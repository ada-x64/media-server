#!/usr/bin/env python3
"""Seed Radarr/Sonarr from Jellyfin's already-reviewed provider IDs.

Items are added unmonitored and no searches are triggered. Existing media remains
hardlinked to qBittorrent's download tree.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

JF_URL = "http://127.0.0.1:8096"


def arr_key(name: str) -> str:
    return ET.parse(f"/opt/media-server/{name}/config/config.xml").findtext("ApiKey") or ""


def jf_key() -> str:
    with sqlite3.connect("/opt/media-server/jellyfin/config/data/jellyfin.db") as db:
        row = db.execute("select AccessToken from ApiKeys where Name='media uploader' limit 1").fetchone()
    if not row:
        raise RuntimeError("Jellyfin API key not found")
    return row[0]


def request(url: str, key: str, method: str = "GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    header = "X-Api-Key" if "/api/v3/" in url else "Authorization"
    value = key if header == "X-Api-Key" else f'MediaBrowser Token="{key}"'
    req = urllib.request.Request(url, data=data, method=method, headers={header: value, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as response:
        payload = response.read()
    return json.loads(payload) if payload else None


def jellyfin_items(kind: str) -> list[dict]:
    query = urllib.parse.urlencode({"Recursive": "true", "IncludeItemTypes": kind, "Fields": "Path,ProviderIds", "Limit": 10000})
    return request(f"{JF_URL}/Items?{query}", jf_key())["Items"]


def safe_folder(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip().rstrip(".")


def import_movies() -> tuple[int, list[str]]:
    key = arr_key("radarr")
    base = "http://127.0.0.1:7878/api/v3"
    existing = {item["tmdbId"] for item in request(base + "/movie", key)}
    imported = 0
    skipped: list[str] = []
    for item in jellyfin_items("Movie"):
        tmdb = item.get("ProviderIds", {}).get("Tmdb")
        old_path = item.get("Path", "")
        if not tmdb or not old_path.startswith("/media/downloads/movies/") or int(tmdb) in existing:
            continue
        relative = Path(old_path).relative_to("/media/downloads/movies")
        catalog_file = Path("/mnt/raid/media/movies") / relative
        if not catalog_file.exists():
            skipped.append(f"missing catalog file: {item['Name']}")
            continue
        if catalog_file.parent == Path("/mnt/raid/media/movies"):
            year = item.get("ProductionYear") or "unknown"
            folder = Path("/mnt/raid/media/movies") / safe_folder(f"{item['Name']} ({year})")
            folder.mkdir(mode=0o775, exist_ok=True)
            destination = folder / catalog_file.name
            os.replace(catalog_file, destination)
            catalog_file = destination
        lookup = request(base + f"/movie/lookup/tmdb?tmdbId={tmdb}", key)
        lookup.update({
            "qualityProfileId": 4,
            "rootFolderPath": "/data/movies",
            "path": "/data/movies/" + str(catalog_file.parent.relative_to("/mnt/raid/media/movies")),
            "monitored": False,
            "addOptions": {"monitor": "movieOnly", "searchForMovie": False, "addMethod": "manual"},
        })
        try:
            request(base + "/movie", key, "POST", lookup)
            imported += 1
            existing.add(int(tmdb))
        except Exception as error:
            skipped.append(f"{item['Name']}: {error}")
    return imported, skipped


def import_series() -> tuple[int, list[str]]:
    key = arr_key("sonarr")
    base = "http://127.0.0.1:8989/api/v3"
    existing = {item["tvdbId"] for item in request(base + "/series", key)}
    imported = 0
    skipped: list[str] = []
    for item in jellyfin_items("Series"):
        tvdb = item.get("ProviderIds", {}).get("Tvdb")
        old_path = item.get("Path", "")
        source_root = next((root for root in ("/media/downloads/tv", "/media/tv") if old_path.startswith(root + "/")), None)
        if not tvdb or not source_root or int(tvdb) in existing:
            if not tvdb and source_root:
                skipped.append(f"no TVDB ID: {item['Name']}")
            continue
        relative = Path(old_path).relative_to(source_root)
        catalog_path = Path("/mnt/raid/media/tv") / relative
        if not catalog_path.exists():
            skipped.append(f"missing catalog directory: {item['Name']}")
            continue
        try:
            candidates = request(base + "/series/lookup?" + urllib.parse.urlencode({"term": f"tvdb:{tvdb}"}), key)
        except Exception as error:
            skipped.append(f"lookup failed: {item['Name']} ({tvdb}): {error}")
            continue
        if not candidates:
            skipped.append(f"lookup returned no result: {item['Name']} ({tvdb})")
            continue
        series = candidates[0]
        series.update({
            "qualityProfileId": 4,
            "rootFolderPath": "/data/tv",
            "path": "/data/tv/" + str(relative),
            "monitored": False,
            "seasonFolder": True,
            "addOptions": {"monitor": "none", "searchForMissingEpisodes": False, "searchForCutoffUnmetEpisodes": False},
        })
        for season in series.get("seasons", []):
            season["monitored"] = False
        try:
            request(base + "/series", key, "POST", series)
            imported += 1
            existing.add(int(tvdb))
        except Exception as error:
            skipped.append(f"{item['Name']}: {error}")
    return imported, skipped


def main() -> None:
    movies, movie_notes = import_movies()
    series, series_notes = import_series()
    report = Path("/opt/media-server/arr/import-existing.log")
    report.write_text(
        f"Imported {movies} movies and {series} series unmonitored.\n\n"
        + "Movies requiring review:\n" + "\n".join(movie_notes)
        + "\n\nSeries requiring review:\n" + "\n".join(series_notes) + "\n"
    )
    print(report.read_text())


if __name__ == "__main__":
    main()
