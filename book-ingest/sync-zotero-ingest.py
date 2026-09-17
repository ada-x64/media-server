#!/usr/bin/env python3
"""Consume ingestion events and upsert their books, BISAC tags, notes, and files in Zotero."""

from __future__ import annotations

import argparse
import fcntl
import html
import json
import logging
import mimetypes
import os
import re
import socket
import sqlite3
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

LIBRARY = Path(os.environ.get("CALIBRE_LIBRARY", "/mnt/raid/media/library"))
DB = LIBRARY / "metadata.db"
OUTBOX = Path(os.environ.get("ZOTERO_INGEST_OUTBOX", "/mnt/raid/media/library-ingest/.zotero-outbox"))
LOCK = OUTBOX / ".sync.lock"
ZOTERO_MEDIA_ROOT = Path(os.environ.get("ZOTERO_MEDIA_ROOT", "/media/library"))
API_ROOT = "https://api.zotero.org"
TAG_RE = re.compile(r"^BISAC ([A-Z]{3}\d{6})(?:\s+—.*)?$")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def clean_isbn(value: str) -> str:
    return re.sub(r"[^0-9Xx]", "", value or "").upper()


def isbn_equivalents(value: str) -> set[str]:
    value = clean_isbn(value)
    result = {value} if value else set()
    if len(value) == 10:
        core = "978" + value[:9]
        check = (10 - sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(core)) % 10) % 10
        result.add(core + str(check))
    elif len(value) == 13 and value.startswith("978"):
        core = value[3:12]
        check = (11 - sum((10 - i) * int(c) for i, c in enumerate(core)) % 11) % 11
        result.add(core + ("X" if check == 10 else str(check)))
    return result


def normalized_title(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").casefold()).strip()


def request(method: str, url: str, api_key: str, data: Any = None, headers: dict[str, str] | None = None) -> Any:
    body = json.dumps(data).encode("utf-8") if data is not None else None
    all_headers = {
        "Zotero-API-Key": api_key,
        "Zotero-API-Version": "3",
        "Content-Type": "application/json",
        **(headers or {}),
    }
    req = urllib.request.Request(url, method=method, data=body, headers=all_headers)
    real_getaddrinfo = socket.getaddrinfo
    socket.getaddrinfo = lambda host, port, family=0, type=0, proto=0, flags=0: real_getaddrinfo(  # type: ignore[assignment]
        host, port, socket.AF_INET, type, proto, flags
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            payload = response.read()
    finally:
        socket.getaddrinfo = real_getaddrinfo  # type: ignore[assignment]
    return json.loads(payload) if payload else None


def get_all(url: str, api_key: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    start = 0
    while True:
        separator = "&" if "?" in url else "?"
        batch = request("GET", f"{url}{separator}limit=100&start={start}", api_key) or []
        items.extend(batch)
        if len(batch) < 100:
            return items
        start += len(batch)


def create_item(baseurl: str, api_key: str, item: dict[str, Any]) -> dict[str, Any]:
    response = request("POST", baseurl, api_key, [item])
    if response.get("failed"):
        raise RuntimeError(f"Zotero create failed: {response['failed']}")
    created = response.get("successful", {}).get("0")
    if not created:
        raise RuntimeError(f"Unexpected Zotero create response: {response!r}")
    return created


def calibre_record(event: dict[str, Any]) -> dict[str, Any]:
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        ids = [int(value) for value in event.get("calibre_ids", [])]
        candidates = []
        if ids:
            placeholders = ",".join("?" for _ in ids)
            candidates = list(db.execute(f"SELECT id,title,path,pubdate FROM books WHERE id IN ({placeholders})", ids))
        if not candidates:
            wanted = isbn_equivalents(event["isbn"])
            for row in db.execute("SELECT b.id,b.title,b.path,b.pubdate,i.val FROM books b JOIN identifiers i ON i.book=b.id WHERE lower(i.type)='isbn'"):
                if wanted & isbn_equivalents(row["val"]):
                    candidates.append(row)
        if not candidates:
            raise LookupError(f"No Calibre record for ISBN {event['isbn']}")
        book = max(candidates, key=lambda row: row["id"])
        book_id = book["id"]
        authors = [row[0] for row in db.execute(
            "SELECT a.name FROM authors a JOIN books_authors_link l ON l.author=a.id WHERE l.book=? ORDER BY l.id", (book_id,)
        )]
        tags = [row[0] for row in db.execute(
            "SELECT t.name FROM tags t JOIN books_tags_link l ON l.tag=t.id WHERE l.book=? ORDER BY t.name", (book_id,)
        )]
        identifiers = {str(row[0]).lower(): str(row[1]) for row in db.execute("SELECT type,val FROM identifiers WHERE book=?", (book_id,))}
        publishers = [row[0] for row in db.execute(
            "SELECT p.name FROM publishers p JOIN books_publishers_link l ON l.publisher=p.id WHERE l.book=?", (book_id,)
        )]
        comments = [row[0] for row in db.execute("SELECT text FROM comments WHERE book=?", (book_id,))]
        formats = []
        for row in db.execute("SELECT name,lower(format) FROM data WHERE book=? ORDER BY format", (book_id,)):
            host = LIBRARY / book["path"] / f"{row[0]}.{row[1]}"
            formats.append({
                "path": str(ZOTERO_MEDIA_ROOT / host.relative_to(LIBRARY)),
                "title": host.name,
                "contentType": mimetypes.guess_type(host.name)[0] or "application/octet-stream",
            })
    return {
        "id": book_id,
        "title": book["title"],
        "authors": authors,
        "tags": tags,
        "isbn": identifiers.get("isbn", event["isbn"]),
        "publisher": publishers[0] if publishers else "",
        "date": str(book["pubdate"] or "")[:10],
        "abstract": re.sub(r"<[^>]+>", " ", comments[0]) if comments else "",
        "formats": formats,
    }


def canonical_bisac_tags(event: dict[str, Any]) -> list[str]:
    classification = event.get("classification") or {}
    return list(classification.get("tags") or [])


def matching_parent(items: list[dict[str, Any]], book: dict[str, Any]) -> dict[str, Any] | None:
    wanted = isbn_equivalents(book["isbn"])
    isbn_matches = [item for item in items if wanted & isbn_equivalents(item.get("data", {}).get("ISBN", ""))]
    if isbn_matches:
        exact_title = [item for item in isbn_matches if normalized_title(item["data"].get("title", "")) == normalized_title(book["title"])]
        return (exact_title or isbn_matches)[0]
    title_matches = [item for item in items if normalized_title(item.get("data", {}).get("title", "")) == normalized_title(book["title"])]
    return title_matches[0] if len(title_matches) == 1 else None


def merge_bisac_tags(existing: list[dict[str, Any]], canonical: list[str]) -> list[dict[str, Any]]:
    new_codes = {match.group(1) for tag in canonical if (match := TAG_RE.match(tag))}
    retained = [tag for tag in existing if not ((match := TAG_RE.match(tag.get("tag", ""))) and match.group(1) in new_codes)]
    seen = {tag.get("tag", "").casefold() for tag in retained}
    for value in canonical:
        if value.casefold() not in seen:
            retained.append({"tag": value, "type": 1})
            seen.add(value.casefold())
    return retained


def note_html(event: dict[str, Any]) -> str:
    classification = event["classification"]
    marker = f"book-ingest-bisac:{clean_isbn(event['isbn'])}"
    subjects = "; ".join(classification["tags"])
    return (
        f"<!-- {marker} -->"
        "<p><strong>Automated BISAC classification</strong></p>"
        f"<p>{html.escape(classification['reason'])}</p>"
        f"<p><strong>Subjects:</strong> {html.escape(subjects)}</p>"
        f"<p><small>Model: {html.escape(classification.get('model', ''))}</small></p>"
    )


def sync_event(event: dict[str, Any], api_key: str, user_id: str, apply: bool) -> dict[str, Any]:
    baseurl = f"{API_ROOT}/users/{user_id}/items"
    book = calibre_record(event)
    tops = [item for item in get_all(f"{baseurl}/top", api_key) if item.get("data", {}).get("itemType") not in {"attachment", "note"}]
    parent = matching_parent(tops, book)
    actions: list[str] = []
    canonical = canonical_bisac_tags(event)
    if parent:
        parent_key = parent["key"]
        merged = merge_bisac_tags(parent["data"].get("tags", []), canonical)
        if merged != parent["data"].get("tags", []):
            actions.append("update-tags")
            if apply:
                data = dict(parent["data"])
                data["tags"] = merged
                request(
                    "PUT", f"{baseurl}/{parent_key}", api_key, data,
                    {"If-Unmodified-Since-Version": str(parent["version"])},
                )
    else:
        actions.append("create-parent")
        template = request("GET", f"{API_ROOT}/items/new?itemType=book", api_key)
        template["title"] = book["title"]
        template["creators"] = [{"creatorType": "author", "name": name} for name in book["authors"]]
        template["publisher"] = book["publisher"]
        template["date"] = book["date"]
        template["ISBN"] = book["isbn"]
        template["abstractNote"] = book["abstract"]
        template["tags"] = [{"tag": tag, "type": 1} for tag in canonical]
        if apply:
            parent_key = create_item(baseurl, api_key, template)["key"]
        else:
            parent_key = "DRYRUN"

    children = [] if parent_key == "DRYRUN" else get_all(f"{baseurl}/{parent_key}/children", api_key)
    classification = event.get("classification")
    if classification:
        marker = f"book-ingest-bisac:{clean_isbn(event['isbn'])}"
        has_note = any(child.get("data", {}).get("itemType") == "note" and marker in child["data"].get("note", "") for child in children)
        if not has_note:
            actions.append("create-note")
            if apply:
                template = request("GET", f"{API_ROOT}/items/new?itemType=note", api_key)
                template["parentItem"] = parent_key
                template["note"] = note_html(event)
                create_item(baseurl, api_key, template)
    existing_paths = {child.get("data", {}).get("path", "") for child in children if child.get("data", {}).get("itemType") == "attachment"}
    for file in book["formats"]:
        if file["path"] in existing_paths:
            continue
        actions.append(f"create-attachment:{file['title']}")
        if apply:
            template = request("GET", f"{API_ROOT}/items/new?itemType=attachment&linkMode=linked_file", api_key)
            template.update(file)
            template["parentItem"] = parent_key
            create_item(baseurl, api_key, template)
    return {"isbn": event["isbn"], "calibre_id": book["id"], "zotero_key": parent_key, "actions": actions}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    api_key = os.environ.get("ZOTERO_API_KEY", "")
    user_id = os.environ.get("ZOTERO_USER_ID", "")
    if not api_key or not user_id:
        raise RuntimeError("ZOTERO_API_KEY and ZOTERO_USER_ID are required")
    OUTBOX.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        events = sorted(OUTBOX.glob("*.json"))
        for path in events:
            try:
                result = sync_event(json.loads(path.read_text(encoding="utf-8")), api_key, user_id, args.apply)
                logging.info("%s", json.dumps(result, ensure_ascii=False))
                if args.apply:
                    path.unlink()
            except Exception:
                logging.exception("Failed Zotero ingestion event %s", path)
        logging.info("Processed %d Zotero ingestion event(s); apply=%s", len(events), args.apply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
