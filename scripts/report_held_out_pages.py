#!/usr/bin/env python3
"""Report on the pages held out of the sitemap. Read-only: writes no page or data file.

build_site_seo.py keeps every page under SITEMAP_HELD_PREFIXES (pairs/, states/,
corrections/, pacvs-vitalscan/) out of sitemap.xml unless config/sitemap-release.txt
releases it. Held pages stay published and crawlable through links. This script measures
them so the owner can decide, section by section, whether to release them to the sitemap,
add them to config/noindex-prefixes.txt, or canonicalise them. The report goes to stdout
as Markdown.

What it measures, per held section:

* Counts: HTML files, redirects, noindex pages, pages whose canonical is another URL, pages
  indexable by their robots tag, and of those the ones that also have no canonical
  elsewhere and are absent from the committed sitemaps. "Linked" means another page links
  to it with a static href (links written by JavaScript are not seen).
* The thin-content gate (scripts/lib/thin_content_gate.py), on the pages indexable by
  their robots tag, using the functions gate() runs:
    words     _word_count(extract_prose(page)): visible text outside script, style, nav,
              header, footer, aside, noscript and template elements (gate() rule 1).
    citation  _has_citation(prose, raw_html=markup): a PMID or DOI in that text, or a
              doi.org or PubMed link in the markup (gate() rule 3).
    overlap   the gate's 5-gram Jaccard against every other page of the same section;
              above 70% fails (gate() rule 2). gate()'s own corpus_dir check globs the
              page's folder and so also compares the page with itself (always 100%), which
              is why the comparison is run here without it.
  gate() itself writes each page to a temporary file before reading it, which makes it
  about ten times slower, so it is called only on a sample (--gate-sample) to confirm it
  gives the same word count and citation result. The pairwise overlap uses
  |A & B| / (|A| + |B| - |A & B|), which equals _jaccard_overlap's |A & B| / |A | B|
  without building the union; each page's closest match is recomputed with
  _jaccard_overlap and the report says whether every value agrees.
  A page passes when words >= N, it has a citation and its overlap is at most 70%. Pass
  counts are given for N = 200 (the gate's tier B/C value, which build_pair_pages.py uses)
  and N = 250 (the function's default).
* Page-specific words: the gate's words that are not inside any run of 5 words found on
  half or more of the section's pages (template text). Not computed for a section of
  fewer than 3 pages.
* Canonical targets. For states/, each page is compared with the page it canonicalises
  to; for pacvs-vitalscan/, each page with the root page of the same name and with its
  closest root page.

Usage:
  python scripts/report_held_out_pages.py [--per-page CSV] [--pair-folders] [--gate-sample N]

--per-page writes one row per held page to CSV, which must be outside the repository.
--pair-folders adds a table per pairs/<condition>/ folder.
--gate-sample sets how many pages are cross-checked with gate() itself (default 30).
"""
from __future__ import annotations

import argparse
import csv
import html as html_lib
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import build_site_seo as seo  # noqa: E402
from scripts.lib.thin_content_gate import (  # noqa: E402
    _has_citation,
    _jaccard_overlap,
    _ngrams,
    _word_count,
    extract_prose,
    gate,
)

WORD_RE = re.compile(r"\b\w+\b")  # the gate's tokeniser (_word_count, _check_overlap)
HREF_RE = re.compile(r"""\bhref\s*=\s*["']([^"']+)["']""", re.I)
NCT_RE = re.compile(r"NCT\d{8}")  # build_pair_pages.py counts a registry id as a citation
OVERLAP_LIMIT = 70.0  # gate(): a page fails when its 5-gram overlap exceeds 70%
MIN_WORDS = (200, 250)
TEMPLATE_SHARE = 0.5
ORIGIN_HOST = urlsplit(seo.ORIGIN).netloc


def rel(page: Path) -> str:
    return page.relative_to(ROOT).as_posix()


def section_of(r: str) -> str:
    return r.split("/", 1)[0] + "/"


def read(page: Path) -> str:
    return page.read_text(encoding="utf-8", errors="replace")


def sitemap_locs() -> set[str]:
    """Every <loc> in the committed sitemap index and its child sitemaps."""
    locs: set[str] = set()
    index = ROOT / "sitemap.xml"
    if not index.exists():
        return locs
    loc_re = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
    for child in loc_re.findall(index.read_text(encoding="utf-8")):
        name = child.rsplit("/", 1)[-1]
        path = ROOT / name
        if path.exists():
            locs.update(loc_re.findall(path.read_text(encoding="utf-8")))
    return locs


def url_forms(page: Path) -> set[str]:
    own = seo.url_for(page)
    forms = {own}
    if own.endswith("/index.html"):
        forms.add(own[: -len("index.html")])
    return forms


def canonical(page: Path, markup: str) -> tuple[str, str]:
    """(kind, href): kind is none, self or elsewhere."""
    tag = seo._CANONICAL_TAG.search(markup)
    if not tag:
        return "none", ""
    m = seo._HREF.search(tag.group(0))
    href = html_lib.unescape(m.group(1)).strip() if m else ""
    return ("self" if seo.sitemap_loc(page, markup) else "elsewhere"), href


def target_rel(source: Path, href: str) -> str | None:
    """The repo path a static href points to on this site, or None."""
    href = href.strip()
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None
    url = urljoin(seo.url_for(source), html_lib.unescape(href))
    parts = urlsplit(url)
    if parts.netloc != ORIGIN_HOST:
        return None
    path = unquote(parts.path)
    if path.endswith("/"):
        path += "index.html"
    return path.lstrip("/")


def inbound_links(pages: list[Path]) -> dict[str, set[str]]:
    inbound: dict[str, set[str]] = defaultdict(set)
    for page in pages:
        src = rel(page)
        try:
            markup = read(page)
        except OSError:
            continue
        for href in HREF_RE.findall(markup):
            t = target_rel(page, href)
            if t and t != src:
                inbound[t].add(src)
    return inbound


def tokens(prose: str) -> list[str]:
    return WORD_RE.findall(prose.lower())


def page_specific_words(words: list[str], template: set[str]) -> int:
    """Words not covered by any 5-gram that is template text for the section."""
    n = len(words)
    if n < 5:
        return n
    covered = [0] * (n + 1)
    for j in range(n - 4):
        if " ".join(words[j:j + 5]) in template:
            covered[j] += 1
            covered[j + 5] -= 1
    run, free = 0, 0
    for i in range(n):
        run += covered[i]
        if run == 0:
            free += 1
    return free


def stats(values: list[float]) -> tuple[str, str]:
    if not values:
        return "–", "–"
    return f"{statistics.median(values):g}", f"{min(values):g}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--per-page", type=Path, help="CSV path for one row per held page (outside the repo)")
    ap.add_argument("--pair-folders", action="store_true", help="add a table per pairs/<condition>/ folder")
    ap.add_argument("--gate-sample", type=int, default=30, help="pages cross-checked with gate() itself")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.per_page:
        out = args.per_page.resolve()
        if out == ROOT or ROOT in out.parents:
            ap.error("--per-page must point outside the repository: this report writes no repo file")

    site = seo.all_site_pages()
    released = seo.sitemap_released_prefixes()
    held = [p for p in site if seo.held_from_sitemap(p, released)]
    locs = sitemap_locs()
    inbound = inbound_links(site)

    rows: dict[str, dict] = {}
    by_section: dict[str, list[str]] = defaultdict(list)
    for page in held:
        r = rel(page)
        markup = read(page)
        kind, href = canonical(page, markup)
        row = {
            "path": r,
            "section": section_of(r),
            "redirect": seo.is_redirect(markup),
            "noindex": seo.is_noindex(markup),
            "canonical": kind,
            "canonical_href": href,
            "in_sitemap": bool(url_forms(page) & locs),
            "linked_from": len(inbound.get(r, ())),
            "linked_from_outside": sum(1 for s in inbound.get(r, ()) if section_of(s) != section_of(r)),
        }
        if not row["redirect"]:
            prose = extract_prose(page)
            words = tokens(prose)
            row.update(words=_word_count(prose), citation=_has_citation(prose, raw_html=markup),
                       nct=bool(NCT_RE.search(markup)), _tokens=words, _grams=_ngrams(words, 5))
        rows[r] = row
        by_section[row["section"]].append(r)

    # gate() itself on a spread-out sample: same word count and citation result?
    live_all = [r for r in sorted(rows) if not rows[r]["redirect"]]
    step = max(1, len(live_all) // max(1, args.gate_sample))
    sample = live_all[::step][: args.gate_sample]
    gate_same = 0
    for r in sample:
        res = gate(read(ROOT / r), min_words=MIN_WORDS[0], corpus_dir=None)
        if res.word_count == rows[r]["words"] and res.has_citation == rows[r]["citation"]:
            gate_same += 1
        else:
            print(f"warning: gate() differs for {r}: {res.word_count}/{res.has_citation} vs "
                  f"{rows[r]['words']}/{rows[r]['citation']}", file=sys.stderr)

    # Overlap within each section (every other page of the section, not the page itself),
    # and template 5-grams for page-specific words.
    overlap_checked = overlap_agree = 0
    for sec, members in by_section.items():
        live = [r for r in members if not rows[r]["redirect"]]
        vocab: dict[str, int] = {}
        ids = {r: frozenset(vocab.setdefault(g, len(vocab)) for g in rows[r]["_grams"]) for r in live}
        for r in live:
            rows[r]["overlap"] = 0.0
            rows[r]["overlap_with"] = ""
        for i, a in enumerate(live):
            ga = ids[a]
            la = len(ga)
            if not la:
                continue
            for b in live[i + 1:]:
                gb = ids[b]
                if not gb:
                    continue
                k = len(ga & gb)
                pct = k / (la + len(gb) - k) * 100.0
                if pct > rows[a]["overlap"]:
                    rows[a]["overlap"], rows[a]["overlap_with"] = pct, b
                if pct > rows[b]["overlap"]:
                    rows[b]["overlap"], rows[b]["overlap_with"] = pct, a
        for r in live:
            other = rows[r]["overlap_with"]
            if other:
                overlap_checked += 1
                exact = _jaccard_overlap(rows[r]["_grams"], rows[other]["_grams"]) * 100.0
                overlap_agree += abs(exact - rows[r]["overlap"]) < 1e-9
        if len(live) >= 3:
            df = Counter(g for r in live for g in rows[r]["_grams"])
            template = {g for g, n in df.items() if n >= TEMPLATE_SHARE * len(live)}
            for r in live:
                rows[r]["specific"] = page_specific_words(rows[r]["_tokens"], template)

    order = [p for p in ("pairs/", "states/", "pacvs-vitalscan/", "corrections/") if p in by_section]
    order += sorted(s for s in by_section if s not in order)

    print("## Held-out pages: counts\n")
    print("| Section | HTML files held | Redirects | Noindex | Canonical elsewhere | Indexable by robots tag | "
          "…and no canonical elsewhere, not in sitemap | …of which linked from another page | …linked from outside the section |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    totals = Counter()
    for sec in order:
        rs = [rows[r] for r in by_section[sec]]
        idx = [x for x in rs if not x["redirect"] and not x["noindex"]]
        out = [x for x in idx if x["canonical"] != "elsewhere" and not x["in_sitemap"]]
        line = Counter(files=len(rs), redirect=sum(x["redirect"] for x in rs), noindex=sum(x["noindex"] for x in rs),
                       elsewhere=sum(x["canonical"] == "elsewhere" for x in rs), indexable=len(idx), held_out=len(out),
                       linked=sum(x["linked_from"] > 0 for x in out),
                       outside=sum(x["linked_from_outside"] > 0 for x in out))
        totals.update(line)
        print(f"| {sec} | {line['files']} | {line['redirect']} | {line['noindex']} | {line['elsewhere']} | "
              f"{line['indexable']} | {line['held_out']} | {line['linked']} | {line['outside']} |")
    print(f"| **Total** | {totals['files']} | {totals['redirect']} | {totals['noindex']} | {totals['elsewhere']} | "
          f"{totals['indexable']} | {totals['held_out']} | {totals['linked']} | {totals['outside']} |")
    print(f"\nCross-checks: gate() gives the same word count and citation result on {gate_same} of "
          f"{len(sample)} sampled pages; _jaccard_overlap agrees with the pairwise overlap on "
          f"{overlap_agree} of {overlap_checked} closest matches.")

    print("\n## Thin-content gate (pages indexable by their robots tag)\n")
    print("| Section | Pages | Median words | Min words | Median page-specific words | Min page-specific words | "
          "With a citation | Overlap > 70% | Pass at 200 words | Pass at 250 words |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for sec in order:
        idx = [rows[r] for r in by_section[sec] if not rows[r]["redirect"] and not rows[r]["noindex"]]
        med, mn = stats([x["words"] for x in idx])
        spec = [x["specific"] for x in idx if "specific" in x]
        smed, smn = stats(spec) if spec else ("n/a", "n/a")
        cit = sum(x["citation"] for x in idx)
        over = sum(x["overlap"] > OVERLAP_LIMIT for x in idx)
        passes = [sum(x["words"] >= n and x["citation"] and x["overlap"] <= OVERLAP_LIMIT for x in idx)
                  for n in MIN_WORDS]
        print(f"| {sec} | {len(idx)} | {med} | {mn} | {smed} | {smn} | {cit} | {over} | {passes[0]} | {passes[1]} |")

    if "pairs/" in by_section:
        def passes(x: dict) -> bool:
            return x["words"] >= MIN_WORDS[0] and x["citation"] and x["overlap"] <= OVERLAP_LIMIT

        def failure(x: dict) -> str:
            no_cite, dup = not x["citation"], x["overlap"] > OVERLAP_LIMIT
            if x["words"] < MIN_WORDS[0]:
                return "words"
            return "both" if no_cite and dup else "citation" if no_cite else "overlap" if dup else "pass"

        px = [rows[r] for r in by_section["pairs/"] if not rows[r]["redirect"] and not rows[r]["noindex"]]
        print("\n## pairs/: why pages fail the gate (at 200 words)\n")
        print("| Pages | Count | Pass | Fail: no PMID/DOI only | Fail: overlap > 70% only | Fail: both | "
              "Fail: under 200 words | No PMID/DOI but an NCT id | Median words |")
        print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for label, sel in (("Condition folder index pages", lambda x: x["path"].endswith("/index.html")),
                           ("Pair detail pages", lambda x: not x["path"].endswith("/index.html"))):
            xs = [x for x in px if sel(x)]
            f = Counter(failure(x) for x in xs)
            med, _ = stats([x["words"] for x in xs])
            print(f"| {label} | {len(xs)} | {f['pass']} | {f['citation']} | {f['overlap']} | {f['both']} | "
                  f"{f['words']} | {sum(not x['citation'] and x['nct'] for x in xs)} | {med} |")
        detail = [x for x in px if not x["path"].endswith("/index.html")]
        same_folder = sum(1 for x in px if x["overlap"] > OVERLAP_LIMIT
                          and x["overlap_with"].split("/")[:2] == x["path"].split("/")[:2])
        folders: dict[str, list[bool]] = defaultdict(list)
        for x in detail:
            folders[x["path"].split("/")[1]].append(passes(x))
        all_pass = [f for f, v in folders.items() if all(v)]
        none_pass = [f for f, v in folders.items() if not any(v)]
        orphans = Counter(x["path"].split("/")[1] for x in px if not x["linked_from"])
        print(f"\n- Pages over 70% overlap whose closest match is in the same condition folder: "
              f"{same_folder} of {sum(x['overlap'] > OVERLAP_LIMIT for x in px)}.")
        print(f"- Condition folders where every detail page passes: {len(all_pass)} "
              f"({sum(len(folders[f]) for f in all_pass)} detail pages): {', '.join(sorted(all_pass)) or '–'}.")
        print(f"- Condition folders where no detail page passes: {len(none_pass)} "
              f"({sum(len(folders[f]) for f in none_pass)} detail pages).")
        print(f"- Pages linked from no page: {sum(orphans.values())} "
              f"({', '.join(f'{f} {n}' for f, n in orphans.most_common())}).")

    print("\n## Canonical tags (all held pages)\n")
    print("| Section | No canonical | Self-canonical | Canonical elsewhere | Where the elsewhere ones point |")
    print("|---|---:|---:|---:|---|")
    for sec in order:
        rs = [rows[r] for r in by_section[sec]]
        targets = Counter(re.sub(r"(https?://[^/]+/(?:[^/]+/)?[^/]+/).*", r"\1…", x["canonical_href"])
                          for x in rs if x["canonical"] == "elsewhere")
        where = "; ".join(f"{t} ({n})" for t, n in targets.most_common(5)) or "–"
        print(f"| {sec} | {sum(x['canonical'] == 'none' for x in rs)} | {sum(x['canonical'] == 'self' for x in rs)} | "
              f"{sum(x['canonical'] == 'elsewhere' for x in rs)} | {where} |")

    if "states/" in by_section:
        print("\n## states/: the pages they canonicalise to\n")
        print("| Check | Result |")
        print("|---|---|")
        st = [rows[r] for r in by_section["states/"]]
        exists = indexable = listed = self_canon = 0
        sims = []
        for x in st:
            t = target_rel(ROOT / x["path"], x["canonical_href"]) if x["canonical_href"] else None
            tp = ROOT / t if t else None
            if not tp or not tp.exists():
                continue
            exists += 1
            tm = read(tp)
            indexable += not seo.is_noindex(tm)
            self_canon += canonical(tp, tm)[0] == "self"
            listed += bool(url_forms(tp) & locs)
            tw = tokens(extract_prose(tp))
            if x.get("_grams"):
                sims.append(round(_jaccard_overlap(x["_grams"], _ngrams(tw, 5)) * 100.0, 1))
        smed, smn = stats(sims)
        print(f"| Pages linked from another page | {sum(x['linked_from'] > 0 for x in st)} of {len(st)} |")
        print(f"| Canonical target exists as a page | {exists} of {len(st)} |")
        print(f"| Target indexable / self-canonical / in sitemap | {indexable} / {self_canon} / {listed} |")
        print(f"| 5-gram overlap with the target: median, min | {smed}%, {smn}% |")

    if "pacvs-vitalscan/" in by_section:
        print("\n## pacvs-vitalscan/: content compared with root pages\n")
        roots = [p for p in sorted(ROOT.glob("*.html")) if p.name not in seo.EXCLUDED_NAMES]
        root_grams = {}
        for p in roots:
            root_grams[p.name] = _ngrams(tokens(extract_prose(p)), 5)
        print("| Page | Words | Root page of the same name | Overlap with it | Closest root page | Overlap | "
              "Root page indexable, in sitemap |")
        print("|---|---:|---|---:|---|---:|---|")
        for r in by_section["pacvs-vitalscan/"]:
            x = rows[r]
            name = r.split("/", 1)[1]
            twin = ROOT / name
            twin_pct, twin_state = "–", "–"
            if twin.exists():
                twin_pct = f"{_jaccard_overlap(x['_grams'], root_grams.get(name, set())) * 100.0:.1f}%"
                tm = read(twin)
                twin_state = f"{'yes' if not seo.is_noindex(tm) else 'no'}, {'yes' if url_forms(twin) & locs else 'no'}"
            best, best_pct = "", 0.0
            for rn, g in root_grams.items():
                pct = _jaccard_overlap(x["_grams"], g) * 100.0 if g and x["_grams"] else 0.0
                if pct > best_pct:
                    best, best_pct = rn, pct
            print(f"| {name} | {x['words']} | {'yes' if twin.exists() else 'no'} | {twin_pct} | {best or '–'} | "
                  f"{best_pct:.1f}% | {twin_state} |")

    if args.pair_folders and "pairs/" in by_section:
        print("\n## pairs/ by condition folder (pages indexable by their robots tag)\n")
        print("| Folder | Pages | Median words | Pass at 200 words | Median overlap | Overlap > 70% |")
        print("|---|---:|---:|---:|---:|---:|")
        folders: dict[str, list[dict]] = defaultdict(list)
        for r in by_section["pairs/"]:
            x = rows[r]
            if not x["redirect"] and not x["noindex"]:
                folders["/".join(r.split("/")[:2]) + "/"].append(x)
        for f in sorted(folders):
            xs = folders[f]
            med, _ = stats([x["words"] for x in xs])
            omed, _ = stats([round(x["overlap"], 1) for x in xs])
            p200 = sum(x["words"] >= 200 and x["citation"] and x["overlap"] <= OVERLAP_LIMIT for x in xs)
            print(f"| {f} | {len(xs)} | {med} | {p200} | {omed}% | {sum(x['overlap'] > OVERLAP_LIMIT for x in xs)} |")

    if args.per_page:
        cols = ["path", "section", "redirect", "noindex", "canonical", "canonical_href", "in_sitemap",
                "linked_from", "linked_from_outside", "words", "specific", "citation", "nct", "overlap",
                "overlap_with"]
        with args.per_page.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for r in sorted(rows):
                row = dict(rows[r])
                if "overlap" in row:
                    row["overlap"] = round(row["overlap"], 3)
                w.writerow(row)
        print(f"\nPer-page rows written to {args.per_page}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
