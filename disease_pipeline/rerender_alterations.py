#!/usr/bin/env python3
"""Re-render the Alterations section of the disease pages from their stored
JSON and splice it into the committed pages.

For each data/disease-intelligence/<slug>.json whose page
disease-intelligence/<slug>.html exists, the page's single
<section id="alterations"> ... </section> block is replaced by the one that
output/generate_html.build_html() renders from the stored data now.

Only that block changes. The rest of each page was post-processed by other
scripts (apply_osmf_chrome.py, apply_osmf_ui.py, build_site_seo.py) and is
left untouched, as in refresh_alteration_provenance.py. Nothing is fetched and
no JSON is written, so with an unchanged generator every page stays
byte-identical; a change to how the section is rendered reaches the published
pages without re-running the pipeline.

The section's sub-line carries the provenance note ("Molecular rows are Open
Targets gene-disease associations ..."), which describes data that went
through refresh_alteration_provenance.py. Use that script, not this one, for a
page whose stored data predates it: this one would add the note without
changing the rows. The ten pages ischemic-stroke to melanoma (alphabetical)
were such pages until their refresh was re-run on 2026-12-24.

Usage:  python -m disease_pipeline.rerender_alterations [--slugs a,b] [--check]
  --check   list the pages whose section would change and write nothing;
            exit status 1 if any would.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from disease_pipeline.output.generate_html import build_html  # noqa: E402

DATA_DIR = _ROOT / "data" / "disease-intelligence"
HTML_DIR = _ROOT / "disease-intelligence"
SECTION_RE = re.compile(r'<section id="alterations">.*?</section>', re.S)


def splice_section(live: str, rendered: str) -> tuple[str | None, str]:
    """Return (new page, '') or (None, reason) when either side lacks exactly one section."""
    old = list(SECTION_RE.finditer(live))
    new = list(SECTION_RE.finditer(rendered))
    if len(old) != 1:
        return None, f"{len(old)} alterations sections in the page"
    if len(new) != 1:
        return None, f"{len(new)} alterations sections in the render"
    return live[: old[0].start()] + new[0].group(0) + live[old[0].end():], ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--slugs", help="comma-separated slugs (default: every page with stored data)")
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 if a page would change")
    args = ap.parse_args(argv)
    wanted = {s.strip() for s in args.slugs.split(",")} if args.slugs else None

    changed, unchanged, skipped = [], [], []
    for path in sorted(DATA_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        slug = data.get("slug", path.stem)
        if wanted is not None and slug not in wanted:
            continue
        page = HTML_DIR / f"{slug}.html"
        if not page.exists():
            skipped.append((slug, "no page"))
            continue
        live = page.read_text(encoding="utf-8")
        new, reason = splice_section(live, build_html(data))
        if new is None:
            skipped.append((slug, reason))
        elif new == live:
            unchanged.append(slug)
        else:
            changed.append(slug)
            if not args.check:
                page.write_text(new, encoding="utf-8")

    verb = "would change" if args.check else "changed"
    print(f"{len(changed)} pages {verb}, {len(unchanged)} unchanged, {len(skipped)} skipped")
    for slug in changed:
        print(f"  {verb}: {slug}")
    for slug, reason in skipped:
        print(f"  skipped: {slug} ({reason})")
    return 1 if (args.check and changed) else 0


if __name__ == "__main__":
    sys.exit(main())
