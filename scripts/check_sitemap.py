#!/usr/bin/env python3
"""Check that the sitemap and the site agree. Fails (exit 1) when either list is non-empty:

  1. indexable pages missing from the sitemap: every HTML page outside NON_SITE_DIRS that has
     no robots noindex, is not a redirect, canonicalises to itself, and is not deliberately held
     back (SITEMAP_HELD_PREFIXES, released via config/sitemap-release.txt);
  2. sitemap URLs that would 404: each <loc> in sitemap.xml and its child sitemaps must map to a
     file in the repo that the Pages deploy publishes (GitHub Pages serves the repo as files, so
     a missing file is a 404; hospital-ranking/ is removed before deploy and counts as missing).

    python scripts/check_sitemap.py            # local check, used in the daily build
    python scripts/check_sitemap.py --live 50  # also request a random sample of 50 sitemap URLs

Run it after scripts/build_site_seo.py.
"""
from __future__ import annotations

import argparse
import random
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_site_seo as seo  # noqa: E402

ROOT = seo.ROOT
ORIGIN = seo.ORIGIN
NOT_DEPLOYED = ("hospital-ranking/",)
_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")


def sitemap_urls() -> tuple[set[str], list[str]]:
    """All page URLs in sitemap.xml (following a sitemap index), and any problems reading it."""
    problems, urls = [], set()
    index = ROOT / "sitemap.xml"
    if not index.exists():
        return urls, ["sitemap.xml is missing"]
    text = index.read_text(encoding="utf-8")
    children = [index]
    if "<sitemapindex" in text:
        children = []
        for loc in _LOC.findall(text):
            path = local_file(loc)
            if path is None or not path.exists():
                problems.append(f"child sitemap not found: {loc}")
            else:
                children.append(path)
    for child in children:
        for loc in _LOC.findall(child.read_text(encoding="utf-8")):
            if loc in urls:
                problems.append(f"listed twice: {loc}")
            urls.add(loc)
    return urls, problems


def local_file(url: str) -> Path | None:
    """The repo file GitHub Pages would serve for a URL on this site, or None if off-site."""
    if not url.startswith(ORIGIN + "/") and url != ORIGIN:
        return None
    rel = url[len(ORIGIN):].lstrip("/").split("#", 1)[0].split("?", 1)[0]
    if rel.startswith(NOT_DEPLOYED):
        return ROOT / "__not_deployed__" / rel
    if rel == "" or rel.endswith("/"):
        return ROOT / rel / "index.html"
    path = ROOT / rel
    if path.suffix:
        return path
    for candidate in (ROOT / f"{rel}.html", ROOT / rel / "index.html"):
        if candidate.exists():
            return candidate
    return path


def indexable_pages() -> dict[str, Path]:
    """URL -> file for every page that should be in the sitemap."""
    released = seo.sitemap_released_prefixes()
    out = {}
    for page in seo.all_site_pages():
        if seo.held_from_sitemap(page, released):
            continue
        try:
            markup = page.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if seo.is_redirect(markup) or seo.is_noindex(markup):
            continue
        loc = seo.sitemap_loc(page, markup)
        if loc is not None:
            out[loc] = page
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", type=int, default=0, metavar="N", help="also request N random sitemap URLs on the live site")
    args = parser.parse_args()

    urls, problems = sitemap_urls()
    missing_files = sorted(u for u in urls if (p := local_file(u)) is None or not p.exists())
    pages = indexable_pages()
    not_listed = sorted(set(pages) - urls)

    print(f"sitemap: {len(urls)} URL(s); indexable pages found: {len(pages)}")
    for p in problems:
        print(f"  PROBLEM {p}")
    if not_listed:
        print(f"{len(not_listed)} indexable page(s) not in any sitemap:")
        for u in not_listed[:200]:
            print(f"  {pages[u].relative_to(ROOT).as_posix()}")
        if len(not_listed) > 200:
            print(f"  ... and {len(not_listed) - 200} more")
    if missing_files:
        print(f"{len(missing_files)} sitemap URL(s) with no published file (would 404):")
        for u in missing_files[:200]:
            print(f"  {u}")

    live_failures = []
    if args.live and urls:
        for u in random.sample(sorted(urls), min(args.live, len(urls))):
            try:
                req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": "osmf-sitemap-check"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    status = r.status
            except urllib.error.HTTPError as e:
                status = e.code
            except Exception as e:  # network trouble: report, but it is not a sitemap error
                print(f"  live: could not reach {u}: {e}")
                continue
            if status >= 400:
                live_failures.append(f"{status} {u}")
        for f in live_failures:
            print(f"  live: {f}")

    ok = not (problems or not_listed or missing_files or live_failures)
    print("sitemap check passed" if ok else "sitemap check FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
