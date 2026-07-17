"""Local Windows OCR adapter; uploaded bytes stay in memory and never leave the PC."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, UnidentifiedImageError


MAX_IMAGE_PIXELS = 20_000_000
MAX_IMAGE_DIMENSION = 4_000


class LocalOcrUnavailable(RuntimeError):
    """Raised when the local OCR engine or installed language pack is unavailable."""


@dataclass(frozen=True)
class OcrText:
    text: str
    engine: str
    language: str
    width: int
    height: int


def _normalized_png(content: bytes) -> tuple[bytes, int, int]:
    try:
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
            if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                raise ValueError(f"Image exceeds {MAX_IMAGE_PIXELS} pixels")
            image.seek(0)
            converted = image.convert("RGB")
            if max(converted.size) > MAX_IMAGE_DIMENSION:
                converted.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)
            output = BytesIO()
            converted.save(output, format="PNG", optimize=True)
            normalized_width, normalized_height = converted.size
            return output.getvalue(), normalized_width, normalized_height
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Uploaded image is invalid or unsupported") from exc


async def _recognize_png(content: bytes) -> tuple[str, str]:
    try:
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    except ImportError as exc:
        raise LocalOcrUnavailable("Windows OCR Python components are not installed") from exc

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise LocalOcrUnavailable("Windows OCR has no installed recognition language")
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(content)
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    result = await engine.recognize_async(bitmap)
    language = getattr(getattr(engine, "recognizer_language", None), "language_tag", "system-default")
    fragments: list[tuple[float, float, float, str]] = []
    for line in result.lines:
        words = list(line.words)
        if not words:
            continue
        boxes = [word.bounding_rect for word in words]
        x = min(float(box.x) for box in boxes)
        y = min(float(box.y) for box in boxes)
        bottom = max(float(box.y + box.height) for box in boxes)
        line_text = " ".join(str(word.text) for word in words).strip()
        line_text = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", line_text)
        line_text = re.sub(r"(?<=[A-Za-z0-9])[ \t]*[一—–_][ \t]*(?=[A-Za-z0-9])", "-", line_text)
        line_text = re.sub(r"(?<=\d)[ \t]*[·．。][ \t]*(?=\d)", ".", line_text)
        line_text = re.sub(r"(?<=\d)[ \t]+(?=\d)", "", line_text)
        fragments.append((y, x, max(1.0, bottom - y), line_text))

    rows: list[dict[str, object]] = []
    for y, x, height, line_text in sorted(fragments, key=lambda item: (item[0], item[1])):
        center = y + height / 2
        if rows and abs(center - float(rows[-1]["center"])) <= max(10.0, min(height, float(rows[-1]["height"])) * 0.65):
            row = rows[-1]
            row["items"].append((x, line_text))  # type: ignore[union-attr]
            row["center"] = (float(row["center"]) + center) / 2
            row["height"] = max(float(row["height"]), height)
        else:
            rows.append({"center": center, "height": height, "items": [(x, line_text)]})
    lines = [
        " | ".join(text for _, text in sorted(row["items"], key=lambda item: item[0]))  # type: ignore[arg-type]
        for row in rows
    ]
    text = "\n".join(line for line in lines if line).strip() or str(result.text or "").strip()
    return text, str(language)


def read_image_with_local_ocr(content: bytes) -> OcrText:
    """Recognize one image in memory through the installed Windows OCR engine."""
    if not content:
        raise ValueError("Uploaded image is empty")
    normalized, width, height = _normalized_png(content)
    try:
        text, language = asyncio.run(_recognize_png(normalized))
    except RuntimeError as exc:
        if "asyncio.run()" in str(exc):
            raise LocalOcrUnavailable("OCR must run outside an active async event loop") from exc
        raise
    if not text:
        raise ValueError("Local OCR did not recognize readable text")
    return OcrText(text, "windows_media_ocr", language, width, height)
