# TechBit architecture plan

Status: adopted 2026-12-26. Owner: Karan. Review this file before any change that adds a module, a status, a check or a country.

## 1. What we are building

TechBit reads supplier invoices for manufacturing SMEs (Malaysia first, then any country), checks them against purchase orders, goods receipts, supplier master data and the country's tax rules, and routes anything wrong to a person before money leaves. Buyers pay for three things, and the architecture exists to protect them:

1. **Reads any invoice correctly** (any layout, language, number format, tax structure).
2. **Never lets a wrong invoice through silently** (zero false accepts beats auto-pass rate).
3. **Every decision is explainable and audited** (who/what set each value, why each exception exists).

## 2. Where the code is today (measured)

| Area | Size | State |
|---|---|---|
| Backend services | 16.5k lines, 37 modules | Works; 260 tests pass; holdout 16/16 correct, 0 false accepts |
| `services/documents.py` | 1,119 lines | `create_invoice_from_document` alone is ~550 lines: reads, decides, persists and raises exceptions in one function |
| `services/field_parser.py` | 1,035 lines | Two money readers still coexist (legacy section + row reader) |
| `api/documents.py` | 920 lines, 24 direct DB queries | Route handlers contain business logic |
| Frontend | React/Vite, 11 pages, 2.3k lines | Each page fetches and holds its own state; no shared data layer |
| Tax rules | `tax_packs/*.yaml` per country | Good: country rules are data, not code |

**The main structural risk.** The same checks (supplier identity, PO link, tax, extraction gate) are written four times, in four paths:

| Path | Where | How it decides tax |
|---|---|---|
| Upload | `documents.create_invoice_from_document` | `invoice_assessment.assess_tax` (fixed in round 2) |
| Process / approve | `documents.apply_record_control_checks` | own inline MY-vs-global choice |
| Re-check | `recheck_controls` | own inline MY-vs-global choice (slightly different conditions) |
| Field correction | `documents.correct_invoice_field` | gate re-run **without** the tax decision, so the old single-rate rule returns |

When these disagree, the same invoice gets different answers depending on which button was pressed. Every "fixed it here, broke it there" bug in this project so far has had this shape.

## 3. Target shape

Five layers. Each layer may only call the layers below it.

```
 Interfaces   api/* (thin HTTP), frontend, scripts/benchmarks
     │
 Act          invoice_status (status), exception_helpers (exceptions), audit, persistence
     │
 Decide       invoice_assessment (tax), extraction_gate, invoice_controls (supplier/PO/duplicate/terms)
     │
 Understand   field_parser, table_extraction, tax_text_parse, entity_extraction, jurisdiction
     │
 Read         multilingual_ocr, document_blocks (rows, reading order), money_locale, vocabulary
```

Rules:

1. **One owner per decision.** Each question has exactly one function that answers it, and every path calls that function:

   | Question | Owner |
   |---|---|
   | Is the tax right? Which regime? | `invoice_assessment.assess_tax` (raw extraction) / `assess_stored_invoice` (saved invoice) |
   | Can this extraction be trusted? | `extraction_gate.evaluate_extraction_gate` |
   | What status is the invoice in? | `invoice_status.set_invoice_status` |
   | How is this number written (1.234,56 vs 1,234.56)? | `money_locale.document_number_style` |
   | What labels/tax-ID patterns exist? | `label_synonyms` (field labels, identifier labels) |
   | Supplier / PO / duplicate / payment-terms / tax / extraction findings, and writing them as exceptions | `invoice_controls` |
| Process (controls + matching) and human approval | `invoice_workflow` |

2. **Decide returns findings; Act applies them.** Decision functions return plain data (verdicts, issue lists) and never write to the database. Exactly one place turns findings into exceptions and a status. This is what makes the four paths agree.
3. **Countries are data.** A new country is a YAML tax pack plus vocabulary entries plus fixtures, never an `if country == ...` in a service.
4. **Money is `Decimal`, rounded with one `money2`.** No floats in any amount path.
5. **Every human or machine value is a versioned `InvoiceField`** with its source (`ocr_*`, `rule`, `human`) and evidence. Never overwrite; add a version.
6. **API handlers parse, authorise, call one service function, and shape the response.** No queries or rules in routes.
7. **Guard tests enforce the rules** (like the existing test that forbids direct `inv.status =` assignments). Every new rule above gets one.
8. **Check-then-act flows lock first.** Anything that reads a value and then writes based on it (payment vs remaining balance, exception still open, next field version, duplicate check, audit chain link) first calls `row_locks.lock_invoice` or `row_locks.lock_org`, then reads, writes and commits. Each such flow has a two-connection race test.

## 4. Roadmap

Each step is a small, separately tested slice. Behaviour is pinned first (characterization outputs + holdout), then changed.

### Done (2026-12-26)

| # | Slice | Result |
|---|---|---|
| R6 | `assess_stored_invoice`: process/approve, re-check and field correction use the one tax decision; gate re-runs get the verdict | Three inline tax paths removed; guard test forbids new ones. Fixed: a correct multi-rate invoice stayed in review after every correction (test fails on old code) |
| R6b | Gate trusts a tax verdict only when tax was actually checked | "Nothing checked" no longer counts as "checked and fine" |
| R5 | Identifier labels (tax ID, VAT, registration numbers) moved into `label_synonyms` | One place to add a country's ID labels |
| B1 | `accept_partial` | No crash; never approves while other exceptions are open; payments capped at total minus held amount |
| C1 | Concurrency: payments, exception actions, field versions, duplicate uploads, audit chain | `row_locks` + two-connection race tests (overpayment RM 1,200 on RM 1,000 and a forked audit chain reproduced on old code, fixed) |

### Done (backend close-out, 2026-12-26)

| # | Slice | Result |
|---|---|---|
| A1 | `invoice_controls`: one function per check, one `apply_findings` | Upload, process/approve, re-check and field correction write exceptions only through it (guard test). One wording per exception; process/approve no longer raises supplier_mismatch twice |
| A2 | `create_invoice_from_document` split into read / understand / find PO / gate / link lines / persist | 550 → 342 lines; line-to-PO linking now unit-tested; 36 full uploads byte-identical before/after |
| A3 | `invoice_workflow`: process and approve moved out of HTTP handlers; batch upload uses the same process step | Approval now locks the invoice before deciding |
| B2 | upload-and-process reported awaiting_approval with control exceptions open | Fixed (test fails on old code) |
| C1 | Benchmark scorer read the wrong "expected total" (largest d.dd number anywhere) | Per-dataset total field + app money parser; review reasons reported. Katanaml totals 0% → 96% (also fixed: net/tax/gross totals row), Czech 2% → 48% |

### Done (launch readiness, 2026-12-26)

| # | Slice | Result |
|---|---|---|
| H1 | Hosting: PostgreSQL, Alembic migrations, Docker images + compose, CI on SQLite and PostgreSQL | Whole suite passes on both engines; migrations are the only way the hosted schema changes (test keeps them equal to the models) |
| H2 | Company isolation | Every route that takes an id is called with another company's ids (test fails on a new unfilled route). Fixed: match result readable across companies, match-line results crashing with no company check, any member able to make themselves admin |
| H3 | Accounts | Company sign-up, invitations, password reset/change (other sessions end), per-address sign-in limit, request size limit |
| H4 | Accounting imports | AutoCount / SQL Account / spreadsheet column names, report headers, day-first dates; supplier accounting code; exports post only approved invoices |
| H5 | MyInvois | Check the e-invoice (status, amount, number, both TINs) and reject within 72 hours; off until credentials are set |
| H6 | Subscriptions | Trial, paid-until, grace, read-only when lapsed; staff record payments |
| H7 | Background worker | Batch uploads queued for `python -m app.worker` in hosted mode; resumable, one worker per job |
| A5 | Frontend data layer (first part) | `useApi` / `rowState`: pages say "Loading…" or the error instead of an empty list; Review split (CapturedData) |
| E1 | Czech totals | Phone, account and reference numbers and dates are never totals; Czech total labels. Czech total accuracy 40.4% -> 67.7% (100 docs), false accepts still 0 |

### Next

| # | Slice | Why |
|---|---|---|
| A4 | Retire the legacy money reader in `field_parser` once the row reader agrees on all fixtures | One money reader |
| A5b | Move the remaining pages (Invoices, Exceptions, POs, GRNs) to `useApi` | Same loading/error behaviour everywhere |
| V1 | Validate the AutoCount / SQL Account import names on real customer exports; MyInvois sandbox run with real credentials | Both are built to the published layouts and tested against fakes |
| B1 | Online card/FPX payment for subscriptions | Manual recording is fine for the first customers |

### Later (when customers require it)

| Trigger | Change |
|---|---|
| A second country goes live | Its tax pack + vocabulary + 20 fixtures + holdout set before launch |

**Not doing:** microservices, a rewrite, or a new framework. The current stack fits the product; the problems are duplication and oversized functions, which slices fix.

## 5. How every change is checked

1. Full backend suite (two halves) passes.
2. Characterization diff over the fixture documents: no unexplained change.
3. Private holdout invoices: correct count does not drop; false accepts stay at 0.
4. Frontend: TypeScript check passes.
5. New behaviour gets a test; new rule from section 3 gets a guard test.
