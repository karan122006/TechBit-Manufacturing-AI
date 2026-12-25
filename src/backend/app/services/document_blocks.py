"""Text block extraction from digital PDFs and scanned images/PDFs.

Licence policy: uses pypdfium2 (BSD/Apache-2.0), pdfplumber (MIT),
RapidOCR + PP-OCRv5 (Apache-2.0), and GLM-OCR via Ollama (MIT weights).
Strictly permissive-licence PDF and OCR libraries.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass
class TextBlock:
    """A line of text with page reference, bounding box, and optional measured OCR score."""

    text: str
    page: int  # 1-based page number
    bbox: list[float]  # [x0, top, x1, bottom] in original PDF points or image pixels
    page_size: list[float]  # [width, height]
    conf: Optional[float] = None  # Measured OCR score (None for native PDF text layer)

    def to_evidence(self, matched_text: Optional[str] = None) -> dict[str, Any]:
        """Convert to evidence dict stored on InvoiceField.bbox (JSON)."""
        w = self.page_size[0] or 1
        h = self.page_size[1] or 1
        x0, top, x1, bottom = self.bbox
        return {
            "page": self.page,
            # Normalized 0..1 coordinates so UI overlay scales to any render size
            "norm_bbox": [round(x0 / w, 4), round(top / h, 4), round(x1 / w, 4), round(bottom / h, 4)],
            "bbox": [round(x0, 2), round(top, 2), round(x1, 2), round(bottom, 2)],
            "page_size": [round(w, 2), round(h, 2)],
            "text": (matched_text or self.text)[:300],
            "ocr_score": round(self.conf, 4) if self.conf is not None else None,
        }


@dataclass
class DocumentRead:
    blocks: list[TextBlock] = field(default_factory=list)
    source_type: str = "digital_pdf"  # 'digital_pdf' | 'image_ocr'
    page_count: int = 1
    ocr_engine: Optional[str] = None
    row_blocks: list[TextBlock] = field(default_factory=list)

    @property
    def rows(self) -> list[TextBlock]:
        return self.row_blocks if self.row_blocks else self.blocks

    @property
    def lines(self) -> list[str]:
        return [b.text for b in self.blocks]

    @property
    def full_text(self) -> str:
        # Reading-order rows, so a label and its amount stay on one line ("IGST @18%  INR 7,380.00").
        # Column segments split them onto separate lines when the amount is right-aligned.
        return "\n".join(b.text for b in self.rows)


def render_pdf_pages_png(pdf_path: str, dpi: int = 150, out_dir: Optional[str] = None) -> list[tuple[bytes, tuple[int, int]]]:
    """Render PDF pages to PNG bytes using pypdfium2. Returns (png_bytes, (w, h)) per page."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf_path)
    results: list[tuple[bytes, tuple[int, int]]] = []
    out_path = Path(out_dir) if out_dir else Path(pdf_path).parent / "rendered_pages"
    out_path.mkdir(parents=True, exist_ok=True)

    for i in range(len(doc)):
        page = doc[i]
        pil_img = page.render(scale=dpi / 72).to_pil()
        if out_path:
            tmp_png = out_path / f"{Path(pdf_path).stem}_p{i + 1}.png"
            pil_img.save(str(tmp_png), format="PNG")
        buf = __import__("io").BytesIO()
        pil_img.save(buf, format="PNG")
        results.append((buf.getvalue(), pil_img.size))
        page.close()

    doc.close()
    return results


def _group_rows_and_segments(raw_items: list[TextBlock], estimate_tilt: bool = True) -> tuple[list[TextBlock], list[TextBlock]]:
    """Group detected text boxes into visual rows and column-aware segments.

    - rows: full horizontal row joined with spaces (for line items and left+label merges)
    - segments: sub-row clusters split at wide horizontal gaps (column boundaries),
      so left letterhead isn't merged with right-column metadata.
    """
    import statistics

    pages: dict[int, list[TextBlock]] = {}
    for it in raw_items:
        pages.setdefault(it.page, []).append(it)

    all_segments: list[TextBlock] = []
    all_rows: list[TextBlock] = []

    for pg in sorted(pages.keys()):
        items = pages[pg]
        if not items:
            continue
        heights = sorted(b.bbox[3] - b.bbox[1] for b in items)
        med_h = statistics.median(heights) if heights else 12.0

        # Estimate page tilt (slope dy/dx) via robust pair slopes on nearby rows
        import math
        pts = [((b.bbox[0] + b.bbox[2]) / 2, (b.bbox[1] + b.bbox[3]) / 2) for b in items]
        pair_slopes = []
        for i in range(len(pts)):
            x1, y1 = pts[i]
            for j in range(i + 1, len(pts)):
                x2, y2 = pts[j]
                dx = x2 - x1
                if 40 < dx < 500:
                    dy = y2 - y1
                    if abs(dy / dx) < 0.12:
                        pair_slopes.append(dy / dx)
        slope = statistics.median(pair_slopes) if len(pair_slopes) >= 3 else 0.0
        # Text-layer (digital) PDFs carry upright coordinates: there is no tilt to correct.
        # Estimating one from word pairs picks up pairs from adjacent rows and shears the rows.
        if not estimate_tilt:
            slope = 0.0
        # Clamp tiny slopes to 0 for straight PDFs
        if abs(slope) < 0.002:
            slope = 0.0

        def adj_y(b: TextBlock) -> float:
            cx = (b.bbox[0] + b.bbox[2]) / 2
            cy = (b.bbox[1] + b.bbox[3]) / 2
            return cy - slope * cx

        # Sort by tilt-corrected vertical center
        sorted_items = sorted(items, key=lambda b: (round(adj_y(b), 1), b.bbox[0]))
        rows: list[list[TextBlock]] = []
        row_centers: list[float] = []

        for b in sorted_items:
            cy = adj_y(b)
            placed = False
            for idx in range(len(rows) - 1, -1, -1):
                rc = row_centers[idx]
                if abs(cy - rc) <= max(4.0, 0.5 * med_h):
                    rows[idx].append(b)
                    row_centers[idx] = sum(adj_y(x) for x in rows[idx]) / len(rows[idx])
                    placed = True
                    break
                if cy - rc > 2 * med_h:
                    break
            if not placed:
                rows.append([b])
                row_centers.append(cy)

        seg_gap = max(25.0, 2.0 * med_h)

        for row in rows:
            row.sort(key=lambda b: b.bbox[0])
            if not row:
                continue

            # Build full row block
            row_text = " ".join(b.text.strip() for b in row if b.text.strip())
            rx0 = min(b.bbox[0] for b in row)
            rtop = min(b.bbox[1] for b in row)
            rx1 = max(b.bbox[2] for b in row)
            rbot = max(b.bbox[3] for b in row)
            confs = [b.conf for b in row if b.conf is not None]
            r_conf = sum(confs) / len(confs) if confs else None
            ps = row[0].page_size
            if row_text:
                all_rows.append(TextBlock(text=row_text, page=pg, bbox=[rx0, rtop, rx1, rbot], page_size=list(ps), conf=r_conf))

            # Build segments split by wide gaps
            segs: list[list[TextBlock]] = [[row[0]]]
            for b in row[1:]:
                prev_x1 = max(x.bbox[2] for x in segs[-1])
                if b.bbox[0] - prev_x1 > seg_gap:
                    segs.append([b])
                else:
                    segs[-1].append(b)

            for seg in segs:
                stext = " ".join(b.text.strip() for b in seg if b.text.strip())
                if not stext:
                    continue
                sx0 = min(b.bbox[0] for b in seg)
                stop = min(b.bbox[1] for b in seg)
                sx1 = max(b.bbox[2] for b in seg)
                sbot = max(b.bbox[3] for b in seg)
                sc = [b.conf for b in seg if b.conf is not None]
                s_conf = sum(sc) / len(sc) if sc else None
                all_segments.append(TextBlock(text=stext, page=pg, bbox=[sx0, stop, sx1, sbot], page_size=list(ps), conf=s_conf))

    all_segments.sort(key=lambda b: (b.page, round(b.bbox[1] - slope * b.bbox[0], 1), b.bbox[0]))
    all_rows.sort(key=lambda b: (b.page, round(b.bbox[1] - slope * b.bbox[0], 1), b.bbox[0]))
    return all_segments, all_rows


def read_digital_pdf_blocks(pdf_path: str) -> DocumentRead:
    """Extract text-layer boxes via pdfplumber (geometry) + pypdfium2 page sizes."""
    import pdfplumber
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf_path)
    page_sizes: list[tuple[float, float]] = []
    for i in range(len(doc)):
        w, h = doc[i].get_size()
        page_sizes.append((float(w), float(h)))
    doc.close()

    raw: list[TextBlock] = []
    with pdfplumber.open(pdf_path) as pdf:
        for p_idx, page in enumerate(pdf.pages):
            pw, ph = float(page.width), float(page.height)
            if page_sizes and p_idx < len(page_sizes):
                pw, ph = page_sizes[p_idx]
            words = page.extract_words(x_tolerance=1.5, y_tolerance=2.5) or []
            for w in words:
                raw.append(TextBlock(
                    text=w["text"], page=p_idx + 1,
                    bbox=[float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"])],
                    page_size=[pw, ph], conf=None,
                ))

    segs, rows = _group_rows_and_segments(raw, estimate_tilt=False)
    return DocumentRead(
        blocks=segs, row_blocks=rows, source_type="digital_pdf", page_count=len(page_sizes)
    )


def read_ocr_blocks_rapidocr(path: str, mime: str, engine=None, min_text_layer_chars: int = 20) -> DocumentRead:
    """Read via RapidOCR PP-OCRv5 on ONNX Runtime (CPU). Uses text layer if PDF already has rich text."""
    # For PDFs with substantial embedded text, caller uses read_digital_pdf_blocks instead.
    image_inputs: list[tuple[bytes, tuple[int, int], int]] = []

    if mime.startswith("image/") or path.lower().endswith((".png", ".jpg", ".jpeg")):
        raw = Path(path).read_bytes()
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(raw))
        image_inputs.append((raw, im.size, 1))
    else:
        rendered = render_pdf_pages_png(path, dpi=150)
        for idx, (png_bytes, size) in enumerate(rendered, start=1):
            image_inputs.append((png_bytes, size, idx))

    if engine is None:
        from rapidocr import EngineType, LangDet, LangRec, ModelType, OCRVersion, RapidOCR
        engine = RapidOCR(params={
            "EngineConfig.onnxruntime.intra_op_num_threads": 4,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Global.use_cls": False,
            "Global.text_score": 0.5,
            "Global.log_level": "error",
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.lang_type": LangDet.CH,
            "Det.model_type": ModelType.MOBILE,
            "Det.limit_type": "max",
            "Det.limit_side_len": 960,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.lang_type": LangRec.EN,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.rec_batch_num": 16,
        })

    raw_blocks: list[TextBlock] = []
    for raw_bytes, (w, h), page_no in image_inputs:
        import numpy as np
        from PIL import Image
        import io
        im_arr = np.array(Image.open(io.BytesIO(raw_bytes)).convert("RGB"))
        result = engine(im_arr)
        txts = getattr(result, "txts", None) or []
        scores = getattr(result, "scores", None) or []
        boxes = getattr(result, "boxes", None)
        if boxes is None:
            continue
        for i, text in enumerate(txts):
            text = str(text).strip()
            if not text:
                continue
            score = float(scores[i]) if i < len(scores) else 0.8
            box_pts = boxes[i]
            xs = [float(p[0]) for p in box_pts]
            ys = [float(p[1]) for p in box_pts]
            raw_blocks.append(TextBlock(
                text=text, page=page_no,
                bbox=[min(xs), min(ys), max(xs), max(ys)],
                page_size=[float(w), float(h)], conf=score,
            ))

    segs, rows = _group_rows_and_segments(raw_blocks)
    return DocumentRead(
        blocks=segs, row_blocks=rows, source_type="image_ocr",
        page_count=len(image_inputs), ocr_engine="rapidocr_ppocrv5_en_mobile",
    )


def glm_ocr_read_text(image_bytes: bytes, model: str = "glm-ocr:q8_0", prompt: str = "Text Recognition:", ollama_url: str = "http://127.0.0.1:11434", timeout: float = 60.0) -> str:
    """Call GLM-OCR vision model via local Ollama HTTP API. Returns raw text/markdown."""
    import httpx2 as httpx

    b64 = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": model,
        "keep_alive": "10m",
        "messages": [{"role": "user", "content": prompt, "images": [b64]}],
        "stream": False,
        "options": {"temperature": 0, "num_predict": 1200, "num_ctx": 4096},
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload)
            if r.status_code != 200:
                return ""
            return (r.json().get("message", {}).get("content") or "").strip()
    except Exception:
        # Offline / Ollama down — return empty so pipeline falls back to RapidOCR/manual entry
        return ""


def read_ocr_blocks_glmocr(path: str, mime: str, rapid_engine=None, model: str = "glm-ocr:q8_0") -> DocumentRead:
    """Read via GLM-OCR for text + RapidOCR for measured scores and bounding boxes.

    GLM-OCR (vision LLM) produces coherent line-level text (merging fragmented detections).
    RapidOCR (PP-OCRv5) supplies measured per-line OCR scores and real text-region boxes,
    aligned to GLM-OCR lines by token overlap.
    """
    if mime.startswith("image/") or path.lower().endswith((".png", ".jpg", ".jpeg")):
        raw_bytes_list = [(Path(path).read_bytes(), None, 1)]
    else:
        raw_bytes_list = [(b, sz, i) for i, (b, sz) in enumerate(render_pdf_pages_png(path, dpi=150), start=1)]

    if rapid_engine is None:
        # Build using our bounded PP-OCRv5 config via a tiny helper call (engine built once and reused)
        from rapidocr import EngineType, LangDet, LangRec, ModelType, OCRVersion, RapidOCR
        rapid_engine = RapidOCR(params={
            "EngineConfig.onnxruntime.intra_op_num_threads": 4,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Global.use_cls": False,
            "Global.text_score": 0.5,
            "Global.log_level": "error",
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.lang_type": LangDet.CH,
            "Det.model_type": ModelType.MOBILE,
            "Det.limit_type": "max",
            "Det.limit_side_len": 960,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.lang_type": LangRec.EN,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.rec_batch_num": 16,
        })

    rapid_doc = read_ocr_blocks_rapidocr(path, mime, engine=rapid_engine)
    out_blocks: list[TextBlock] = []

    for img_bytes, size, page_no in raw_bytes_list:
        # GLM-OCR text
        glm_text = glm_ocr_read_text(img_bytes, model=model)
        page_blocks = [b for b in rapid_doc.blocks if b.page == page_no]

        if not glm_text.strip():
            # Fallback to RapidOCR blocks directly if GLM-OCR failed
            out_blocks.extend(page_blocks)
            continue

        glm_lines = [ln.strip() for ln in glm_text.split("\n") if ln.strip()]
        page_sizes_list = [b.page_size for b in page_blocks]
        default_size = page_sizes_list[0] if page_sizes_list else (size or (1240, 1754))

        for gl in glm_lines:
            matched_blocks = _align_blocks_for_text(gl, page_blocks)
            if matched_blocks:
                # Union bbox of contributing OCR boxes
                x0 = min(b.bbox[0] for b in matched_blocks)
                top = min(b.bbox[1] for b in matched_blocks)
                x1 = max(b.bbox[2] for b in matched_blocks)
                bot = max(b.bbox[3] for b in matched_blocks)
                mean_conf = sum(b.conf for b in matched_blocks if b.conf is not None) / max(len(matched_blocks), 1)
                ps = matched_blocks[0].page_size
            else:
                # No exact OCR box alignment (rare): use page-level approximation and OCR mean score
                x0, top, x1, bot = 0.0, 0.0, default_size[0], default_size[1]
                ps = default_size
                mean_conf = (sum(b.conf for b in page_blocks if b.conf is not None) / max(len(page_blocks), 1)) * 0.85 if page_blocks else 0.5

            out_blocks.append(TextBlock(text=gl, page=page_no, bbox=[x0, top, x1, bot], page_size=list(ps), conf=mean_conf))

    # Use GLM-OCR lines for headers + RapidOCR segments as fallback; RapidOCR spatial rows for line-item tables
    combined_blocks = list(out_blocks) + list(rapid_doc.blocks)
    combined_blocks.sort(key=lambda b: (b.page, round(b.bbox[1], 1), b.bbox[0]))
    return DocumentRead(
        blocks=combined_blocks, row_blocks=list(rapid_doc.rows), source_type="image_ocr", page_count=rapid_doc.page_count,
        ocr_engine=f"glm-ocr({model})+rapidocr_bbox",
    )


def _align_blocks_for_text(text: str, blocks: list[TextBlock]) -> list[TextBlock]:
    """Find OCR blocks whose text overlaps the given line (for bounding-box evidence)."""
    import re
    tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]{3,}", text)]
    if not tokens:
        return []
    token_set = set(tokens)
    matched = []
    for b in blocks:
        btokens = set(t.lower() for t in re.findall(r"[A-Za-z0-9]{3,}", b.text))
        if btokens & token_set and len(btokens & token_set) >= max(1, min(2, len(btokens))):
            matched.append(b)
    # Sort matched blocks in spatial reading order
    matched.sort(key=lambda b: (b.bbox[1], b.bbox[0]))
    return matched
