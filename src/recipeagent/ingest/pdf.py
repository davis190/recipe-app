"""PDFs (a recipe site printed to PDF, a cookbook scan): page count, and the text layer for grounding checks.

Claude reads the PDF itself (layout matters: printed web pages interleave columns), so the text layer here is
only used to check what was extracted. Scanned PDFs have no text layer; then the model's own transcription is
the grounding text and the recipe is marked as read from an image.
"""

from __future__ import annotations

import io

from recipeagent.domain.errors import Invalid

MAX_PAGES = 30


def read(data: bytes) -> tuple[int, str]:
    """→ (pages, text layer). Raises Invalid for unreadable, encrypted or too-long PDFs."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        r = PdfReader(io.BytesIO(data))
        if r.is_encrypted:
            raise Invalid("That PDF is password-protected.")
        n = len(r.pages)
        if n > MAX_PAGES:
            raise Invalid(f"That PDF has {n} pages; I can read up to {MAX_PAGES}. Print just the recipe pages.")
        text = "\n".join((p.extract_text() or "") for p in r.pages)
    except (PdfReadError, ValueError, KeyError) as e:
        raise Invalid("I couldn't open that PDF.") from e
    return n, text
