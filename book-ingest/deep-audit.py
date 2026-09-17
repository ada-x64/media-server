#!/usr/bin/env python3
"""Deep, read-only Calibre audit using content identifiers, Zotero, and Crossref."""

from __future__ import annotations

import csv
import html
import importlib.util
import json
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

BASE_SCRIPT = Path("/opt/media-server/book-ingest/audit-library.py")
IMPORT_SCRIPT = Path("/opt/media-server/book-ingest/import.py")
CALIBRE_ROOT = Path("/mnt/raid/media/library")
OUTPUT_DIR = Path("/opt/media-server/book-ingest/audit")
CACHE_PATH = OUTPUT_DIR / "crossref-cache.json"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


base = load_module("library_audit", BASE_SCRIPT)
ingest = load_module("library_ingest", IMPORT_SCRIPT)

DOI_RE = re.compile(r"(?i)\b10\.\d{4,9}/[-._;()/:A-Z0-9]+")
# Requiring the arXiv label avoids mistaking DOI suffixes and URLs for IDs.
ARXIV_RE = re.compile(r"(?i)\barxiv\s*:\s*((?:[a-z-]+(?:\.[a-z]{2})?/\d{7})|(?:\d{4}\.\d{4,5}))(?:v\d+)?\b")
ARTICLE_MARKERS = ("abstract", "keywords", "journal", "volume", "received", "accepted", "issn")


def strip_markup(value: str) -> str:
    value = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", value)
    value = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", value)
    return html.unescape(re.sub(r"(?s)<[^>]+>", " ", value))


def text_regions(path: Path) -> tuple[str, str]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        info = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, timeout=30, check=False)
        match = re.search(r"^Pages:\s*(\d+)", info.stdout, re.M | re.I)
        if info.returncode or not match:
            return "", ""
        pages = int(match.group(1))
        front = subprocess.run(
            ["pdftotext", "-enc", "UTF-8", "-f", "1", "-l", str(min(10, pages)), str(path), "-"],
            capture_output=True, text=True, timeout=120, check=False,
        ).stdout
        back = ""
        if pages > 15:
            back = subprocess.run(
                ["pdftotext", "-enc", "UTF-8", "-f", str(pages - 4), "-l", str(pages), str(path), "-"],
                capture_output=True, text=True, timeout=120, check=False,
            ).stdout
        return front[:2_000_000], back[-1_000_000:]
    if suffix in {".epub", ".kepub"}:
        try:
            with zipfile.ZipFile(path) as archive:
                names = [n for n in archive.namelist() if n.lower().endswith((".html", ".xhtml", ".htm"))]
                front_names = names[:12]
                back_names = names[-6:] if len(names) > 12 else []
                front = "\n".join(strip_markup(archive.read(n).decode("utf-8", "replace")) for n in front_names)
                back = "\n".join(strip_markup(archive.read(n).decode("utf-8", "replace")) for n in back_names)
                return front[:2_000_000], back[-1_000_000:]
        except (OSError, zipfile.BadZipFile, KeyError):
            return "", ""
    with tempfile.TemporaryDirectory(prefix="deep-audit-") as directory:
        output = Path(directory) / "book.txt"
        converted = subprocess.run(
            ["ebook-convert", str(path), str(output), "--txt-output-formatting", "plain"],
            capture_output=True, text=True, timeout=300, check=False,
        )
        if converted.returncode or not output.exists():
            return "", ""
        text = output.read_text(encoding="utf-8", errors="replace")
        return text[:2_000_000], text[-1_000_000:]


def content_identifiers(path: Path) -> dict:
    front, back = text_regions(path)
    dois = []
    for match in DOI_RE.finditer(front):
        doi = base.normalized_doi(match.group())
        if doi and doi not in dois:
            dois.append(doi)
    arxiv = []
    for match in ARXIV_RE.finditer(front):
        value = match.group(1).lower()
        if value not in arxiv:
            arxiv.append(value)
    isbns = ingest.find_isbns(front + "\n" + back)
    lowered = front.lower()
    markers = sum(marker in lowered for marker in ARTICLE_MARKERS)
    return {"dois": dois, "arxiv": arxiv, "isbns": isbns, "article_markers": markers}


def preferred_path(book: dict) -> Path | None:
    if not book["formats"]:
        return None
    preferred = sorted(book["formats"], key=lambda f: {"pdf": 0, "epub": 1, "mobi": 2}.get(f["format"], 9))[0]
    path = CALIBRE_ROOT / book["path"] / f"{preferred['name']}.{preferred['format']}"
    return path if path.exists() else None


def source_labels(book: dict) -> list[str]:
    labels = [book["title"], Path(book["path"]).name, book["embedded"]["title"], book["embedded"]["source_hint"]]
    labels.extend(f["name"] for f in book["formats"])
    return [x for x in labels if x]


def title_agreement(book: dict, title: str) -> float:
    return max((base.similarity(label, title) for label in source_labels(book)), default=0.0)


def crossref_type(value: str) -> str:
    if value in {"journal-article", "proceedings-article", "posted-content", "reference-entry", "book-chapter", "dissertation", "report"}:
        return "article"
    if value in {"book", "monograph", "edited-book", "reference-book"}:
        return "book"
    return "review"


def crossref_lookup(doi: str, cache: dict) -> dict | None:
    if doi in cache:
        return cache[doi] or None
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="")
    request = urllib.request.Request(url, headers={"User-Agent": "calibre-library-audit/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            message = json.load(response).get("message", {})
        result = {
            "doi": base.normalized_doi(message.get("DOI", doi)),
            "title": " ".join(message.get("title", [])).strip(),
            "type": message.get("type", ""),
            "category": crossref_type(message.get("type", "")),
            "authors": [" ".join(filter(None, [a.get("given"), a.get("family")])) for a in message.get("author", [])],
        }
        cache[doi] = result
        time.sleep(0.1)
        return result
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        cache[doi] = None
        return None


def main() -> int:
    credentials = base.env_file(base.ZOTERO_ENV)
    base.force_ipv4()
    top = base.zotero_items(credentials["ZOTERO_USER_ID"], credentials["ZOTERO_API_KEY"])
    attachments = base.zotero_items(credentials["ZOTERO_USER_ID"], credentials["ZOTERO_API_KEY"], "attachment")
    zotero = base.prepare_zotero(top, attachments)
    calibre = base.load_calibre()
    by_doi = defaultdict(list)
    by_isbn = defaultdict(list)
    by_arxiv = defaultdict(list)
    for item in zotero:
        if item["doi"]:
            by_doi[item["doi"]].append(item)
        for isbn in item["isbns"]:
            by_isbn[isbn].append(item)
        if item["arxiv"]:
            by_arxiv[item["arxiv"]].append(item)
    cache = json.loads(CACHE_PATH.read_text()) if CACHE_PATH.exists() else {}
    rows = []
    for number, book in enumerate(calibre, 1):
        path = preferred_path(book)
        identifiers = content_identifiers(path) if path else {"dois": [], "arxiv": [], "isbns": [], "article_markers": 0}
        candidates = []
        for doi in identifiers["dois"]:
            for item in by_doi.get(doi, []):
                candidates.append((1.0, "content DOI+Zotero", item, item["category"], item["title"]))
        for arxiv in identifiers["arxiv"]:
            for item in by_arxiv.get(arxiv, []):
                candidates.append((1.0, "content arXiv+Zotero", item, "article", item["title"]))
        for isbn in identifiers["isbns"]:
            for item in by_isbn.get(isbn, []):
                agreement = title_agreement(book, item["title"])
                # ISBNs in references or containing volumes are not enough by themselves.
                if agreement >= 0.55:
                    candidates.append((0.90 + min(agreement, 1.0) * 0.09, "content ISBN+Zotero+title", item, item["category"], item["title"]))
        crossref = None
        crossref_options = []
        for doi in identifiers["dois"][:8]:
            result = crossref_lookup(doi, cache)
            if result:
                agreement = title_agreement(book, result["title"])
                crossref_options.append((agreement, result))
        if crossref_options:
            agreement, crossref = max(crossref_options, key=lambda value: value[0])
            score = 0.96 if agreement >= 0.55 else 0.78
            candidates.append((score, "content DOI+Crossref", None, crossref["category"], crossref["title"]))
        base_match, base_score, base_reason, base_second = base.match_record(book, zotero)
        if base_match:
            agreement = title_agreement(book, base_match["title"])
            # An ISBN alone can identify a containing volume cited by an
            # article. Require title corroboration before treating it as exact.
            if base_reason == "isbn" and agreement < 0.55:
                base_score = min(base_score, 0.75)
            candidates.append((base_score, "catalog " + base_reason, base_match, base_match["category"], base_match["title"]))
        candidates.sort(key=lambda x: x[0], reverse=True)
        score, basis, match, category, matched_title = candidates[0] if candidates else (0.0, "none", None, book["existing_category"], "")
        exact_content = basis.startswith("content DOI") or basis.startswith("content arXiv")
        if exact_content and score >= 0.95:
            confidence = "high"
        elif basis == "content ISBN+Zotero+title" and score >= 0.95:
            confidence = "high"
        elif score >= 0.90 and title_agreement(book, matched_title) >= 0.65:
            confidence = "high"
        elif score >= 0.78:
            confidence = "medium"
        else:
            confidence = "review"
        if confidence == "review":
            category = book["existing_category"]
        row = {
            "calibre_id": book["id"], "calibre_title": book["title"],
            "calibre_authors": "; ".join(book["authors"]), "calibre_path": book["path"],
            "format_scanned": path.suffix.lower().lstrip(".") if path else "",
            "existing_category": book["existing_category"], "content_dois": ";".join(identifiers["dois"]),
            "content_arxiv": ";".join(identifiers["arxiv"]), "content_isbns": ";".join(identifiers["isbns"]),
            "article_markers": identifiers["article_markers"], "match_basis": basis,
            "match_score": f"{score:.3f}", "confidence": confidence, "proposed_category": category,
            "matched_title": matched_title, "zotero_key": match["key"] if match else "",
            "zotero_type": match["type"] if match else "", "zotero_tags": "; ".join(match["tags"]) if match else "",
            "crossref_type": crossref["type"] if crossref else "",
            "embedded_title": book["embedded"]["title"], "source_hint": book["embedded"]["source_hint"],
        }
        rows.append(row)
        if number % 20 == 0:
            print(f"Deep-scanned: {number}/{len(calibre)}", flush=True)
    CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    csv_path = OUTPUT_DIR / f"library-deep-audit-{stamp}.csv"
    json_path = OUTPUT_DIR / f"library-deep-audit-{stamp}.json"
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)
    summary = {
        "generated_at": stamp, "calibre_records": len(rows),
        "confidence": dict(Counter(r["confidence"] for r in rows)),
        "proposed_categories": dict(Counter(r["proposed_category"] for r in rows)),
        "records_with_content_doi": sum(bool(r["content_dois"]) for r in rows),
        "records_with_content_arxiv": sum(bool(r["content_arxiv"]) for r in rows),
        "records_with_content_isbn": sum(bool(r["content_isbns"]) for r in rows),
        "rows": rows,
    }
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=2))
    print(csv_path); print(json_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
