#!/usr/bin/env python3
"""Read-only audit matching Calibre records to the canonical Zotero library."""

from __future__ import annotations

import csv
import html
import json
import re
import socket
import sqlite3
import subprocess
import tempfile
import unicodedata
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

CALIBRE_DB = Path("/mnt/raid/media/library/metadata.db")
ZOTERO_ENV = Path("/opt/media-server/book-ingest/zotero.env")
OUTPUT_DIR = Path("/opt/media-server/book-ingest/audit")
ARTICLE_TYPES = {"journalArticle", "conferencePaper", "preprint", "bookSection", "report"}
BOOK_TYPES = {"book"}


def env_file(path: Path) -> dict[str, str]:
    values = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def force_ipv4() -> None:
    original = socket.getaddrinfo

    def ipv4(host, port, family=0, type=0, proto=0, flags=0):
        return original(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = ipv4


def zotero_items(user_id: str, api_key: str, item_type: str | None = None) -> list[dict]:
    result = []
    start = 0
    while True:
        query = {"format": "json", "limit": "100", "start": str(start)}
        endpoint = "items/top"
        if item_type:
            endpoint = "items"
            query["itemType"] = item_type
        url = f"https://api.zotero.org/users/{user_id}/{endpoint}?{urllib.parse.urlencode(query)}"
        request = urllib.request.Request(url, headers={
            "Zotero-API-Key": api_key,
            "Zotero-API-Version": "3",
        })
        with urllib.request.urlopen(request, timeout=60) as response:
            page = json.load(response)
            total = int(response.headers.get("Total-Results", len(page)))
        result.extend(page)
        start += len(page)
        if not page or start >= total:
            return result


def normalized(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    value = re.sub(r"\([^)]*\bid\s*\d+[^)]*\)$", "", value, flags=re.I)
    value = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", value.lower())).strip()
    return value


def normalized_isbns(value: str) -> set[str]:
    found = set()
    for piece in re.split(r"[,;\s]+", value or ""):
        digits = re.sub(r"[^0-9Xx]", "", piece)
        if len(digits) in {10, 13}:
            found.add(digits.upper())
    # Zotero often stores multiple hyphenated ISBNs separated by spaces.
    for match in re.finditer(r"(?:97[89][0-9\- ]{10,20}[0-9]|[0-9][0-9\- ]{7,16}[0-9Xx])", value or ""):
        digits = re.sub(r"[^0-9Xx]", "", match.group())
        if len(digits) in {10, 13}:
            found.add(digits.upper())
    return found


def normalized_doi(value: str) -> str:
    value = (value or "").strip().lower()
    value = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value)
    return value.rstrip(" .;,)")


def creator_name(creator: dict) -> str:
    return creator.get("name") or " ".join(filter(None, [creator.get("firstName"), creator.get("lastName")]))


def zotero_category(item_type: str) -> str:
    if item_type in BOOK_TYPES:
        return "book"
    if item_type in ARTICLE_TYPES:
        return "article"
    if item_type == "webpage":
        return "article"
    return "exclude" if item_type == "videoRecording" else "review"


def inspect_embedded(book: dict) -> dict:
    result = {"title": "", "authors": [], "isbns": [], "doi": "", "source_hint": ""}
    if not book["formats"]:
        return result
    preferred = sorted(book["formats"], key=lambda f: {"epub": 0, "mobi": 1, "pdf": 2}.get(f["format"], 9))[0]
    path = Path("/mnt/raid/media/library") / book["path"] / f"{preferred['name']}.{preferred['format']}"
    if not path.exists():
        return result
    with tempfile.NamedTemporaryFile(suffix=".opf") as opf:
        command = subprocess.run(
            ["ebook-meta", str(path), "--to-opf", opf.name], capture_output=True,
            text=True, timeout=120, check=False,
        )
        if command.returncode == 0:
            try:
                root = ET.parse(opf.name).getroot()
                for element in root.iter():
                    text = (element.text or "").strip()
                    if element.tag.endswith("title") and text and not result["title"]:
                        result["title"] = text
                    elif element.tag.endswith("creator") and text:
                        result["authors"].append(text)
                    elif element.tag.endswith("identifier") and text:
                        scheme = " ".join(element.attrib.values()).lower()
                        if "isbn" in scheme or "isbn" in text.lower():
                            result["isbns"].extend(normalized_isbns(text))
                        elif "doi" in scheme or "doi.org/" in text.lower():
                            result["doi"] = normalized_doi(text)
            except (ET.ParseError, OSError):
                pass
    if path.suffix.lower() == ".epub":
        try:
            with zipfile.ZipFile(path) as archive:
                for name in archive.namelist():
                    if not name.lower().endswith((".html", ".xhtml", ".htm")):
                        continue
                    text = archive.read(name)[:10000].decode("utf-8", "replace")
                    match = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
                    if match and "/cwa-book-ingest/" in match.group(1):
                        hint = html.unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()
                        result["source_hint"] = Path(hint).stem
                        break
        except (OSError, zipfile.BadZipFile, KeyError):
            pass
    result["isbns"] = sorted(set(result["isbns"]))
    return result


def load_calibre() -> list[dict]:
    db = sqlite3.connect(f"file:{CALIBRE_DB}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    books = []
    for book in db.execute("SELECT id,title,author_sort,path FROM books ORDER BY id"):
        book_id = book["id"]
        authors = [r[0] for r in db.execute(
            "SELECT a.name FROM authors a JOIN books_authors_link l ON l.author=a.id WHERE l.book=? ORDER BY l.id", (book_id,)
        )]
        tags = [r[0] for r in db.execute(
            "SELECT t.name FROM tags t JOIN books_tags_link l ON l.tag=t.id WHERE l.book=? ORDER BY t.name", (book_id,)
        )]
        identifiers = {str(r[0]).lower(): str(r[1]) for r in db.execute(
            "SELECT type,val FROM identifiers WHERE book=?", (book_id,)
        )}
        formats = [dict(r) for r in db.execute(
            "SELECT name,lower(format) format FROM data WHERE book=? ORDER BY format", (book_id,)
        )]
        lowered = {tag.casefold() for tag in tags}
        if "book" in lowered and "article" not in lowered:
            existing_category = "book"
        elif "article" in lowered and "book" not in lowered:
            existing_category = "article"
        elif "book" in lowered and "article" in lowered:
            existing_category = "both"
        else:
            existing_category = "unclassified"
        books.append({
            "id": book_id, "title": book["title"] or "", "author_sort": book["author_sort"] or "",
            "authors": authors, "tags": tags, "identifiers": identifiers, "path": book["path"] or "",
            "formats": formats, "existing_category": existing_category,
        })
    db.close()
    for number, book in enumerate(books, 1):
        book["embedded"] = inspect_embedded(book)
        if number % 25 == 0:
            print(f"Inspected embedded metadata: {number}/{len(books)}", flush=True)
    return books


def prepare_zotero(top: list[dict], attachments: list[dict]) -> list[dict]:
    attachment_names: dict[str, list[str]] = defaultdict(list)
    for attachment in attachments:
        data = attachment.get("data", {})
        parent = data.get("parentItem")
        if parent:
            for value in (data.get("filename"), data.get("title"), data.get("path")):
                if value:
                    attachment_names[parent].append(Path(value.replace("\\", "/")).name)
    result = []
    for raw in top:
        data = raw.get("data", {})
        creators = [creator_name(c) for c in data.get("creators", []) if creator_name(c)]
        tags = [t.get("tag", "").strip() for t in data.get("tags", []) if t.get("tag", "").strip()]
        isbns = normalized_isbns(data.get("ISBN", ""))
        doi = normalized_doi(data.get("DOI", ""))
        extra = data.get("extra", "") or ""
        arxiv = ""
        match = re.search(r"(?i)\barxiv\s*:\s*([a-z-]+(?:\.[a-z]{2})?/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?", extra)
        if match:
            arxiv = match.group(1).lower()
        result.append({
            "key": raw.get("key", data.get("key", "")), "type": data.get("itemType", ""),
            "title": data.get("title", "") or "", "authors": creators, "tags": tags,
            "doi": doi, "isbns": sorted(isbns), "arxiv": arxiv,
            "attachments": attachment_names.get(raw.get("key", ""), []),
            "category": zotero_category(data.get("itemType", "")),
        })
    return result


def similarity(a: str, b: str) -> float:
    a, b = normalized(a), normalized(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    sequence = SequenceMatcher(None, a, b).ratio()
    aa, bb = set(a.split()), set(b.split())
    jaccard = len(aa & bb) / len(aa | bb) if aa | bb else 0.0
    return 0.65 * sequence + 0.35 * jaccard


def match_record(book: dict, zotero: list[dict]) -> tuple[dict | None, float, str, float]:
    book_isbns = set()
    for key, value in book["identifiers"].items():
        if key.lower() == "isbn":
            book_isbns |= normalized_isbns(value)
    book_doi = normalized_doi(book["identifiers"].get("doi", ""))
    embedded = book["embedded"]
    book_isbns |= set(embedded["isbns"])
    if not book_doi:
        book_doi = embedded["doi"]
    labels = [
        book["title"], re.sub(r"\s+\(\d+\)$", "", Path(book["path"]).name),
        embedded["title"], embedded["source_hint"],
    ]
    labels.extend(f["name"] for f in book["formats"])
    author_text = " ".join(embedded["authors"] or book["authors"])
    scored = []
    for item in zotero:
        reason = "title"
        score = 0.0
        if book_doi and item["doi"] and book_doi == item["doi"]:
            score, reason = 1.0, "doi"
        elif book_isbns & set(item["isbns"]):
            score, reason = 1.0, "isbn"
        else:
            for label in labels:
                score = max(score, similarity(label, item["title"]))
                for filename in item["attachments"]:
                    file_score = similarity(Path(label).stem, Path(filename).stem)
                    if file_score > score:
                        score, reason = file_score, "attachment filename"
            if score and author_text and item["authors"]:
                author_score = max(similarity(author_text, name) for name in item["authors"])
                if author_score >= 0.65:
                    score = min(0.99, score + 0.03)
                    reason += "+author"
        scored.append((score, item, reason))
    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        return None, 0.0, "none", 0.0
    best = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0.0
    return best[1], best[0], best[2], second


def main() -> int:
    credentials = env_file(ZOTERO_ENV)
    force_ipv4()
    top = zotero_items(credentials["ZOTERO_USER_ID"], credentials["ZOTERO_API_KEY"])
    attachments = zotero_items(credentials["ZOTERO_USER_ID"], credentials["ZOTERO_API_KEY"], "attachment")
    zotero = prepare_zotero(top, attachments)
    calibre = load_calibre()
    rows = []
    for book in calibre:
        match, score, reason, second = match_record(book, zotero)
        margin = score - second
        exact = reason in {"doi", "isbn"}
        if exact or (score >= 0.93 and margin >= 0.05):
            confidence = "high"
        elif score >= 0.78 and margin >= 0.03:
            confidence = "medium"
        else:
            confidence = "review"
        suspicious_reasons = []
        if book["title"].casefold() in {"unknown", "untitled"} or re.fullmatch(r"[0-9a-f]{24,}(?:-.*)?", book["title"], re.I):
            suspicious_reasons.append("placeholder title")
        if any(a.casefold() == "wendy higgins" for a in book["authors"]):
            suspicious_reasons.append("Wendy Higgins")
        if any(t.casefold() == "comics" for t in book["tags"]):
            suspicious_reasons.append("Comics tag")
        if any(k in {"comicvine", "hardcover-id", "hardcover-slug"} for k in book["identifiers"]):
            suspicious_reasons.append("CWA provider identifier")
        proposed = match["category"] if match and confidence in {"high", "medium"} else book["existing_category"]
        rows.append({
            "calibre_id": book["id"], "calibre_title": book["title"],
            "calibre_authors": "; ".join(book["authors"]), "calibre_path": book["path"],
            "formats": ",".join(f["format"] for f in book["formats"]),
            "embedded_title": book["embedded"]["title"],
            "embedded_authors": "; ".join(book["embedded"]["authors"]),
            "embedded_isbns": ",".join(book["embedded"]["isbns"]),
            "embedded_doi": book["embedded"]["doi"],
            "source_hint": book["embedded"]["source_hint"],
            "existing_category": book["existing_category"], "suspicious": "; ".join(suspicious_reasons),
            "zotero_key": match["key"] if match else "", "zotero_type": match["type"] if match else "",
            "zotero_title": match["title"] if match else "", "zotero_authors": "; ".join(match["authors"]) if match else "",
            "zotero_doi": match["doi"] if match else "", "zotero_isbns": ",".join(match["isbns"]) if match else "",
            "zotero_tags": "; ".join(match["tags"]) if match else "", "match_score": f"{score:.3f}",
            "match_margin": f"{margin:.3f}", "match_reason": reason, "confidence": confidence,
            "proposed_category": proposed,
        })
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = OUTPUT_DIR / f"library-zotero-audit-{stamp}.csv"
    json_path = OUTPUT_DIR / f"library-zotero-audit-{stamp}.json"
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = {
        "generated_at": stamp,
        "calibre_records": len(calibre),
        "zotero_top_level_items": len(zotero),
        "zotero_attachments": len(attachments),
        "confidence": dict(Counter(r["confidence"] for r in rows)),
        "proposed_categories": dict(Counter(r["proposed_category"] for r in rows)),
        "suspicious_records": sum(bool(r["suspicious"]) for r in rows),
        "rows": rows,
    }
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=2))
    print(csv_path)
    print(json_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
