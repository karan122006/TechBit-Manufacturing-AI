"""Rows of a straight text-layer PDF must not be sheared by tilt estimation."""
from app.services import document_blocks as db
from app.services.document_blocks import TextBlock


def _grid():
    # Label column at x=50, value column at x=300, rows 14pt apart. Pairs from *adjacent* rows
    # outnumber same-row pairs, which made the tilt estimator report ~0.05 on a straight page.
    raw = []
    for i in range(8):
        y = 100 + 14 * i
        raw.append(TextBlock(text=f"L{i}", page=1, bbox=[50, y, 70, y + 9], page_size=[595, 842], conf=None))
        raw.append(TextBlock(text=f"V{i}", page=1, bbox=[300, y, 330, y + 9], page_size=[595, 842], conf=None))
    return raw


def test_text_layer_rows_keep_label_and_value_together():
    _, rows = db._group_rows_and_segments(_grid(), estimate_tilt=False)
    assert [r.text for r in rows] == [f"L{i} V{i}" for i in range(8)]


def test_digital_pdf_reader_disables_tilt(monkeypatch, tmp_path):
    from reportlab.pdfgen import canvas
    pdf = tmp_path / "grid.pdf"
    c = canvas.Canvas(str(pdf))
    for i in range(8):
        c.drawString(50, 700 - 14 * i, f"L{i}")
        c.drawString(300, 700 - 14 * i, f"V{i}")
    c.save()
    seen = {}
    orig = db._group_rows_and_segments

    def spy(raw, estimate_tilt=True):
        seen["estimate_tilt"] = estimate_tilt
        return orig(raw, estimate_tilt=estimate_tilt)

    monkeypatch.setattr(db, "_group_rows_and_segments", spy)
    doc = db.read_digital_pdf_blocks(str(pdf))
    assert seen["estimate_tilt"] is False
    assert [r.text for r in doc.rows] == [f"L{i} V{i}" for i in range(8)]
