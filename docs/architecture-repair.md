# Architecture repair — invoice reading generalisation

**Pain:** Invoices that don't look like our own generated layout are misread. On independent holdout invoices (different but ordinary layouts), 0/6 correct invoices auto-pass; subtotal/tax are "unreadable" or tax-ID digits are taken as the tax amount. Every fix so far patched individual parsers and made other layouts regress.

**Root causes**
1. **Layout phase reconstructs rows wrongly on digital PDFs** (high confidence). `document_blocks._group_rows_and_segments` estimates page tilt from pairs of word centres (dx 40–500, |dy/dx| < 0.12). On layouts with a label column and a value column, pairs from *adjacent* rows dominate and the median slope is non-zero (0.0407 on a straight PDF vs 0.0 on our Malaysian template). Rows are then sheared: labels separated from their amounts, the table header merged into line 1, reading order scrambled. Every downstream parser receives broken rows. Evidence: `document_blocks.py:105-122`; measured slope per file. Text-layer PDFs never need deskewing.
2. **Money/tax values are picked from tokens without knowing what the token is** (high confidence). Amount candidates are taken from any digit run near a tax word, so `USt-IdNr DE987654321` (USt = VAT) yields tax 987,654,321 and `GST Reg No M2-…` yields 2.00. There is no notion of "this token is an identifier".
3. **Label→value pairing relies on segments, not rows** (medium — verify after 1). Right-hand totals blocks render label and amount as separate segments split at a wide gap; parsers that read segments can't pair them.

**Target:** one layout phase that produces correct reading-order rows for every source (digital: no tilt; OCR: tilt estimated from same-line pairs only), and value extraction that rejects identifier tokens. No new layers; parsers keep their interfaces.

**Not doing:** rewriting field_parser (1,000+ lines) or unifying the three tax parsers now — high risk, and root causes 1–3 explain the observed failures. OCR tilt estimator unchanged in this pass (separate slice, needs scan fixtures).

**Check command:** `pytest tests/` (two halves) + characterization diff over 52 fixture documents (`tools/capture.py`) + new `tests/test_layout_generalisation.py`.
**Baseline:** e12191a — 227 passed, 0 failed (2 skipped e2e). 52 fixture outputs recorded.

| # | Slice | Techniques | Risk | Done when | Status |
|---|---|---|---|---|---|
| 0 | Safety net: characterization capture of 52 fixtures; failing pattern tests | Characterization tests | low | captured; tests fail for the right reason | done |
| 1 | Digital PDFs: no tilt estimation | Introduce Parameter (`estimate_tilt`) | low | rows correct; guarded by tests/test_layout_rows.py | done |
| 2 | Line numbers read per column cell | Extract Function (`row_cells`) | low | "SB-2 150 8.20 1,230.00" no longer one token | done |
| 3 | Money: "51,200" = 51200 | Substitute Algorithm (one rule) | low | money tests + fixtures unchanged | done |
| 4 | One row-based totals reader, used only when current values don't add up | Extract Function, Substitute Algorithm (guarded) | medium | 52 fixtures unchanged; pattern tests pass | done |
| 5 | full_text from rows; English "Consumption Tax"; line-triple ranking bug; legacy lines replaced only when global lines match subtotal | Substitute Algorithm | medium | 6 fixtures improve (all verified vs labels), none regress | done |
| 6 | Jurisdiction detection: tax IDs with spaces (GB 123 4567 89), TRN + AED weight | — | low | AE/GB invoices detected | next |
| 7 | Retire the legacy money section in field_parser once the row reader has run in production | Remove Dead Code | medium | legacy and row reader agree on all fixtures | later |

**Result (independent holdout, 16 invoices):** 4/16 correct before (e12191a) -> 14/16 after; 0 false accepts before and after. Remaining 2 are slice 6 (sent to review, values read correctly).
**Fixture diff vs baseline (52 docs):** 7 changed, all improvements verified field-by-field against labels; 0 regressions.
**Tests:** 227 -> 237 passed (10 new), 0 failed.

**Bugs found, not fixed:**
- jurisdiction: GB tax-ID regex requires no spaces; AE TRN+AED below 0.50 confidence (slice 6).
- OCR tilt estimator (document_blocks `_group_rows_and_segments`, estimate_tilt=True path) uses the same adjacent-row pairs and can shear rows on scans; needs scan fixtures to fix safely.
- Two money parsers still exist (field_parser section 5 and tax_text_parse fallback); the row reader now arbitrates, but the duplication remains (slice 7).

**Next step:** slice 6.


---

# Round 2 — consistency repair (branch stage-3-arch-repair, on main 5e10291)

**Pain:** the same invoice got different answers from different parts of the product (gate said
"Invalid DE/JP tax rate" on correct multi-rate invoices while the tax checker said pass; the buyer
kit and benchmarks used a different validator call and OCR setting than the app); invoice knowledge
(number format, rounding) duplicated with drift; invoice status changed from six modules.

| # | Slice | Techniques | Status |
|---|---|---|---|
| R1 | `invoice_assessment.assess_tax` — one tax decision (MY vs global) used by upload flow, gate, buyer kit, C2 benchmark | Extract Function, Move Function | done |
| R2 | Gate skips its single-rate rule when the tax decision found no tax issue; unchanged otherwise (Stage 2 review/exception split kept) | Substitute Algorithm (guarded) | done |
| R3 | One `money2`; one `document_number_style` replaces four regex copies | Inline/Move Function | done |
| R4 | `invoice_status.set_invoice_status` owns status changes; guard test forbids direct assignment | Encapsulate Variable | done |
| R5 | Labels and tax-ID patterns into one vocabulary (label_synonyms) for totals reader + table parser | Move Function | next |
| R6 | recheck_controls and field-correction re-evaluation call assess_tax | Replace Inline Code with Function Call | next |

**Proof:** 254 tests passed (was 245 on main); 62 fixture + holdout documents unchanged through R3;
independent holdout 16/16, 0 false accepts; no correct invoice carries an "Invalid tax rate" gate reason.

**Bugs found, not fixed (need a product decision):**
- `services/exceptions.py` accept_partial: `INV_PARTIAL` is undefined -> crash when hold_amount > 0.
- accept_partial without a hold sets the invoice to approved even when other exceptions are open
  (the approve action checks for them).
- C1 benchmark: Katanaml totals accuracy 0% looks like a scoring bug.
