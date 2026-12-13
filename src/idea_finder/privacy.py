"""Deterministic contact redaction for unstructured text."""

import re


def redact_contacts(text: str) -> str:
    text = re.sub(r"https?://\S+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\w)@\w+", "[redacted]", text)
    return re.sub(r"(?<!\w)\+?\d[\d .()-]{6,}\d(?!\w)", "[redacted]", text)
