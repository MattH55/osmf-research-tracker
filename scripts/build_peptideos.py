#!/usr/bin/env python3
"""Build PeptideOS (research.opensourcemed.info/peptideos/) from verified YAML records.

    python scripts/build_peptideos.py                    # validate + lint + render
    python scripts/build_peptideos.py --refresh-trials   # also refresh ClinicalTrials.gov denominators
    python scripts/build_peptideos.py --check            # validate + lint + check generated copy, write nothing

Records: peptideos/data/compounds/<slug>.yaml (protocol: peptideos/data/RESEARCH_PROTOCOL.md).
Any schema or editorial-lint violation, or a failed source check recorded in
peptideos/data/source-check.json (scripts/verify_peptideos_sources.py), exits 1 and writes nothing.
The generated copy is checked too (copy_errors: titles, metas, H1s, FAQs, comparison pages), in --check as well.
Pages: index, one page per compound with a record-built FAQ, regulatory-status.html, compare/<a>-vs-<b>.html +
compare/index.html, and the policy pages.
"""
from __future__ import annotations

import argparse
import csv
import html as html_lib
import io
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import date
from html import escape as esc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from peptideos_lib import (CLASSES, DATA, JURIS, PEP, REG_STATUS, SAFETY, TIER_LABEL, TIER_SHORT, TIERS, TRIALS,  # noqa: E402
                           WADA, best_tier, lint_text, load_all, main_class)

SITE = "https://research.opensourcemed.info/peptideos/"
REPO = "https://github.com/MattH55/osmf-research-tracker"
SRC = REPO + "/blob/main/peptideos/"
TODAY = date.today().isoformat()
CHECK = PEP / "data" / "source-check.json"
GA = "G-202S9N21TE"

# Law and Policy Watch (opensourcemed.info/regulatory/). Pilot pages carry one empty, hidden box and the
# shared script. The script fills the box when a published record names the compound; if the shared data
# does not load or holds nothing for the compound, the box stays hidden. It sits outside the regulatory
# status section, and nothing in that section reads from it.
POLICY_WATCH_JS = "https://opensourcemed.info/regulatory/panels/panel.js"
POLICY_WATCH_PILOT = frozenset({"aod-9604", "bpc-157", "cjc-1295", "epitalon", "ghk-cu", "ipamorelin", "kisspeptin-10", "kpv",
                                "mots-c", "semax", "tb-500", "thymosin-alpha-1"})


def policy_watch(slug: str) -> str:
    if slug not in POLICY_WATCH_PILOT:
        return ""
    return ('<!-- policy-watch:start --><div data-osmf-policy-watch hidden></div>'
            f'<script src="{POLICY_WATCH_JS}" data-site="peptideos" data-entity="{slug}" defer></script>'
            '<!-- policy-watch:end -->')

STANDING = {
    "B": ("This compound is an investigational drug. It is not approved in any jurisdiction. There is no lawful "
          "supply. Any material sold under this name is of unverified origin, and is neither manufactured nor "
          "tested to pharmaceutical standards."),
    "C": ("This compound is not approved as a medicine in any jurisdiction tracked here and has no active sponsor "
          "seeking approval. Material sold under this name, typically labelled “research chemical, not for human "
          "consumption”, is of unverified identity and purity and is not manufactured to pharmaceutical standards."),
}

# ── search-facing names and titles (SEO spec Phase 1, 4.3) ───────────────
# Name people search for, keyed by slug. Every part must be one of the record's
# own names (checked in copy_errors); records are never renamed.
SEARCH_NAME = {
    "elamipretide": "SS-31 (elamipretide)",
    "bremelanotide": "PT-141 (bremelanotide)",
    "afamelanotide": "Afamelanotide (Melanotan-1)",
    "melanotan-ii": "Melanotan II (MT-II)",
    "ghk-cu": "GHK-Cu (copper peptide)",
    "epitalon": "Epitalon (epithalon)",
    "thymosin-alpha-1": "Thymosin alpha-1 (thymalfasin)",
    "leuprolide": "Leuprolide (leuprorelin)",
}
# <title> stems for the priority pages; the rest use TITLE_DEFAULT. fit_title() adds "| PeptideOS" when it fits.
TITLE_STEM = {
    "ghk-cu": "GHK-Cu (copper peptide): evidence, regulatory status, safety",
    "bpc-157": "BPC-157 peptide: evidence, regulatory status and safety",
    "tb-500": "TB-500 peptide: evidence, regulatory status and safety",
    "sermorelin": "Sermorelin: what it is, human evidence and FDA status",
    "tesamorelin": "Tesamorelin: evidence, FDA approval status and safety",
    "kpv": "KPV peptide: evidence, regulatory status and safety",
    "elamipretide": "SS-31 (elamipretide): evidence, regulatory status, safety",
    "thymosin-alpha-1": "Thymosin alpha-1: evidence, regulatory status and safety",
    "epitalon": "Epitalon (epithalon): evidence, regulatory status, safety",
    "mots-c": "MOTS-c peptide: evidence, regulatory status and safety",
    "cjc-1295": "CJC-1295 peptide: evidence, regulatory status and safety",
    "ipamorelin": "Ipamorelin: evidence, regulatory status and safety",
    "aod-9604": "AOD-9604 peptide: evidence, regulatory status and safety",
    "melanotan-ii": "Melanotan II (MT-II): evidence, regulatory status, safety",
    "afamelanotide": "Afamelanotide (Melanotan-1): evidence and FDA status",
    "bremelanotide": "PT-141 (bremelanotide): evidence, FDA status and safety",
    "semax": "Semax peptide: evidence, regulatory status and safety",
    "selank": "Selank peptide: evidence, regulatory status and safety",
    "retatrutide": "Retatrutide peptide: evidence, regulatory status and safety",
    "ll-37": "LL-37 peptide: evidence, regulatory status and safety",
}
TITLE_DEFAULT = "{name}: what it is, human evidence and FDA status"
TITLE_MAX = 65
# Related pairs (4.5). Both slugs must be records; stored in alphabetical order, which is the URL order.
PAIRS = [("bpc-157", "tb-500"), ("cjc-1295", "ipamorelin"), ("sermorelin", "tesamorelin"), ("ipamorelin", "sermorelin"),
         ("ipamorelin", "tesamorelin"), ("selank", "semax"), ("afamelanotide", "melanotan-ii"), ("cjc-1295", "sermorelin"),
         ("cjc-1295", "tesamorelin"), ("aod-9604", "tesamorelin"), ("aod-9604", "retatrutide")]
PAIR_NAMES: dict[str, str] = {}  # slug -> display name, filled in render_all()
# Words generated copy (titles, metas, headings, FAQs, comparison text) must not contain. A record field that
# contains one is left out of that copy whole (whole()), with a pointer to the page section that shows it;
# it is never shortened, so a dropped caveat cannot make an answer read more favourably than the record.
BANNED_COPY = re.compile(r"\b(?:dos(?:e|es|ed|age|ing)|protocols?|reconstitut\w*|vendors?|buy\w*|for sale|stack\w*)\b", re.I)
# Meta descriptions: places a too-long first sentence may be cut (before a trailing modifier), and words
# that, if they fall in the dropped part, forbid the cut because the shortened sentence would overstate.
META_CUT = re.compile(r", | (?:that|which|developed|first described|made|found|designed|encoded|matching|corresponding|"
                      r"originally|with|modified|engineered|from|related to|derived from) ")
QUALIFIER = re.compile(r"\b(?:only|not|no|except|but|unless|without)\b", re.I)


def fit_title(*stems: str) -> str:
    """First stem that fits with the brand suffix, else first that fits alone, else the shortest."""
    for s in stems:
        if len(s + " | PeptideOS") <= TITLE_MAX:
            return s + " | PeptideOS"
    for s in stems:
        if len(s) <= TITLE_MAX:
            return s
    return min(stems, key=len)


def whole(text: str) -> str:
    """The record field as written, or "" when it holds a banned word."""
    text = (text or "").strip()
    return "" if BANNED_COPY.search(text) else text


def sentence(text: str) -> str:
    text = (text or "").strip().rstrip(":;,").rstrip()
    return text if not text or text[-1] in ".?!" else text + "."


# ── page chrome ──────────────────────────────────────────────────────────
def page(*, title: str, desc: str, path: str, body: str, active: str = "", reviewed: str = TODAY,
         source: str = "", jsonld: list | None = None, extra_head: str = "") -> str:
    depth = path.count("/")
    up = "../" * depth
    canon = SITE + (path[:-10] if path.endswith("index.html") else path)
    nav = [("index.html", "Compounds", "idx"), ("methods.html", "Method", "methods"),
           ("what-we-wont-tell-you.html", "What we won’t tell you", "wont"), ("purity.html", "Purity", "purity"),
           ("data.html", "Open data", "data")]
    navh = "".join(f'<a href="{up}{h}"{" aria-current=\"page\"" if k == active else ""}>{t}</a>' for h, t, k in nav)
    src_link = f'<a href="{esc(source)}">source file</a>' if source else f'<a href="{REPO}/tree/main/peptideos">source</a>'
    ld = "".join(f'<script type="application/ld+json">{json.dumps(j, ensure_ascii=False)}</script>' for j in (jsonld or []))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<link rel="canonical" href="{canon}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:type" content="article">
<meta property="og:url" content="{canon}">
<meta name="twitter:card" content="summary">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Archivo:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&display=swap" rel="stylesheet">
<link rel="stylesheet" href="{up}assets/peptideos.css">
<script async src="https://www.googletagmanager.com/gtag/js?id={GA}"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments);}}gtag('js',new Date());gtag('config','{GA}');</script>
{ld}{extra_head}
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="mast"><div class="wrap">
<a class="brand" href="{up}index.html"><b>P/OS</b>PeptideOS <span>evidence &amp; status map</span></a>
<nav aria-label="PeptideOS">{navh}</nav>
</div></header>
<div class="docstrip"><div class="wrap"><span>OPEN SOURCE MEDICINE FOUNDATION</span><span>Last reviewed <b>{esc(str(reviewed))}</b></span><span>No dosing &middot; no vendors &middot; no advice</span><span>{src_link}</span></div></div>
<main id="main"><div class="wrap">
{body}
</div></main>
<footer class="foot"><div class="wrap cols">
<div class="coi"><p><strong>Conflict of interest.</strong> PeptideOS is published by the Open Source Medicine Foundation. No peptide vendor, manufacturer, compounding pharmacy or supplement company funds any part of it, and it carries no advertising or affiliate links. <a href="{up}coi-disclosure.html">Full disclosure</a>.</p>
<p>Information only. Nothing here is medical advice, and nothing here describes how to obtain or use any compound.</p></div>
<div><ul><li><a href="{up}corrections.html">Corrections log</a></li><li><a href="{up}coi-disclosure.html">COI disclosure</a></li><li><a href="{up}what-we-wont-tell-you.html">What we won’t tell you</a></li><li><a href="{up}methods.html">Evidence tier rubric</a></li></ul></div>
<div><ul><li><a href="{up}data.html">Open data (CC BY 4.0)</a></li><li><a href="{REPO}/tree/main/peptideos">GitHub</a></li><li><a href="https://research.opensourcemed.info/">OSMF Research</a></li><li><a href="mailto:contact@opensourcemed.info">contact@opensourcemed.info</a></li></ul></div>
</div></footer>
</body>
</html>
"""


# ── components ───────────────────────────────────────────────────────────
def tnum(t: str) -> int:
    return TIERS.index(t) + 1


def mini(tiers: set[str]) -> str:
    return '<div class="mini" aria-hidden="true">' + "".join(
        f'<i class="t{i + 1}{" on" if t in tiers else ""}"></i>' for i, t in enumerate(TIERS)) + "</div>"


def display_name(rec: dict) -> str:
    n = rec["names"]
    name = n.get("inn") or (n.get("common") or [rec["slug"]])[0]
    return name[:1].upper() + name[1:]


def search_name(rec: dict) -> str:
    return SEARCH_NAME.get(rec["slug"], display_name(rec))


def all_names(rec: dict) -> list[str]:
    n = rec["names"]
    out = []
    for x in [n.get("inn")] + (n.get("common") or []) + (n.get("codes") or []) + (n.get("brands") or []):
        if x and x.lower() not in {y.lower() for y in out}:
            out.append(x)
    return out


def reg_by_j(rec: dict) -> dict[str, list[dict]]:
    by_j: dict[str, list[dict]] = {}
    for r in rec["regulatory"]:
        by_j.setdefault(r["jurisdiction"], []).append(r)
    return by_j


def distinct(xs):
    out = []
    for x in xs:
        if x not in out:
            out.append(x)
    return out


def src_label(r: dict, width: int = 60) -> str:
    """Link text for a regulatory source: its recorded title (cut at a word boundary), else the host."""
    t = (r.get("source_title") or "").strip()
    if not t:
        return (urllib.parse.urlparse(r["source_url"]).hostname or "").removeprefix("www.")
    return t if len(t) <= width else t[:width].rsplit(" ", 1)[0].rstrip(" ,;:(") + "…"


def us_labels(rec: dict) -> str:
    labs = distinct(REG_STATUS[r["status"]] for r in reg_by_j(rec).get("US", []))
    return "; ".join(labs) if labs else "Not verified"


def compound_meta(rec: dict) -> str:
    """{Name}: {first sentence of what_it_is}. Best evidence tier. US status. Safety grade. Record fields only, <=160."""
    name = search_name(rec)
    tail = f" Best evidence tier {best_tier(rec)}. US status: {us_labels(rec)}. Safety grade {rec['safety']['grade']}."
    first = whole(re.split(r"(?<=[.!?])\s+", rec["what_it_is"].strip())[0])
    if first and first.split()[0] in ("A", "An", "The"):
        first = first[0].lower() + first[1:]
    cands = []
    if first:
        cands.append(first)
        # Too long: cut before a trailing modifier (comma clause, relative clause, participle), longest first.
        # A cut needs at least four words before it, and is refused when the dropped part carries a
        # qualifier ("only", "not", "no", "except", "but"), so a shortened sentence never changes meaning.
        body = first.rstrip(".")
        cuts = sorted({m.start() for m in META_CUT.finditer(body)}, reverse=True)
        for at in cuts:
            head, rest = body[:at].rstrip(" ,"), body[at:]
            if len(head.split()) >= 4 and not QUALIFIER.search(rest) and not re.search(r"\b(?:and|or)$", head):
                cands.append(head + ".")
    for c in cands:
        for nm in distinct([name, name.split(" (")[0]]):
            d = f"{nm}: {c}{tail}"
            if len(d) <= 160:
                return d
    return f"{name}:{tail}"


REG_POINTER = "The full regulatory detail, with its quoted source, is in the Regulatory status section of this page."


def faq_items(rec: dict) -> list[tuple[str, str]]:
    """Question/answer pairs assembled only from record fields; a question whose source is empty is skipped."""
    nm = search_name(rec)
    n = rec["names"]
    qa: list[tuple[str, str]] = []
    what = whole(rec["what_it_is"])
    if what:
        qa.append((f"What is {nm}?", what))
    disp = display_name(rec).lower()
    codes = n.get("codes") or []
    others, seen = [], {disp}
    for x in [n.get("inn")] + (n.get("common") or []):
        if x and x.lower() not in seen and x not in codes:
            others.append(x)
            seen.add(x.lower())
    parts = []
    if others: parts.append("Other names: " + ", ".join(others) + ".")
    if codes: parts.append("Development codes: " + ", ".join(codes) + ".")
    if n.get("brands"): parts.append("Brand names: " + ", ".join(n["brands"]) + ".")
    if parts:
        qa.append((f"What other names does {nm} have?", " ".join(parts)))
    by_j = reg_by_j(rec)
    held: set[str] = set()
    us = []
    for r in by_j.get("US", []):
        s = f"US status: {REG_STATUS[r['status']]}."
        d = whole(r["detail"])
        if d: s += " " + sentence(d)
        else: held.add("reg")
        q = r.get("quote") or ""
        if q and not BANNED_COPY.search(q):
            s += f" Quoted from the source: “{q.strip()}”"
        src = r.get("source_title") or urllib.parse.urlparse(r["source_url"]).hostname
        s += f" Source: {src.strip()}, retrieved {r['retrieved']}."
        us.append(s)
    if us:
        if "reg" in held:
            us.append(REG_POINTER)
        qa.append((f"Is {nm} approved by the FDA?", " ".join(us)))
    held.discard("reg")
    out = []
    for j in [j for j in JURIS if j != "US"]:
        rs = by_j.get(j, [])
        if not rs:
            out.append(f"{JURIS[j]}: Not verified.")
        for r in rs:
            d = whole(r["detail"])
            if not d: held.add("reg")
            out.append(f"{JURIS[j]}: {REG_STATUS[r['status']]}." + (" " + sentence(d) if d else ""))
    if "reg" in held:
        out.append(REG_POINTER)
    qa.append((f"What is the regulatory status of {nm} outside the US?", " ".join(out)))
    ev = []
    for e in sorted(rec["evidence"], key=lambda e: TIERS.index(e["tier"])):
        if BANNED_COPY.search(e["indication"]):
            continue
        s = f"{sentence(e['indication'])} Tier {e['tier']} ({TIER_LABEL[e['tier']]})."
        summ = whole(e["summary"])
        if summ: s += " " + sentence(summ)
        else: held.add("ev")
        ev.append(s)
    if ev:
        if "ev" in held:
            ev.append("The full summary for each use is in the What the human evidence shows section of this page.")
        qa.append((f"What does the human evidence show for {nm}?", " ".join(ev)))
    sf = rec["safety"]
    s = f"Safety grade {sf['grade']}: {SAFETY[sf['grade']]}."
    if sf.get("no_data_statement"):
        s += " There are no adequate human safety data. The absence of reported harm is not evidence of safety."
    skipped = False
    sigs = []
    for sg in sf.get("known_signals") or []:
        if BANNED_COPY.search(sg["signal"]):
            skipped = True
            continue
        evd = whole(sg.get("evidence") or "")
        if sg.get("evidence") and not evd:
            skipped = True
        sigs.append(sentence(sg["signal"]) + (" " + sentence(evd) if evd else ""))
    if sigs:
        s += " Recorded signals: " + " ".join(sigs)
    elif not sf.get("no_data_statement") and not skipped:
        s += " No specific safety signal is recorded here."
    if skipped:
        s += " The full text of every recorded signal is in the Safety signals section of this page."
    qa.append((f"What safety signals are recorded for {nm}?", s))
    sp = rec.get("sport")
    if sp:
        s = f"WADA status: {WADA[sp['wada_status']]}" + (f", class {sp['wada_class']}" if sp.get("wada_class") else "") + "."
        d = whole(sp.get("detail") or "")
        if d: s += " " + sentence(d)
        elif sp.get("detail"): s += " " + REG_POINTER
        qa.append((f"Is {nm} prohibited in sport?", s))
    unk = [sentence(u) for u in rec["unknowns"] if not BANNED_COPY.search(u)]
    if unk:
        s = " ".join(unk)
        if len(unk) < len(rec["unknowns"]):
            s += " Further unknowns are listed in the What is unknown section of this page."
        qa.append((f"What is unknown about {nm}?", s))
    return qa


def faq_html(qa: list[tuple[str, str]]) -> str:
    return '<div class="faq">' + "".join(f'<h3>{esc(q)}</h3><p>{esc(a)}</p>' for q, a in qa) + "</div>"


def faq_ld(qa: list[tuple[str, str]]) -> dict:
    return {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in qa]}


def pair_slug(a: str, b: str) -> str:
    a, b = sorted((a, b))
    return f"{a}-vs-{b}"


def matrix(evs: list[dict]) -> str:
    """Several claimed uses: one ladder per row, sharing the E1-E8 axis."""
    head = "".join(f'<th scope="col">{t}</th>' for t in TIERS)
    rows = "".join(
        f'<tr><th scope="row"><span class="chip t{tnum(e["tier"])}">{e["tier"]}</span> {esc(e["indication"])}</th>'
        + "".join(f'<td class="t{i + 1}{" on" if t == e["tier"] else ""}">{"<span>" + t + "</span>" if t == e["tier"] else ""}</td>'
                  for i, t in enumerate(TIERS)) + "</tr>"
        for e in evs)
    return (f'<div class="tablewrap"><table class="matrix"><caption class="kicker">Evidence tier for each claimed use &middot; '
            f'&larr; established &middot; unknown &rarr;</caption><thead><tr><th scope="col">Use</th>{head}</tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def cite_href(c: dict) -> str:
    if c.get("doi"):
        return "https://doi.org/" + c["doi"]
    if c.get("pmid"):
        return f"https://pubmed.ncbi.nlm.nih.gov/{c['pmid']}/"
    return c.get("url", "")


def trial_counts(rec: dict, refresh: bool) -> dict:
    TRIALS.mkdir(parents=True, exist_ok=True)
    f = TRIALS / f"{rec['slug']}.json"
    cache = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    queries = sorted({ev.get("trials_query") for ev in rec["evidence"] if ev.get("trials_query")})
    if refresh:
        for q in queries:
            try:
                base = "https://clinicaltrials.gov/api/v2/studies?" + urllib.parse.urlencode(
                    {"query.intr": q, "countTotal": "true", "pageSize": 1})
                tot = _ctgov_total(base)
                res = _ctgov_total(base + "&" + urllib.parse.urlencode({"aggFilters": "results:with"}))
                cache[q] = {"registered": tot, "with_results": res, "fetched": TODAY}
            except Exception as ex:  # keep the old count; never invent one
                print(f"  trials: {q}: {ex}", file=sys.stderr)
        f.write_text(json.dumps(cache, indent=1, sort_keys=True), encoding="utf-8")
    return cache


def _ctgov_total(url: str) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": "OSMF-PeptideOS/1.0 (contact@opensourcemed.info)"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return int(json.load(r).get("totalCount", 0))


# ── compound page ────────────────────────────────────────────────────────
def compound_page(rec: dict, counts: dict, n_recs: int = 0, slugs: frozenset = frozenset()) -> str:
    name = display_name(rec)
    sname = search_name(rec)
    n = rec["names"]
    cls = main_class(rec)
    cites: list[dict] = []
    idx: dict[str, int] = {}

    def ref(c: dict) -> str:
        key = str(c.get("doi") or c.get("pmid") or c.get("url") or c["title"]).lower()
        if key not in idx:
            cites.append(c)
            idx[key] = len(cites)
        k = idx[key]
        return f'<a class="ref" href="#c{k}">[{k}]</a>'

    evs = sorted(rec["evidence"], key=lambda e: TIERS.index(e["tier"]))
    # 1. tier ladders: one row per claimed use on a shared E1-E8 axis
    top = matrix(evs)
    # 2-3. sequence, names, class
    seq = rec.get("sequence")
    if seq:
        seqh = f'<p class="seq{" long" if len(seq) > 30 else ""}" aria-label="Amino acid sequence">{esc(seq)}</p>'
        seqnote = (f'<p class="seqnote">{esc(rec["sequence_note"])}</p>' if rec.get("sequence_note")
                   else f'<p class="seqnote">{len(seq)} residues &middot; one-letter code</p>')
    else:
        seqh = (f'<p class="seq struct" aria-label="Structure">{esc(rec["sequence_note"])}</p>' if rec.get("sequence_note") else "")
        seqnote = '<p class="seqnote">Non-standard residues or modifications: no plain one-letter sequence</p>' if seqh else ""
    bits = []
    alts = [x for x in n.get("common") or [] if x.lower() != name.lower() and x not in (n.get("codes") or [])]
    if alts: bits.append("Also: " + ", ".join(esc(x) for x in alts))
    if n.get("codes"): bits.append("Codes: " + ", ".join(esc(x) for x in n["codes"]))
    if n.get("brands"): bits.append("Brands: " + ", ".join(esc(x) for x in n["brands"]))
    if n.get("cas"): bits.append("CAS " + esc(n["cas"]))
    classrow = "".join(
        (f'<li class="cls-{c}" title="{JURIS[j]}: {CLASSES[c]}">{j} <b>{c}</b> {CLASSES[c].lower()}</li>' if c else
         f'<li class="unver" title="{JURIS[j]}: not verified">{j} <b>?</b> not verified</li>')
        for j, c in ((j, rec["class_by_jurisdiction"].get(j)) for j in JURIS))
    hero = (f'<div class="hero"><div class="kicker">Class {cls} &middot; {CLASSES[cls]}</div><h1>{esc(sname)}: evidence, regulatory status and safety</h1>'
            f'{seqh}{seqnote}<p class="names">{" &middot; ".join(bits)}</p>'
            f'<p class="lede">{esc(rec["what_it_is"])}</p><ul class="classrow" aria-label="Class by jurisdiction">{classrow}</ul></div>')

    secs = []
    # 4. regulatory
    notice = f'<div class="notice" role="note"><strong>Standing notice.</strong> {STANDING[cls]}</div>' if cls in STANDING else ""
    elsewhere = [j for j, c in rec["class_by_jurisdiction"].items() if c in ("B", "C")]
    if cls == "A" and elsewhere:
        approved = [j for j, c in rec["class_by_jurisdiction"].items() if c == "A"]
        notice = (f'<div class="notice" role="note"><strong>Standing notice.</strong> Approved in {", ".join(JURIS[j] for j in approved)} only. '
                  f'In {", ".join(JURIS[j] for j in elsewhere)} it is not an approved medicine: material sold there under this name '
                  'is of unverified origin and is not manufactured or tested to pharmaceutical standards there.</div>')
    by_j = {}
    for r in rec["regulatory"]:
        by_j.setdefault(r["jurisdiction"], []).append(r)
    rows = []
    missing = [j for j in JURIS if j not in by_j]
    for j in [j for j in JURIS if j in by_j]:
        for r in by_j[j]:
            rows.append(
                f'<tr><td class="j">{j}</td><td><span class="st">{REG_STATUS[r["status"]]}</span></td>'
                f'<td>{esc(r["detail"])}<blockquote>“{esc(r["quote"])}”</blockquote>'
                f'<span class="src"><a class="citeurl" href="{esc(r["source_url"])}">{esc(r.get("source_title") or urllib.parse.urlparse(r["source_url"]).hostname)}</a>'
                f' &middot; retrieved {esc(str(r["retrieved"]))}</span></td></tr>')
    if missing:
        rows.append(f'<tr><td class="j">{" ".join(missing)}</td><td colspan="2" class="unver">Not yet verified from a primary source. '
                    f'No status is shown rather than an unsourced one.</td></tr>')
    sport = rec.get("sport")
    sporth = ""
    if sport:
        why = esc(sport.get("detail") or "")
        if not why and sport["wada_status"] == "not_prohibited" and cls == "A":
            why = ("Not named on the Prohibited List. As an approved medicine it also falls outside class S0, "
                   "which covers only substances without current regulatory approval:")
        sporth = (f'<p class="notice" style="margin-top:14px"><strong>Sport (WADA):</strong> {WADA[sport["wada_status"]]}'
                  f'{" &middot; class " + esc(sport["wada_class"]) if sport.get("wada_class") else ""}. {why} '
                  f'“{esc(sport.get("quote", ""))}” <a class="citeurl" href="{esc(sport["source_url"])}">WADA source</a></p>')
    secs.append(("Regulatory status, by jurisdiction",
                 notice + f'<div class="tablewrap"><table class="reg"><thead><tr><th>Jurisdiction</th><th>Status</th><th>Detail and primary source</th></tr></thead>'
                 f'<tbody>{"".join(rows)}</tbody></table></div>{sporth}'
                 f'<p class="muted" style="font-size:.85rem">Status of all {n_recs or "PeptideOS"} compounds side by side: '
                 '<a href="../regulatory-status.html">regulatory status table, by jurisdiction</a>.</p>'))
    # 5. human evidence
    evh = []
    for e in evs:
        rcts, anyh = e.get("human_rcts"), e.get("human_trials_any")
        fmt = lambda v: "n/c" if v is None else v  # noqa: E731
        c = counts.get(e.get("trials_query") or "", {})
        reg = (f'<div><b>{c["registered"]}</b><span>registered studies</span></div>'
               f'<div><b>{c["with_results"]}</b><span>with posted results</span></div>') if c else ""
        absent = ""
        if rcts == 0:
            absent = ('<p class="absent">No randomised controlled trial in humans has been published for this use.</p>'
                      if anyh else '<p class="absent">No human trial of any design has been published for this use.</p>')
        crefs = "".join(f'<li>{ref(ci)} {esc(ci.get("finding") or "")}</li>' for ci in e.get("citations") or [])
        query = (f'<p class="muted" style="font-size:.82rem">Registered-study counts: ClinicalTrials.gov intervention search '
                 f'“{esc(e["trials_query"])}”, fetched {esc(c["fetched"])}. Registered studies include trials of other '
                 f'uses; the gap between registered and reported is itself a finding.</p>') if c else ""
        evh.append(f'<div class="indic"><div class="indic-head"><span class="chip t{tnum(e["tier"])}">{e["tier"]}</span>'
                   f'<h3>{esc(e["indication"])}</h3></div>{absent}<div class="counts"><div><b>{fmt(rcts)}</b><span>published human RCTs</span></div>'
                   f'<div><b>{fmt(anyh)}</b><span>published human trials</span></div>{reg}</div>'
                   f'{"<p class=muted style=font-size:.82rem>n/c: not counted here; see the cited review.</p>" if rcts is None or anyh is None else ""}<p>{esc(e["summary"])}</p>'
                   f'{"<ul class=cites>" + crefs + "</ul>" if crefs else ""}{query}</div>')
    tr = rec.get("trials") or []
    if tr:
        evh.append('<h3>Key registered trials</h3><div class="tablewrap"><table class="trials"><thead><tr><th>NCT</th><th>Title (as registered)</th><th>Phase</th><th>Status</th></tr></thead><tbody>'
                   + "".join(f'<tr><td><a href="https://clinicaltrials.gov/study/{t["nct"]}">{t["nct"]}</a></td><td>{esc(t["title"])}</td>'
                             f'<td>{esc(str(t.get("phase") or ""))}</td><td>{esc(str(t.get("status") or ""))}</td></tr>' for t in tr)
                   + "</tbody></table></div>")
    secs.append(("What the human evidence shows", "".join(evh)))
    # 6. safety
    sf = rec["safety"]
    sig = sf.get("known_signals") or []
    sh = f'<div class="grade"><b>{sf["grade"]}</b><span>{esc(SAFETY[sf["grade"]])}</span></div>'
    if sf.get("no_data_statement"):
        sh += '<p class="absent">There are no adequate human safety data. The absence of reported harm is not evidence of safety.</p>'
    if sig:
        sh += '<ul class="signals">' + "".join(
            f'<li class="signal"><span class="signal-title">{esc(s["signal"])}</span> {ref(s["citation"])}<br>{esc(s.get("evidence") or "")}</li>'
            for s in sig) + "</ul>"
    elif not sf.get("no_data_statement"):
        sh += "<p>No specific safety signal is recorded here; see the cited trials and label.</p>"
    secs.append(("Safety signals", sh))
    # 7. unknowns
    secs.append(("What is unknown", '<ul class="unknowns">' + "".join(f"<li>{esc(u)}</li>" for u in rec["unknowns"]) + "</ul>"))
    # 7b. questions, answered only from the record fields above (FAQPage JSON-LD carries the same text)
    qa = faq_items(rec)
    secs.append((f"Questions about {esc(sname)}", faq_html(qa)
                 + '<p class="muted" style="font-size:.85rem">Each answer repeats fields of this compound&rsquo;s record; '
                   'sources, quotes and citations are in the sections above.</p>'))
    # 8. purity
    secs.append(("Product quality", '<p>No independent purity results have been published for this compound yet. '
                 'The <a href="../purity.html">purity programme</a> will publish full methods and vendor-named results, passes and failures, '
                 'once its protocol has had legal review.</p>'))
    # 9. citations
    cl = "".join(
        f'<li id="c{i}">{esc(c["title"])}{(" (" + str(c["year"]) + ")") if c.get("year") else ""}. '
        f'<a class="citeurl" href="{esc(cite_href(c))}">{esc("doi:" + c["doi"] if c.get("doi") else ("PMID " + str(c["pmid"]) if c.get("pmid") else cite_href(c)))}</a></li>'
        for i, c in enumerate(cites, 1))
    secs.append(("Citations", (f'<ol class="cites">{cl}</ol>' if cl else '<p class="muted">No efficacy literature exists to cite.</p>')
                 + '<p class="muted" style="font-size:.85rem">Every DOI is resolved against Crossref and every NCT number against '
                   'ClinicalTrials.gov, title for title, before publication. Regulatory sources are cited inline above with a verbatim quote and retrieval date.</p>'))
    # 10. mechanism last
    if rec.get("mechanism"):
        secs.append(("Mechanism", f'<p class="mech">{esc(rec["mechanism"])}</p><p class="muted" style="font-size:.85rem">'
                     'Mechanism is placed last on purpose: a plausible mechanism is not evidence that a compound works in people.</p>'))
    body_secs = "".join(f'<section class="sec"><h2><span class="n">{i:02d}</span>{t}</h2>{b}</section>' for i, (t, b) in enumerate(secs, 1))
    rel = [(a, b) for a, b in PAIRS if rec["slug"] in (a, b) and a in slugs and b in slugs]
    if rel:
        items = []
        for a, b in rel:
            other = b if a == rec["slug"] else a
            items.append(f'<li><a href="../compare/{pair_slug(a, b)}.html">{esc(PAIR_NAMES[a])} vs {esc(PAIR_NAMES[b])}</a>, side by side '
                         f'&middot; <a href="{other}.html">{esc(PAIR_NAMES[other])} record</a></li>')
        body_secs += ('<section class="sec"><h2>Compare with related compounds</h2><ul>' + "".join(items) + "</ul>"
                      '<p class="muted" style="font-size:.85rem"><a href="../compare/index.html">All comparisons</a></p></section>')
    rv = f'<p class="muted" style="font-size:.85rem;margin-top:30px">Reviewed by {esc(rec["reviewer"])} on {esc(str(rec["last_reviewed"]))}. ' \
         f'Found an error? It goes in the <a href="../corrections.html">corrections log</a>: <a href="mailto:contact@opensourcemed.info?subject=PeptideOS%20correction:%20{esc(rec["slug"])}">report it</a>.</p>'
    best = best_tier(rec)
    desc = compound_meta(rec)
    url = SITE + f"compounds/{rec['slug']}.html"
    ld = [{"@context": "https://schema.org", "@type": "MedicalWebPage", "name": f"{sname} — PeptideOS",
           "url": url, "lastReviewed": str(rec["last_reviewed"]),
           "reviewedBy": {"@type": "Organization", "name": "Open Source Medicine Foundation"},
           "about": {"@type": "Drug", "name": name, "alternateName": [x for x in all_names(rec) if x.lower() != name.lower()] or None,
                     "nonProprietaryName": n.get("inn") or None},
           "breadcrumb": {"@id": url + "#breadcrumb"},
           "isAccessibleForFree": True},
          {"@context": "https://schema.org", "@type": "BreadcrumbList", "@id": url + "#breadcrumb", "itemListElement": [
              {"@type": "ListItem", "position": 1, "name": "PeptideOS", "item": SITE},
              {"@type": "ListItem", "position": 2, "name": name, "item": url}]},
          faq_ld(qa)]
    first = ('<p class="kicker"><a href="../index.html">&larr; All compounds</a> &middot; evidence tier first, by design</p>'
             f'<section aria-label="Evidence tier by indication">{top}</section>')
    return page(title=fit_title(TITLE_STEM.get(rec["slug"]) or TITLE_DEFAULT.format(name=sname)), desc=desc,
                path=f"compounds/{rec['slug']}.html", body=first + hero + policy_watch(rec["slug"]) + body_secs + rv, active="idx",
                reviewed=rec["last_reviewed"], source=SRC + f"data/compounds/{rec['slug']}.yaml", jsonld=ld)


# ── index (the thesis) ───────────────────────────────────────────────────
def index_page(recs: list[dict]) -> str:
    N = len(recs)
    no_rct = [r for r in recs if all(e.get("human_rcts") == 0 for e in r["evidence"])]
    claimed_gap = [r for r in recs if any(e.get("human_rcts") == 0 for e in r["evidence"])]
    dist = {t: 0 for t in TIERS}
    for r in recs:
        for e in r["evidence"]:
            dist[e["tier"]] += 1
    mx = max(dist.values() or [1]) or 1
    ramp = "".join(
        f'<div title="{t}: {dist[t]} indication{"s" if dist[t] != 1 else ""}"><span class="bar" style="height:{max(2, round(40 * dist[t] / mx))}px;background:var(--e{i + 1})"></span>'
        f'<span class="lab">{t}&middot;{dist[t]}</span></div>' for i, t in enumerate(TIERS))
    bands = []
    for t in TIERS:
        rs = [r for r in recs if best_tier(r) == t]
        if not rs:
            continue
        cards = []
        for r in sorted(rs, key=lambda r: display_name(r).lower()):
            tiers = {e["tier"] for e in r["evidence"]}
            cls = main_class(r)
            alt = [x for x in (r["names"].get("common") or []) + (r["names"].get("brands") or []) if x != display_name(r)][:3]
            jattr = " ".join(f'data-{j.lower()}="{c or ""}"' for j, c in r["class_by_jurisdiction"].items())
            wada = (r.get("sport") or {}).get("wada_status", "unknown")
            ind = "; ".join(f'{e["indication"]} ({e["tier"]})' for e in sorted(r["evidence"], key=lambda e: TIERS.index(e["tier"])))
            cards.append(
                f'<a class="card b{tnum(t)}" href="compounds/{r["slug"]}.html" data-class="{cls}" data-tiers="{" ".join(sorted(tiers))}" '
                f'data-wada="{wada}" {jattr}><div style="display:flex;justify-content:space-between;gap:8px;align-items:start">'
                f'<h3>{esc(display_name(r))}</h3><span class="clsbadge" title="Class {cls}: {CLASSES[cls]}">{cls} &middot; {CLASSES[cls].replace("Investigational", "Investig.")}</span></div>'
                f'<div class="alt">{esc(", ".join(alt))}</div>{mini(tiers)}<div class="ind">{esc(ind)}</div>'
                f'<div class="meta"><span>safety {r["safety"]["grade"]}</span><span>reviewed {esc(str(r["last_reviewed"]))}</span></div></a>')
        bands.append(f'<section class="band" data-band="{t}"><h2><span class="chip t{tnum(t)}">{t}</span>{esc(TIER_LABEL[t])}</h2>'
                     f'<div class="grid">{"".join(cards)}</div></section>')
    opts = lambda d: "".join(f'<option value="{k}">{esc(v)}</option>' for k, v in d.items())  # noqa: E731
    filters = (
        '<form class="filters noprint" id="flt" aria-label="Filter compounds" onsubmit="return false">'
        f'<label>Class<select name="class"><option value="">All classes</option>{opts({k: k + " · " + v for k, v in CLASSES.items()})}</select></label>'
        f'<label>Class in<select name="jur"><option value="">Best class anywhere</option>{opts(JURIS)}</select></label>'
        f'<label>Has an indication at<select name="tier"><option value="">Any tier</option>{opts({t: t + " · " + TIER_SHORT[t] for t in TIERS})}</select></label>'
        f'<label>WADA<select name="wada"><option value="">Any</option>{opts(WADA)}</select></label>'
        f'<span class="count" id="cnt" aria-live="polite">{N} compound{"s" if N != 1 else ""}</span></form>')
    js = """<script>
(function(){var f=document.getElementById('flt');if(!f)return;var cards=[].slice.call(document.querySelectorAll('.card'));
function run(){var c=f['class'].value,j=f.jur.value,t=f.tier.value,w=f.wada.value,n=0;
cards.forEach(function(el){var cls=j?el.getAttribute('data-'+j.toLowerCase()):el.dataset['class'];
var ok=(!c||cls===c)&&(!t||(' '+el.dataset.tiers+' ').indexOf(' '+t+' ')>-1)&&(!w||el.dataset.wada===w);el.hidden=!ok;if(ok)n++;});
[].forEach.call(document.querySelectorAll('.band'),function(b){b.hidden=!b.querySelector('.card:not([hidden])');});
document.getElementById('cnt').textContent=n+' of '+cards.length+' compounds';}
f.addEventListener('change',run);})();
</script>"""
    pct = round(100 * len(no_rct) / N) if N else 0
    thesis = (
        '<div class="thesis"><div><div class="kicker">PeptideOS &middot; therapeutic peptides, approved to gray market</div>'
        '<h1>What is the evidence that it works in people? Is it legal where you are?</h1>'
        '<p class="lede">An evidence and regulatory map with no dosing, no vendors and no advice. Every compound gets the same '
        'treatment: evidence tier first, regulatory status from primary sources, then what nobody knows. Mechanism comes last.</p></div>'
        f'<div><div class="stat">{len(no_rct)} of {N}<small>{'compound here has' if N == 1 else 'compounds here have'} no published randomised human trial for <em>any</em> use. '
        f'{len(claimed_gap)} {"has" if len(claimed_gap) == 1 else "have"} at least one claimed use with none.</small></div>'
        f'<div class="ramp" role="img" aria-label="Indications by evidence tier: {", ".join(f"{t} {dist[t]}" for t in TIERS)}">{ramp}</div></div></div>')
    if not N:
        thesis += '<p class="absent">No compound has completed source verification yet.</p>'
    legend = ('<p class="muted" style="font-size:.88rem">Sorted by the best-supported use, strongest first. Tiers run from '
              '<span class="chip t1">E1</span> multiple adequate RCTs to <span class="chip t8">E8</span> no published efficacy evidence in any model; '
              'colour encodes knowledge, not danger (<a href="methods.html">rubric</a>). Each small bar marks one claimed use.</p>')
    views = ('<p class="kicker noprint" style="margin-top:6px">Other views: <a href="regulatory-status.html">regulatory status of all '
             f'{N} compounds, by jurisdiction</a> &middot; <a href="compare/index.html">side-by-side comparisons</a></p>')
    return page(title=fit_title(f"Peptides: evidence tiers and regulatory status for {N} compounds"),
                desc=f"{N} peptides from semaglutide to BPC-157, each graded E1–E8 for human evidence and S1–S5 for safety, with regulatory status by jurisdiction from primary sources.",
                path="index.html", body=thesis + views + filters + legend + "".join(bands) + js, active="idx", jsonld=[dataset_ld(SITE)])


def dataset_ld(url: str) -> dict:
    return {"@context": "https://schema.org", "@type": "Dataset", "name": "PeptideOS evidence and regulatory map",
            "description": "Evidence tiers, regulatory status by jurisdiction with primary-source quotes, safety grades and documented unknowns for therapeutic peptides.",
            "url": url, "license": "https://creativecommons.org/licenses/by/4.0/", "dateModified": TODAY,
            "creator": {"@type": "Organization", "name": "Open Source Medicine Foundation", "url": "https://opensourcemed.info"},
            "distribution": [{"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": SITE + "data/peptideos.json"},
                             {"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": SITE + "data/peptideos.csv"}]}


def crumbs(*items: tuple[str, str]) -> dict:
    return {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": n, "item": u} for i, (n, u) in enumerate((("PeptideOS", SITE),) + items, 1)]}


# ── regulatory-status table (4.7.1) ──────────────────────────────────────
def regulatory_page(recs: list[dict]) -> str:
    N = len(recs)
    rows = []
    for r in sorted(recs, key=lambda r: display_name(r).lower()):
        by_j = reg_by_j(r)
        cells = []
        for j in JURIS:
            c = r["class_by_jurisdiction"].get(j)
            sts = distinct(x["status"] for x in by_j.get(j, []))
            st = (" ".join(f"<code>{esc(x)}</code>" for x in sts) if sts else '<span class="unver">Not verified</span>')
            cells.append(f'<td data-j="{j}"><b title="{esc(CLASSES[c]) if c else "Class not verified"}">{c or "?"}</b> {st}</td>')
        srcs = distinct((x["source_url"], src_label(x), x.get("source_title") or "", str(x["retrieved"])) for x in by_j.get("US", []))
        src = "<br>".join(f'<a class="citeurl" href="{esc(u)}" title="{esc(t)}">{esc(h)}</a> &middot; {esc(d)}'
                          for u, h, t, d in srcs) or '<span class="unver">Not verified</span>'
        rows.append(f'<tr><th scope="row"><a href="compounds/{r["slug"]}.html">{esc(display_name(r))}</a></th>{"".join(cells)}<td>{src}</td></tr>')
    head = "".join(f'<th scope="col" title="{JURIS[j]}">{j}</th>' for j in JURIS)
    classes = ("<li><b>A</b>, Approved: marketing authorisation in the jurisdiction.</li>"
               "<li><b>B</b>, Investigational: in active, sponsored clinical development and not approved there.</li>"
               "<li><b>C</b>, Gray market: neither.</li><li><b>?</b>: class not verified.</li>")
    stl = "".join(f"<li><code>{k}</code>: shown on compound pages as &ldquo;{esc(v)}&rdquo;.</li>" for k, v in REG_STATUS.items())
    body = f"""<div class="prose"><div class="kicker">Regulatory status &middot; {N} compounds &middot; 7 jurisdictions</div>
<h1>Regulatory status of {N} peptides, by jurisdiction</h1>
<p class="lede">Each cell shows the compound&rsquo;s class in that jurisdiction and the status value stored in its record. Every status comes from a dated primary regulator source, quoted on the compound page. Where no source has been verified the cell says &ldquo;Not verified&rdquo; rather than showing an unsourced status.</p></div>
<div class="tablewrap"><table class="reg regall"><caption class="kicker">Class letter, then status value as stored; the last column links the US primary source(s) with retrieval date</caption>
<thead><tr><th scope="col">Compound</th>{head}<th scope="col">US primary source</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<div class="prose"><h2>Legend</h2>
<h3>Class (per jurisdiction)</h3><ul>{classes}</ul>
<h3>Status values, exactly as stored</h3><ul>{stl}</ul>
<p>Class and status are recorded separately: a class letter can appear where no status has yet been verified from a primary source. A status value records a regulator&rsquo;s listing; it is not a legal conclusion. The detail, verbatim quote and retrieval date behind each status are on the compound page, and the full records are in the <a href="data.html">open data</a>. Grading rules: <a href="methods.html">method</a>.</p>
<p><a href="compare/index.html">Side-by-side comparisons</a> &middot; <a href="index.html">All compounds by evidence tier</a></p></div>"""
    url = SITE + "regulatory-status.html"
    return page(title=fit_title("Peptide regulatory status: FDA and 6 other jurisdictions"),
                desc=(f"Approval and compounding status of {N} peptides in the US, EU, UK, Canada, Australia, Japan and China, "
                      "as recorded from dated primary regulator sources."),
                path="regulatory-status.html", body=body, active="idx", reviewed=min(str(r["last_reviewed"]) for r in recs),
                jsonld=[dataset_ld(url), crumbs(("Regulatory status by jurisdiction", url))])


# ── comparison pages (4.7.2) ─────────────────────────────────────────────
def _ul(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>" if items else '<span class="muted">None recorded</span>'


def compare_cells(rec: dict) -> dict[str, str]:
    by_j = reg_by_j(rec)
    disp = display_name(rec).lower()
    names = [x for x in all_names(rec) if x.lower() != disp]
    cls = " &middot; ".join(f'{j} <b>{c or "?"}</b>' for j, c in ((j, rec["class_by_jurisdiction"].get(j)) for j in JURIS))
    us = []
    for x in by_j.get("US", []):
        us.append(f'{esc(REG_STATUS[x["status"]])} (<code>{esc(x["status"])}</code>) &middot; '
                  f'<a class="citeurl" href="{esc(x["source_url"])}" title="{esc(x.get("source_title") or "")}">{esc(src_label(x))}</a>, '
                  f'retrieved {esc(str(x["retrieved"]))}')
    evs = []
    for e in sorted(rec["evidence"], key=lambda e: TIERS.index(e["tier"])):
        if BANNED_COPY.search(e["indication"]):
            continue
        rc = e.get("human_rcts")
        evs.append(f'<span class="chip t{tnum(e["tier"])}">{e["tier"]}</span> {esc(e["indication"])}'
                   f' &middot; published human RCTs: {"not counted" if rc is None else rc}')
    sf = rec["safety"]
    sigs = [esc(s["signal"]) for s in sf.get("known_signals") or [] if not BANNED_COPY.search(s["signal"])]
    if len(sigs) < len(sf.get("known_signals") or []):
        sigs.append('<span class="muted">further signals on the compound page</span>')
    if not sigs and sf.get("no_data_statement"):
        sigs = ["No adequate human safety data"]
    sp = rec.get("sport")
    wada = (WADA[sp["wada_status"]] + (f', class {esc(sp["wada_class"])}' if sp.get("wada_class") else "")) if sp else "Not recorded"
    unk = [esc(u) for u in rec["unknowns"] if not BANNED_COPY.search(u)]
    if len(unk) < len(rec["unknowns"]):
        unk.append('<span class="muted">further unknowns on the compound page</span>')
    return {"Other names": esc(", ".join(names)) or '<span class="muted">None recorded</span>',
            "Class by jurisdiction": cls,
            "US regulatory status and source": "<br>".join(us) or '<span class="unver">Not verified</span>',
            "Evidence tier by claimed use": _ul(evs),
            "Safety grade": f'{sf["grade"]}: {esc(SAFETY[sf["grade"]])}',
            "Recorded safety signals": _ul(sigs),
            "WADA status": wada,
            "Documented unknowns": _ul(unk)}


def compare_titles(A: str, B: str) -> str:
    return fit_title(f"{A} vs {B}: evidence tiers, regulatory status and safety",
                     f"{A} vs {B}: evidence, regulatory status and safety",
                     f"{A} vs {B}: evidence, regulatory status, safety")


def compare_page(a: dict, b: dict) -> str:
    A, B = display_name(a), display_name(b)
    ca, cb = compare_cells(a), compare_cells(b)
    rows = "".join(f'<tr><th scope="row">{k}</th><td>{ca[k]}</td><td>{cb[k]}</td></tr>' for k in ca)
    whats = "".join(f'<h2>What the {esc(display_name(r))} record says it is</h2><p>{esc(whole(r["what_it_is"]))}</p>'
                    f'<p><a href="../compounds/{r["slug"]}.html">Full {esc(display_name(r))} record</a>: regulatory quotes, evidence by use, citations.</p>'
                    for r in (a, b))
    body = f"""<p class="kicker"><a href="../index.html">&larr; All compounds</a> &middot; <a href="index.html">All comparisons</a></p>
<div class="prose"><div class="kicker">Comparison &middot; two PeptideOS records</div><h1>{esc(A)} vs {esc(B)}</h1>
<p class="lede">The PeptideOS records for {esc(A)} and {esc(B)}, side by side. Each column repeats what that compound&rsquo;s own record states. The page does not rank the two compounds or compare how well they work.</p></div>
<div class="tablewrap"><table class="reg cmp"><thead><tr><th scope="col">Field</th><th scope="col"><a href="../compounds/{a["slug"]}.html">{esc(A)}</a></th><th scope="col"><a href="../compounds/{b["slug"]}.html">{esc(B)}</a></th></tr></thead>
<tbody>{rows}</tbody></table></div>
<div class="prose">{whats}
<p class="muted" style="font-size:.85rem">Tiers: <a href="../methods.html">evidence tier rubric</a>. Status by jurisdiction for every compound: <a href="../regulatory-status.html">regulatory status table</a>.</p></div>"""
    path = f"compare/{pair_slug(a['slug'], b['slug'])}.html"
    url = SITE + path
    both_sport = bool(a.get("sport")) and bool(b.get("sport"))
    tail = ", safety grade and WADA status" if both_sport else " and safety grade"
    descs = [f"Side-by-side comparison of {A} and {B}: evidence tier for each claimed use, regulatory status by jurisdiction{tail}, from PeptideOS records.",
             f"{A} and {B} side by side: evidence tier for each claimed use, regulatory status by jurisdiction{tail}, from PeptideOS records.",
             f"{A} and {B} side by side: evidence tier for each claimed use, regulatory status by jurisdiction{tail}."]
    desc = next((d for d in descs if len(d) <= 160), descs[-1])
    ld = [{"@context": "https://schema.org", "@type": "WebPage", "name": f"{A} vs {B}", "url": url, "description": desc,
           "isAccessibleForFree": True, "breadcrumb": {"@id": url + "#breadcrumb"}},
          {**crumbs(("Comparisons", SITE + "compare/"), (f"{A} vs {B}", url)), "@id": url + "#breadcrumb"},
          {"@context": "https://schema.org", "@type": "ItemList", "itemListElement": [
              {"@type": "ListItem", "position": i, "item": {"@type": "Drug", "name": display_name(r), "url": SITE + f"compounds/{r['slug']}.html",
               "alternateName": [x for x in all_names(r) if x.lower() != display_name(r).lower()] or None}}
              for i, r in enumerate((a, b), 1)]}]
    return page(title=compare_titles(A, B), desc=desc, path=path, body=body, active="idx", jsonld=ld,
                reviewed=min(str(a["last_reviewed"]), str(b["last_reviewed"])))


def compare_index(pairs: list[tuple[dict, dict]]) -> str:
    items = "".join(f'<li><a href="{pair_slug(a["slug"], b["slug"])}.html">{esc(display_name(a))} vs {esc(display_name(b))}</a></li>'
                    for a, b in pairs)
    body = f"""<p class="kicker"><a href="../index.html">&larr; All compounds</a></p>
<div class="prose"><div class="kicker">Comparisons</div><h1>Peptide comparisons, side by side</h1>
<p class="lede">Each page places two PeptideOS records next to each other: other names, class by jurisdiction, US regulatory status with its source, evidence tier for each claimed use, safety grade and recorded signals, WADA status and documented unknowns. No page ranks one compound over another.</p>
<ul class="cmplist">{items}</ul>
<p>Every compound&rsquo;s status by jurisdiction in one table: <a href="../regulatory-status.html">regulatory status</a>.</p></div>"""
    url = SITE + "compare/"
    names = ", ".join(f"{display_name(a)} vs {display_name(b)}" for a, b in pairs[:2])
    desc = (f"{len(pairs)} side-by-side comparisons of PeptideOS records, including {names}: "
            "evidence tiers, regulatory status and safety grades.")
    ld = [{"@context": "https://schema.org", "@type": "CollectionPage", "name": "Peptide comparisons", "url": url, "description": desc,
           "breadcrumb": {"@id": url + "#breadcrumb"}},
          {**crumbs(("Comparisons", url)), "@id": url + "#breadcrumb"},
          {"@context": "https://schema.org", "@type": "ItemList", "itemListElement": [
              {"@type": "ListItem", "position": i, "name": f"{display_name(a)} vs {display_name(b)}",
               "url": SITE + f"compare/{pair_slug(a['slug'], b['slug'])}.html"} for i, (a, b) in enumerate(pairs, 1)]}]
    return page(title=fit_title("Peptide comparisons: side-by-side PeptideOS records"), desc=desc, path="compare/index.html",
                body=body, active="idx", jsonld=ld, reviewed=min(str(r["last_reviewed"]) for pr in pairs for r in pr))


# ── static pages ─────────────────────────────────────────────────────────
def methods_page(recs) -> str:
    rows = "".join(f'<tr><td><span class="chip t{tnum(t)}">{t}</span></td><td>{esc(TIER_LABEL[t])}</td></tr>' for t in TIERS)
    srows = "".join(f'<tr><td class="mono">{k}</td><td>{esc(v)}</td></tr>' for k, v in SAFETY.items())
    body = f"""<div class="prose"><div class="kicker">Method</div><h1>How a compound is graded</h1>
<p class="lede">Every record answers three questions: what the human evidence shows, what the regulatory status is, and what is actually in the vial. The rules below are applied the same way to an approved drug and to a research chemical.</p>
<h2>Evidence tier (per claimed use)</h2>
<p>Each use the compound is <em>marketed or claimed</em> for is tiered separately, not only its approved use. A compound with three claimed uses shows three ladders.</p>
<table><thead><tr><th>Tier</th><th>Definition</th></tr></thead><tbody>{rows}</tbody></table>
<p>&ldquo;Adequately powered&rdquo; means the trial was designed and sized for the outcome reported. Tiers are checked by the build: an E1 claim with fewer than two human RCTs, or an E6 claim with any human trial, fails and is not published.</p>
<h2>Safety grade</h2>
<table><thead><tr><th>Grade</th><th>Definition</th></tr></thead><tbody>{srows}</tbody></table>
<p>A documented harm is listed with its citation, in the only red on the site. Absence of data is stated and never presented as safety.</p>
<h2>Class</h2>
<p><strong>A, Approved:</strong> marketing authorisation in the jurisdiction. <strong>B, Investigational:</strong> in active, sponsored clinical development and not approved there. <strong>C, Gray market:</strong> neither. Class is assigned per jurisdiction: one compound can be A in one country and C in another.</p>
<h2>Verification</h2>
<ul>
<li>Every journal citation carries a DOI or PMID; a script resolves it against Crossref or PubMed and compares the title. A mismatch blocks publication.</li>
<li>Every NCT number is checked against the ClinicalTrials.gov API, title for title.</li>
<li>Every regulatory status cites a primary regulator source (FDA, EMA, MHRA, Health Canada, TGA, PMDA, NMPA, WADA), a verbatim quote and the date it was read. Where no source has been verified the table says so.</li>
<li>Registered-study counts come from the ClinicalTrials.gov API and are dated.</li>
<li>Editorial rules are enforced by a linter: no dose amounts, no administration language, no vendors or purchase language, no advice, no testimonials, no benefit verbs without a named model.</li>
</ul>
<p>Records are researched with AI assistance under a written <a href="{SRC}data/RESEARCH_PROTOCOL.md">protocol</a> and then machine-checked; every record names its reviewer and review date. The previous version of PeptideOS failed this standard, and was withdrawn (see the <a href="corrections.html">corrections log</a>).</p>
<h2>What this resource will not say</h2>
<p>No doses, no administration, no vendors, no advice: <a href="what-we-wont-tell-you.html">what we won&rsquo;t tell you, and why</a>.</p></div>"""
    return page(title="Evidence tier rubric and verification method | PeptideOS",
                desc="How PeptideOS grades human evidence (E1–E8), safety (S1–S5) and regulatory class, and how every citation and regulatory status is machine-checked.",
                path="methods.html", body=body, active="methods")


def wont_page() -> str:
    items = [
        ("Doses", "No dose amounts appear anywhere on this site, including the doses printed on approved labels. Approved drugs have a label and a prescriber; for everything else, a number on this page would be the first line of a usage guide.",
         "A dose table is the single line that turns an information resource into an instruction manual for unapproved drugs."),
        ("How to use it", "Nothing about reconstitution, injection, cycling, stacking, timing or storage.",
         "Usage guidance is the rest of the instruction manual."),
        ("Where to get it", "No vendor names, links, rankings or “reputable source” lists. Vendors will appear only as the subjects of published purity testing, with passes and failures.",
         "The existing peptide content ecosystem is paid for by sales. A resource that earns nothing when someone buys is the only kind that can be believed about whether the product works."),
        ("Whether you should take it", "No recommendations, no second-person advice, no testimonials or before-and-after stories.",
         "That decision belongs to a person and their clinician, with the evidence in front of them. Anecdote is not evidence, and it is the main form of marketing in this market."),
        ("That a mechanism means it works", "Mechanisms are described last on every page, in neutral language, with the model named (“in rats”, “in cultured cells”).",
         "A plausible mechanism reads like evidence to a non-specialist and costs nothing to assert."),
    ]
    rows = "".join(f'<h2>{esc(h)}</h2><p>{esc(a)}</p><p class="muted"><strong>Why:</strong> {esc(b)}</p>' for h, a, b in items)
    body = f"""<div class="prose"><div class="kicker">Editorial policy</div><h1>What we won&rsquo;t tell you</h1>
<p class="lede">PeptideOS answers three questions about each compound: what the human evidence shows, what its legal status is, and what is actually in the vial. It does not answer the questions below, on any page, in any format.</p>
{rows}
<h2>How this is enforced</h2>
<p>These rules are code, not intentions. The build runs a linter over every record and refuses to publish one that contains a dose amount, administration language, a vendor or purchase phrase, second-person advice, a testimonial, or a benefit claim without a named model. The rules and the linter are <a href="{REPO}/blob/main/scripts/peptideos_lib.py">public</a>.</p>
<p>If you need dosing information for an approved medicine, it is on the official label and comes from your prescriber or pharmacist.</p></div>"""
    return page(title="What we won’t tell you: no doses, no vendors, no advice | PeptideOS",
                desc="PeptideOS publishes no doses, no administration guidance, no vendors and no advice about any peptide. Why, and how the rule is enforced in code.",
                path="what-we-wont-tell-you.html", body=body, active="wont")


def purity_page() -> str:
    body = """<div class="prose"><div class="kicker">Purity programme &middot; not started</div><h1>What is actually in the vial?</h1>
<p class="lede">For a gray-market compound, the live question is often not what it does in a rat but what was sold. No published results exist here yet, and none will appear until the protocol below has had legal review.</p>
<h2>Planned design</h2>
<table><thead><tr><th>Element</th><th>Plan</th></tr></thead><tbody>
<tr><td>Procurement</td><td>Blinded retail purchase, documented chain of custody from purchase to laboratory.</td></tr>
<tr><td>Assay panel</td><td>Identity (LC-MS/MS), purity (HPLC), quantity against label claim, endotoxin (LAL), sterility; for lyophilised injectables, visible particulates and residual solvents.</td></tr>
<tr><td>Laboratory</td><td>Independent analytical laboratory with no commercial relationship to any vendor.</td></tr>
<tr><td>Publication</td><td>Full methods and full results, vendor-named, passes and failures alike, in a form a critic could replicate.</td></tr>
</tbody></table>
<h2>Status</h2>
<p>Not started. Purchasing unapproved drugs, even for analysis, raises legal questions that differ by jurisdiction, so counsel reviews the protocol before any procurement. This page will say when that has happened.</p>
<p>Purity results do not imply that a product is safe or effective to use. A pure compound with no human evidence is still a compound with no human evidence.</p></div>"""
    return page(title="Purity programme: independent testing of gray-market peptides | PeptideOS",
                desc="The PeptideOS purity programme plan: blinded procurement, LC-MS/MS identity, HPLC purity, endotoxin and sterility testing, vendor-named results. Not yet started.",
                path="purity.html", body=body, active="purity")


def coi_page() -> str:
    body = """<div class="prose"><div class="kicker">Governance</div><h1>Conflict of interest disclosure</h1>
<p class="lede">PeptideOS is published by the Open Source Medicine Foundation (OSMF). This page states who is responsible for it, how it is paid for and what it refuses.</p>
<h2>What PeptideOS refuses</h2>
<ul><li>Funding of any kind from peptide vendors, manufacturers, compounding pharmacies or supplement companies, including &ldquo;educational grants&rdquo;.</li>
<li>Advertising, sponsored content, affiliate links and referral fees.</li>
<li>Any arrangement that lets a funder see or change a record before publication.</li></ul>
<p>If any of this ever changes, this page changes first.</p>
<h2>Funding</h2>
<p>PeptideOS has no dedicated external funding. It is maintained as part of OSMF&rsquo;s open research work. Specific funding sources, if any are received, will be listed here with amounts and terms before the money is used.</p>
<p class="muted">An earlier version of this page listed grants and amounts that could not be substantiated. It was withdrawn on 2026-10-10; see the <a href="corrections.html">corrections log</a>.</p>
<h2>Responsibility</h2>
<p>Editorial responsibility rests with OSMF. Each compound record names its reviewer and review date. Records are researched with AI assistance under a written protocol and machine-checked against Crossref, ClinicalTrials.gov and primary regulator sources before publication.</p>
<h2>Related work</h2>
<p>OSMF also runs clinical research of its own. If OSMF ever studies a compound listed here, the compound page will say so at the top.</p>
<h2>Contact</h2>
<p><a href="mailto:contact@opensourcemed.info">contact@opensourcemed.info</a></p></div>"""
    return page(title="Conflict of interest disclosure | PeptideOS",
                desc="Who publishes PeptideOS, how it is funded, and what it refuses: no vendor, manufacturer or supplement money, no ads, no affiliate links.",
                path="coi-disclosure.html", body=body)


CORRECTIONS = [
    ("2026-12-21", "Contradictory safety statement removed from seven compound pages",
     "The pages for afamelanotide, bremelanotide, cagrilintide, mazdutide, retatrutide, setmelanotide and survodutide "
     "said \u201cThere are no adequate human safety data\u201d next to safety grade S2 (substantial controlled-trial safety data). "
     "Each of these records cites controlled-trial or prescribing-information safety data, so the statement contradicted "
     "the grade and has been removed. The safety grades, the recorded safety signals and their citations are unchanged. "
     "The limits of the evidence, such as long-term safety, are still listed under "
     "\u201cWhat is unknown\u201d on each page. The build now rejects a record graded S1 or S2 that carries this statement."),
    ("2026-10-10", "Previous compound content and funding disclosure withdrawn",
     "An audit found that the first version of PeptideOS cited DOIs and ClinicalTrials.gov numbers that did not correspond to the claimed papers or trials: of 26 DOIs checked, 18 did not resolve and 7 of the 8 that did pointed to unrelated papers; all 5 NCT numbers checked were wrong. The conflict-of-interest page listed grants and amounts that could not be substantiated. All of that content has been withdrawn. Every record now published was rebuilt from scratch under a written protocol and passes automated checks: titles matched against Crossref and ClinicalTrials.gov, and regulatory statuses quoted from primary regulator pages with retrieval dates. Dose amounts, including label doses, are no longer shown anywhere."),
    ("2026-07-13", "Initial launch", "First build of PeptideOS governance pages, schema and lint rules."),
]


def corrections_page() -> str:
    items = "".join(f'<li><time datetime="{d}">{d}</time><h3>{esc(h)}</h3><p>{esc(t)}</p></li>' for d, h, t in CORRECTIONS)
    body = f"""<div class="prose"><div class="kicker">Governance</div><h1>Corrections log</h1>
<p class="lede">Every substantive correction is recorded here, newest first. Earlier versions of every page remain in the <a href="{REPO}/commits/main/peptideos">public history</a>.</p>
<ul class="log">{items}</ul>
<h2>Report an error</h2>
<p>Email <a href="mailto:contact@opensourcemed.info?subject=PeptideOS%20correction">contact@opensourcemed.info</a> or <a href="{REPO}/issues">open an issue</a>. Factual errors (a wrong source, a wrong tier, a wrong status) are fixed first.</p></div>"""
    return page(title="Corrections log | PeptideOS",
                desc="Public log of corrections to PeptideOS, including the October 2026 withdrawal of unverifiable citations and funding claims.",
                path="corrections.html", body=body)


# ── open data ────────────────────────────────────────────────────────────
def export(recs: list[dict]) -> None:
    out = PEP / "data"
    clean = [{k: v for k, v in r.items() if not k.startswith("_")} for r in recs]
    payload = {"name": "PeptideOS", "license": "CC-BY-4.0", "generated": TODAY, "publisher": "Open Source Medicine Foundation",
               "tiers": TIER_LABEL, "safety_grades": SAFETY, "classes": CLASSES, "compounds": clean}
    (out / "peptideos.json").write_text(json.dumps(payload, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["slug", "name", "indication", "tier", "human_rcts", "human_trials_any", "safety_grade", *[f"class_{j}" for j in JURIS],
                "wada_status", "last_reviewed"])
    for r in recs:
        for e in r["evidence"]:
            w.writerow([r["slug"], display_name(r), e["indication"], e["tier"], e.get("human_rcts", 0), e.get("human_trials_any", 0),
                        r["safety"]["grade"], *[r["class_by_jurisdiction"].get(j) or "" for j in JURIS],
                        (r.get("sport") or {}).get("wada_status", ""), r["last_reviewed"]])
    (out / "peptideos.csv").write_text(buf.getvalue(), encoding="utf-8")


def data_page(recs) -> str:
    body = f"""<div class="prose"><div class="kicker">Open data</div><h1>Download the dataset</h1>
<p class="lede">Every record behind these pages, under <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Cite as: Open Source Medicine Foundation, <em>PeptideOS evidence and regulatory map</em>, {TODAY[:7]}.</p>
<div class="dl"><a href="data/peptideos.json">peptideos.json</a><a href="data/peptideos.csv">peptideos.csv (one row per use)</a><a href="{REPO}/tree/main/peptideos/data/compounds">YAML sources on GitHub</a></div>
<p>The JSON holds the complete records: names, sequence, class by jurisdiction, evidence by indication with citations, safety signals, regulatory statuses with source URLs, verbatim quotes and retrieval dates, and documented unknowns. {len(recs)} compounds as of {TODAY}.</p>
<p>Institutions that want a maintained feed or a licence on other terms can write to <a href="mailto:contact@opensourcemed.info">contact@opensourcemed.info</a>.</p></div>"""
    return page(title="Open data: PeptideOS dataset (JSON, CSV, CC BY) | PeptideOS",
                desc="Download PeptideOS as JSON or CSV under CC BY 4.0: evidence tiers, regulatory status with primary-source quotes and safety grades for therapeutic peptides.",
                path="data.html", body=body, active="data")


# ── checks on output ─────────────────────────────────────────────────────
def source_check_errors(recs) -> list[str]:
    if not CHECK.exists():
        return []
    chk = json.loads(CHECK.read_text(encoding="utf-8"))
    live = {r["slug"] for r in recs}
    return [f"source-check: {f['slug']}: {f['what']}" for f in chk.get("failures", []) if f.get("slug") in live]


def css_signal_lint() -> list[str]:
    errs = []
    css = (PEP / "assets" / "peptideos.css").read_text(encoding="utf-8")
    for m in re.finditer(r"([^{}]+)\{([^}]*var\(--signal\)[^}]*)\}", css):
        sel = m.group(1).strip()
        if not all(re.match(r"\.signal", s.strip()) for s in sel.split(",")):
            errs.append(f"peptideos.css: --signal used outside .signal rules: {sel}")
    return errs


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def copy_errors(rendered: dict[str, str], recs: list[dict]) -> tuple[list[str], list[str]]:
    """Checks on generated copy, not records: one title/description/H1 each, unique titles and descriptions,
    self-canonical, JSON-LD that parses with the required types, FAQ JSON-LD equal to the visible FAQ, and
    no dose, administration, vendor or purchase wording in titles, metas, H1s, FAQs or the new view pages."""
    errs, warns = [], []
    slugs = {r["slug"] for r in recs}
    for r in recs:
        if r["slug"] in SEARCH_NAME:
            names = [x.lower() for x in all_names(r)]
            for part in re.split(r"\s*\(\s*|\s*\)\s*", SEARCH_NAME[r["slug"]]):
                if part and not any(part.lower() in x for x in names):
                    errs.append(f"SEARCH_NAME[{r['slug']}]: '{part}' is not one of the record's names")
    for a, b in PAIRS:
        if a not in slugs or b not in slugs or a >= b:
            errs.append(f"PAIRS: ({a}, {b}) must be two record slugs in alphabetical order")
    seen_t: dict[str, str] = {}
    seen_d: dict[str, str] = {}
    for path, doc in rendered.items():
        titles = re.findall(r"<title>(.*?)</title>", doc, re.S)
        descs = re.findall(r'<meta name="description" content="([^"]*)">', doc)
        h1s = re.findall(r"<h1\b[^>]*>(.*?)</h1>", doc, re.S)
        canon = re.findall(r'<link rel="canonical" href="([^"]+)">', doc)
        want = SITE + (path[:-10] if path.endswith("index.html") else path)
        if len(titles) != 1 or len(descs) != 1 or len(h1s) != 1 or canon != [want]:
            errs.append(f"{path}: needs exactly one title, description, H1 and a self-canonical")
            continue
        t, d, h1 = _text(titles[0]), html_lib.unescape(descs[0]), _text(h1s[0])
        new_view = path.startswith(("compounds/", "compare/")) or path in ("regulatory-status.html", "index.html")
        (errs if new_view else warns).extend(
            ([f"{path}: title over 70 characters ({len(t)}): {t}"] if len(t) > 70 else []) +
            ([f"{path}: description over 160 characters ({len(d)})"] if len(d) > 160 else []))
        if TITLE_MAX < len(t) <= 70: warns.append(f"{path}: title {len(t)} characters: {t}")
        if t in seen_t: errs.append(f"{path}: title duplicates {seen_t[t]}")
        if d in seen_d: errs.append(f"{path}: description duplicates {seen_d[d]}")
        seen_t[t], seen_d[d] = path, path
        checked = [("title", t), ("description", d), ("h1", h1)] if new_view else []
        lds = []
        for blob in re.findall(r'<script type="application/ld\+json">(.*?)</script>', doc, re.S):
            try:
                lds.append(json.loads(blob))
            except ValueError as ex:
                errs.append(f"{path}: JSON-LD does not parse: {ex}")
        types = {x.get("@type") for x in lds}
        need = ({"MedicalWebPage", "BreadcrumbList", "FAQPage"} if path.startswith("compounds/") else
                {"WebPage", "BreadcrumbList", "ItemList"} if path.startswith("compare/") and path != "compare/index.html" else
                {"Dataset", "BreadcrumbList"} if path == "regulatory-status.html" else set())
        if need - types:
            errs.append(f"{path}: JSON-LD missing {sorted(need - types)}")
        faq = next((x for x in lds if x.get("@type") == "FAQPage"), None)
        if faq:
            m = re.search(r'<div class="faq">(.*?)</div>', doc, re.S)
            vis = re.findall(r"<h3>(.*?)</h3><p>(.*?)</p>", m.group(1) if m else "", re.S)
            ld_qa = [(q["name"], q["acceptedAnswer"]["text"]) for q in faq["mainEntity"]]
            if [(_text(q), _text(a)) for q, a in vis] != [(re.sub(r"\s+", " ", q).strip(), re.sub(r"\s+", " ", a).strip()) for q, a in ld_qa]:
                errs.append(f"{path}: FAQ JSON-LD text differs from the visible FAQ")
            for q, a in ld_qa:
                checked += [("FAQ question", q), ("FAQ answer", a)]
        if path.startswith("compare/") or path == "regulatory-status.html":
            main = re.search(r'<main id="main">(.*?)</main>', doc, re.S)
            checked.append(("page text", _text(main.group(1)) if main else ""))
        for where, txt in checked:
            m = BANNED_COPY.search(txt)
            if m:
                errs.append(f"{path}: {where}: banned word '{m.group(0)}'")
            if where in ("title", "description", "h1", "FAQ question"):
                errs.extend(f"{path}: {where}: {e}" for e in lint_text(where, txt))
    return errs, warns


def render_all(recs: list[dict], refresh: bool) -> dict[str, str]:
    PAIR_NAMES.clear()
    PAIR_NAMES.update({r["slug"]: display_name(r) for r in recs})
    by_slug = {r["slug"]: r for r in recs}
    slugs = frozenset(by_slug)
    out = {f"compounds/{r['slug']}.html": compound_page(r, trial_counts(r, refresh), len(recs), slugs) for r in recs}
    pairs = [(by_slug[a], by_slug[b]) for a, b in PAIRS if a in slugs and b in slugs]
    for a, b in pairs:
        out[f"compare/{pair_slug(a['slug'], b['slug'])}.html"] = compare_page(a, b)
    out["compare/index.html"] = compare_index(pairs)
    out.update({"index.html": index_page(recs), "regulatory-status.html": regulatory_page(recs), "methods.html": methods_page(recs),
                "what-we-wont-tell-you.html": wont_page(), "purity.html": purity_page(), "coi-disclosure.html": coi_page(),
                "corrections.html": corrections_page(), "data.html": data_page(recs)})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh-trials", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    recs, errs = load_all()
    errs += css_signal_lint() + source_check_errors(recs)
    if errs:
        print(f"PeptideOS: {len(errs)} problem(s); nothing written.", file=sys.stderr)
        for e in errs:
            print("  " + e, file=sys.stderr)
        return 1
    print(f"PeptideOS: {len(recs)} records valid and lint-clean.")
    rendered = render_all(recs, a.refresh_trials and not a.check)
    cerrs, warns = copy_errors(rendered, recs)
    for w in warns:
        print("  note: " + w)
    if cerrs:
        print(f"PeptideOS: {len(cerrs)} problem(s) in generated copy; nothing written.", file=sys.stderr)
        for e in cerrs:
            print("  " + e, file=sys.stderr)
        return 1
    print(f"PeptideOS: {len(rendered)} generated pages pass the copy checks.")
    if a.check:
        return 0
    for sub in ("compounds", "compare"):
        (PEP / sub).mkdir(exist_ok=True)
        keep = {p.split("/", 1)[1] for p in rendered if p.startswith(sub + "/")}
        for old in (PEP / sub).glob("*.html"):
            if old.name not in keep:
                old.unlink()
    for path, html_ in rendered.items():
        (PEP / path).write_text(html_, encoding="utf-8")
    export(recs)
    n_comp = sum(p.startswith("compounds/") for p in rendered)
    print(f"Wrote {n_comp} compound pages and {len(rendered) - n_comp} other pages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
