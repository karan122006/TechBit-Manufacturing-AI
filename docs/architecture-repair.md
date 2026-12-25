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
| 0 | Safety net: characterization capture of 52 fixtures + failing pattern tests | Characterization tests | low | captured; new tests fail for the right reason | done |
| 1 | Digital PDFs: no tilt estimation | Introduce Parameter (`estimate_tilt`) | low | pattern rows correct; 227 still pass; fixture diff only improves | |
| 2 | Identifier-aware amount extraction | Extract Function (`is_identifier_token`), Replace Inline Code with Function Call | medium | tax-ID digits never become amounts | |
| 3 | Totals pairing on rows (if still needed after 1) | Substitute Algorithm | medium | right-hand totals read | |

**Bugs found, not fixed:** (filled in as found)
**Next step:** slice 1
