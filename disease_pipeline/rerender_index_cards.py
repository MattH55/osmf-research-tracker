#!/usr/bin/env python3
"""Re-render the count and date lines of the cards on the RepurpOS index
(disease-intelligence/index.html) from the stored JSON and splice them into
the committed index.

For each card already in the index whose data/disease-intelligence/<slug>.json
exists, the card's <p class="muted"> line ("N biomarkers · ... therapeutics")
and its <p class="date"> line are replaced by the ones that
output/generate_html.index_card_html() renders from the stored data now.

Only those two lines change. The rest of the index was post-processed by other
scripts (apply_osmf_ui.py; scripts/build_access_atlas.py adds the legal-access
note to some cards and sets each card's date from its page's own "Updated"
line, which shows the same date) and is left untouched. No card is added or
removed, nothing is fetched and no JSON is written.

refresh_alteration_provenance.py does not touch the index, so after a refresh
the cards keep their old counts until this is run for the refreshed slugs.

Usage:  python -m disease_pipeline.rerender_index_cards [--slugs a,b] [--check]
  --check   list the cards that would change and write nothing;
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

from disease_pipeline.output.generate_html import index_card_html  # noqa: E402

DATA_DIR = _ROOT / "data" / "disease-intelligence"
INDEX = _ROOT / "disease-intelligence" / "index.html"
CARD_RE = re.compile(r'(<a class="disease-card" href="[^"]+" data-slug="([^"]+)"[^>]*>)(.*?)(</a>)', re.S)
MUTED_RE = re.compile(r'<p class="muted">[^<]*</p>')
DATE_RE = re.compile(r'<p class="date">Updated [^<]*</p>')


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--slugs", help="comma-separated slugs (default: every card with stored data)")
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 if a card would change")
    args = ap.parse_args(argv)
    wanted = {s.strip() for s in args.slugs.split(",")} if args.slugs else None

    changed, unchanged, skipped = [], [], []
    seen: set[str] = set()

    def fix(m: re.Match) -> str:
        head, slug, body, tail = m.group(1), m.group(2), m.group(3), m.group(4)
        seen.add(slug)
        if wanted is not None and slug not in wanted:
            return m.group(0)
        path = DATA_DIR / f"{slug}.json"
        if not path.exists():
            skipped.append((slug, "no stored data"))
            return m.group(0)
        card = index_card_html(json.loads(path.read_text(encoding="utf-8")))
        if len(MUTED_RE.findall(body)) != 1 or len(DATE_RE.findall(body)) != 1:
            skipped.append((slug, "card lacks exactly one count line and one date line"))
            return m.group(0)
        new_body = MUTED_RE.sub(lambda _: MUTED_RE.search(card).group(0), body, count=1)
        new_body = DATE_RE.sub(lambda _: DATE_RE.search(card).group(0), new_body, count=1)
        (changed if new_body != body else unchanged).append(slug)
        return head + new_body + tail

    text = INDEX.read_text(encoding="utf-8")
    new_text = CARD_RE.sub(fix, text)
    if wanted is not None:
        for slug in sorted(wanted - seen):
            skipped.append((slug, "no card in the index"))
    if new_text != text and not args.check:
        INDEX.write_text(new_text, encoding="utf-8")

    verb = "would change" if args.check else "changed"
    print(f"{len(changed)} cards {verb}, {len(unchanged)} unchanged, {len(skipped)} skipped")
    for slug in changed:
        print(f"  {verb}: {slug}")
    for slug, reason in skipped:
        print(f"  skipped: {slug} ({reason})")
    return 1 if (args.check and changed) else 0


if __name__ == "__main__":
    sys.exit(main())
