"""Local, offline multiscript OCR router using RapidOCR PP-OCRv5 multilingual mobile models.

MIT/Apache-2.0 stack only (NO python-bidi LGPL package).
Runs 100% locally on CPU via ONNX Runtime — no network calls at inference time, no Ollama calls.

Script model selection is evidence-based from recognition outputs on a sample of detected line crops:
scores how many script-specific characters (Cyrillic, CJK, Thai, Arabic, Czech/Latin diacritics) each
recognizer actually produces on the page's crops, plus its mean recognition score.
Models are cached in-process per language so workers reuse ONNX sessions across documents.
"""
from __future__ import annotations

import os
import threading
import unicodedata
from pathlib import Path
from typing import Any, Optional

from app.services.document_blocks import DocumentRead, TextBlock, _group_rows_and_segments

# Model files inside gitignored workspace src/data/external/ocr_models/
MODELS_DIR = Path(__file__).resolve().parents[3] / "data" / "external" / "ocr_models"

# Fallback bundled det path inside rapidocr wheel
def _bundled_det_path() -> Path:
    import rapidocr as ro
    return Path(ro.__file__).resolve().parent / "models" / "ch_PP-OCRv5_det_mobile.onnx"


_MODEL_FILES = {
    "en": "en_PP-OCRv5_rec_mobile.onnx",  # bundled in rapidocr wheel too
    "latin": "latin_PP-OCRv5_rec_mobile.onnx",
    "eslav": "eslav_PP-OCRv5_rec_mobile.onnx",
    "arabic": "arabic_PP-OCRv5_rec_mobile.onnx",
    "th": "th_PP-OCRv5_rec_mobile.onnx",
    "ch": "ch_PP-OCRv5_rec_mobile.onnx",
}

_LANG_ENUMS = {
    "en": "en", "latin": "latin", "eslav": "eslav",
    # For arabic use 'en' lang_type label in TextRecognizer so it skips LGPL bidi reorder and returns logical/visual CTC text
    "arabic": "en",
    "th": "th", "ch": "ch",
}

_ENGINES: dict[str, Any] = {}
_LOCK = threading.Lock()


def _ensure_model_file(key: str) -> Path:
    fn = _MODEL_FILES[key]
    if key == "en":
        p = _bundled_det_path().parent / fn
        if p.exists():
            return p
    p = MODELS_DIR / fn
    if p.exists():
        return p
    # Local file only — raise if missing so offline guarantee holds (no silent network fetch in app code)
    raise FileNotFoundError(
        f"Multilingual OCR model {fn} not found in {MODELS_DIR}. "
        "Run scripts/download_global_models.py once while online to cache models locally."
    )


def get_ml_engine(key: str, threads: int = 2):
    key = key if key in _MODEL_FILES else "en"
    with _LOCK:
        if key in _ENGINES:
            return _ENGINES[key]
        from rapidocr import EngineType, ModelType, OCRVersion, LangRec, RapidOCR
        rec_lang_enum = {
            "en": LangRec.EN, "latin": LangRec.LATIN, "eslav": LangRec.ESLAV,
            "arabic": LangRec.EN, "th": LangRec.TH, "ch": LangRec.CH,
        }[key]
        import onnxruntime as _ort
        use_dml = ("DmlExecutionProvider" in _ort.get_available_providers()) and os.environ.get("OCR_USE_DML", "1") != "0"
        eng = RapidOCR(params={
            "EngineConfig.onnxruntime.use_dml": use_dml,
            "EngineConfig.onnxruntime.intra_op_num_threads": threads if not use_dml else 1,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Global.use_cls": False,
            "Global.text_score": 0.45,
            "Global.log_level": "error",
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.model_path": str(_bundled_det_path()),
            "Det.limit_type": "max",
            "Det.limit_side_len": 960,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.model_path": str(_ensure_model_file(key)),
            "Rec.lang_type": rec_lang_enum,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.rec_batch_num": 16,
        })
        # Warm up lazy ONNX session load once at engine creation
        import numpy as np
        dummy = np.full((48, 320, 3), 255, dtype=np.uint8)
        try:
            eng(dummy)
        except Exception:
            pass
        _ENGINES[key] = eng
        return eng


def _count_script(text: str) -> dict[str, int]:
    counts = {"cyrillic": 0, "cjk": 0, "thai": 0, "arabic": 0, "latin_diacritics": 0}
    for ch in text:
        o = ord(ch)
        if 0x0400 <= o <= 0x052F:
            counts["cyrillic"] += 1
        elif 0x4E00 <= o <= 0x9FFF or 0x3040 <= o <= 0x30FF:
            counts["cjk"] += 1
        elif 0x0E00 <= o <= 0x0E7F:
            counts["thai"] += 1
        elif 0x0600 <= o <= 0x06FF or 0xFB50 <= o <= 0xFEFF:
            counts["arabic"] += 1
        elif ch in "ěščřžýáíéůúďťňěÁÉÍÓÚÝŽŠČŘŮĚŇŤĎąęłńśźżąć":
            counts["latin_diacritics"] += 1
    return counts


def logical_arabic_text(text: str) -> str:
    """Convert visual-order Arabic CTC segment to logical order for readable entity values."""
    if not text:
        return text
    # Pure Arabic+space segments: reversing whole segment restores exact logical phrase order
    ar_cnt = len([c for c in text if "\u0600" <= c <= "\u06FF"])
    if ar_cnt >= 2:
        non_sp = len([c for c in text if not c.isspace()])
        if ar_cnt >= 0.7 * max(non_sp, 1):
            return text[::-1]
    return re_sub_arabic_runs(text)


def re_sub_arabic_runs(text: str) -> str:
    import re
    return re.sub(r"[\u0600-\u06FF]+", lambda m: m.group(0)[::-1], text)


def _crop_quad(img_np, box):
    import cv2
    import numpy as np
    pts = np.array(box, dtype=np.float32)
    s = pts.sum(axis=1)
    diff = np.diff(pts, axis=1).reshape(-1)
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmin(diff)]
    bl = pts[np.argmax(diff)]
    w = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl), 10))
    h = int(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl), 10))
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    M = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl], dtype=np.float32), dst)
    return cv2.warpPerspective(img_np, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _pad_crops_fixed(crops: list, target_w: int = 640, target_h: int = 48) -> list:
    """Pad/resize crops to a constant (target_h, target_w) canvas so DirectML/ONNX never recompiles shapes.

    Grey 127 background maps to ~0 after TextRecognizer's (px/255 - 0.5)/0.5 normalization (matches zero padding).
    """
    import cv2
    import numpy as np
    out = []
    for c in crops:
        if c is None or c.size == 0:
            out.append(np.full((target_h, target_w, 3), 127, dtype=np.uint8))
            continue
        h, w = c.shape[:2]
        scale = min(target_w / max(w, 1), target_h / max(h, 1))
        nw = max(1, min(target_w, int(round(w * scale))))
        nh = max(1, min(target_h, int(round(h * scale))))
        resized = cv2.resize(c, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        canvas = np.full((target_h, target_w, 3), 127, dtype=np.uint8)
        canvas[:nh, :nw] = resized
        out.append(canvas)
    return out


def _recognize_crops(key: str, crops: list) -> tuple[list[str], list[float]]:
    eng = get_ml_engine(key, threads=int(os.environ.get("GLOBAL_OCR_THREADS", "1")))
    if not crops:
        return [], []
    padded = _pad_crops_fixed(crops, target_w=640, target_h=48)
    rec_out = eng.recognize_txt(padded)
    txts = list(rec_out.txts or ())
    scores = [float(s) for s in (rec_out.scores or ())]
    if key == "arabic":
        txts = [logical_arabic_text(t) for t in txts]
    return txts, scores


def read_multiscript_blocks(
    file_path: str, mime: str = "", allowed_keys: Optional[list[str]] = None,
    source_type_override: Optional[str] = None, threads: int = 2,
) -> DocumentRead:
    """Read PDF/image via script-adaptive multilingual RapidOCR (fully local & offline)."""
    import numpy as np
    import pypdfium2 as pdfium
    from PIL import Image

    p = Path(file_path)
    is_image = (mime or "").startswith("image/") or p.suffix.lower() in (".png", ".jpg", ".jpeg")
    page_images: list[np.ndarray] = []
    if is_image:
        im = Image.open(str(p)).convert("RGB")
        page_images.append(np.array(im))
    else:
        pdf = pdfium.PdfDocument(str(p))
        try:
            for i in range(len(pdf)):
                pil = pdf[i].render(scale=150 / 72).to_pil().convert("RGB")
                page_images.append(np.array(pil))
                pdf[i].close()
        finally:
            pdf.close()

    keys = allowed_keys or ["en", "latin", "eslav", "ch", "th", "arabic"]
    raw_items: list[TextBlock] = []
    used_keys: list[str] = []

    for pg_no, img_np in enumerate(page_images, start=1):
        eng0 = get_ml_engine("en", threads=threads)
        full_en = eng0(np.array(img_np))
        boxes = getattr(full_en, "boxes", None)
        if boxes is None or len(boxes) == 0:
            continue
        en_txts = list(full_en.txts or [])
        en_scores = [float(s) for s in (full_en.scores or [])]

        # Build crops for probe using RapidOCR's own tested crop_text_regions helper
        sample_indices = list(range(min(len(boxes), 24)))[:18]
        all_crops_en = eng0.crop_text_regions(img_np, boxes)
        crops = [all_crops_en[i] for i in sample_indices]

        scores_by_key: dict[str, float] = {}
        latin_diacritics_cnt = 0
        for k in keys:
            if k == "en":
                probe_txts = [en_txts[i] for i in sample_indices if i < len(en_txts)]
                probe_scores = [en_scores[i] for i in sample_indices if i < len(en_scores)]
            else:
                probe_txts, probe_scores = _recognize_crops(k, crops)
            sc = _count_script(" ".join(probe_txts))
            mean_conf = sum(probe_scores) / max(len(probe_scores), 1)
            # Script signal: characters only that script's recognizer produces cleanly
            script_bonus = 0.0
            if k == "eslav":
                script_bonus = min(sc["cyrillic"], 15) * 0.08
            elif k == "ch":
                script_bonus = min(sc["cjk"], 15) * 0.08
            elif k == "th":
                script_bonus = min(sc["thai"], 15) * 0.10
            elif k == "arabic":
                script_bonus = min(sc["arabic"], 15) * 0.08
            elif k == "latin":
                latin_diacritics_cnt = sc["latin_diacritics"]
                script_bonus = min(sc["latin_diacritics"], 10) * 0.05
            scores_by_key[k] = mean_conf * 0.6 + script_bonus

        # Prefer English recognizer if its own confidence is very high and no competing script signal exists
        best_key = max(keys, key=lambda k: scores_by_key[k])
        if best_key == "latin" and latin_diacritics_cnt < 2:
            best_key = "en"  # Plain ASCII English: use fast single 'en' pass result without second OCR pass
        if best_key != "en" and scores_by_key.get("en", 0) >= 0.58 and (scores_by_key[best_key] - scores_by_key["en"]) < 0.18:
            # Check whether en text already contains real script chars matching winner
            en_sc = _count_script(" ".join(en_txts[:18]))
            target_map = {"eslav": "cyrillic", "ch": "cjk", "th": "thai", "arabic": "arabic", "latin": "latin_diacritics"}
            if en_sc.get(target_map.get(best_key, ""), 0) >= 3:
                best_key = "en"

        used_keys.append(best_key)
        if best_key == "en":
            txts = en_txts
            scs = en_scores
        else:
            # Recognize ALL boxes with winner recognizer using RapidOCR's crop_text_regions
            txts, scs = _recognize_crops(best_key, all_crops_en)
            # Fallback fill if recognizer skipped empty crop
            if len(txts) < len(boxes):
                txts = txts + [""] * (len(boxes) - len(txts))
                scs = scs + [0.5] * (len(scs) if len(scs) < len(boxes) else 0)

        h_img, w_img = img_np.shape[:2]
        for i, b in enumerate(boxes):
            t = str(txts[i] if i < len(txts) else "").strip()
            if not t:
                continue
            xs = [float(pt[0]) for pt in b]
            ys = [float(pt[1]) for pt in b]
            conf = float(scs[i]) if i < len(scs) and scs[i] is not None else 0.8
            raw_items.append(TextBlock(
                text=t, page=pg_no, bbox=[min(xs), min(ys), max(xs), max(ys)],
                page_size=[float(w_img), float(h_img)], conf=conf,
            ))

    segs, rows = _group_rows_and_segments(raw_items)
    engine_names = sorted(set(used_keys)) or ["en"]
    label = "+".join(f"ppocrv5_{k}" for k in engine_names) if len(engine_names) > 1 else f"rapidocr_ppocrv5_{engine_names[0]}_multi"
    return DocumentRead(blocks=segs, row_blocks=rows, source_type=source_type_override or "image_ocr", page_count=len(page_images), ocr_engine=label)
