"""Extract approved Q1 FINDINGS supervision from released study reports."""

from __future__ import annotations

import re


_HEADER = re.compile(r"(?m)^[ \t]*([A-Z][A-Z \t()/,&'\-]{1,63})[ \t]*:[ \t]*")
_FINDINGS_HEADINGS = {
    "FINDINGS",
    "FINDING",
    "FINDINS",
    "FINDINDGS",
    "FINDGINGS",
    "FINDNGS",
    "FINDNINGS",
    "FINIDNGS",
    "REFERENCE FINDINGS",
}


def extract_findings(text: str) -> tuple[str | None, str]:
    """Return the strict FINDINGS target and an auditable disposition."""
    text = text.removeprefix("\ufeff")
    headers = list(_HEADER.finditer(text))
    sections: list[tuple[str, str]] = []
    for index, header in enumerate(headers):
        name = " ".join(header[1].split())
        if "FINDING" in name and "IMPRESSION" in name:
            return None, "ambiguous_combined"
        if name in _FINDINGS_HEADINGS:
            end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
            sections.append((name, text[header.end():end].strip()))

    if len(sections) > 1:
        return None, "repeated_explicit"
    if not sections:
        return None, "missing_explicit"
    name, body = sections[0]
    if not body:
        return None, "empty_explicit"
    if name != "FINDINGS":
        return None, "variant_explicit"
    return body, "usable_exact"
