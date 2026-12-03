"""Чтение PDF и изображений. Скан PDF уходит в Tesseract через poppler."""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)


def read_document(path: str) -> str:
    lower = path.lower()
    try:
        if lower.endswith(".pdf"):
            text = _pdf_text(path)
            if len(text.strip()) >= 40:
                return text
            scanned = _ocr_pdf(path)
            return scanned or text
        return _ocr_image(path)
    except Exception:
        logger.exception("Не удалось прочитать %s", path)
        return ""


def _pdf_text(path: str) -> str:
    from pypdf import PdfReader

    reader = PdfReader(path)
    parts = []
    for index, page in enumerate(reader.pages):
        if index >= 5:
            break
        parts.append(page.extract_text() or "")
    return "\n".join(parts).strip()


def _ocr_image(path: str) -> str:
    if shutil.which("tesseract") is None:
        logger.warning("Tesseract не установлен, изображение не распознано")
        return ""
    import pytesseract
    from PIL import Image

    image = Image.open(path)
    try:
        return pytesseract.image_to_string(image, lang="rus+eng").strip()
    except pytesseract.TesseractError:
        logger.warning("Язык rus недоступен в Tesseract, повтор без него")
        return pytesseract.image_to_string(image).strip()


def _ocr_pdf(path: str) -> str:
    if shutil.which("pdftoppm") is None or shutil.which("tesseract") is None:
        logger.warning("Для скана PDF нужны poppler (pdftoppm) и tesseract")
        return ""
    with tempfile.TemporaryDirectory() as folder:
        prefix = str(Path(folder) / "page")
        subprocess.run(
            ["pdftoppm", "-png", "-f", "1", "-l", "3", "-r", "200", path, prefix],
            check=False,
            capture_output=True,
        )
        texts = []
        for image in sorted(Path(folder).glob("page*.png")):
            texts.append(_ocr_image(str(image)))
        return "\n".join(part for part in texts if part).strip()
