#!/usr/bin/env python3
"""Build a bounded-choice tree from the local BISAC authority file."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator


@dataclass
class TaxonomyNode:
    """One BISAC path segment and its descendants."""

    name: str
    path: tuple[str, ...]
    children: dict[str, "TaxonomyNode"] = field(default_factory=dict)
    code: str | None = None
    label: str | None = None

    @property
    def terminal(self) -> bool:
        return self.code is not None


@dataclass(frozen=True)
class BisacTaxonomy:
    roots: dict[str, TaxonomyNode]
    labels: dict[str, str]

    def nodes(self) -> Iterator[TaxonomyNode]:
        stack = list(reversed(list(self.roots.values())))
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(list(node.children.values())))

    def validate(self, choice_limit: int = 255) -> None:
        seen: dict[str, str] = {}
        for node in self.nodes():
            if len(node.children) + (1 if node.children else 0) > choice_limit:
                raise ValueError(f"BISAC node exceeds {choice_limit} choices: {' / '.join(node.path)}")
            if node.code:
                if node.children:
                    raise ValueError(f"BISAC code is not a leaf: {node.code}")
                if node.code in seen:
                    raise ValueError(f"Duplicate BISAC code in tree: {node.code}")
                seen[node.code] = node.label or ""
        if seen != self.labels:
            missing = sorted(set(self.labels) - set(seen))
            extra = sorted(set(seen) - set(self.labels))
            raise ValueError(f"BISAC tree does not match authority; missing={missing[:5]} extra={extra[:5]}")
        if len(self.roots) > choice_limit:
            raise ValueError(f"BISAC root exceeds {choice_limit} choices")


def load_taxonomy(path: Path) -> BisacTaxonomy:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    roots: dict[str, TaxonomyNode] = {}
    labels: dict[str, str] = {}
    for category in data["categories"]:
        heading = str(category["heading"])
        root = TaxonomyNode(heading, (heading,))
        if heading in roots:
            raise ValueError(f"Duplicate BISAC category: {heading}")
        roots[heading] = root
        for subject in category["subjects"]:
            code = str(subject["code"])
            label = str(subject["label"])
            clean_parts = tuple(part.strip() for part in label.replace(" *", "").split(" / "))
            if len(clean_parts) < 2:
                raise ValueError(f"BISAC label has no subject path in category {heading}: {label}")
            # The authority has at least one upstream display typo ("J UVENILE").
            # Category membership in the JSON structure is authoritative; preserve
            # the exact published label for output while using the canonical heading
            # as the root of the decision tree.
            node = root
            for part in clean_parts[1:]:
                node = node.children.setdefault(part, TaxonomyNode(part, (*node.path, part)))
            if node.code is not None:
                raise ValueError(f"Duplicate BISAC label path: {label}")
            node.code = code
            node.label = label
            labels[code] = label
    taxonomy = BisacTaxonomy(roots, labels)
    taxonomy.validate()
    return taxonomy
