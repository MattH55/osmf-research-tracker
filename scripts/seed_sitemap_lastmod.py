#!/usr/bin/env python3
"""Seed data/sitemap-lastmod.json from git history (one-off; safe to rerun).

build_site_seo.py dates each sitemap URL by the day its normalised content hash
(content_fingerprint) last changed. For pages it has never seen it can only say
"today". This script backfills a real date for every page already in the
ledger: it walks the page's committed versions newest-first and takes the commit
date of the oldest version in the unbroken run whose fingerprint equals the
page's current one. The daily CI rewrites ~500 pages only to bump date stamps,
so "last commit touching the file" would be wrong; the fingerprint ignores those.

Run from the repo root after build_site_seo.py has written the ledger, then run
build_site_seo.py again so sitemap.xml picks the seeded dates up:

    python scripts/build_site_seo.py
    python scripts/seed_sitemap_lastmod.py
    python scripts/build_site_seo.py
"""
from __future__ import annotations

import subprocess
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_site_seo import ROOT, content_fingerprint, load_lastmod_ledger, save_lastmod_ledger  # noqa: E402


def history(paths: set[str]) -> dict[str, list[tuple[str, str]]]:
    """path -> [(commit date, blob id), ...] newest first, for commits on HEAD."""
    out = subprocess.run(
        ["git", "-C", str(ROOT), "-c", "core.quotePath=false", "log", "--format=@@%cs", "--raw", "--no-renames", "--no-abbrev",
         "--no-merges", "HEAD", "--", "*.html"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    result: dict[str, list[tuple[str, str]]] = defaultdict(list)
    day = ""
    for line in out.splitlines():
        if line.startswith("@@"):
            day = line[2:]
        elif line.startswith(":"):
            meta, path = line.split("\t", 1)
            if path in paths:
                result[path].append((day, meta.split()[3]))
    return result


def main() -> int:
    ledger = load_lastmod_ledger()
    if not ledger:
        print("ledger empty: run scripts/build_site_seo.py first")
        return 1
    hist = history(set(ledger))
    cat = subprocess.Popen(["git", "-C", str(ROOT), "cat-file", "--batch"],
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    cache: dict[str, str] = {}

    def fingerprint(blob: str) -> str | None:
        if blob not in cache:
            cat.stdin.write(blob.encode() + b"\n")
            cat.stdin.flush()
            header = cat.stdout.readline().decode()
            if header.rstrip().endswith("missing"):
                return None
            data = cat.stdout.read(int(header.split()[2]))
            cat.stdout.read(1)
            cache[blob] = content_fingerprint(data.decode("utf-8", "replace"))
        return cache[blob]

    seeded = 0
    for path, entry in ledger.items():
        since = None
        for day, blob in hist.get(path, []):
            if set(blob) == {"0"}:  # deletion
                break
            if fingerprint(blob) != entry["sha256"]:
                break
            since = day
        if since and since != entry["lastmod"]:
            entry["lastmod"] = since
            seeded += 1
    cat.stdin.close()
    cat.wait()
    save_lastmod_ledger(ledger)
    print(f"seeded {seeded} of {len(ledger)} ledger dates from git history")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
