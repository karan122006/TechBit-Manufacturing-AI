"""Jurisdiction pack special tax component checks: split (IN CGST+SGST vs IGST), compound (CA GST+QST), WHT."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from app.services.tax_packs import valid_rates_for_date, _to_date


def round_dec(v: Decimal, decimals: int) -> Decimal:
    q = Decimal(1).scaleb(-decimals) if decimals > 0 else Decimal("1")
    return v.quantize(q, rounding=ROUND_HALF_UP)


def rate_subtype(pack: dict, r_val: Decimal, inv_date: Any) -> str:
    hist = [e for e in pack.get("rates", []) if Decimal(str(e["rate"])) == r_val]
    if hist:
        d = _to_date(inv_date) if inv_date is not None else None
        for e in hist:
            ef_to = _to_date(e.get("effective_to"))
            ef_from = _to_date(e.get("effective_from"))
            if ef_to and (d is None or d > ef_to):
                return "old_superseded_rate"
            if ef_from and d and d < ef_from:
                return "wrong_rate_for_jurisdiction"
    return "wrong_rate_for_jurisdiction"


def check_withholding_lines(
    pack: dict, wht_lines: list[dict], inv_sub: Optional[Decimal], line_sum: Decimal,
    decimals: int, issues: list[dict], tax_issues: list[dict], checks_run: list[str],
) -> None:
    wht_cfg = pack.get("withholding") or {}
    if not wht_lines or not wht_cfg.get("supported"):
        return
    checks_run.append("withholding_arithmetic")
    valid_w = [Decimal(str(x)) for x in wht_cfg.get("valid_rates", [])]
    base_for_wht = inv_sub if inv_sub is not None else (line_sum if line_sum > 0 else None)
    for wl in wht_lines:
        wr = None
        if wl.get("rate") is not None:
            wr = Decimal(str(wl["rate"]))
            # parse_amounts_by_labels preserves the printed percentage value;
            # convert it to a fraction whenever the source line has '%'.
            wr_frac = wr / Decimal("100") if "%" in str(wl.get("line", "")) else (wr / Decimal("100") if wr > Decimal("1") else wr)
            if valid_w and all(abs(wr_frac - v) > Decimal("0.002") for v in valid_w):
                # Only flag explicit printed WHT % when clearly wrong and no % label noise
                ti = {"type": "incorrect_tax", "subtype": "withholding_rate_invalid", "detail": f"Withholding rate {wl.get('rate')}% not valid for {pack['country']} withholding rules"}
                tax_issues.append(ti); issues.append(ti)
        if base_for_wht and wl["amount"] is not None and base_for_wht > 0 and wr is not None:
            exp_w = round_dec(base_for_wht * wr_frac, decimals)
            if abs(wl["amount"] - exp_w) > Decimal("0.06"):
                ti = {"type": "incorrect_tax", "subtype": "withholding_amount_mismatch", "detail": f"Withholding amount {wl['amount']} != base {base_for_wht} x rate {wr_frac} (expected {exp_w})"}
                tax_issues.append(ti); issues.append(ti)


def check_split_tax(
    pack: dict, band_lines: list[dict], tax_bands: Optional[list[dict]], inv_sub: Optional[Decimal],
    line_sum: Decimal, inv_tax: Decimal, inv_date: Any, text_low: str, decimals: int,
    issues: list[dict], tax_issues: list[dict], computed_tax_bands: list[dict], checks_run: list[str],
) -> bool:
    """Run CGST+SGST vs IGST checks when applicable; returns True if handled."""
    split_cfg = pack.get("split_components")
    has_split_label = any(b["label"] in ("CGST", "SGST", "IGST") for b in band_lines) or any(k in text_low for k in ("cgst", "sgst", "igst"))
    if not split_cfg or split_cfg.get("mode") != "cgst_sgst_or_igst" or not has_split_label:
        return False

    checks_run.append("split_cgst_sgst_vs_igst")
    cgst = next((b for b in band_lines if b["label"] == "CGST"), None)
    sgst = next((b for b in band_lines if b["label"] == "SGST"), None)
    igst = next((b for b in band_lines if b["label"] == "IGST"), None)

    cgst_amt = Decimal(str(cgst["tax"])) if cgst and cgst.get("tax") is not None else Decimal("0")
    sgst_amt = Decimal(str(sgst["tax"])) if sgst and sgst.get("tax") is not None else Decimal("0")
    igst_amt = Decimal(str(igst["tax"])) if igst and igst.get("tax") is not None else Decimal("0")

    if igst and igst_amt > 0 and (cgst_amt > 0 or sgst_amt > 0):
        ti = {"type": "incorrect_tax", "subtype": "split_tax_double_charged", "detail": "Both IGST and CGST/SGST charged on same supply"}
        tax_issues.append(ti); issues.append(ti)

    split_rate = None
    if igst and igst.get("rate") is not None:
        split_rate = Decimal(str(igst["rate"]))
    elif cgst and cgst.get("rate") is not None:
        split_rate = Decimal(str(cgst["rate"])) * Decimal("2")
    for tb in (tax_bands or []):
        if tb.get("rate") is not None:
            split_rate = Decimal(str(tb["rate"]))

    base_for_split = inv_sub if inv_sub is not None else line_sum
    if split_rate is not None and base_for_split:
        allowed = valid_rates_for_date(pack, inv_date, doc_text=text_low)
        if split_rate > 0 and split_rate not in allowed:
            st = rate_subtype(pack, split_rate, inv_date)
            ti = {"type": "incorrect_tax", "subtype": st, "detail": f"GST rate {split_rate * 100}% invalid on {inv_date} for India"}
            tax_issues.append(ti); issues.append(ti)

        expected_total_gst = round_dec(base_for_split * split_rate, decimals)
        half_each = round_dec(expected_total_gst / Decimal("2"), decimals)

        if igst is not None:
            if abs(igst_amt - expected_total_gst) > Decimal("0.06"):
                ti = {"type": "incorrect_tax", "subtype": "split_igst_amount_mismatch", "detail": f"IGST {igst_amt} != base {base_for_split} x rate {split_rate} (expected {expected_total_gst})"}
                tax_issues.append(ti); issues.append(ti)
            computed_tax_bands.append({"label": "IGST", "rate": str(split_rate), "base": str(base_for_split), "expected_tax": str(expected_total_gst), "actual_tax": str(igst_amt)})

        if cgst is not None or sgst is not None or not igst:
            if cgst is None:
                ti = {"type": "incorrect_tax", "subtype": "missing_tax_on_taxable_supply", "detail": "CGST component missing on intra-state GST invoice"}
                tax_issues.append(ti); issues.append(ti)
            else:
                if abs(cgst_amt - half_each) > Decimal("0.06"):
                    ti = {"type": "incorrect_tax", "subtype": "split_component_amount_mismatch", "detail": f"CGST {cgst_amt} != half GST {half_each} (base {base_for_split} x {split_rate}/2)"}
                    tax_issues.append(ti); issues.append(ti)
                computed_tax_bands.append({"label": "CGST", "rate": str(split_rate / 2), "base": str(base_for_split), "expected_tax": str(half_each), "actual_tax": str(cgst_amt)})
            if sgst is None:
                ti = {"type": "incorrect_tax", "subtype": "missing_tax_on_taxable_supply", "detail": "SGST component missing on intra-state GST invoice"}
                tax_issues.append(ti); issues.append(ti)
            else:
                if abs(sgst_amt - half_each) > Decimal("0.06"):
                    ti = {"type": "incorrect_tax", "subtype": "split_component_amount_mismatch", "detail": f"SGST {sgst_amt} != half GST {half_each} (base {base_for_split} x {split_rate}/2)"}
                    tax_issues.append(ti); issues.append(ti)
                computed_tax_bands.append({"label": "SGST", "rate": str(split_rate / 2), "base": str(base_for_split), "expected_tax": str(half_each), "actual_tax": str(sgst_amt)})

    # Total tax sum check (sum of printed components vs total tax)
    comp_total = (igst_amt if igst is not None else Decimal("0")) + (cgst_amt if cgst is not None else Decimal("0")) + (sgst_amt if sgst is not None else Decimal("0"))
    if inv_tax is not None and abs(comp_total - inv_tax) > Decimal("0.06") and (cgst is not None or sgst is not None or igst is not None):
        # Only flag when all printed component amounts were found
        expected_present = sum(1 for x in (igst, cgst, sgst) if x is not None)
        if expected_present == (1 if igst is not None else 2):
            ti = {"type": "incorrect_tax", "subtype": "split_component_total_mismatch", "detail": f"Sum of GST components {comp_total} != invoice tax {inv_tax}"}
            tax_issues.append(ti); issues.append(ti)
    return True


def check_compound_or_alternative(
    pack: dict, band_lines: list[dict], inv_sub: Optional[Decimal], line_sum: Decimal, inv_tax: Decimal,
    text_low: str, decimals: int, issues: list[dict], tax_issues: list[dict], computed_tax_bands: list[dict], checks_run: list[str],
) -> bool:
    """Run CA alternative component sets (GST+QST, GST+PST, HST, GST-only) when applicable."""
    alt_sets = pack.get("alternative_component_sets") or []
    if not alt_sets:
        return False
    band_labels = {b["label"] for b in band_lines}
    is_ca_style = bool(band_labels & {"GST", "HST", "QST", "PST"})
    if not is_ca_style:
        return False
    # Repeated GST bands are ordinary multi-rate supplies, not a Canadian
    # compound/alternative component set. Let the generic band validator
    # handle their separate bases.
    if len(band_lines) > 1 and len(band_labels) == 1:
        return False
    if "reverse charge" in text_low or "reverse-charge" in text_low:
        return False

    checks_run.append("compound_or_alternative_tax_components")
    cand_sets = []
    for cs in alt_sets:
        req_all = cs.get("labels_all") or []
        req_any = cs.get("labels_any") or []
        if req_all and all(lbl in band_labels for lbl in req_all):
            if not req_any or any(la in band_labels for la in req_any):
                cand_sets.append(cs)

    if "HST" in band_labels:
        hst_rates = sorted({Decimal(str(e["rate"])) for e in pack.get("rates", []) if "hst" in str(e.get("kind", ""))})
        cand_sets = [{"id": f"hst_{hr}", "components": [{"name": "HST", "rate": str(hr), "base": "net"}]} for hr in hst_rates]
    elif not cand_sets:
        cand_sets = [{"id": "gst_only", "components": [{"name": "GST", "rate": str(pack.get("standard_rate", "0.05")), "base": "net"}]}]

    base_c = inv_sub if inv_sub is not None else line_sum
    any_set_ok = False
    best_details = ""
    best_bands: list[dict] = []

    for cs in cand_sets:
        set_errs: list[str] = []
        comp_sum = Decimal("0")
        bands_here: list[dict] = []
        found_count = 0
        for comp in cs["components"]:
            clabel = comp["name"]
            b_line = next((b for b in band_lines if b["label"] == clabel and b["rate"] is not None), None)
            if b_line is None or b_line.get("tax") is None:
                set_errs.append(f"{clabel} component line missing")
                continue
            found_count += 1
            c_rate = Decimal(str(comp["rate"]))
            comp_actual = Decimal(str(b_line["tax"]))
            if base_c is not None:
                if "prices include tax" in text_low or "tax inclusive" in text_low:
                    expected_c = round_dec(base_c * c_rate / (Decimal("1") + c_rate), decimals)
                else:
                    expected_c = round_dec(base_c * c_rate, decimals)
                if abs(comp_actual - expected_c) > Decimal("0.06"):
                    set_errs.append(f"{clabel} {comp_actual} != base {base_c} x {c_rate} (expected {expected_c})")
            else:
                expected_c = None
            comp_sum += comp_actual
            bands_here.append({"label": clabel, "rate": str(c_rate), "base": str(base_c) if base_c is not None else None, "expected_tax": str(expected_c) if expected_c is not None else None, "actual_tax": str(comp_actual)})
        if inv_tax is not None and inv_tax > 0 and found_count == len(cs["components"]) and abs(comp_sum - inv_tax) > Decimal("0.06"):
            set_errs.append(f"Sum of components {comp_sum} != total tax {inv_tax}")
        if not set_errs:
            any_set_ok = True
            computed_tax_bands.extend(bands_here)
            break
        if len(set_errs) < len(best_details.split("; ")) or not best_details:
            best_details = "; ".join(set_errs)
            best_bands = bands_here

    if not any_set_ok:
        ti = {"type": "incorrect_tax", "subtype": "compound_component_mismatch", "detail": best_details or "Tax component combination invalid"}
        tax_issues.append(ti); issues.append(ti)
        computed_tax_bands.extend(best_bands)
    return True
