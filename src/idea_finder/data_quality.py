"""Archive and validate bounded UTF-8 JSON batches in the existing Post format."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Sequence
from datetime import UTC
from pathlib import Path
from typing import Never, TypedDict

from pydantic import ValidationError

from idea_finder.models import Post
from idea_finder.postgresql import POSTGRES_ERRORS
from idea_finder.privacy import redact_contacts
from idea_finder.storage import Store

TRANSFORM = "post-quality-v1"
REQUIRED = {"source", "external_id", "url", "published_at", "text"}
MAX_BYTES = 16 * 1024 * 1024
PLACEHOLDERS = {"unknown", "n/a", "null", "tbd", "לא ידוע", "לא צוין"}
VAGUE = {"road issue", "service request", "בעיה כללית", "תקלה כללית", "מפגע כללי"}
ADDRESS = re.compile(
    r"\b(?:רחוב|רח[׳']|שדרות)\s+[\w־-]+(?:\s+[\w־-]+){0,2}\s+\d+[א-ת]?(?!\w)"
    r"|\b\d{1,6}\s+(?:[\w'-]+\s+){1,4}"
    r"(?:street|st\.?|avenue|ave\.?|road|rd\.?|lane|ln\.?|drive|dr\.?)\b",
    re.IGNORECASE,
)

LABELED_NAME = re.compile(
    r"(?im)(\b(?:full name|contact name|resident name|שם מלא|שם הפונה)\s*[:=]\s*)"
    r"[^,;.!?\r\n]+"
)


class CleanRow(TypedDict):
    row: int
    source_key: str
    record_key: str
    published_at: str
    text: str
    comments: int | None
    likes: int | None


class Quarantine(TypedDict):
    row: int | None
    reason: str


class QualityReport(TypedDict):
    batch_id: str
    raw_sha256: str
    processed_sha256: str
    quarantine_sha256: str
    transformation: str
    batch_error: str | None
    input_records: int
    accepted_records: int
    quarantined_records: int
    redacted_records: int
    reasons: dict[str, int]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def serialize(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode()


def archive(path: Path, payload: bytes) -> None:
    """Publish immutable artifacts, including when concurrent imports share a destination."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent) as staging:
        staging.write(payload)
        staging.flush()
        os.fsync(staging.fileno())
        try:
            os.link(staging.name, path)
        except FileExistsError:
            if path.read_bytes() != payload:
                raise ValueError(
                    f"Artifact differs from existing immutable file: {path.name}"
                ) from None


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate object keys")
        result[key] = value
    return result


def invalid_constant(_value: str) -> Never:
    raise ValueError("Non-finite JSON number")


def clean(raw: object, row: int) -> tuple[CleanRow, str, bool]:
    if not isinstance(raw, dict):
        raise ValueError("schema")
    if any(key not in raw or raw[key] is None for key in REQUIRED):
        raise ValueError("missing_field")
    if any(isinstance(raw[key], str) and not raw[key].strip() for key in REQUIRED):
        raise ValueError("missing_field")
    for key in ("comments", "likes"):
        if raw.get(key) is not None and type(raw[key]) is not int:
            raise ValueError("schema")
    if not all(isinstance(raw[key], str) for key in REQUIRED):
        raise ValueError("schema")
    try:
        post = Post.model_validate(raw)
    except ValidationError:
        raise ValueError("schema") from None
    if post.published_at.utcoffset() is None or post.url.username or post.url.password:
        raise ValueError("inconsistent")
    if any(
        unicodedata.category(char) in {"Cc", "Cs"} and char not in "\n\r\t"
        for value in (raw["source"], raw["external_id"], raw["url"], raw["text"])
        for char in value
    ):
        raise ValueError("encoding")
    normalized = " ".join(unicodedata.normalize("NFC", post.text).split())
    private = LABELED_NAME.sub("[redacted]", ADDRESS.sub("[redacted]", normalized))
    text = redact_contacts(private)
    visible = text.replace("[redacted]", "").strip(" .?!…-")
    lower = visible.casefold()
    if lower in PLACEHOLDERS or not visible or re.search(r"(?:\.{3}|…)\s*$", text):
        raise ValueError("incomplete")
    if lower in VAGUE:
        raise ValueError("ambiguous")
    if sum(char.isalnum() for char in visible) < 12 or len(visible.split()) < 3:
        raise ValueError("insufficient")

    try:
        timestamp = post.published_at.astimezone(UTC).isoformat()
    except (OverflowError, ValueError):
        raise ValueError("inconsistent") from None

    source = unicodedata.normalize("NFC", post.source).casefold()
    key = sha(serialize([source, unicodedata.normalize("NFC", post.external_id)]))
    url_key = sha(str(post.url).encode())
    return (
        {
            "row": row,
            "source_key": sha(source.encode()),
            "record_key": key,
            "published_at": timestamp,
            "text": text,
            "comments": post.comments,
            "likes": post.likes,
        },
        url_key,
        text != normalized,
    )


def transform(data: bytes) -> tuple[list[CleanRow], list[Quarantine], int, int]:
    try:
        text = data.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        return [], [{"row": None, "reason": "encoding"}], 0, 0
    try:
        raw = json.loads(text, object_pairs_hook=unique_keys, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        return [], [{"row": None, "reason": "invalid_json"}], 0, 0
    if not isinstance(raw, list):
        return [], [{"row": None, "reason": "expected_array"}], 0, 0

    cleaned: list[CleanRow] = []
    quarantine: list[Quarantine] = []
    by_identity: dict[str, bytes] = {}
    by_url: dict[str, bytes] = {}
    redactions = 0
    for row, record in enumerate(raw, 1):
        try:
            result, url_key, redacted = clean(record, row)
        except ValueError as error:
            quarantine.append({"row": row, "reason": str(error)})
            continue
        # Compare original fields so that redaction cannot hide conflicting records.
        original = serialize(record)
        prior_identity = by_identity.get(result["record_key"])
        prior_url = by_url.get(url_key)
        if prior_identity is not None or prior_url is not None:
            reason = "duplicate" if original in (prior_identity, prior_url) else "identity_conflict"
            quarantine.append({"row": row, "reason": reason})
            continue
        by_identity[result["record_key"]] = original
        by_url[url_key] = original
        cleaned.append(result)
        redactions += redacted
    return cleaned, quarantine, len(raw), redactions


def run(source: Path, root: Path, store: Store) -> QualityReport:
    with source.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f"Input exceeds the {MAX_BYTES}-byte batch limit. Split it before import.")
    raw_hash = sha(data)
    batch = sha(serialize([TRANSFORM, raw_hash]))
    archive(root / "raw" / f"{raw_hash}.json", data)
    records, quarantine, count, redactions = transform(data)
    processed = serialize(records)
    rejected = serialize(quarantine)
    batch_error = quarantine[0]["reason"] if quarantine and quarantine[0]["row"] is None else None
    report: QualityReport = {
        "batch_id": batch,
        "raw_sha256": raw_hash,
        "processed_sha256": sha(processed),
        "quarantine_sha256": sha(rejected),
        "transformation": TRANSFORM,
        "batch_error": batch_error,
        "input_records": count,
        "accepted_records": len(records),
        "quarantined_records": sum(item["row"] is not None for item in quarantine),
        "redacted_records": redactions,
        "reasons": dict(Counter(item["reason"] for item in quarantine)),
    }
    archive(root / "processed" / f"{batch}.json", processed)
    archive(root / "quarantine" / f"{batch}.json", rejected)
    store.save_quality_batch(
        batch,
        serialize(report).decode(),
        [(row["row"], serialize(row).decode()) for row in records],
    )
    return report


def passes_gate(report: QualityReport) -> bool:
    return bool(
        not report["batch_error"]
        and report["accepted_records"]
        and not report["quarantined_records"]
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Local JSON array in the Post import format")
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument(
        "--db", type=Path, default=os.getenv("IDEA_FINDER_DB") or "data/ideas.sqlite3"
    )
    parser.add_argument("--report", type=Path, help="New path for an aggregate JSON report")
    parser.add_argument(
        "--gate", action="store_true", help="Require a nonempty batch with zero rejects"
    )
    args = parser.parse_args(argv)
    try:
        report = run(args.source, args.root, Store.configured(args.db))
        output = serialize(report)
        if args.report:
            with args.report.open("xb") as stream:
                stream.write(output)
        print(output.decode(), end="")
    except POSTGRES_ERRORS as error:
        print(f"PostgreSQL operation failed ({type(error).__name__}).", file=sys.stderr)
        return 1
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Data quality import failed: {error}\n")
    return 2 if args.gate and not passes_gate(report) else 0


if __name__ == "__main__":
    raise SystemExit(main())
