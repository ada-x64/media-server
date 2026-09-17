#!/usr/bin/env python3
"""Classify ISBN-bearing Calibre books that do not yet have BISAC tags."""

from __future__ import annotations

import argparse
import fcntl
import importlib.util
import logging
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bisac_openrouter as bisac

IMPORT_SPEC = importlib.util.spec_from_file_location("book_ingest_import", HERE / "import.py")
book_import = importlib.util.module_from_spec(IMPORT_SPEC)
assert IMPORT_SPEC.loader
IMPORT_SPEC.loader.exec_module(book_import)

LIBRARY = Path("/mnt/raid/media/library")
DB = LIBRARY / "metadata.db"
LOCK = Path("/mnt/raid/media/library-ingest/.import.lock")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def candidates(only_id: int | None = None, limit: int | None = None) -> list[dict]:
    query = """
        SELECT b.id,b.title,b.path,b.pubdate,i.val
        FROM books b
        JOIN identifiers i ON i.book=b.id AND lower(i.type)='isbn'
        WHERE EXISTS (
            SELECT 1 FROM books_tags_link l JOIN tags t ON t.id=l.tag
            WHERE l.book=b.id AND lower(t.name)='book'
        )
        AND NOT EXISTS (
            SELECT 1 FROM books_tags_link l JOIN tags t ON t.id=l.tag
            WHERE l.book=b.id AND t.name LIKE 'BISAC %'
        )
    """
    parameters: list[int] = []
    if only_id is not None:
        query += " AND b.id=?"
        parameters.append(only_id)
    query += " ORDER BY b.id"
    if limit is not None:
        query += " LIMIT ?"
        parameters.append(limit)
    records = []
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        for book in db.execute(query, parameters):
            book_id = book["id"]
            records.append({
                "id": book_id,
                "title": book["title"],
                "isbn": book["val"],
                "metadata": {
                    "title": book["title"],
                    "creators": [row[0] for row in db.execute(
                        "SELECT a.name FROM authors a JOIN books_authors_link l ON l.author=a.id WHERE l.book=? ORDER BY l.id", (book_id,)
                    )],
                    "publisher": next((row[0] for row in db.execute(
                        "SELECT p.name FROM publishers p JOIN books_publishers_link l ON l.publisher=p.id WHERE l.book=?", (book_id,)
                    )), ""),
                    "date": str(book["pubdate"] or "")[:10],
                    "description": next((row[0] for row in db.execute("SELECT text FROM comments WHERE book=?", (book_id,))), ""),
                    "subjects": [
                        row[0]
                        for row in db.execute(
                            "SELECT t.name FROM tags t JOIN books_tags_link l ON l.tag=t.id WHERE l.book=? ORDER BY t.name", (book_id,)
                        )
                        if row[0].casefold() not in {"book", "article"}
                    ],
                },
            })
    return records


def apply_calibre_tags(book_id: int, existing: list[str], canonical: list[str]) -> None:
    merged: list[str] = []
    for tag in [*existing, *[value.replace(",", ";") for value in canonical], "book"]:
        if tag and tag.casefold() not in {value.casefold() for value in merged}:
            merged.append(tag)
    subprocess.run(
        [
            "calibredb", "set_metadata", "--library-path", str(LIBRARY), str(book_id),
            "--field", "tags:" + ",".join(merged),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write Calibre tags and queue Zotero updates")
    parser.add_argument("--id", type=int, help="process one Calibre book ID")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if not args.apply:
        raise SystemExit("Refusing to spend model calls without --apply; use --limit or --id for a small run")

    with LOCK.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        books = candidates(args.id, args.limit)
        logging.info("Found %d untagged ISBN-bearing book(s)", len(books))
        succeeded = failed = 0
        for index, book in enumerate(books, 1):
            logging.info("[%d/%d] Classifying Calibre %d: %s", index, len(books), book["id"], book["title"])
            try:
                hints = bisac.google_hints(book["isbn"])
                result = bisac.classify(book["isbn"], book["metadata"], hints)
                apply_calibre_tags(book["id"], book["metadata"]["subjects"], result.tags)
                source = Path(book["title"])
                book_import.audit_classification(book["isbn"], source, book["metadata"], hints, result)
                event = book_import.queue_zotero_sync(book["isbn"], [book["id"]], source, result)
                logging.info("Calibre %d -> %s; queued %s", book["id"], ", ".join(result.subjects), event.name)
                succeeded += 1
            except Exception:
                logging.exception("Failed Calibre %d: %s", book["id"], book["title"])
                failed += 1
        logging.info("Backfill complete: %d classified, %d failed", succeeded, failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
