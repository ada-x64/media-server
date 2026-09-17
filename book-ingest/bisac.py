#!/usr/bin/env python3
"""Configured BISAC classifier backend with shared metadata helpers."""

from __future__ import annotations

import os
from typing import Any

import bisac_openrouter
from bisac_openrouter import Classification, google_hints, opf_metadata


def backend_name() -> str:
    backend = os.environ.get("BISAC_BACKEND", "openrouter").strip().casefold()
    if backend not in {"openrouter", "typesafe"}:
        raise ValueError(f"Unsupported BISAC_BACKEND: {backend!r}")
    return backend


def classify(isbn: str, metadata: dict[str, Any], hints: dict[str, Any]) -> Classification:
    if backend_name() == "typesafe":
        import bisac_typesafe

        return bisac_typesafe.classify(isbn, metadata, hints)
    return bisac_openrouter.classify(isbn, metadata, hints)
