#!/usr/bin/env python3
"""SEO checks for the four live offerings: PeptideOS, Medical Freedom Maps, trials, PAIS cohorts.

Reads the built files (no JavaScript is run; what a crawler gets without JS is what is checked).
Exits 1 on any error. Warnings are printed but do not fail the run.

  python scripts/check_seo_offerings.py             # built files + sitemap
  python scripts/check_seo_offerings.py --live      # also GET every sitemap URL of the offerings (HTTP 200)
  python scripts/check_seo_offerings.py --verbose   # list every finding, not 10 per check

Checks (spec CODING_AGENT_SEO_EXISTING_OFFERINGS section 7.3):
 1 HTTP 200 for sitemap URLs (--live)        7 exactly one H1; maps H1 is not the brand
 2 visible static text (words)               8 JSON-LD parses; required types; FAQ text visible
 3 indexability of the offering hubs         9 sitemap covers indexable pages; no dead sitemap URLs
 4 one absolute canonical, the right one    10 pages linking to /peptideos/ from outside (reported)
 5 titles present, unique, <= 70 chars      11 forbidden strings
 6 meta descriptions present, unique        12 /states/ and /maps/states/ not both self-canonical
                                            13 mis-encoded text (Â§, â€™, U+FFFD) - warning

An X/index.html page may declare either X/ or X/index.html as its canonical; the sitemap must list
the form it declares. Check 11 skips verbatim statute quotes (<span class="evq">): their words are
the law's, not the site's (a compounding statute says "for sale to a practitioner").
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "https://research.opensourcemed.info"
SECTIONS = ("peptideos", "maps", "trials", "pais-cohorts")
EXTRA_PAGES = ("pais-cohorts.html", "clinical_trials.html")
HUBS = ("peptideos/index.html", "maps/index.html", "trials/index.html", "pais-cohorts.html")
NOINDEX_OK = ("maps/compare/",)
FORBIDDEN = re.compile(
    r"imahealth|independent medical alliance|\bfor sale\b|\bwhere to buy\b|\bbuy (?:now|online|here)\b"
    r"|[?&](?:ref|aff|affiliate|partner|tag)=", re.I)
PEPTIDEOS_LINT = re.compile(r"\bdosage\b|\bdosing\b|reconstitut|\bvendors?\b", re.I)
REQUIRED_TYPES = {
    "peptideos/compounds/": {"MedicalWebPage", "BreadcrumbList"},
    "maps/": {"BreadcrumbList"},
    "trials/": {"BreadcrumbList"},
    "pais-cohorts/": {"BreadcrumbList"},
}
SM = "{http://www.sitemaps.org/schemas/sitemap/0.9}"

TAG_RE = re.compile(r"<(script|style|noscript|template)\b.*?</\1>", re.S | re.I)
ROBOTS_RE = re.compile(r'<meta[^>]+name=["\']robots["\'][^>]*>', re.I)
CANON_RE = re.compile(r'<link\b[^>]*\brel=["\']canonical["\'][^>]*>', re.I)
HREF_RE = re.compile(r'\bhref=["\']([^"\']+)["\']', re.I)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
DESC_RE = re.compile(r'<meta\b[^>]*\bname=["\']description["\'][^>]*>', re.I)
CONTENT_RE = re.compile(r'\bcontent=["\']([^"\']*)["\']', re.I)
H1_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.S | re.I)
EVQ_RE = re.compile(r'<span\b[^>]*class=["\']evq["\'][^>]*>.*?</span>', re.S | re.I)
MOJIBAKE_RE = re.compile("Â[§©®°±·»«]|â€[™œ\u009d“”˜]|\ufffd")
LD_RE = re.compile(r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)


def text_of(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def page_url(rel: str) -> str:
    if rel == "index.html":
        return ORIGIN + "/"
    if rel.startswith("maps/") and rel.endswith("/index.html") or rel == "maps/index.html":
        return ORIGIN + "/" + rel[: -len("index.html")]
    return ORIGIN + "/" + rel


def canonical_forms(rel: str) -> set[str]:
    """Acceptable canonicals: the expected URL, plus the directory form for an X/index.html page."""
    want = expected_canonical(rel)
    forms = {want}
    if want.endswith("/index.html"):
        forms.add(want[: -len("index.html")])
    elif want.endswith("/") and not rel.startswith("states/"):
        forms.add(want + "index.html")
    return forms


def expected_canonical(rel: str) -> str:
    m = re.match(r"states/([^/]+)/index\.html$", rel)
    if m:
        return f"{ORIGIN}/maps/states/{m.group(1)}/"
    if rel.startswith("corrections/") and rel.endswith("index.html"):
        return f"{ORIGIN}/{rel[: -len('index.html')]}"
    return page_url(rel)


def ld_types(node, out: set[str]) -> None:
    if isinstance(node, dict):
        t = node.get("@type")
        for x in (t if isinstance(t, list) else [t]):
            if isinstance(x, str):
                out.add(x)
        for v in node.values():
            ld_types(v, out)
    elif isinstance(node, list):
        for v in node:
            ld_types(v, out)


def faq_pairs(node, out: list[tuple[str, str]]) -> None:
    if isinstance(node, dict):
        if node.get("@type") == "Question":
            ans = node.get("acceptedAnswer") or {}
            out.append((str(node.get("name") or ""), str(ans.get("text") if isinstance(ans, dict) else "")))
        for v in node.values():
            faq_pairs(v, out)
    elif isinstance(node, list):
        for v in node:
            faq_pairs(v, out)


def _squash(s: str) -> str:
    # a tag boundary before punctuation ("Alabama</a>,") must not leave "alabama ,"
    return re.sub(r"\s+([,.;:!?)])", r"\1", " ".join(s.split())).lower()


def norm(s: str) -> str:
    """Visible text of an HTML fragment, for comparison."""
    return _squash(html.unescape(re.sub(r"<[^>]+>", " ", s)))


def norm_plain(s: str) -> str:
    """JSON-LD text is plain text: never entity-decode it ('&sectionid=' would become '§ionid=')."""
    return _squash(re.sub(r"<[^>]+>", " ", s))


def sitemap_urls() -> set[str]:
    """Every <loc> in sitemap.xml, following a sitemap index into local child files."""
    urls: set[str] = set()
    todo, seen = [ROOT / "sitemap.xml"], set()
    while todo:
        f = todo.pop()
        if f in seen or not f.exists():
            continue
        seen.add(f)
        root = ET.parse(f).getroot()
        if root.tag == SM + "sitemapindex":
            for loc in root.iter(SM + "loc"):
                rel = (loc.text or "").strip().removeprefix(ORIGIN + "/")
                todo.append(ROOT / rel)
        else:
            urls |= {(loc.text or "").strip() for loc in root.iter(SM + "loc")}
    return urls


def url_to_file(url: str) -> Path | None:
    if not url.startswith(ORIGIN + "/"):
        return None
    rel = url[len(ORIGIN) + 1:]
    p = ROOT / rel
    if rel == "" or rel.endswith("/"):
        p = ROOT / rel / "index.html"
    return p


class Report:
    def __init__(self, verbose: bool):
        self.errors: dict[str, list[str]] = defaultdict(list)
        self.warnings: dict[str, list[str]] = defaultdict(list)
        self.verbose = verbose

    def err(self, check: str, msg: str) -> None:
        self.errors[check].append(msg)

    def warn(self, check: str, msg: str) -> None:
        self.warnings[check].append(msg)

    def print(self) -> int:
        for label, bucket in (("ERROR", self.errors), ("WARN", self.warnings)):
            for check in sorted(bucket):
                items = bucket[check]
                print(f"{label} {check}: {len(items)}")
                for m in items if self.verbose else items[:10]:
                    print(f"    {m}")
                if not self.verbose and len(items) > 10:
                    print(f"    ... {len(items) - 10} more (--verbose)")
        n = sum(len(v) for v in self.errors.values())
        print(f"\n{'FAIL' if n else 'OK'}: {n} error(s), {sum(len(v) for v in self.warnings.values())} warning(s)")
        return 1 if n else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--live", action="store_true", help="GET every offering URL in the sitemap")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    rep = Report(args.verbose)

    pages: list[str] = []
    for sec in SECTIONS:
        pages += sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / sec).rglob("*.html"))
    pages += [p for p in EXTRA_PAGES if (ROOT / p).exists()]
    state_pages = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "states").rglob("index.html")) \
        if (ROOT / "states").exists() else []

    titles: dict[str, list[str]] = defaultdict(list)
    descs: dict[str, list[str]] = defaultdict(list)
    indexable: set[str] = set()
    self_canonical: set[str] = set()
    declared: dict[str, str] = {}

    for rel in pages + state_pages:
        h = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
        robots = " ".join(ROBOTS_RE.findall(h)).lower()
        noindex = "noindex" in robots
        is_state_copy = rel.startswith("states/")

        # 4 canonical
        canons = [m.group(1) for c in CANON_RE.findall(h) for m in [HREF_RE.search(c)] if m]
        want = expected_canonical(rel)
        if len(canons) != 1:
            if not noindex:
                rep.err("4 canonical count", f"{rel}: {len(canons)} canonical tags")
        else:
            c = canons[0]
            if not c.startswith("https://"):
                rep.err("4 canonical absolute", f"{rel}: {c}")
            elif c not in canonical_forms(rel):
                rep.err("4 canonical target", f"{rel}: {c} (expected {want})")
            declared[rel] = c
            u = page_url(rel)
            if c in {u, u[: -len("index.html")] if u.endswith("/index.html") else u + ("index.html" if u.endswith("/") else "")}:
                self_canonical.add(rel)
        if is_state_copy:
            continue  # duplicates: only the canonical checks apply

        # 3 indexability
        if noindex:
            if rel in HUBS:
                rep.err("3 indexability", f"{rel}: hub is noindex")
            elif not any(rel.startswith(ok) for ok in NOINDEX_OK):
                rep.warn("3 noindex pages", rel)
            continue
        indexable.add(rel)

        # 5 title, 6 description
        t = TITLE_RE.search(h)
        title = text_of(t.group(1)) if t else ""
        if not title:
            rep.err("5 title missing", rel)
        else:
            titles[title].append(rel)
            if len(title) > 70:
                rep.warn("5 title > 70 chars", f"{rel}: {len(title)} '{title}'")
        d = DESC_RE.search(h)
        cm = CONTENT_RE.search(d.group(0)) if d else None
        desc = html.unescape(cm.group(1)).strip() if cm else ""
        if not desc:
            rep.err("6 description missing", rel)
        else:
            descs[desc].append(rel)
            if desc.startswith(("Curation status", "←")):
                rep.err("6 description is interface text", f"{rel}: {desc[:60]}")
            if not 70 <= len(desc) <= 160:
                rep.warn("6 description length outside 70-160", f"{rel}: {len(desc)}")

        # 7 H1
        h1s = [text_of(x) for x in H1_RE.findall(h)]
        if len(h1s) != 1:
            rep.err("7 h1 count", f"{rel}: {len(h1s)}")
        elif rel.startswith("maps/") and h1s[0].strip().lower() == "medical freedom maps" and rel != "maps/index.html":
            rep.err("7 maps h1 is the brand", rel)

        # 2 static text
        visible = text_of(TAG_RE.sub(" ", h))
        words = len(visible.split())
        hubish = rel in HUBS or rel.endswith("/index.html") or rel.startswith("peptideos/compounds/")
        if words < (200 if hubish else 100):
            rep.warn("2 thin static text", f"{rel}: {words} words")

        # 8 JSON-LD
        types: set[str] = set()
        faqs: list[tuple[str, str]] = []
        for block in LD_RE.findall(h):
            try:
                data = json.loads(block)
            except ValueError as e:
                rep.err("8 JSON-LD invalid", f"{rel}: {e}")
                continue
            ld_types(data, types)
            faq_pairs(data, faqs)
        for prefix, need in REQUIRED_TYPES.items():
            if rel.startswith(prefix) and not need <= types:
                rep.err("8 JSON-LD required types", f"{rel}: missing {sorted(need - types)}")
        if faqs:
            body = norm(TAG_RE.sub(" ", h))
            for q, a in faqs:
                if norm_plain(q) not in body or norm_plain(a) not in body:
                    rep.err("8 FAQ JSON-LD not visible", f"{rel}: '{q[:60]}'")
                    break

        # 11 forbidden strings (visible text and link targets)
        own_text = text_of(TAG_RE.sub(" ", EVQ_RE.sub(" ", h)))
        hit = FORBIDDEN.search(own_text) or FORBIDDEN.search(" ".join(HREF_RE.findall(h)))
        if hit:
            rep.err("11 forbidden string", f"{rel}: '{hit.group(0)}'")
        if rel.startswith("peptideos/") and (m := PEPTIDEOS_LINT.search(visible)):
            rep.warn("11 PeptideOS lint term (check context)", f"{rel}: '{m.group(0)}'")

        # 13 mis-encoded text (UTF-8 read as Latin-1 somewhere upstream)
        bad = MOJIBAKE_RE.findall(h)
        if bad:
            rep.warn("13 mis-encoded text", f"{rel}: {len(bad)} x {sorted(set(bad))}")

    for title, rels in titles.items():
        if len(rels) > 1:
            rep.err("5 title duplicated", f"'{title[:70]}' x{len(rels)}: {', '.join(rels[:3])}")
    for desc, rels in descs.items():
        if len(rels) > 1:
            rep.err("6 description duplicated", f"'{desc[:70]}' x{len(rels)}: {', '.join(rels[:3])}")

    # 12 duplicates
    for rel in state_pages:
        twin = "maps/" + rel
        if rel in self_canonical and twin in self_canonical:
            rep.err("12 duplicate state hubs", f"{rel} and {twin} are both self-canonical")

    # 9 sitemap coverage
    urls = sitemap_urls()
    if not urls:
        rep.err("9 sitemap", "sitemap.xml not found or empty")
    for rel in sorted(indexable):
        if declared.get(rel, page_url(rel)) not in urls and page_url(rel) not in urls:
            rep.err("9 indexable page not in sitemap", rel)
    offering_urls = sorted(u for u in urls if any(u.startswith(f"{ORIGIN}/{s}") for s in SECTIONS + ("states",)))
    for u in offering_urls:
        f = url_to_file(u)
        if f is None or not f.exists():
            rep.err("9 sitemap URL without a file", u)
        if u.startswith(f"{ORIGIN}/states/"):
            rep.err("9 /states/ duplicate in sitemap", u)

    # 10 links to PeptideOS from outside it (owner decision P0-5: reported, not enforced)
    linking = 0
    for p in ROOT.rglob("*.html"):
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith(("peptideos/", "node_modules/", "hospital-ranking/", ".git/")):
            continue
        try:
            if re.search(r'href=["\'](?:https://research\.opensourcemed\.info)?/peptideos/', p.read_text(
                    encoding="utf-8", errors="replace")):
                linking += 1
        except OSError:
            pass
    print(f"pages outside peptideos/ linking to /peptideos/: {linking} (owner decision P0-5)")
    print(f"offering pages checked: {len(pages)} ({len(indexable)} indexable), /states/ copies: {len(state_pages)}, "
          f"offering URLs in sitemap: {len(offering_urls)}")

    # 1 live HTTP
    if args.live:
        for u in offering_urls:
            try:
                req = urllib.request.Request(u, method="GET", headers={"User-Agent": "osmf-seo-check"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    if r.status != 200:
                        rep.err("1 live HTTP status", f"{u}: {r.status}")
            except Exception as e:  # noqa: BLE001 - report every failure
                rep.err("1 live HTTP status", f"{u}: {e}")

    return rep.print()


if __name__ == "__main__":
    sys.exit(main())
