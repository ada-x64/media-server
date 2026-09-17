#!/usr/bin/env python3
"""Stage completed slskd downloads and import them into the Beets library."""

from __future__ import annotations

import fcntl
import logging
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

DOWNLOADS = Path(os.environ.get("SLSKD_DOWNLOADS", "/mnt/raid/media/slskd/downloads"))
INGEST_ROOT = Path(os.environ.get("AUDIO_INGEST_ROOT", "/mnt/raid/media/audio-ingest"))
QUEUE = INGEST_ROOT / "queue"
REVIEW = INGEST_ROOT / "review"
LOCK = INGEST_ROOT / ".ingest.lock"
CONFIG = os.environ.get("BEETS_CONFIG", "/opt/media-server/beets/config.yaml")
STABLE_SECONDS = int(os.environ.get("AUDIO_STABLE_SECONDS", "300"))
AUDIO_EXTENSIONS = {".aac", ".aiff", ".alac", ".ape", ".flac", ".m4a", ".mp3", ".mpc", ".ogg", ".opus", ".wav", ".wma", ".wv"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def has_audio(path: Path) -> bool:
    if path.is_file():
        return path.suffix.lower() in AUDIO_EXTENSIONS
    return any(item.is_file() and item.suffix.lower() in AUDIO_EXTENSIONS for item in path.rglob("*"))


def newest_mtime(path: Path) -> float:
    if path.is_file():
        return path.stat().st_mtime
    mtimes = [path.stat().st_mtime]
    mtimes.extend(item.stat().st_mtime for item in path.rglob("*") if item.is_file())
    return max(mtimes)


def unique_destination(directory: Path, name: str) -> Path:
    candidate = directory / name
    if not candidate.exists():
        return candidate
    source = Path(name)
    for number in range(1, 10000):
        candidate = directory / f"{source.stem} ({number}){source.suffix}"
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"Cannot allocate a destination for {name}")


def stage_downloads() -> int:
    QUEUE.mkdir(parents=True, exist_ok=True)
    now = time.time()
    count = 0
    for source in sorted(DOWNLOADS.iterdir()):
        if source.name.startswith(".") or not has_audio(source):
            continue
        try:
            if now - newest_mtime(source) < STABLE_SECONDS:
                continue
            destination = unique_destination(QUEUE, source.name)
            shutil.move(str(source), str(destination))
            logging.info("Queued completed download: %s", destination)
            count += 1
        except FileNotFoundError:
            # slskd may have changed the directory while it was inspected.
            continue
    return count


def queue_has_audio() -> bool:
    return any(item.is_file() and item.suffix.lower() in AUDIO_EXTENSIONS for item in QUEUE.rglob("*"))


def retain_leftovers() -> None:
    leftovers = list(QUEUE.iterdir())
    if not leftovers:
        return
    destination = REVIEW / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination.mkdir(parents=True, exist_ok=True)
    for source in leftovers:
        shutil.move(str(source), str(unique_destination(destination, source.name)))
    logging.warning("Moved Beets-skipped files and sidecars to %s for review", destination)


def main() -> int:
    INGEST_ROOT.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logging.info("Another audio ingest run is active")
            return 0
        staged = stage_downloads()
        logging.info("Staged %d completed download(s)", staged)
        if not queue_has_audio():
            return 0
        result = subprocess.run([
            "beet", "-c", CONFIG, "import", "-q", "--quiet-fallback=asis", str(QUEUE)
        ], check=False)
        if result.returncode:
            logging.error("Beets import failed with exit code %d; queue retained", result.returncode)
            return result.returncode
        retain_leftovers()
        logging.info("Beets import completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
