#!/usr/bin/env python3
"""Classify incoming documents, embed a Calibre tag, and queue them for CWA."""

from __future__ import annotations

import argparse
import fcntl
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(os.environ.get("INGEST_ROOT", "/mnt/raid/media/library-ingest"))
QUEUE = ROOT / ".cwa-queue"
STAGING = ROOT / ".staging"
LOCK = ROOT / ".classifier.lock"
LOG = ROOT / "classifier.log"
SUPPORTED = {
    ".azw", ".azw1", ".azw3", ".azw4", ".cb7", ".cbc", ".cbr", ".cbz",
    ".chm", ".docx", ".epub", ".fb2", ".fbz", ".html", ".htmlz", ".kepub",
    ".lit", ".lrf", ".lrx", ".mobi", ".odt", ".pdb", ".pdf", ".pml",
    ".pmlz", ".pobi", ".prc", ".rar", ".rb", ".rtf", ".snb", ".tpz",
    ".txt", ".txtz", ".updb", ".zip",
}
BOOKISH = {".azw", ".azw1", ".azw3", ".azw4", ".epub", ".kepub", ".mobi", ".pobi", ".prc"}
SKIP_DIRS = {"books", "articles", "classify", ".cwa-queue", ".staging", "failed"}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(LOG), logging.StreamHandler()],
)


def command_text(command: list[str], timeout: int = 30) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
        return result.stdout or ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def existing_tags(path: Path) -> list[str]:
    with tempfile.NamedTemporaryFile(suffix=".opf") as opf:
        result = subprocess.run(
            ["ebook-meta", str(path), "--to-opf", opf.name],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if result.returncode:
            return []
        try:
            root = ET.parse(opf.name).getroot()
        except ET.ParseError:
            return []
    return [
        element.text.strip()
        for element in root.iter()
        if element.tag.endswith("subject") and element.text and element.text.strip()
    ]


def classify(path: Path, forced: str | None) -> tuple[str, str]:
    if forced:
        return forced, "intake directory"

    suffix = path.suffix.lower()
    name = path.name.lower()
    if suffix in BOOKISH:
        return "book", f"{suffix} format"
    if re.search(r"(?:^|[^0-9])(?:arxiv[_:-]?)?\d{4}\.\d{4,5}(?:v\d+)?", name):
        return "article", "arXiv-style filename"

    if suffix == ".pdf":
        info = command_text(["pdfinfo", str(path)], timeout=30)
        pages_match = re.search(r"^Pages:\s*(\d+)", info, re.MULTILINE | re.IGNORECASE)
        pages = int(pages_match.group(1)) if pages_match else None
        text = command_text(["pdftotext", "-f", "1", "-l", "3", str(path), "-"], timeout=60)[:100000]
        lowered = text.lower()
        if re.search(r"\b(?:isbn(?:-1[03])?\s*[: ]|978[- 0-9]{10,})", lowered):
            return "book", "ISBN in opening pages"
        article_markers = sum(token in lowered for token in (
            "abstract", "keywords", "journal", "doi.org/", "volume ", "vol. ", "received:", "accepted:",
        ))
        if "arxiv:" in lowered or article_markers >= 2:
            return "article", "article metadata in opening pages"
        if pages is not None:
            return ("article", f"short PDF ({pages} pages)") if pages <= 80 else ("book", f"long PDF ({pages} pages)")
        return "article", "PDF without book metadata"

    return "book", f"{suffix or 'unknown'} document format"


def destination_for(name: str) -> Path:
    destination = QUEUE / name
    if not destination.exists():
        return destination
    stem, suffix = Path(name).stem, Path(name).suffix
    for number in range(1, 10000):
        destination = QUEUE / f"{stem} ({number}){suffix}"
        if not destination.exists():
            return destination
    raise RuntimeError(f"Unable to allocate queue name for {name}")


def process(path: Path, forced: str | None, dry_run: bool) -> bool:
    if path.suffix.lower() not in SUPPORTED or path.name.startswith("."):
        return False
    # Avoid processing files that are probably still being copied.
    if time.time() - path.stat().st_mtime < 60:
        return False

    tag, reason = classify(path, forced)
    logging.info("Classified %s as %s (%s)", path, tag, reason)
    if dry_run:
        return True

    STAGING.mkdir(parents=True, exist_ok=True)
    QUEUE.mkdir(parents=True, exist_ok=True)
    # Keep the original basename while editing metadata. Calibre derives missing
    # titles from the basename, so a UUID basename permanently poisoned the
    # metadata search that CWA runs after import. A unique parent directory
    # avoids collisions without changing the inferred title.
    temporary_dir = STAGING / uuid.uuid4().hex
    temporary_dir.mkdir()
    temporary = temporary_dir / path.name
    try:
        shutil.copy2(path, temporary)
        tags = existing_tags(temporary)
        tags = [value for value in tags if value.casefold() not in {"book", "article"}]
        tags.append(tag)
        result = subprocess.run(
            ["ebook-meta", str(temporary), "--tags", ", ".join(tags)],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "ebook-meta failed")
        destination = destination_for(path.name)
        os.replace(temporary, destination)
        path.unlink()
        logging.info("Queued %s with tag %s", destination, tag)
        return True
    except Exception:
        logging.exception("Failed to prepare %s", path)
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    finally:
        try:
            temporary_dir.rmdir()
        except OSError:
            pass


def candidates(include_legacy_root: bool):
    for dirname, tag in (("books", "book"), ("articles", "article"), ("classify", None)):
        directory = ROOT / dirname
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                yield path, tag
    if include_legacy_root:
        for path in sorted(ROOT.iterdir()):
            if path.is_file() and path.name not in {LOCK.name, LOG.name}:
                yield path, None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-legacy-root", action="store_true")
    args = parser.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logging.info("Another classifier run is active")
            return 0
        processed = sum(process(path, forced, args.dry_run) for path, forced in candidates(not args.no_legacy_root))
        logging.info("Run complete: %d file(s) processed", processed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
