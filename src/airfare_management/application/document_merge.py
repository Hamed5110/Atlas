"""Combine a ticket's documents (generated slip, uploaded PDFs, photos) into one PDF."""

from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO

from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

PAGE_MARGIN = 28  # ~10 mm
# Photos are resampled to ~200 dpi on A4: sharp in print, small enough to share.
IMAGE_MAX_EDGE = 2339
IMAGE_JPEG_QUALITY = 85
IMAGE_TYPES = {"image/jpeg", "image/png"}


def sniff_content_type(data: bytes, declared: str | None = None) -> str:
    """Prefer magic bytes over a wrong upload Content-Type so merge never skips a real PDF/photo."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    declared = (declared or "").split(";")[0].strip().lower()
    if declared in IMAGE_TYPES or declared == "application/pdf":
        return declared
    return declared or "application/octet-stream"


@dataclass(frozen=True)
class MergePart:
    """One input document; content_type decides whether it is read as a PDF or a photo."""

    label: str
    name: str
    content_type: str
    data: bytes


@dataclass
class MergeResult:
    """The merged PDF; skipped lists file names replaced by a notice page."""

    pdf: bytes
    pages: int
    skipped: list[str] = field(default_factory=list)


def _flatten(image: Image.Image) -> Image.Image:
    """Phone photos carry EXIF rotation; PNGs may carry alpha. Both become upright RGB."""
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB") if image.mode != "RGB" else image


def image_to_pdf(data: bytes) -> bytes:
    """One A4 page with the image centred inside the margins, landscape for wide images."""
    with Image.open(BytesIO(data)) as source:
        image = _flatten(source)
        image.thumbnail((IMAGE_MAX_EDGE, IMAGE_MAX_EDGE), Image.Resampling.LANCZOS)
        width, height = image.size
        page_w, page_h = A4 if height >= width else (A4[1], A4[0])
        scale = min((page_w - 2 * PAGE_MARGIN) / width, (page_h - 2 * PAGE_MARGIN) / height)
        draw_w, draw_h = width * scale, height * scale
        jpeg = BytesIO()
        image.save(jpeg, "JPEG", quality=IMAGE_JPEG_QUALITY, optimize=True)
    jpeg.seek(0)
    out = BytesIO()
    page = canvas.Canvas(out, pagesize=(page_w, page_h))
    page.drawImage(
        ImageReader(jpeg), (page_w - draw_w) / 2, (page_h - draw_h) / 2, draw_w, draw_h
    )
    page.showPage()
    page.save()
    return out.getvalue()


def _notice_pdf(label: str, name: str) -> bytes:
    out = BytesIO()
    page = canvas.Canvas(out, pagesize=A4)
    _, page_h = A4
    page.setFont("Helvetica-Bold", 16)
    page.drawString(PAGE_MARGIN * 2, page_h - 90, f"{label}: not included")
    page.setFont("Helvetica", 11)
    page.drawString(PAGE_MARGIN * 2, page_h - 115, name[:110])
    page.drawString(
        PAGE_MARGIN * 2,
        page_h - 140,
        "This file is password-protected, damaged or missing. Open it on its own from the viewer.",
    )
    page.showPage()
    page.save()
    return out.getvalue()


def _readable_pdf(part: MergePart) -> PdfReader:
    ctype = sniff_content_type(part.data, part.content_type)
    data = image_to_pdf(part.data) if ctype in IMAGE_TYPES else part.data
    reader = PdfReader(BytesIO(data), strict=False)
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("encrypted")
    if len(reader.pages) == 0:
        raise ValueError("empty")
    return reader


def merge_documents(parts: list[MergePart]) -> MergeResult:
    """Append every part in order with a bookmark each; unreadable parts become a notice page."""
    writer = PdfWriter()
    skipped: list[str] = []
    for part in parts:
        try:
            if not part.data:
                raise ValueError("missing")
            reader = _readable_pdf(part)
        except Exception:  # noqa: BLE001 - any unreadable upload must not block the others
            skipped.append(part.name)
            reader = PdfReader(BytesIO(_notice_pdf(part.label, part.name)))
        writer.append(reader, outline_item=f"{part.label} - {part.name}")
    out = BytesIO()
    writer.write(out)
    return MergeResult(pdf=out.getvalue(), pages=len(writer.pages), skipped=skipped)
