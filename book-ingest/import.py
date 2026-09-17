#!/usr/bin/env python3
"""Import completed files into Calibre, using exact ISBN metadata when available."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import bisac_openrouter as bisac

INGEST_ROOT = Path(os.environ.get("INGEST_ROOT", "/mnt/raid/media/library-ingest"))
LIBRARY = Path(os.environ.get("CALIBRE_LIBRARY", "/mnt/raid/media/library"))
FAILED = INGEST_ROOT / "failed"
LOCK = INGEST_ROOT / ".import.lock"
ZOTERO_OUTBOX = INGEST_ROOT / ".zotero-outbox"
BISAC_AUDIT = INGEST_ROOT / "bisac-audit.jsonl"
MIN_AGE_SECONDS = 60
SUPPORTED = {
    ".azw", ".azw1", ".azw3", ".azw4", ".cb7", ".cbc", ".cbr", ".cbz",
    ".chm", ".docx", ".epub", ".fb2", ".fbz", ".html", ".htmlz", ".kepub",
    ".lit", ".lrf", ".lrx", ".mobi", ".odt", ".pdb", ".pdf", ".pml",
    ".pmlz", ".pobi", ".prc", ".rar", ".rb", ".rtf", ".snb", ".tpz",
    ".txt", ".txtz", ".updb", ".zip",
}
ISBN_PATTERN = re.compile(r"\s*([0-9\-.–­―—^ ]{9,22}[0-9Xx])")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def run(command: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)


def valid_isbn(value: str) -> bool:
    digits = re.sub(r"[^0-9Xx]", "", value)
    if len(digits) == 10:
        total = sum((10 - i) * (10 if c in "Xx" else int(c)) for i, c in enumerate(digits))
        return total % 11 == 0
    if len(digits) == 13 and digits.isdigit():
        total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(digits[:12]))
        return (10 - total % 10) % 10 == int(digits[-1])
    return False


def find_isbns(text: str) -> list[str]:
    """Find checksum-valid ISBNs, preferring ISBN-13 while preserving order."""
    isbn10: list[str] = []
    isbn13: list[str] = []
    for match in ISBN_PATTERN.finditer(text):
        candidate = match.group(1).replace("\n", "")
        if candidate.startswith(("-10 ", "-13 ")):
            candidate = candidate[4:]
        digits = re.sub(r"[^0-9Xx]", "", candidate)
        if len(set(digits)) == 1 or not valid_isbn(digits):
            continue
        if len(digits) == 13 and digits.startswith(("978", "979")):
            if digits not in isbn13:
                isbn13.append(digits)
        elif len(digits) == 10:
            digits = digits.upper()
            if digits not in isbn10:
                isbn10.append(digits)
    return isbn13 + isbn10


def embedded_isbn(book: Path, opf: Path) -> str | None:
    result = run(["ebook-meta", str(book), "--to-opf", str(opf)], 120)
    if result.returncode or not opf.exists():
        logging.warning("Could not read embedded metadata from %s", book.name)
        return None
    try:
        root = ET.parse(opf).getroot()
    except (ET.ParseError, OSError):
        return None
    for element in root.iter():
        if not element.tag.endswith("identifier") or not element.text:
            continue
        scheme = " ".join(element.attrib.values()).lower()
        text = element.text.strip()
        if "isbn" not in scheme and "isbn" not in text.lower():
            continue
        candidate = re.sub(r"(?i)^urn:isbn:", "", text)
        if valid_isbn(candidate):
            return re.sub(r"[^0-9Xx]", "", candidate)
    return None


def pdf_content_isbns(book: Path) -> list[str]:
    info = run(["pdfinfo", str(book)], 30)
    match = re.search(r"^Pages:\s*(\d+)", info.stdout, re.MULTILINE | re.IGNORECASE)
    if info.returncode or not match:
        return []
    pages = int(match.group(1))
    ranges = [(1, pages)] if pages <= 15 else [(1, 10), (max(1, pages - 4), pages)]
    found: list[str] = []
    for first, last in ranges:
        result = run([
            "pdftotext", "-enc", "UTF-8", "-f", str(first), "-l", str(last),
            str(book), "-",
        ], 120)
        if result.returncode == 0:
            for isbn in find_isbns(result.stdout):
                if isbn not in found:
                    found.append(isbn)
    return found


def ebook_content_isbns(book: Path, text_path: Path) -> list[str]:
    result = run([
        "ebook-convert", str(book), str(text_path),
        "--txt-output-formatting", "plain",
    ], 300)
    if result.returncode or not text_path.exists():
        return []
    text = text_path.read_text(encoding="utf-8", errors="replace")
    # Copyright pages are normally near an end. Search those regions first.
    regions = (text[:1_000_000], text[-1_000_000:], text)
    found: list[str] = []
    for region in regions:
        for isbn in find_isbns(region):
            if isbn not in found:
                found.append(isbn)
    return found


def content_isbns(book: Path, text_path: Path) -> list[str]:
    if book.suffix.lower() == ".pdf":
        return pdf_content_isbns(book)
    return ebook_content_isbns(book, text_path)


def category_for(source: Path) -> str | None:
    relative = source.relative_to(INGEST_ROOT)
    if len(relative.parts) < 2:
        return None
    directory = relative.parts[0].casefold()
    if directory in {"book", "books"}:
        return "book"
    if directory in {"article", "articles"}:
        return "article"
    return None


def set_tags(book: Path, category: str, bisac_tags: list[str], opf: Path) -> bool:
    result = run(["ebook-meta", str(book), "--to-opf", str(opf)], 120)
    if result.returncode or not opf.exists():
        logging.error("Could not read tags while categorizing %s", book.name)
        return False
    try:
        root = ET.parse(opf).getroot()
    except (ET.ParseError, OSError):
        return False
    tags = [
        element.text.strip()
        for element in root.iter()
        if element.tag.endswith("subject") and element.text and element.text.strip()
        and element.text.strip().casefold() not in {"book", "article"}
    ]
    tags.extend(bisac_tags)
    tags.append(category)
    tags = list(dict.fromkeys(tags))
    result = run(["ebook-meta", str(book), "--tags", ", ".join(tags)], 180)
    if result.returncode:
        logging.error("Could not apply category to %s: %s", book.name, result.stderr.strip())
        return False
    return True


def fetch_isbn_metadata(isbn: str, opf: Path, cover: Path) -> bool:
    result = run([
        "fetch-ebook-metadata", "--isbn", isbn, "--opf", "--timeout", "60",
        "--cover", str(cover),
    ], 180)
    if result.returncode or not result.stdout.strip():
        logging.warning("No metadata result for ISBN %s", isbn)
        return False
    opf.write_text(result.stdout, encoding="utf-8")
    return True


def apply_metadata(book: Path, opf: Path, cover: Path) -> bool:
    command = ["ebook-meta", str(book), "--from-opf", str(opf)]
    if cover.exists() and cover.stat().st_size:
        command += ["--cover", str(cover)]
    result = run(command, 180)
    if result.returncode:
        logging.error("Could not apply fetched metadata to %s: %s", book.name, result.stderr.strip())
        return False
    return True


def queue_zotero_sync(
    isbn: str,
    calibre_ids: list[int],
    source: Path,
    classification: bisac.Classification | None,
) -> Path:
    ZOTERO_OUTBOX.mkdir(parents=True, exist_ok=True)
    event = {
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "isbn": isbn,
        "calibre_ids": calibre_ids,
        "source_filename": source.name,
        "classification": asdict(classification) if classification else None,
    }
    event_id = uuid.uuid4().hex
    temporary = ZOTERO_OUTBOX / f".{event_id}.tmp"
    destination = ZOTERO_OUTBOX / f"{event_id}.json"
    temporary.write_text(json.dumps(event, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, destination)
    return destination


def audit_classification(
    isbn: str,
    source: Path,
    metadata: dict,
    hints: dict,
    classification: bisac.Classification,
) -> None:
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "isbn": isbn,
        "filename": source.name,
        "metadata": metadata,
        "google_books_preliminary_hints": hints,
        "classification": asdict(classification),
    }
    with BISAC_AUDIT.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def import_one(source: Path) -> bool:
    if time.time() - source.stat().st_mtime < MIN_AGE_SECONDS:
        return False
    logging.info("Processing %s", source)
    with tempfile.TemporaryDirectory(prefix="calibre-import-") as directory:
        work = Path(directory) / source.name
        embedded_opf = Path(directory) / "embedded.opf"
        fetched_opf = Path(directory) / "fetched.opf"
        cover = Path(directory) / "cover.jpg"
        extracted_text = Path(directory) / "book.txt"
        category_opf = Path(directory) / "category.opf"
        shutil.copy2(source, work)

        category = category_for(source)
        supplied_opf = Path(str(source) + ".opf")
        supplied_cover = Path(str(source) + ".cover.jpg")
        curated_metadata = supplied_opf.exists()
        isbns: list[str] = []
        if curated_metadata:
            if not apply_metadata(work, supplied_opf, supplied_cover):
                return False
            logging.info("Applied curated staging metadata to %s", source.name)
        elif category == "book":
            # Content wins over embedded metadata because a previous metadata
            # provider may have written an unrelated book's identifiers.
            isbns = content_isbns(work, extracted_text)
            embedded = embedded_isbn(work, embedded_opf)
            if embedded and embedded not in isbns:
                isbns.append(embedded)
            if isbns:
                logging.info("Found ISBN candidate(s) %s in %s", ", ".join(isbns), source.name)
        elif category == "article":
            logging.info("Article intake: skipping book metadata lookup for %s", source.name)
        else:
            # Unsorted files get only the cheap, unambiguous embedded-ID check.
            embedded = embedded_isbn(work, embedded_opf)
            if embedded:
                isbns.append(embedded)
                logging.info("Found embedded ISBN %s in %s", embedded, source.name)

        metadata_applied = False
        selected_isbn: str | None = None
        for isbn in isbns:
            if fetch_isbn_metadata(isbn, fetched_opf, cover):
                if not apply_metadata(work, fetched_opf, cover):
                    return False
                logging.info("Applied Calibre metadata for ISBN %s", isbn)
                metadata_applied = True
                selected_isbn = isbn
                break
        if isbns and not metadata_applied:
            logging.warning("No metadata found for any ISBN in %s; importing unchanged", source.name)
        elif not isbns and category != "article":
            logging.info("No ISBN found in %s; importing without online lookup", source.name)

        bisac_tags: list[str] = []
        classification: bisac.Classification | None = None
        if category == "book" and selected_isbn:
            try:
                metadata = bisac.opf_metadata(fetched_opf)
                hints = bisac.google_hints(selected_isbn)
                classification = bisac.classify(selected_isbn, metadata, hints)
                audit_classification(selected_isbn, source, metadata, hints, classification)
                # Calibre reserves commas as tag separators. Keep the code
                # stable and use semicolons in its display label; Zotero
                # synchronization canonicalizes labels from the authority.
                bisac_tags = [tag.replace(",", ";") for tag in classification.tags]
                logging.info("BISAC %s: %s", selected_isbn, ", ".join(classification.subjects))
            except Exception:
                # Classification is enrichment: an API or vocabulary failure must
                # not strand a valid book in intake.
                logging.exception("BISAC lookup failed for ISBN %s", selected_isbn)

        if category and not set_tags(work, category, bisac_tags, category_opf):
            return False

        result = run([
            "calibredb", "add", "--library-path", str(LIBRARY),
            "--automerge", "ignore", str(work),
        ], 300)
        if result.returncode:
            logging.error("Calibre import failed for %s: %s", source.name, result.stderr.strip())
            return False
        message = (result.stdout + result.stderr).strip()
        if message:
            logging.info("calibredb: %s", message.replace("\n", " "))
        calibre_ids = [int(value) for value in re.findall(r"(?:Added|Merged) book ids?:\s*(\d+)", message)]
        if category == "book" and selected_isbn:
            event = queue_zotero_sync(selected_isbn, calibre_ids, source, classification)
            logging.info("Queued Zotero synchronization in %s", event)
        source.unlink()
        supplied_opf.unlink(missing_ok=True)
        supplied_cover.unlink(missing_ok=True)
        logging.info("Finished %s", source.name)
        return True


def candidates():
    for path in sorted(INGEST_ROOT.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED:
            continue
        relative = path.relative_to(INGEST_ROOT)
        if any(part.startswith(".") for part in relative.parts) or FAILED in path.parents:
            continue
        yield path


def main() -> int:
    INGEST_ROOT.mkdir(parents=True, exist_ok=True)
    FAILED.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logging.info("Another import is already running")
            return 0
        processed = 0
        for path in candidates():
            try:
                processed += import_one(path)
            except (OSError, subprocess.TimeoutExpired):
                logging.exception("Failed to process %s", path)
        logging.info("Run complete: %d file(s) imported or handled by Calibre", processed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
