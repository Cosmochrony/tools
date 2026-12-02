#!/usr/bin/env python3
"""Offline equivalence check of the Zenodo fields extracted from two paper trees.

Usage:
    python3 tests/check_wp_equivalence.py <paper_dir_a> <paper_dir_b>
        [--publisher-a PATH] [--publisher-b PATH]

Each paper directory is a plain extraction of a paper repository (e.g. `git archive <commit> | tar -x`), with a
zenodo.json naming its main_tex. Each side is parsed with a zenodo_publish.py (default: the one next to this
directory), following exactly the extraction steps of zenodo_publish.main(): resolve_inputs, extract_macros,
expand_macros on the document body, then extract_title / extract_abstract / extract_keywords.

Prints the length and sha256 of each field per side and exits 0 only when title, abstract and keywords are
byte-identical. Nothing is written and nothing contacts the network.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

DEFAULT_PUBLISHER = Path(__file__).resolve().parent.parent / "zenodo_publish.py"


def load_publisher(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def extract_fields(zp, paper_dir: Path) -> dict:
    config = json.loads((paper_dir / "zenodo.json").read_text(encoding="utf-8"))
    tex_path = zp.find_main_tex(paper_dir, config)
    args = (tex_path.read_text(encoding="utf-8"), tex_path.parent)
    if zp.resolve_inputs.__code__.co_argcount > 2:  # older publishers do not take the file name
        args += (tex_path,)
    raw = zp.resolve_inputs(*args)
    macros = zp.extract_macros(raw)
    if macros:
        doc_start = raw.find(r"\begin{document}")
        if doc_start >= 0:
            raw = raw[:doc_start] + zp.expand_macros(raw[doc_start:], macros)
    return {
        "title": zp.extract_title(raw, macros),
        "abstract": zp.extract_abstract(raw),
        "keywords": json.dumps(zp.extract_keywords(raw), ensure_ascii=False),
    }


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paper_a", type=Path)
    ap.add_argument("paper_b", type=Path)
    ap.add_argument("--publisher-a", type=Path, default=DEFAULT_PUBLISHER)
    ap.add_argument("--publisher-b", type=Path, default=DEFAULT_PUBLISHER)
    args = ap.parse_args()

    sides = []
    for tag, paper, publisher in (("A", args.paper_a, args.publisher_a), ("B", args.paper_b, args.publisher_b)):
        zp = load_publisher(publisher.resolve(), f"zenodo_publish_{tag}")
        fields = extract_fields(zp, paper.resolve())
        print(f"{tag}: paper={paper}  publisher={publisher}")
        for key, value in fields.items():
            print(f"   {key:9s} len={len(value):5d}  sha256[:16]={digest(value)}")
        sides.append(fields)

    a, b = sides
    differing = [key for key in a if a[key] != b[key]]
    for key in differing:
        print(f"DIFF {key}:\n  A={a[key]!r}\n  B={b[key]!r}")
    print("RESULT:", "byte-identical (title, abstract, keywords)" if not differing else f"DIFFERENT: {differing}")
    return 0 if not differing else 1


if __name__ == "__main__":
    sys.exit(main())
