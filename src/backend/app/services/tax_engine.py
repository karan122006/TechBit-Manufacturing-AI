"""Universal jurisdiction-pack tax & arithmetic engine (Stage 3 Part A).

Pure Decimal math everywhere (never floats). Never approves or pays anything.

Verdicts:
  - 'pass'   : jurisdiction verified (high confidence) AND all applicable tax & arithmetic checks pass.
  - 'flag'   : arithmetic or tax regime error found (incorrect_tax, line/subtotal/total mismatch, bad tax ID format, currency mismatch).
  - 'review' : jurisdiction unknown or low confidence -> universal arithmetic ONLY is run, and invoice is
               sent to review with 'tax regime not verified' (never silently passed, never failed as wrong tax).

MY legacy entry point (app.services.tax_validation.validate_invoice_tax_and_math) reads MY pack values
so Stage 2 Malaysian checks behave identically from pack data.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from app.services.jurisdiction import detect_jurisdiction, normalize_script_text
from app.services.label_synonyms import contains_label
from app.services.tax_packs import (
    effective_rate_entries, load_pack, match_any_wording, valid_rates_for_date, validate_tax_id_format,
)
from app.services.tax_text_parse import (
    is_credit_note_text, is_explicit_tax_inclusive, parse_amounts_by_labels,
    parse_labelled_tax_id, parse_tax_lines, _CHARGE_RE, _FREIGHT_RE, _WHT_RE,
)
from app.services.tax_components import (
    check_compound_or_alternative, check_split_tax, check_withholding_lines, rate_subtype, round_dec,
)


def _g(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _dec(v: Any, default: Optional[Decimal] = None) -> Optional[Decimal]:
    if v is None or v == "":
        return default
    try:
        return Decimal(str(v))
    except Exception:
        return default


def _supply_kind_of_line(ln: Any) -> str:
    from app.services.tax_validation import is_service_line
    return "services" if is_service_line(_g(ln, "description"), _g(ln, "uom")) else "goods"


def _my_service_tax_rule_applies(inv_date: Any, pack: dict) -> bool:
    if inv_date is None:
        return True
    from app.services.tax_packs import _to_date
    d = _to_date(inv_date)
    start = _to_date(pack.get("service_tax_on_goods_applies_from", "2018-09-01"))
    return d >= start if (d and start) else True


def _explicit_zero_exempt(doc_text: str, pack: dict) -> bool:
    if not doc_text:
        return False
    low = normalize_script_text(doc_text).lower()
    for w in ("zero-rated", "zero rated", "zero rate", "gst-free", "gst free", "exempt"):
        if w in low:
            return True
    for w in pack.get("exempt_wording", []):
        wl = str(w).lower()
        if len(wl) >= 4 and wl != "0%" and wl in low:
            return True
    return False


def validate_invoice_global(
    invoice: Any,
    lines: list[Any],
    pack_code: Optional[str] = None,
    currency: Optional[str] = None,
    tax_id: Optional[str] = None,
    invoice_date: Any = None,
    doc_text: Optional[str] = None,
    printed_tax_rate: Any = None,
    tax_bands: Optional[list[dict[str, Any]]] = None,
    charges: Any = None,
    withholding: Any = None,
    prices_inclusive: Optional[bool] = None,
    tax_currency: Optional[str] = None,
    is_credit_note: Optional[bool] = None,
) -> dict[str, Any]:
    """Run universal arithmetic + jurisdiction pack tax checks on an invoice (pure function)."""
    inv_sub = _dec(_g(invoice, "subtotal"))
    inv_tax = _dec(_g(invoice, "tax"), Decimal("0")) or Decimal("0")
    inv_total_raw = _g(invoice, "total")
    inv_total = _dec(inv_total_raw, Decimal("0")) or Decimal("0")
    inv_freight = _dec(_g(invoice, "freight"), Decimal("0")) or Decimal("0")
    inv_date = invoice_date if invoice_date is not None else _g(invoice, "invoice_date")
    inv_ccy = str(currency or _g(invoice, "currency") or "").upper() or None
    txt_norm = normalize_script_text(doc_text or "")
    text_low = txt_norm.lower()

    if is_credit_note is None:
        is_credit_note = (inv_total < 0 or (inv_sub is not None and inv_sub < 0) or is_credit_note_text(txt_norm))
    if prices_inclusive is None:
        prices_inclusive = is_explicit_tax_inclusive(txt_norm)

    # --- Jurisdiction detection ---
    det = detect_jurisdiction(txt_norm, currency=inv_ccy, tax_id=tax_id, invoice_date=inv_date)
    resolved_code = (str(pack_code).upper() if pack_code else det["country"])
    regime_verified_jurisdiction = bool(pack_code) or det["is_high_confidence"]
    j_conf = Decimal("1") if pack_code else Decimal(str(det["confidence"]))

    pack = load_pack(resolved_code) if resolved_code else None
    style = "european" if (pack and pack.get("decimal_style") == "european") else "standard"
    decimals = int(pack.get("rounding", {}).get("decimals", 2)) if pack else 2
    arith_tol = Decimal("0.05") if decimals >= 2 else Decimal("0.5")
    if pack and pack.get("tolerances", {}).get("arithmetic") is not None and resolved_code == "MY":
        arith_tol = Decimal(str(pack["tolerances"]["arithmetic"]))

    issues: list[dict[str, Any]] = []
    review_reasons: list[str] = []
    checks_run: list[str] = []
    computed_tax_bands: list[dict[str, Any]] = []
    expected_total_repr: Optional[Decimal] = None

    # Missing values are a readability problem, not evidence of bad tax math.
    # Stop before arithmetic so an unreadable correct invoice cannot be
    # misclassified as an incorrect-tax document.
    missing_fields = []
    if inv_sub is None:
        missing_fields.append("subtotal")
    if inv_total_raw is None or _dec(inv_total_raw) is None:
        missing_fields.append("total")
    tax_expected = (
        _g(invoice, "tax") is not None
        or printed_tax_rate is not None
        or tax_bands
        or contains_label(txt_norm, "tax")
    )
    if _g(invoice, "tax") is None and tax_expected:
        missing_fields.append("tax")
    if missing_fields:
        issues = [{
            "type": "field_unreadable",
            "field": field,
            "detail": f"Could not read {field} from the invoice",
        } for field in missing_fields]
        review_reasons = [f"could not read {field}" for field in missing_fields]
        checks_run.append("required_field_readability")
        return _build_result(
            verdict="review", issues=issues, tax_issues=[],
            review_reasons=review_reasons, country=resolved_code,
            j_conf=j_conf, det=det, tax_regime_verified=False,
            checks_run=checks_run, line_sum=Decimal("0"),
            expected_total=None, bands=[], inv_tax=inv_tax,
            inv_sub=inv_sub, arithmetic_valid=False,
        )

    # ================= 1. UNIVERSAL ARITHMETIC (every jurisdiction incl. unknown) =================
    checks_run.append("line_amount_equals_qty_x_price_minus_discount")
    line_sum = Decimal("0")
    line_errors: list[str] = []
    for idx, ln in enumerate(lines or [], start=1):
        qty = _dec(_g(ln, "qty"), Decimal("0")) or Decimal("0")
        price = _dec(_g(ln, "unit_price"), Decimal("0")) or Decimal("0")
        amt = _dec(_g(ln, "amount"), Decimal("0")) or Decimal("0")
        disc = _dec(_g(ln, "discount"), Decimal("0")) or Decimal("0")
        dpct = _dec(_g(ln, "discount_pct"))
        if dpct is not None:
            disc = round_dec(qty * price * (dpct / Decimal("100")), decimals)
        exp_line = round_dec(qty * price - disc, decimals)
        line_sum += amt
        ok = abs(amt - exp_line) <= arith_tol or (is_credit_note and abs(amt + exp_line) <= arith_tol)
        if not ok:
            line_errors.append(f"Line {_g(ln, 'line_no', idx)}: amount {amt} != qty {qty} x price {price} - discount {disc} (expected {exp_line})")
    line_sum = round_dec(line_sum, 2 if decimals >= 2 else decimals)
    if line_errors:
        issues.append({"type": "line_arithmetic_mismatch", "detail": "; ".join(line_errors)})

    checks_run.append("sum_of_lines_equals_subtotal")
    if inv_sub is not None and lines and not (prices_inclusive and abs(inv_total - line_sum) <= arith_tol):
        if abs(inv_sub - line_sum) > arith_tol and not (is_credit_note and abs(inv_sub + line_sum) <= arith_tol):
            issues.append({"type": "subtotal_mismatch", "detail": f"Subtotal {inv_sub} != sum of line amounts {line_sum}", "expected": str(line_sum), "actual": str(inv_sub)})

    if charges is None:
        ch_list = parse_amounts_by_labels(txt_norm, _CHARGE_RE, style=style)
        charges_dec = sum((c["amount"] for c in ch_list), Decimal("0")) if ch_list else Decimal("0")
    else:
        charges_dec = _dec(charges, Decimal("0")) or Decimal("0")

    wht_lines = parse_amounts_by_labels(txt_norm, _WHT_RE, style=style)
    wht_dec = (_dec(withholding, Decimal("0")) or Decimal("0")) if withholding is not None else (sum((w["amount"] for w in wht_lines), Decimal("0")) if wht_lines else Decimal("0"))

    freight_dec = inv_freight
    freight_added_to_subtotal = False
    if freight_dec == 0 and txt_norm:
        fr_lines = parse_amounts_by_labels(txt_norm, _FREIGHT_RE, style=style)
        if fr_lines and (inv_sub is None or (line_sum and abs(inv_sub - line_sum) <= arith_tol) or not lines):
            # Add text freight into total equation only when line amounts sum to subtotal (freight outside line subtotal) or no lines
            if inv_sub is None or not lines or abs(inv_sub - line_sum) <= arith_tol:
                freight_dec = sum((f["amount"] for f in fr_lines), Decimal("0"))

    checks_run.append("subtotal_plus_taxes_plus_charges_minus_withholding_equals_total")
    if inv_total_raw is not None:
        base_sub = inv_sub if inv_sub is not None else (line_sum if lines else None)
        if prices_inclusive and base_sub is not None:
            expected_total_repr = round_dec(base_sub + charges_dec + freight_dec - wht_dec, decimals)
            total_ok = abs(inv_total - expected_total_repr) <= arith_tol
        elif base_sub is not None:
            expected_total_repr = round_dec(base_sub + inv_tax + freight_dec + charges_dec - wht_dec, decimals)
            total_ok = abs(inv_total - expected_total_repr) <= arith_tol or (is_credit_note and abs(inv_total + expected_total_repr) <= arith_tol)
        else:
            total_ok = True
        if not total_ok and expected_total_repr is not None:
            issues.append({
                "type": "total_mismatch",
                "detail": f"Total {inv_total} != subtotal {base_sub} + tax {inv_tax} + freight {freight_dec} + charges {charges_dec} - withholding {wht_dec} = {expected_total_repr}",
                "expected": str(expected_total_repr), "actual": str(inv_total),
            })

    checks_run.append("currency_consistency")
    import re as _re
    ccy_mentions = set(m.group(1).upper() for m in _re.finditer(r"\b(USD|EUR|MYR|SGD|GBP|IDR|THB|VND|PHP|INR|AED|SAR|AUD|NZD|JPY|CNY|SEK|CZK|UAH|CAD)\b", txt_norm))
    detected_tax_ccy = tax_currency
    if not detected_tax_ccy:
        for bl in parse_tax_lines(txt_norm, pack=pack, default_style=style):
            tc = bl.get("tax_currency")
            if tc and inv_ccy and tc != inv_ccy:
                detected_tax_ccy = tc
                break
    if inv_ccy and detected_tax_ccy and detected_tax_ccy != inv_ccy:
        has_fx_rate = any(k in text_low for k in ("exchange rate", "fx rate", "kurs", "taux de change", "exchange:"))
        if not has_fx_rate:
            issues.append({
                "type": "currency_mismatch",
                "detail": f"Tax currency {detected_tax_ccy} differs from declared currency {inv_ccy} without an exchange rate",
            })
    allowed_ccys = {c for c in (inv_ccy, detected_tax_ccy) if c}
    if inv_ccy and ccy_mentions:
        if inv_ccy not in ccy_mentions:
            issues.append({"type": "currency_mismatch", "detail": f"Declared currency {inv_ccy} does not appear in document currency labels ({sorted(ccy_mentions)})"})
        unexplained = ccy_mentions - allowed_ccys
        if unexplained and detected_tax_ccy is None:
            has_fx_rate = any(k in text_low for k in ("exchange rate", "fx rate", "kurs", "taux de change", "exchange:"))
            if not has_fx_rate or len(unexplained) > 1:
                issues.append({"type": "currency_mismatch", "detail": f"Multiple currencies without stated exchange rate context: declared {inv_ccy}, found {sorted(ccy_mentions)}"})

    arithmetic_valid = not issues

    # ================= 2. UNKNOWN / LOW-CONFIDENCE JURISDICTION -> UNIVERSAL ONLY + REVIEW =================
    if not regime_verified_jurisdiction or pack is None:
        review_reasons.append("tax regime not verified")
        return _build_result(
            verdict="review", issues=issues, tax_issues=[], review_reasons=review_reasons,
            country=None, j_conf=j_conf, det=det, tax_regime_verified=False, checks_run=checks_run,
            line_sum=line_sum, expected_total=expected_total_repr, bands=computed_tax_bands,
            inv_tax=inv_tax, inv_sub=inv_sub, arithmetic_valid=arithmetic_valid,
        )

    # ================= 3. PACK-SPECIFIC TAX CHECKS (verified jurisdiction) =================
    tax_issues: list[dict[str, Any]] = []
    checks_run.append("pack_effective_rate_and_arithmetic")
    rc_hit = match_any_wording(txt_norm, pack.get("reverse_charge_wording", []))
    exempt_hit = _explicit_zero_exempt(txt_norm, pack)

    label_id = tax_id or parse_labelled_tax_id(txt_norm)
    checks_run.append("tax_id_format")
    if label_id and not validate_tax_id_format(pack, label_id):
        ti = {"type": "tax_id_format_invalid", "subtype": "tax_id_format_invalid", "detail": f"Tax ID '{label_id}' does not match {pack['country']} tax ID format ({pack.get('tax_id_regex')})"}
        tax_issues.append(ti); issues.append(ti)

    parsed_lines = parse_tax_lines(txt_norm, pack=pack, default_style=style)
    band_lines = [b for b in parsed_lines if not b["is_total_summary"] and b.get("rate") is not None]

    check_withholding_lines(pack, wht_lines, inv_sub, line_sum, decimals, issues, tax_issues, checks_run)

    if rc_hit:
        checks_run.append("reverse_charge_zero_vat")
        if inv_tax > (Decimal("0.05") if decimals >= 2 else Decimal("0.5")):
            ti = {"type": "incorrect_tax", "subtype": "reverse_charge_with_tax", "detail": f"Reverse charge wording '{rc_hit}' present but supplier charged tax {inv_tax} (expected 0)"}
            tax_issues.append(ti); issues.append(ti)

    handled_by_special = check_split_tax(
        pack, band_lines, tax_bands, inv_sub, line_sum, inv_tax, inv_date, text_low, decimals,
        issues, tax_issues, computed_tax_bands, checks_run,
    )
    if not handled_by_special:
        handled_by_special = check_compound_or_alternative(
            pack, band_lines, inv_sub, line_sum, inv_tax, text_low, decimals,
            issues, tax_issues, computed_tax_bands, checks_run,
        )

    if not handled_by_special:
        bands_in: list[dict[str, Any]] = []
        if tax_bands:
            for tb in tax_bands:
                bands_in.append({
                    "label": str(tb.get("label") or ""), "rate": _dec(tb.get("rate")),
                    "base": _dec(tb.get("base"), inv_sub if inv_sub is not None else line_sum),
                    "actual_tax": _dec(tb.get("tax"), inv_tax),
                })
        elif band_lines:
            for b in band_lines:
                br = Decimal(str(b["rate"]))
                bb = Decimal(str(b["base"])) if b.get("base") is not None else (
                    inv_sub if len([x for x in band_lines if Decimal(str(x["rate"])) > 0]) <= 1 and inv_sub is not None else None
                )
                bt = Decimal(str(b["tax"])) if b.get("tax") is not None else Decimal("0")
                bands_in.append({"label": b["label"], "rate": br, "base": bb, "actual_tax": bt})
        elif (inv_sub is not None or lines) and (inv_tax is not None):
            pr = _dec(printed_tax_rate) if printed_tax_rate is not None else _dec(_g(invoice, "tax_rate"))
            if pr is not None and pr > Decimal("1"):
                pr = pr / Decimal("100")
            bands_in.append({"label": "invoice", "rate": pr, "base": inv_sub if inv_sub is not None else line_sum, "actual_tax": inv_tax})

        rates_in_bands = sorted({b["rate"] for b in bands_in if b["rate"] is not None and b["rate"] > 0})
        allowed_any_kind = valid_rates_for_date(pack, inv_date, doc_text=text_low)

        for r_val in rates_in_bands:
            if not pack.get("arithmetic_only"):
                kinds = {_supply_kind_of_line(l) for l in lines} if lines else set()
                sk = next(iter(kinds)) if len(kinds) == 1 else None
                allowed_sk = valid_rates_for_date(pack, inv_date, supply_kind=sk, doc_text=text_low) if sk else allowed_any_kind
                if r_val not in allowed_sk and r_val not in allowed_any_kind:
                    st = rate_subtype(pack, r_val, inv_date)
                    detail = f"Rate {r_val * 100}% is not valid for {pack['country']} on {inv_date or 'current date'}" if st == "old_superseded_rate" else f"Rate {r_val * 100}% is not a valid {pack['country']} tax rate"
                    ti = {"type": "incorrect_tax", "subtype": st, "detail": detail, "rate": str(r_val)}
                    tax_issues.append(ti); issues.append(ti)
                elif sk == "goods" and resolved_code == "MY" and r_val in {Decimal(str(x)) for x in pack.get("service_tax_on_goods_rates", [])} and _my_service_tax_rule_applies(inv_date, pack):
                    ti = {"type": "incorrect_tax", "subtype": "service_tax_on_goods", "detail": f"6% service tax applied to goods lines ({', '.join(str(_g(l, 'description') or '')[:30] for l in lines[:3])}) — 6% is service tax rate"}
                    tax_issues.append(ti); issues.append(ti)

            r_bands = [b for b in bands_in if b["rate"] == r_val]
            bases_known = all(b.get("base") is not None for b in r_bands)
            if bases_known:
                sum_base = sum((b["base"] for b in r_bands), Decimal("0"))
                if (
                    pack.get("rounding", {}).get("mode") == "per_line"
                    and lines
                    and not prices_inclusive
                    and any(_dec(_g(l, "tax_rate")) is not None for l in lines)
                ):
                    exp_tax = Decimal("0")
                    matched_lines = 0
                    for ln in lines:
                        lr = _dec(_g(ln, "tax_rate"))
                        if lr is not None and lr > Decimal("1"):
                            lr = lr / Decimal("100")
                        if lr is None or lr == r_val:
                            q = _dec(_g(ln, "qty"), Decimal("0")) or Decimal("0")
                            pr = _dec(_g(ln, "unit_price"), Decimal("0")) or Decimal("0")
                            disc = _dec(_g(ln, "discount"), Decimal("0")) or Decimal("0")
                            exp_tax += round_dec((q * pr - disc) * r_val, decimals)
                            matched_lines += 1
                    if matched_lines == 0:
                        exp_tax = round_dec(sum_base * r_val, decimals)
                elif prices_inclusive:
                    exp_tax = round_dec(sum_base * r_val / (Decimal("1") + r_val), decimals)
                else:
                    exp_tax = round_dec(sum_base * r_val, decimals)

                actual_for_rate = inv_tax if len(rates_in_bands) == 1 else sum(((b.get("actual_tax") or Decimal("0")) for b in r_bands), Decimal("0"))

                if pack.get("arithmetic_only") and pack.get("plausibility_rate_range"):
                    lo, hi = [Decimal(str(x)) for x in pack["plausibility_rate_range"]]
                    if r_val < lo or r_val > hi:
                        ti = {"type": "incorrect_tax", "subtype": "rate_implausible", "detail": f"Sales tax rate {r_val * 100}% outside plausible range {lo * 100}%-{hi * 100}%"}
                        tax_issues.append(ti); issues.append(ti)

                tol_rate = Decimal("0.05") if decimals >= 2 else Decimal("0.5")
                if pack.get("stage2_compatibility"):
                    exp_pr = round_dec(inv_sub * r_val, 2) if inv_sub is not None else exp_tax
                    tol_rate = max(Decimal("1.00"), round_dec(exp_pr * Decimal("0.01"), 2))
                if abs(actual_for_rate - exp_tax) > tol_rate and len(bands_in) > 1:
                    ti = {"type": "incorrect_tax", "subtype": "rate_base_mismatch", "detail": f"Tax at {r_val * 100}% is {actual_for_rate} but base {sum_base} x {r_val} = {exp_tax}"}
                    tax_issues.append(ti); issues.append(ti)
                computed_tax_bands.append({"rate": str(r_val), "base": str(sum_base), "expected_tax": str(exp_tax), "actual_tax": str(actual_for_rate)})

            # Single-band printed rate vs tax check (also covers inclusive back-calc and mixed tax currency)
            if len(bands_in) == 1 and inv_sub is not None and inv_sub > 0 and not is_credit_note:
                mixed_tax_ccy = detected_tax_ccy and inv_ccy and detected_tax_ccy != inv_ccy and band_lines and band_lines[0].get("tax") is not None
                if mixed_tax_ccy:
                    bb_m = bands_in[0].get("base") if bands_in[0].get("base") is not None else inv_sub
                    exp_single = round_dec(bb_m * r_val, decimals)
                    actual_s = Decimal(str(band_lines[0]["tax"]))
                    exp_base_for_msg = bb_m
                else:
                    exp_single = exp_tax if bases_known else (round_dec(inv_sub * r_val, decimals) if decimals >= 2 else round_dec(inv_sub * r_val, decimals))
                    actual_s = inv_tax
                    exp_base_for_msg = inv_sub
                tol_s = Decimal("0.05") if decimals >= 2 else Decimal("0.5")
                if mixed_tax_ccy:
                    pass
                elif pack.get("stage2_compatibility") and not mixed_tax_ccy:
                    tol_s = max(Decimal("1.00"), round_dec(exp_single * Decimal("0.01"), 2))
                if abs(actual_s - exp_single) > tol_s:
                    ti = {
                        "type": "incorrect_tax", "subtype": "printed_rate_amount_disagreement",
                        "detail": f"Printed tax rate ({r_val * 100}%) and tax amount disagree: tax is {actual_s}, but expected {exp_single} on base {exp_base_for_msg}",
                    }
                    tax_issues.append(ti); issues.append(ti)

        # Explicit 0% band with non-zero tax
        for b in bands_in:
            if b.get("rate") == Decimal("0") and len(bands_in) == 1 and inv_tax > arith_tol and not rc_hit:
                ti = {"type": "incorrect_tax", "subtype": "tax_on_zero_rate_band", "detail": f"0% tax band printed but tax amount is {inv_tax}"}
                tax_issues.append(ti); issues.append(ti)

        # Missing tax line on taxable supply
        if rates_in_bands and inv_tax == Decimal("0") and (inv_sub is None or inv_sub > Decimal("0")) and not rc_hit and not exempt_hit and not pack.get("arithmetic_only"):
            explicit_pos_band = bool(band_lines or tax_bands or printed_tax_rate is not None)
            if explicit_pos_band:
                ti = {"type": "incorrect_tax", "subtype": "missing_tax_on_taxable_supply", "detail": f"Taxable supply at {rates_in_bands[0] * 100}% indicated but tax amount is 0.00 (missing tax charge)"}
                tax_issues.append(ti); issues.append(ti)

        # MY legacy implied-rate check when tax > 0 and no earlier incorrect_tax flagged
        if pack.get("stage2_compatibility") and inv_sub and inv_sub > 0 and inv_tax > 0 and not is_credit_note and not prices_inclusive:
            allowed_impl = [Decimal(str(x)) for x in pack.get("implied_valid_rates", ["0", "0.05", "0.06", "0.08", "0.10"])]
            if not any(abs(inv_tax - round_dec(inv_sub * r_imp, 2)) <= max(arith_tol, round_dec(inv_sub * r_imp * Decimal("0.02"), 2)) for r_imp in allowed_impl):
                if not any(i.get("type") == "incorrect_tax" for i in tax_issues):
                    implied = inv_tax / inv_sub
                    ti = {"type": "incorrect_tax", "subtype": "implied_rate_invalid", "detail": f"Tax {inv_tax} on subtotal {inv_sub} implies {implied * 100:.2f}% rate — not matching allowed rates"}
                    tax_issues.append(ti); issues.append(ti)

    verdict = "pass" if (arithmetic_valid and len(tax_issues) == 0) else "flag"
    return _build_result(
        verdict=verdict, issues=issues, tax_issues=tax_issues, review_reasons=review_reasons,
        country=resolved_code, j_conf=j_conf, det=det, tax_regime_verified=(verdict == "pass"), checks_run=checks_run,
        line_sum=line_sum, expected_total=expected_total_repr, bands=computed_tax_bands,
        inv_tax=inv_tax, inv_sub=inv_sub, arithmetic_valid=arithmetic_valid,
    )


def _build_result(
    verdict: str, issues: list[dict], tax_issues: list[dict], review_reasons: list[str],
    country: Optional[str], j_conf: Decimal, det: dict, tax_regime_verified: bool, checks_run: list[str],
    line_sum: Decimal, expected_total: Any, bands: list[dict], inv_tax: Decimal, inv_sub: Any, arithmetic_valid: bool,
) -> dict[str, Any]:
    all_review = list(review_reasons)
    if verdict == "flag" and "tax or arithmetic check failed — review required" not in all_review:
        all_review.append("tax or arithmetic check failed — review required")
    return {
        "valid": verdict == "pass",
        "verdict": verdict,
        "needs_review": verdict != "pass",
        "issues": issues,
        "tax_issues": tax_issues,
        "review_reasons": all_review,
        "country": country,
        "jurisdiction_confidence": str(j_conf),
        "jurisdiction_top_candidate": det.get("top_candidate"),
        "jurisdiction_evidence": det.get("evidence", []),
        "tax_regime_verified": tax_regime_verified,
        "checks_run": checks_run,
        "line_sum": str(line_sum),
        "effective_subtotal": str(inv_sub) if inv_sub is not None else None,
        "tax": str(inv_tax),
        "expected_total": str(expected_total) if expected_total is not None else None,
        "bands": bands,
    }
