"""Merging a ticket's slip, uploaded PDFs and photos into one PDF."""

from __future__ import annotations

from io import BytesIO

from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from airfare_management.application.document_merge import (
    MergePart,
    merge_documents,
    sniff_content_type,
)


def _pdf(pages: int, text: str = "doc") -> bytes:
    out = BytesIO()
    page = canvas.Canvas(out, pagesize=A4)
    for n in range(pages):
        page.drawString(72, 720, f"{text} page {n + 1}")
        page.showPage()
    page.save()
    return out.getvalue()


def _image(size: tuple[int, int], fmt: str, *, mode: str = "RGB", orientation: int = 1) -> bytes:
    out = BytesIO()
    image = Image.new(mode, size, (200, 30, 30, 128) if mode == "RGBA" else (200, 30, 30))
    exif = Image.Exif()
    if orientation != 1:
        exif[0x0112] = orientation
    image.save(out, fmt, **({"exif": exif} if fmt == "JPEG" else {}))
    return out.getvalue()


def _read(pdf: bytes) -> PdfReader:
    return PdfReader(BytesIO(pdf))


def _orientation(reader: PdfReader, index: int) -> str:
    box = reader.pages[index].mediabox
    return "portrait" if box.height >= box.width else "landscape"


def test_pdfs_and_photos_merge_in_order_with_bookmarks() -> None:
    """Every page of every part, in the given order, one bookmark per document."""
    result = merge_documents(
        [
            MergePart("Allocation slip", "slip.pdf", "application/pdf", _pdf(2, "slip")),
            MergePart("Ticket document", "ticket.pdf", "application/pdf", _pdf(1, "ticket")),
            MergePart("Leave settlement", "leave.png", "image/png", _image((300, 500), "PNG")),
        ]
    )
    reader = _read(result.pdf)
    assert result.pages == len(reader.pages) == 4
    assert result.skipped == []
    assert [item.title for item in reader.outline] == [
        "Allocation slip - slip.pdf",
        "Ticket document - ticket.pdf",
        "Leave settlement - leave.png",
    ]
    assert "slip page 2" in reader.pages[1].extract_text()
    assert "ticket page 1" in reader.pages[2].extract_text()


def test_photo_page_follows_exif_rotation_and_image_shape() -> None:
    """A phone photo stored sideways (EXIF 6) prints upright on a portrait page."""
    sideways = _image((800, 400), "JPEG", orientation=6)
    wide = _image((800, 400), "JPEG")
    transparent = _image((400, 400), "PNG", mode="RGBA")
    result = merge_documents(
        [
            MergePart("Ticket document", "phone.jpg", "image/jpeg", sideways),
            MergePart("Ticket document", "wide.jpg", "image/jpeg", wide),
            MergePart("Leave settlement", "alpha.png", "image/png", transparent),
        ]
    )
    reader = _read(result.pdf)
    assert result.skipped == []
    assert [_orientation(reader, i) for i in range(3)] == ["portrait", "landscape", "portrait"]


def test_large_photo_is_downsampled() -> None:
    """A 48 MP photo is resampled for A4 instead of being embedded at full size."""
    big = _image((6000, 8000), "JPEG")
    result = merge_documents([MergePart("Ticket document", "big.jpg", "image/jpeg", big)])
    assert result.pages == 1
    assert len(result.pdf) < len(big) + 200_000


def test_sniff_content_type_prefers_magic_bytes() -> None:
    assert sniff_content_type(b"%PDF-1.4", "image/jpeg") == "application/pdf"
    assert sniff_content_type(b"\xff\xd8\xff\xe0", "application/pdf") == "image/jpeg"
    assert sniff_content_type(b"\x89PNG\r\n\x1a\nxxxx", "application/octet-stream") == "image/png"


def test_pdf_mislabelled_as_image_still_merges() -> None:
    """Wrong Content-Type must not turn a real PDF into a notice page."""
    result = merge_documents(
        [MergePart("Ticket document", "eticket.bin", "image/jpeg", _pdf(1, "E-TICKET"))]
    )
    assert result.skipped == []
    assert "E-TICKET" in _read(result.pdf).pages[0].extract_text()


def test_unreadable_files_become_a_notice_page_without_blocking_the_rest() -> None:
    """Password-protected, damaged and missing files each leave a page saying so."""
    locked = PdfWriter()
    locked.append(_read(_pdf(1)))
    locked.encrypt(user_password="secret", algorithm="RC4-128")
    locked_bytes = BytesIO()
    locked.write(locked_bytes)

    result = merge_documents(
        [
            MergePart("Allocation slip", "slip.pdf", "application/pdf", _pdf(1, "slip")),
            MergePart("Ticket document", "locked.pdf", "application/pdf", locked_bytes.getvalue()),
            MergePart("Ticket document", "broken.pdf", "application/pdf", b"%PDF-1.4 not really"),
            MergePart("Leave settlement", "missing.pdf", "application/pdf", b""),
        ]
    )
    reader = _read(result.pdf)
    assert result.skipped == ["locked.pdf", "broken.pdf", "missing.pdf"]
    assert result.pages == 4
    assert "not included" in reader.pages[1].extract_text()
    assert "broken.pdf" in reader.pages[2].extract_text()
