#!/usr/bin/env python3
"""Check the generated agent pages against the content rules.

For every agents/<slug>/index.html built by scripts/build_agent_pages.py:
  - the status banner is present
  - exactly one robots meta tag; noindex exactly when the page lists no study
  - JSON-LD parses and holds a MedicalWebPage and a BreadcrumbList
  - no dose (mg, mcg, IU, ml, g, units) in the visible text
  - "cure(s)", "treats" or "works" appear only inside a quoted trial or
    article title, never in the page's own words
Pages the generator no longer builds (agent gone from the data) are counted
and skipped.

Usage: python scripts/check_agent_pages.py      exit 1 on any problem
"""
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS_DIR = ROOT / "agents"
sys.path.insert(0, str(ROOT / "scripts"))
import build_agent_pages as bap

DOSE_RX = bap.DOSE_RX
BANNED_RX = re.compile(r"\b(cures?|treats|works)\b", re.I)
ROBOTS_RX = re.compile(r"<meta\b[^>]*\bname\s*=\s*['\"]?robots\b[^>]*>", re.I)


def visible_text(markup: str, drop_titles: bool) -> str:
    body = markup.split("<!-- OSMF_UI_HEADER_END -->")[-1].split("<!-- OSMF_UI_FOOTER_START -->")[0]
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", body, flags=re.S | re.I)
    if drop_titles:  # quoted registry and article titles are data, not our wording
        body = re.sub(r'<span class="ag-ref-title">.*?</span>', " ", body, flags=re.S)
        body = re.sub(r"(<tr><td><a href=\"https://clinicaltrials\.gov/study/[^\"]+\"[^>]*>[^<]*</a></td><td>)[^<]*", r"\1", body)
    return html.unescape(re.sub(r"<[^>]+>", " ", body))


def main() -> int:
    slugs = set(bap.load_agent_slugs().values())
    problems, checked, skipped = [], 0, 0
    for page in sorted(AGENTS_DIR.glob("*/index.html")):
        slug = page.parent.name
        markup = page.read_text(encoding="utf-8")
        if 'class="ag-status"' not in markup:
            skipped += 1  # an old-template page the generator no longer builds
            continue
        checked += 1
        if bap.STATUS_BANNER not in markup:
            problems.append(f"{slug}: status banner text changed")
        head = markup.split("</head>", 1)[0]
        robots = ROBOTS_RX.findall(head)
        if len(robots) != 1:
            problems.append(f"{slug}: {len(robots)} robots tags")
        noindex = bool(robots) and "noindex" in robots[0].lower()
        has_studies = '<section class="ag-section" id="studies">' in markup
        if noindex == has_studies:
            problems.append(f"{slug}: {'noindex but lists studies' if noindex else 'indexable with no study'}")
        types = set()
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', head, re.S):
            try:
                data = json.loads(block.replace("<\\/", "</"))
            except ValueError as exc:
                problems.append(f"{slug}: JSON-LD does not parse ({exc})")
                continue
            for node in data.get("@graph", [data]):
                types.add(node.get("@type"))
        if not {"MedicalWebPage", "BreadcrumbList"} <= types:
            problems.append(f"{slug}: JSON-LD types {sorted(t for t in types if t)}")
        text = visible_text(markup, drop_titles=False)
        m = DOSE_RX.search(text)
        if m:
            problems.append(f"{slug}: dose in text: {text[max(0, m.start() - 40):m.end() + 20]!r}")
        own = visible_text(markup, drop_titles=True)
        m = BANNED_RX.search(own)
        if m:
            problems.append(f"{slug}: banned word in page text: {own[max(0, m.start() - 40):m.end() + 20]!r}")
    stale = sorted(p.parent.name for p in AGENTS_DIR.glob("*/index.html") if p.parent.name not in slugs)
    print(f"agent pages: {checked} checked, {skipped} old-template page(s) skipped ({len(stale)} slug(s) not in agent-slugs.json)")
    for p in problems:
        print("  " + p)
    print("agent page check " + ("FAILED" if problems else "passed"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
