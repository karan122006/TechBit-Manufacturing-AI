from app.services.jurisdiction import detect_jurisdiction


def test_spaced_gb_vat_registration_number_detects_gb():
    result = detect_jurisdiction("VAT Reg No: GB 123 4567 89\nUnited Kingdom")
    assert result["country"] == "GB"


def test_uae_trn_and_aed_detects_uae():
    result = detect_jurisdiction("TRN: 100123456789003\nCurrency: AED\nVAT 5%")
    assert result["country"] == "AE"
