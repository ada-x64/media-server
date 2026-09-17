#!/usr/bin/env python3
"""Mirror Calibre book/article tags into Jellyfin collections."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CALIBRE_DB = Path(os.environ.get("CALIBRE_DB", "/mnt/raid/media/library/metadata.db"))
CALIBRE_ROOT = Path(os.environ.get("CALIBRE_ROOT", "/mnt/raid/media/library"))
JELLYFIN_ROOT = os.environ.get("JELLYFIN_ROOT", "/media/library")
JELLYFIN_URL = os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096").rstrip("/")
API_KEY = os.environ.get("JELLYFIN_API_KEY", "")
COLLECTIONS = {"book": "Books (Calibre)", "article": "Articles"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def request(method: str, endpoint: str, query: dict | None = None):
    if not API_KEY:
        raise RuntimeError("JELLYFIN_API_KEY is not configured")
    url = JELLYFIN_URL + endpoint
    if query:
        url += "?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(
        url,
        method=method,
        headers={"Authorization": f'MediaBrowser Token="{API_KEY}"'},
        data=b"" if method in {"POST", "DELETE"} else None,
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            payload = response.read()
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        raise RuntimeError(f"Jellyfin {method} {endpoint}: HTTP {error.code}: {body}") from error
    return json.loads(payload) if payload else None


def calibre_paths() -> dict[str, set[str]]:
    result = {tag: set() for tag in COLLECTIONS}
    query = """
        SELECT lower(t.name), b.path, d.name, lower(d.format)
        FROM books b
        JOIN books_tags_link btl ON btl.book = b.id
        JOIN tags t ON t.id = btl.tag
        JOIN data d ON d.book = b.id
        WHERE lower(t.name) IN ('book', 'article')
    """
    with sqlite3.connect(f"file:{CALIBRE_DB}?mode=ro", uri=True, timeout=30) as db:
        for tag, relative_dir, filename, extension in db.execute(query):
            host_path = CALIBRE_ROOT / relative_dir / f"{filename}.{extension}"
            relative = host_path.relative_to(CALIBRE_ROOT)
            result[tag].add(str(Path(JELLYFIN_ROOT) / relative))
    return result


def jellyfin_books() -> dict[str, str]:
    payload = request("GET", "/Items", {
        "Recursive": "true",
        "IncludeItemTypes": "Book",
        "Fields": "Path",
        "Limit": "10000",
    })
    return {item["Path"]: item["Id"] for item in payload["Items"] if item.get("Path")}


def existing_collections() -> dict[str, str]:
    payload = request("GET", "/Items", {
        "Recursive": "true",
        "IncludeItemTypes": "BoxSet",
        "Fields": "Path",
        "Limit": "1000",
    })
    return {item["Name"]: item["Id"] for item in payload["Items"]}


def ensure_collection(name: str, collections: dict[str, str]) -> str:
    if name in collections:
        return collections[name]
    created = request("POST", "/Collections", {"Name": name})
    collection_id = created["Id"]
    collections[name] = collection_id
    logging.info("Created Jellyfin collection %s", name)
    return collection_id


def members(collection_id: str) -> set[str]:
    payload = request("GET", "/Items", {
        "ParentId": collection_id,
        "Recursive": "true",
        "IncludeItemTypes": "Book",
        "Limit": "10000",
    })
    return {item["Id"] for item in payload["Items"]}


def update_collection(collection_id: str, wanted: set[str]) -> None:
    current = members(collection_id)
    add = sorted(wanted - current)
    remove = sorted(current - wanted)
    if add:
        request("POST", f"/Collections/{collection_id}/Items", {"Ids": ",".join(add)})
    if remove:
        request("DELETE", f"/Collections/{collection_id}/Items", {"Ids": ",".join(remove)})
    logging.info("Collection %s: %d members, +%d, -%d", collection_id, len(wanted), len(add), len(remove))


def main() -> int:
    desired_paths = calibre_paths()
    jellyfin_by_path = jellyfin_books()
    collections = existing_collections()
    for tag, name in COLLECTIONS.items():
        wanted = {jellyfin_by_path[path] for path in desired_paths[tag] if path in jellyfin_by_path}
        missing = len(desired_paths[tag]) - len(wanted)
        collection_id = ensure_collection(name, collections)
        update_collection(collection_id, wanted)
        if missing:
            logging.warning("%s: %d Calibre file(s) are not indexed by Jellyfin yet", name, missing)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        logging.exception("Jellyfin synchronization failed: %s", error)
        raise SystemExit(1)
