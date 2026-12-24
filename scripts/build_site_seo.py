#!/usr/bin/env python3
"""Apply baseline + medical technical SEO to the public research tracker and build its sitemap.

Fills absent metadata across all public HTML pages: canonical URLs, Open Graph, Twitter Cards,
structured data (WebSite + MedicalWebPage + MedicalCondition + BreadcrumbList where applicable).

Run after any generator that writes HTML:

    python scripts/build_site_seo.py
    python scripts/build_site_seo.py --check
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "https://research.opensourcemed.info"
SITE_NAME = "Open Source Medicine — Research Tracker"
PUBLIC_DIRS = (
    "pais-cohorts", "chronic-disease-interventions", "disease-intelligence", "ntd",
    "biomarkers", "compare", "trials", "pairs", "digest", "reports", "tools", "embed", "peptideos",
    "nondrug", "evidence-gaps", "supplement-safety", "briefs", "access",
)
EXCLUDED_DIRS = {"hospital-ranking", "med-freedom-map", "data", "config", "files"}
EXCLUDED_NAMES = {"agents-local.html", "clinical_trials-local.html"}

# The sitemap is built from every HTML page in the repo, not from PUBLIC_DIRS, so a new
# section can't be left out again (agents/ was, until 2026-12-19). Only folders that are
# not site pages are skipped: code, pipeline templates, build inputs and unpublished tools.
# hospital-ranking/ is removed before the Pages deploy (see deploy-pages.yml).
# Add a folder here only if its pages are not meant to be found in search; the check
# script (scripts/check_sitemap.py) reads this same list.
NON_SITE_DIRS = EXCLUDED_DIRS | {
    ".git", ".github", "node_modules", "__pycache__", "scripts", "tests",
    "biomarker_pipeline", "disease_pipeline", "genetics_pipeline", "ntd-pipeline",
}


def all_site_pages() -> list[Path]:
    """Every HTML page the site serves, for the sitemap (metadata patching keeps to PUBLIC_DIRS)."""
    pages = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in NON_SITE_DIRS and not d.startswith(".")]
        for name in filenames:
            if name.endswith(".html") and name not in EXCLUDED_NAMES:
                pages.append(Path(dirpath) / name)
    return sorted(pages)


def public_pages() -> list[Path]:
    pages = []
    for page in ROOT.glob("*.html"):
        if page.name not in EXCLUDED_NAMES:
            pages.append(page)
    for name in PUBLIC_DIRS:
        directory = ROOT / name
        if directory.exists():
            pages.extend(p for p in directory.rglob("*.html") if "ntd-pipeline" not in p.parts and "__pycache__" not in p.parts)
    return sorted(set(pages))


def url_for(page: Path) -> str:
    rel = page.relative_to(ROOT).as_posix()
    return ORIGIN + "/" + ("" if rel == "index.html" else rel)


def text_content(value: str) -> str:
    value = re.sub(r"<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>", " ", value, flags=re.I | re.S)
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def has(markup: str, pattern: str) -> bool:
    return bool(re.search(pattern, markup, re.I | re.S))


def is_redirect(markup: str) -> bool:
    return has(markup, r"<meta\b[^>]*http-equiv\s*=\s*['\"]?refresh")


def is_noindex(markup: str) -> bool:
    """Check if page has a robots meta with noindex directive."""
    return has(markup, r'<meta\s+name\s*=\s*[\'"]robots[\'"][^>]*content\s*=\s*[\'"][^\'"]*noindex')


def page_title(markup: str, page: Path) -> str:
    match = re.search(r"<title\b[^>]*>(.*?)</title\s*>", markup, re.I | re.S)
    if match and text_content(match.group(1)):
        return text_content(match.group(1))
    match = re.search(r"<h1\b[^>]*>(.*?)</h1\s*>", markup, re.I | re.S)
    if match and text_content(match.group(1)):
        return text_content(match.group(1)) + " | Open Source Medicine Research"
    return page.stem.replace("-", " ").title() + " | Open Source Medicine Research"


def page_description(markup: str, title: str) -> str:
    """Extract a meaningful description, preferring lede/intro paragraphs over anything else."""
    # try to find a "lede" class paragraph
    match = re.search(r'<p\b[^>]*\bclass\s*=\s*[\'"]?[^\'">]*lede[^\'">]*[\'"]?\s*[^>]*>(.*?)</p\s*>', markup, re.I | re.S)
    if match:
        desc = text_content(match.group(1))
        if len(desc) >= 50:
            return desc[:157].rstrip(" ,;:-")
    # try meta description already present (hand-authored)
    match = re.search(r'<meta\b[^>]*\bname\s*=\s*[\'"]?description[\'"]?\s*[^>]*\bcontent\s*=\s*[\'"]([^\'"]+)[\'"]', markup, re.I | re.S)
    if match:
        desc = text_content(match.group(1))
        if len(desc) >= 40:
            return desc[:157].rstrip(" ,;:-")
    # try first meaningful paragraph (skip nav / header-like paras)
    for match in re.finditer(r"<p\b[^>]*>(.*?)</p\s*>", markup, re.I | re.S):
        desc = text_content(match.group(1))
        if len(desc) >= 50:
            return desc[:157].rstrip(" ,;:-")
    # fallback
    description = f"Evidence-focused research, clinical data, and reference material: {title}."
    return description[:157].rstrip(" ,;:-")


def breadcrumb_items(page: Path) -> list[dict]:
    """Return schema.org BreadcrumbList items for this page's URL path."""
    rel = page.relative_to(ROOT).as_posix()
    if rel == "index.html":
        return [{"@type": "ListItem", "position": 1, "name": "Home", "item": ORIGIN + "/"}]
    parts = rel.split("/")
    items = [{"@type": "ListItem", "position": 1, "name": "Home", "item": ORIGIN + "/"}]
    if parts[-1] == "index.html":
        parts = parts[:-1]
    pos = 2
    for i, segment in enumerate(parts):
        if segment.endswith(".html"):
            segment = segment[:-5]
        name = segment.replace("-", " ").title()
        url = ORIGIN + "/" + "/".join(parts[:i + 1])
        items.append({"@type": "ListItem", "position": pos, "name": name, "item": url})
        pos += 1
    return items


# Conditions a page's JSON-LD can name in `about`, in this order (at most 5 are kept). Names match
# in any case; acronyms only in capitals, so "topics" or "Pascal" can't match one. Every term
# matches whole words only: "hotspots" is not POTS and "lymecycline" is not Lyme. A synonym is
# listed only if it names the same condition, not a broader or a different one (so not
# dysautonomia for POTS, polio for post-polio syndrome or dementia for Alzheimer's).
CONDITION_TERMS = (
    # (name written into `about`, names matched in any case, acronyms matched in capitals)
    ("Long COVID", (r"long[\s-]+covid", r"post[\s-]+acute sequelae of (?:covid|sars-cov-2)"), ("PASC",)),
    ("ME/CFS", (r"me[/\s-]+cfs", r"myalgic encephalomyelitis", r"chronic fatigue syndrome"), ("CFS",)),
    ("PACVS", (r"post[\s-]+acute covid(?:-19)?[\s/-]+vaccination syndrome", r"post[\s-]+vaccination syndrome"),
     ("PACVS",)),
    ("POTS", (r"postural orthostatic tachycardia",), ("POTS",)),
    ("MCAS", (r"mast cell activation syndrome",), ("MCAS",)),
    ("Gulf War Illness", (r"gulf[\s-]+war[\s-]+(?:illness|syndrome)",), ("GWI",)),
    ("Lyme Disease", (r"lyme",), ("PTLDS",)),
    ("Post-Polio Syndrome", (r"post[\s-]*polio",), ()),
    ("Fibromyalgia", (r"fibromyalgia",), ()),
    ("Post-Sepsis Syndrome", (r"post[\s-]*sepsis",), ()),
    ("Type 2 Diabetes", (r"type[\s-]*2[\s-]+diabetes",), ()),
    ("Rheumatoid Arthritis", (r"rheumatoid arthritis",), ()),
    ("Major Depressive Disorder", (r"major depressive disorder",), ()),
    ("Alzheimer", (r"alzheimer(?:['’]?s)?",), ()),
    ("Multiple Sclerosis", (r"multiple sclerosis",), ()),
    ("Asthma", (r"asthma",), ()),
    ("COPD", (r"chronic obstructive pulmonary",), ("COPD",)),
    ("Chronic Kidney Disease", (r"chronic kidney disease",), ("CKD",)),
    ("Epilepsy", (r"epilepsy",), ()),
)
CONDITION_PATTERNS = tuple(
    (name, re.compile(r"(?<!\w)(?:" + "|".join([f"(?i:{term})" for term in names] + list(acronyms)) + r")(?!\w)"))
    for name, names, acronyms in CONDITION_TERMS
)


def page_heading(markup: str) -> str:
    """Text of the page's first <h1>, or "" when it has none."""
    match = re.search(r"<h1\b[^>]*>(.*?)</h1\s*>", markup, re.I | re.S)
    return text_content(match.group(1)) if match else ""


def detect_medical_conditions(title: str, heading: str = "") -> list[dict]:
    """Conditions named in the page's own title or first <h1>, for the WebPage's `about`.

    Never the whole page: the shared menu names Long COVID, ME/CFS, PACVS, POTS, MCAS and Lyme
    on every page, so reading the markup tagged unrelated pages with all of them. A condition
    named only in the body text is missed, which is the safer mistake.
    """
    conditions = [
        {"@type": "MedicalCondition", "name": name}
        for name, pattern in CONDITION_PATTERNS
        if any(pattern.search(text) for text in (title, heading))
    ]
    return conditions[:5]  # Google recommends ≤5 about nodes


def structured_data(page: Path, markup: str, title: str, description: str) -> str:
    """Generate rich JSON-LD for the page — medical where applicable."""
    canonical = url_for(page)
    breadcrumb = breadcrumb_items(page)
    # base WebSite + WebPage
    base = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "WebSite",
                "@id": ORIGIN + "/#website",
                "url": ORIGIN + "/",
                "name": SITE_NAME,
                "description": "Open-access research tracker for post-viral and chronic complex conditions — Long COVID, PACVS, ME/CFS, Lyme, Gulf War Illness, and more. Daily PubMed feeds, cohort database, biomarker atlases, and therapeutic-agent evidence synthesis.",
                "publisher": {"@id": "https://opensourcemed.info/#org"},
                "inLanguage": "en",
            },
            {
                "@type": "WebPage",
                "@id": canonical + "#webpage",
                "url": canonical,
                "name": title,
                "description": description,
                "inLanguage": "en",
                "isPartOf": {"@id": ORIGIN + "/#website"},
                "publisher": {"@id": "https://opensourcemed.info/#org"},
            },
            {"@type": "BreadcrumbList", "itemListElement": breadcrumb},
        ],
    }
    # medical enrichment
    conditions = detect_medical_conditions(title, page_heading(markup))
    if conditions:
        wp = base["@graph"][1]  # WebPage node
        wp["about"] = conditions
        wp["@type"] = "MedicalWebPage"
    return '<script type="application/ld+json">' + json.dumps(base, ensure_ascii=False, separators=(",", ":")) + '</script>'


def og_image_path(page: Path) -> str:
    """Find the best OG image — prefer a local headshot/logo, fall back to favicon."""
    headshot = ROOT / "Halma_Headshot.png"
    if headshot.exists():
        return "https://opensourcemed.info/favicon.png"  # default — keep existing
    return "https://opensourcemed.info/favicon.png"


def add_to_head(markup: str, tags: list[str]) -> str:
    if not tags:
        return markup
    return re.sub(r"</head\s*>", "\n  " + "\n  ".join(tags) + "\n</head>", markup, count=1, flags=re.I)


def patch_page(page: Path, check: bool) -> tuple[bool, bool]:
    markup = page.read_text(encoding="utf-8")
    title = page_title(markup, page)
    description = page_description(markup, title)
    canonical = url_for(page)
    redirect = is_redirect(markup)
    tags: list[str] = []
    redirect_robot_changed = False

    if redirect and has(markup, r"<meta\b[^>]*\bname\s*=\s*['\"]?robots\b"):
        updated = re.sub(
            r"<meta\b(?=[^>]*\bname\s*=\s*['\"]?robots\b)[^>]*>",
            '<meta name="robots" content="noindex, follow">', markup, count=1, flags=re.I)
        if updated != markup:
            markup = updated
            redirect_robot_changed = True

    if not has(markup, r"<meta\b[^>]*\bname\s*=\s*['\"]?description\b"):
        tags.append(f'<meta name="description" content="{html.escape(description, quote=True)}">')
    if not has(markup, r"<meta\b[^>]*\bname\s*=\s*['\"]?robots\b"):
        tags.append('<meta name="robots" content="noindex, follow"' if redirect else '<meta name="robots" content="index, follow, max-image-preview:large">')
    if not has(markup, r"<link\b[^>]*\brel\s*=\s*['\"]?canonical\b"):
        tags.append(f'<link rel="canonical" href="{canonical}">')

    # Open Graph
    if not has(markup, r"<meta\b[^>]*\bproperty\s*=\s*['\"]?og:title\b"):
        tags.extend([
            '<meta property="og:type" content="website">',
            '<meta property="og:site_name" content="Open Source Medicine Research">',
            f'<meta property="og:title" content="{html.escape(title, quote=True)}">',
            f'<meta property="og:description" content="{html.escape(description, quote=True)}">',
            f'<meta property="og:url" content="{canonical}">',
            f'<meta property="og:image" content="{og_image_path(page)}">',
            '<meta property="og:image:width" content="256">',
            '<meta property="og:image:height" content="256">',
        ])
    if not has(markup, r"<meta\b[^>]*\bname\s*=\s*['\"]?twitter:card\b"):
        tags.extend([
            '<meta name="twitter:card" content="summary_large_image">',
            f'<meta name="twitter:title" content="{html.escape(title, quote=True)}">',
            f'<meta name="twitter:description" content="{html.escape(description, quote=True)}">',
            f'<meta name="twitter:image" content="{og_image_path(page)}">',
        ])

    # Structured data — always replace if missing or if it was a bare auto-generated WebPage
    if not has(markup, r"application/ld\+json") and not redirect:
        tags.append(structured_data(page, markup, title, description))

    if not tags:
        if redirect_robot_changed and not check:
            page.write_text(markup, encoding="utf-8")
        return redirect_robot_changed, redirect

    if check:
        return True, redirect

    page.write_text(add_to_head(markup, tags), encoding="utf-8")
    return True, redirect


# Generated sections held out of the sitemap so thin templated pages don't drag
# down the rest of the host. Pages stay published and crawlable via links; they
# are only left out of sitemap.xml. Release them in batches by adding path
# prefixes (e.g. "pairs/long-covid/") to config/sitemap-release.txt.
SITEMAP_HELD_PREFIXES = (
    "pairs/",
    # maps/ released 2026-12-21 (owner's SEO spec, P0-2): every map page now has an absolute
    # self-canonical, so it is listed in directory form (/maps/<layer>/<state>/). /maps/compare/
    # and where-compact-effective-date/ are noindex and drop out on their own.
    # states/ copies canonicalise to /maps/states/<slug>/ and stay out; corrections/ awaits the owner.
    "states/", "corrections/",
    "pacvs-vitalscan/",  # an older VitalScan-branded copy of root tracker pages (duplicate content)
)
SITEMAP_ALWAYS_INCLUDE = {"pairs/index.html"}
SITEMAP_RELEASE_FILE = ROOT / "config" / "sitemap-release.txt"


def sitemap_released_prefixes() -> tuple[str, ...]:
    if not SITEMAP_RELEASE_FILE.exists():
        return ()
    lines = SITEMAP_RELEASE_FILE.read_text(encoding="utf-8").splitlines()
    return tuple(l.strip() for l in lines if l.strip() and not l.strip().startswith("#"))


def held_from_sitemap(page: Path, released: tuple[str, ...]) -> bool:
    rel = page.relative_to(ROOT).as_posix()
    if rel in SITEMAP_ALWAYS_INCLUDE:
        return False
    if not rel.startswith(SITEMAP_HELD_PREFIXES):
        return False
    return not (released and rel.startswith(released))


# Per-URL <lastmod>: the date a page's *content* last changed. File mtimes are
# useless in CI (checkout sets them all to "now") and git commit dates are too:
# the daily run rewrites ~500 pages whose only change is a "Retrieved <date>" /
# "Last updated <date>" stamp. So the sitemap keeps a ledger of a normalised
# content hash per page (data/sitemap-lastmod.json, committed by the daily
# workflow's `git add data/*.json`); a page's date moves only when that hash
# changes. Pages new to the ledger get today's date (UTC).
LASTMOD_LEDGER = ROOT / "data" / "sitemap-lastmod.json"
_CHROME_BLOCKS = re.compile(
    r"<!-- (OSMF_UI_HEAD|OSMF_UI_HEADER|OSMF_UI_FOOTER|OSMF_CITE)_START -->.*?<!-- \1_END -->", re.S)
_NON_CONTENT = re.compile(
    r"<script\b[^>]*>.*?</script\s*>|<style\b[^>]*>.*?</style\s*>|<!--.*?-->", re.I | re.S)
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DATE_STAMP = re.compile(
    r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2} (?:%s) \d{4}\b|\b(?:%s) \d{1,2}, \d{4}\b" % (_MONTHS, _MONTHS))


def content_fingerprint(markup: str) -> str:
    """sha256 of what a reader sees: title, meta description and body text/markup,
    minus shared site chrome, scripts (incl. JSON-LD), styles, comments and
    date stamps. Rebuilding a page with unchanged data keeps the same hash."""
    markup = markup.replace("\r\n", "\n")
    title = re.search(r"<title\b[^>]*>(.*?)</title\s*>", markup, re.I | re.S)
    desc = re.search(r"<meta\b[^>]*\bname\s*=\s*['\"]?description\b[^>]*>", markup, re.I)
    body = re.search(r"<body\b[^>]*>(.*)</body\s*>", markup, re.I | re.S)
    body = body.group(1) if body else markup
    body = _CHROME_BLOCKS.sub(" ", body)
    body = _NON_CONTENT.sub(" ", body)
    body = _DATE_STAMP.sub(" ", body)
    text = "\n".join([title.group(1) if title else "", desc.group(0) if desc else "", body])
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()


def load_lastmod_ledger() -> dict[str, dict]:
    try:
        return json.loads(LASTMOD_LEDGER.read_text(encoding="utf-8")).get("pages", {})
    except (OSError, ValueError, AttributeError):
        return {}


def save_lastmod_ledger(entries: dict[str, dict]) -> bool:
    data = {
        "_about": "Sitemap <lastmod> ledger written by scripts/build_site_seo.py: "
                  "path -> normalised content sha256 + the date that hash first appeared.",
        "pages": {k: entries[k] for k in sorted(entries)},
    }
    output = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if LASTMOD_LEDGER.exists() and LASTMOD_LEDGER.read_text(encoding="utf-8") == output:
        return False
    LASTMOD_LEDGER.write_text(output, encoding="utf-8")
    return True


_CANONICAL_TAG = re.compile(r"<link\b[^>]*\brel\s*=\s*['\"]?canonical\b[^>]*>", re.I)
_HREF = re.compile(r"\bhref\s*=\s*['\"]([^'\"]+)['\"]", re.I)


def sitemap_loc(page: Path, markup: str) -> str | None:
    """The URL to list for this page: its own <link rel=canonical> (so e.g.
    compare/index.html is listed as /compare/ when that is its canonical).
    None when the page canonicalises to a different page or host: duplicates
    don't belong in a sitemap."""
    own = url_for(page)
    tag = _CANONICAL_TAG.search(markup)
    match = _HREF.search(tag.group(0)) if tag else None
    href = html.unescape(match.group(1)).strip() if match else own
    if href.startswith("/"):
        href = ORIGIN + href
    same_page = {own}
    if own.endswith("/index.html"):
        same_page.add(own[: -len("index.html")])
    return href if href in same_page else None


# Published pages kept out of search: see config/noindex-prefixes.txt.
NOINDEX_FILE = ROOT / "config" / "noindex-prefixes.txt"
NOINDEX_TAG = '<meta name="robots" content="noindex, follow">'
_ROBOTS_TAG = re.compile(r"<meta\b(?=[^>]*\bname\s*=\s*['\"]?robots\b)[^>]*>", re.I)
_HEAD_OPEN = re.compile(r"<head\b[^>]*>", re.I)


def noindex_rules() -> tuple[tuple[str, ...], frozenset[str]]:
    """(prefixes, exact paths exempt from them) from config/noindex-prefixes.txt."""
    if not NOINDEX_FILE.exists():
        return (), frozenset()
    lines = [l.strip() for l in NOINDEX_FILE.read_text(encoding="utf-8").splitlines()]
    lines = [l for l in lines if l and not l.startswith("#")]
    return (tuple(l for l in lines if not l.startswith("!")),
            frozenset(l[1:].strip() for l in lines if l.startswith("!")))


def enforce_noindex(pages: list[Path], check: bool) -> list[str]:
    """Set the robots tag to noindex, follow on every page under a configured prefix.
    Returns the pages that needed the change (written unless check)."""
    prefixes, exempt = noindex_rules()
    changed = []
    if not prefixes:
        return changed
    for page in pages:
        rel = page.relative_to(ROOT).as_posix()
        if rel in exempt or not rel.startswith(prefixes):
            continue
        try:
            markup = page.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if is_redirect(markup) or is_noindex(markup):
            continue
        if _ROBOTS_TAG.search(markup):
            updated = _ROBOTS_TAG.sub(lambda _m: NOINDEX_TAG, markup, count=1)
        elif _HEAD_OPEN.search(markup):
            updated = _HEAD_OPEN.sub(lambda m: m.group(0) + "\n  " + NOINDEX_TAG, markup, count=1)
        else:
            print(f"  noindex: no <head> in {rel}; left as it is")
            continue
        changed.append(rel)
        if not check:
            page.write_text(updated, encoding="utf-8")
    return changed


def build_sitemap(pages: list[Path], redirects: set[Path], check: bool) -> bool:
    today = datetime.now(timezone.utc).date().isoformat()
    ledger = load_lastmod_ledger()
    new_ledger: dict[str, dict] = {}
    locs: dict[Path, str] = {}
    seen_locs: set[str] = set()
    canonical_elsewhere = 0
    urls = []
    noindex_count = 0
    held_count = 0
    released = sitemap_released_prefixes()
    for page in pages:
        if page in redirects:
            continue
        if held_from_sitemap(page, released):
            held_count += 1
            continue
        try:
            markup = page.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if is_redirect(markup):
            continue
        if is_noindex(markup):
            noindex_count += 1
            continue
        loc = sitemap_loc(page, markup)
        if loc is None or loc in seen_locs:
            canonical_elsewhere += 1
            continue
        seen_locs.add(loc)
        locs[page] = loc
        rel = page.relative_to(ROOT).as_posix()
        digest = content_fingerprint(markup)
        prior = ledger.get(rel) or {}
        lastmod = prior.get("lastmod") if prior.get("sha256") == digest and prior.get("lastmod") else today
        new_ledger[rel] = {"sha256": digest, "lastmod": lastmod}
        urls.append(page)
    if noindex_count:
        print(f"  sitemap: excluded {noindex_count} noindex-flagged page(s)")
    if canonical_elsewhere:
        print(f"  sitemap: excluded {canonical_elsewhere} page(s) whose canonical is another URL")
    if held_count:
        print(f"  sitemap: held back {held_count} page(s) under {', '.join(SITEMAP_HELD_PREFIXES)}")

    def priority_for(page: Path) -> float:
        rel = page.relative_to(ROOT).as_posix()
        if rel == "index.html":
            return 1.0
        if rel.endswith("/index.html") and rel.count("/") == 1:
            return 0.9  # section index pages (agents/<slug>/index.html etc. are detail pages)
        if "/" not in rel:
            return 0.8  # top-level condition pages
        return 0.6  # generated detail pages

    def changefreq_for(page: Path) -> str:
        rel = page.relative_to(ROOT).as_posix()
        return "daily" if "/" not in rel else "weekly"

    # One child sitemap per top-level section (sitemap-agents.xml, sitemap-biomarkers.xml, ...);
    # pages in the site root go in sitemap-pages.xml and small sections share sitemap-other.xml.
    # sitemap.xml is the index that robots.txt and Search Console point at.
    groups: dict[str, list[Path]] = {}
    for page in urls:
        groups.setdefault(sitemap_section(page), []).append(page)
    for name in [n for n, members in groups.items() if len(members) < SMALL_SECTION and n != "pages"]:
        groups.setdefault("other", []).extend(groups.pop(name))

    outputs: dict[str, str] = {}
    index_lines = ['<?xml version="1.0" encoding="UTF-8"?>',
                   '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for name in sorted(groups):
        members = sorted(groups[name], key=lambda p: locs[p])
        lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
        for page in members:
            lines.extend([
                "  <url>",
                f"    <loc>{html.escape(locs[page], quote=False)}</loc>",
                f"    <lastmod>{new_ledger[page.relative_to(ROOT).as_posix()]['lastmod']}</lastmod>",
                f"    <changefreq>{changefreq_for(page)}</changefreq>",
                f"    <priority>{priority_for(page):.1f}</priority>",
                "  </url>",
            ])
        lines.append("</urlset>")
        filename = f"sitemap-{name}.xml"
        outputs[filename] = "\n".join(lines) + "\n"
        newest = max(new_ledger[p.relative_to(ROOT).as_posix()]["lastmod"] for p in members)
        index_lines.extend(["  <sitemap>", f"    <loc>{ORIGIN}/{filename}</loc>", f"    <lastmod>{newest}</lastmod>", "  </sitemap>"])
    index_lines.append("</sitemapindex>")
    outputs["sitemap.xml"] = "\n".join(index_lines) + "\n"
    print(f"  sitemap: {len(urls)} URL(s) in {len(groups)} child sitemap(s): "
          + ", ".join(f"{n} {len(groups[n])}" for n in sorted(groups)))

    stale = [p for p in ROOT.glob("sitemap-*.xml") if p.name not in outputs]
    changed = bool(stale) or any(
        not (ROOT / name).exists() or (ROOT / name).read_text(encoding="utf-8") != text for name, text in outputs.items())
    if not check:
        for name, text in outputs.items():
            target = ROOT / name
            if not target.exists() or target.read_text(encoding="utf-8") != text:
                target.write_text(text, encoding="utf-8")
        for path in stale:
            path.unlink()
        save_lastmod_ledger(new_ledger)
    return changed


SMALL_SECTION = 25  # sections with fewer URLs than this share sitemap-other.xml


def sitemap_section(page: Path) -> str:
    rel = page.relative_to(ROOT).as_posix()
    return rel.split("/", 1)[0] if "/" in rel else "pages"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="report stale metadata without writing")
    args = parser.parse_args()
    pages = public_pages()
    redirects: set[Path] = set()
    changed = []
    for page in pages:
        needs_update, redirect = patch_page(page, args.check)
        if redirect:
            redirects.add(page)
        if needs_update:
            changed.append(page.relative_to(ROOT).as_posix())
    site_pages = all_site_pages()
    # Before the sitemap is built, so a newly noindexed page drops out of it in the same run.
    noindexed = enforce_noindex(site_pages, args.check)
    if noindexed:
        print(f"  noindex: {len(noindexed)} page(s) under config/noindex-prefixes.txt {'need' if args.check else 'given'} the tag")
    sitemap_changed = build_sitemap(site_pages, redirects, args.check)
    print(f"SEO checked: {len(pages)} public pages; {len(changed)} metadata updates; sitemap {'updated' if sitemap_changed else 'current'}.")
    if args.check and (changed or noindexed or sitemap_changed):
        for item in changed:
            print(f"  stale metadata: {item}")
        for item in noindexed[:50]:
            print(f"  missing noindex: {item}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())