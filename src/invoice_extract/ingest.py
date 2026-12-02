"""Turn an uploaded PDF or image into page images for the vision model."""
from __future__ import annotations

from dataclasses import dataclass

from .config import Settings

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # API limit per image


class IngestError(ValueError):
    pass


@dataclass(frozen=True)
class PageImage:
    media_type: str
    data: bytes


def sniff(data: bytes) -> str | None:
    """Identify the type from magic bytes; never trust the filename or Content-Type."""
    if data.startswith(b"%PDF"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def load_pages(data: bytes, settings: Settings) -> list[PageImage]:
    kind = sniff(data)
    if kind is None:
        raise IngestError("Unsupported file. Upload a PDF, PNG, JPEG or WebP.")
    if kind != "application/pdf":
        if len(data) > MAX_IMAGE_BYTES:
            raise IngestError("Image is larger than 5 MB. Please downscale it.")
        return [PageImage(kind, data)]

    import fitz  # PyMuPDF; imported lazily so the rest of the package works without it

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as e:  # corrupt file
        raise IngestError(f"Could not open PDF: {e}") from e
    with doc:
        if doc.needs_pass:
            raise IngestError("PDF is password-protected.")
        if doc.page_count == 0:
            raise IngestError("PDF has no pages.")
        if doc.page_count > settings.max_pages:
            raise IngestError(f"PDF has {doc.page_count} pages (limit {settings.max_pages}).")
        return [
            PageImage("image/png", page.get_pixmap(dpi=settings.render_dpi).tobytes("png"))
            for page in doc
        ]
