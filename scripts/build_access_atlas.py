#!/usr/bin/env python3
"""Medical Freedom Map: access by procedure and by jurisdiction (static pages under access/).

Reads data/med-freedom/access-public.json (the verified export of med-freedom-map) and writes
  access/index.html                      finder: every procedure, filterable, with access counts
  access/<procedure>.html                one page per procedure: every jurisdiction, by access tier
  access/in/<jurisdiction>.html          one page per jurisdiction: every procedure, by access tier

Only what the export holds is shown. Fields the October 2026 verification pass could not source are
null in the export and are left out here; a record whose legal status could not be sourced is
listed as "No source found", never guessed. Each status is shown with the source quotes that
support it. No cost figures are shown (the export removed unsourced costs, leaving too few).

Built on scripts/osmf_site.page(); apply_osmf_ui.py adds the shared header and footer.
    python scripts/build_access_atlas.py
"""
from __future__ import annotations

import collections
import datetime as dt
import html as htmllib
import json
import re
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import osmf_site as o  # noqa: E402

ROOT = SCRIPTS.parent
DATA = ROOT / "data" / "med-freedom" / "access-public.json"
VERIFY = ROOT / "med-freedom-map" / "data" / "verification"
OUT = ROOT / "access"
SITE = o.SITE
esc = o.esc

TIERS = [
    ("available", "Available", "Legal to get: approved, off-label, through a licensed programme, or permitted without regulation",
     ["FULLY_APPROVED", "APPROVED_ON_LABEL", "APPROVED_OFF_LABEL", "REGULATED_THERAPY", "UNREGULATED_PERMITTED"]),
    ("special", "Special access only", "Trials, expanded access, Right to Try, doctor's discretion or decriminalised possession",
     ["PERMITTED_EXPANDED_ACCESS", "RIGHT_TO_TRY", "CLINICAL_TRIAL_ONLY", "PHYSICIAN_DISCRETION_GRAY",
      "DECRIMINALIZED", "DECRIMINALIZED_NO_SUPPLY"]),
    ("blocked", "Not available", "Prohibited or not authorised", ["PROHIBITED", "NOT_AUTHORISED"]),
    ("unknown", "No source found", "The verification pass found no source for the legal status", ["UNKNOWN"]),
]
TIER_OF = {s: t[0] for t in TIERS for s in t[3]}
TIER_NAME = {t[0]: t[1] for t in TIERS}

STATUS = {
    "FULLY_APPROVED": "Approved", "APPROVED_ON_LABEL": "Approved for this use",
    "APPROVED_OFF_LABEL": "Off-label use allowed", "REGULATED_THERAPY": "Legal, licensed programme",
    "UNREGULATED_PERMITTED": "Legal, unregulated", "PERMITTED_EXPANDED_ACCESS": "Expanded access",
    "RIGHT_TO_TRY": "Right to Try", "CLINICAL_TRIAL_ONLY": "Clinical trials only",
    "PHYSICIAN_DISCRETION_GRAY": "Grey area: doctor's discretion", "DECRIMINALIZED": "Decriminalised",
    "DECRIMINALIZED_NO_SUPPLY": "Decriminalised, no legal supply", "PROHIBITED": "Prohibited",
    "NOT_AUTHORISED": "Not authorised", "UNKNOWN": "No source found",
}
PATHWAY = {
    "STANDARD_PRESCRIPTION": "Standard prescription", "OFF_LABEL_PRESCRIPTION": "Off-label prescription",
    "LICENSED_PROVIDER_REGIME": "Licensed provider", "CLINICAL_TRIAL_ENROLLMENT": "Clinical trial enrolment",
    "EXPANDED_ACCESS": "Expanded access programme", "COMPOUNDING": "Compounding pharmacy",
    "MEDICAL_TOURISM_CASH": "Cash-pay clinic", "NONE": "No legal route",
}
MODALITY = {
    "REPURPOSED": "Repurposed drugs", "PSYCHEDELICS": "Psychedelics", "PEPTIDE": "Peptides",
    "STEM_CELL": "Stem cells", "REPRODUCTIVE": "Reproductive", "ONCOLOGY": "Oncology",
    "CELLULAR": "Cell therapy", "GENE_THERAPY": "Gene therapy", "ASSISTED_DYING": "Assisted dying",
    "PHYTOCANNABINOID": "Cannabinoids",
}
JTYPE = {"COUNTRY": "Country", "US_STATE": "US state", "FEDERAL": "US federal", "ZEDE": "Special economic zone"}
SUPPORTS = {
    "legal_status": "legal status", "access_pathway": "access route", "regulatory_authority": "regulator",
    "legal_basis": "legal basis", "eligibility_requirements": "eligibility", "provider_requirements": "provider rules",
    "oversight_quality": "oversight", "risk_notes": "risks", "residency_travel_notes": "travel and residency",
    "arbitrage_summary": "summary", "access_pathway_details": "route details", "cost_notes": "cost",
}
DETAIL_FIELDS = [
    ("access_pathway_details", "How access works"), ("eligibility_requirements", "Who is eligible"),
    ("provider_requirements", "Provider rules"), ("residency_travel_notes", "Travel and residency"),
    ("risk_notes", "Risks and caveats"), ("legal_basis", "Legal basis"), ("regulatory_authority", "Regulator"),
]

CSS = """
.ax-numbers{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:10px 0 28px}
.ax-numbers div{background:#f6f7fb;border:1px solid rgba(14,20,68,.09);border-radius:14px;padding:14px 16px}
.ax-numbers b{display:block;font-size:1.55rem;font-weight:800;color:#0e1444;letter-spacing:-.02em;line-height:1.1}
.ax-numbers span{font-size:.84rem;color:#525a73}
.ax-tier{display:inline-flex;align-items:center;gap:6px;font-size:.78rem;font-weight:700;border-radius:999px;padding:3px 10px;white-space:nowrap}
.ax-t-available{background:#dcfce7;color:#14532d}.ax-t-special{background:#fef3c7;color:#78350f}
.ax-t-blocked{background:#fee2e2;color:#7f1d1d}.ax-t-unknown{background:#eef0f5;color:#3f4660}
.ax-bar{display:flex;height:8px;border-radius:999px;overflow:hidden;background:#eef0f5;margin:8px 0 6px}
.ax-bar i{display:block;height:100%}.ax-bar .available{background:#16a34a}.ax-bar .special{background:#d97706}
.ax-bar .blocked{background:#dc2626}.ax-bar .unknown{background:#c3c8d6}
.ax-legend{display:flex;flex-wrap:wrap;gap:8px 14px;font-size:.84rem;color:#3f4660;margin:6px 0 18px}
.ax-legend span::before{content:"";display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px;background:var(--c)}
.ax-controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:8px 0 16px}
.ax-controls input[type=search]{flex:1 1 260px;min-width:0;font:inherit;font-size:15px;padding:10px 14px;border:1px solid #d5d9ea;border-radius:12px}
.ax-chips{display:flex;flex-wrap:wrap;gap:6px}
.ax-chips button{font:inherit;font-size:.84rem;font-weight:600;border:1px solid #d5d9ea;background:#fff;color:#2a3160;border-radius:999px;padding:6px 12px;cursor:pointer;min-height:36px}
.ax-chips button[aria-pressed=true]{background:#0e1444;border-color:#0e1444;color:#fff}
.ax-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px;margin:0 0 30px}
.ax-card{display:block;border:1px solid rgba(14,20,68,.1);border-radius:14px;padding:14px 16px;background:#fff;color:inherit;text-decoration:none}
.ax-card:hover{border-color:#8090ea;box-shadow:0 6px 20px rgba(14,20,68,.07)}
.ax-card[hidden]{display:none}
.ax-card strong{display:block;color:#0e1444;font-size:1rem;line-height:1.35}
.ax-card small{display:block;color:#525a73;font-size:.8rem;margin-top:2px}
.ax-card em{font-style:normal;font-size:.82rem;color:#3f4660}
.ax-empty{color:#525a73;font-style:italic}
.ax-group{margin:26px 0 8px}
.ax-group h2{display:flex;align-items:center;gap:10px;font-size:1.2rem;margin:0 0 4px}
.ax-group > p{margin:0 0 12px;color:#525a73;font-size:.92rem}
.ax-rec{border:1px solid rgba(14,20,68,.1);border-radius:14px;margin:0 0 10px;background:#fff}
.ax-rec > summary{list-style:none;cursor:pointer;padding:14px 16px;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 14px;align-items:start}
.ax-rec > summary::-webkit-details-marker{display:none}
.ax-rec > summary b{color:#0e1444;font-size:1rem}
.ax-rec > summary .ax-sum{grid-column:1 / -1;color:#3f4660;font-size:.92rem;line-height:1.55}
.ax-rec > summary .ax-more{grid-column:1 / -1;font-size:.82rem;font-weight:600;color:#2f45c4}
.ax-rec[open] > summary .ax-more{display:none}
.ax-body{padding:0 16px 14px;border-top:1px solid #eef0f5}
.ax-body dl{display:grid;grid-template-columns:170px minmax(0,1fr);gap:8px 16px;margin:14px 0}
.ax-body dt{font-weight:700;color:#2a3160;font-size:.86rem}.ax-body dd{margin:0;font-size:.92rem;line-height:1.55}
.ax-src{margin:12px 0 0;padding:0;list-style:none;display:grid;gap:8px}
.ax-src li{background:#f6f7fb;border-radius:10px;padding:10px 12px;font-size:.88rem;line-height:1.5}
.ax-src q{display:block;color:#2a3160;margin:4px 0}
.ax-src small{color:#525a73}
.ax-unknown{columns:3 220px;font-size:.9rem;padding-left:18px}
.ax-tbl{width:100%;border-collapse:collapse;font-size:.92rem}
.ax-tbl th,.ax-tbl td{text-align:left;padding:9px 10px;border-bottom:1px solid #eef0f5;vertical-align:top}
.ax-tbl th{font-size:.76rem;letter-spacing:.06em;text-transform:uppercase;color:#525a73}
.ax-links{display:flex;flex-wrap:wrap;gap:8px;margin:4px 0 22px}
.ax-links a{font-size:.88rem;font-weight:600;border:1px solid #d5d9ea;border-radius:999px;padding:7px 13px;text-decoration:none;color:#2a3160;background:#fff}
.ax-ledger{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin:8px 0 24px}
.ax-ledger div{border:1px solid rgba(14,20,68,.09);border-radius:12px;padding:12px 14px;font-size:.9rem}
.ax-ledger b{display:block;font-size:1.2rem;color:#0e1444}
@media (max-width:640px){.ax-body dl{grid-template-columns:1fr;gap:2px}.ax-body dt{margin-top:8px}.ax-rec > summary{grid-template-columns:1fr}}
"""


def slug(s: str) -> str:
    s = htmllib.unescape(s).lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", "-", s.encode("ascii", "ignore").decode())
    return s.strip("-")[:80] or "item"


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def tier_badge(status: str) -> str:
    t = TIER_OF.get(status, "unknown")
    return f'<span class="ax-tier ax-t-{t}">{esc(STATUS.get(status, status.title()))}</span>'


def bar(counts: dict, total: int) -> str:
    if not total:
        return ""
    parts = "".join(f'<i class="{k}" style="width:{counts.get(k, 0) * 100 / total:.2f}%"></i>' for k, *_ in TIERS)
    label = ", ".join(f"{counts.get(k, 0)} {TIER_NAME[k].lower()}" for k, *_ in TIERS)
    return f'<div class="ax-bar" role="img" aria-label="{esc(label)}">{parts}</div>'


LEGEND = ('<div class="ax-legend">' + "".join(
    f'<span style="--c:{c}">{n}</span>' for n, c in
    (("Available", "#16a34a"), ("Special access only", "#d97706"), ("Not available", "#dc2626"), ("No source found", "#c3c8d6"))) + "</div>")


def sources_html(sources: list) -> str:
    if not sources:
        return '<p class="ax-empty">No source quote is attached to this record.</p>'
    items = []
    for s in sources:
        url, title = s.get("url") or "", s.get("title") or s.get("url") or "Source"
        sup = ", ".join(SUPPORTS.get(x, x.replace("_", " ")) for x in (s.get("supports") or []))
        quote = f'<q>{esc(s["quote"])}</q>' if s.get("quote") else ""
        link = f'<a href="{esc(url)}" rel="noopener">{esc(title)}</a>' if url.startswith("http") else esc(title)
        items.append(f"<li>{link}{quote}" + (f"<small>Supports: {esc(sup)}</small>" if sup else "") + "</li>")
    return '<ul class="ax-src">' + "".join(items) + "</ul>"


def record_html(r: dict, heading: str, heading_href: str) -> str:
    summary = r.get("arbitrage_summary") or r.get("access_pathway_details") or ""
    path = PATHWAY.get(r.get("access_pathway") or "", "")
    dl = "".join(f"<dt>{lab}</dt><dd>{esc(r[k])}</dd>" for k, lab in DETAIL_FIELDS
                 if r.get(k) and not (k == "access_pathway_details" and r.get(k) == summary))
    if path:
        dl = f"<dt>Access route</dt><dd>{esc(path)}</dd>" + dl
    if r.get("last_verified"):
        dl += f"<dt>Last verified</dt><dd>{esc(r['last_verified'][:10])}</dd>"
    n = len(r.get("sources") or [])
    return (f'<details class="ax-rec" id="{esc(r["id"])}"><summary><b><a href="{heading_href}">{esc(heading)}</a></b>'
            f'{tier_badge(r["legal_status"])}'
            + (f'<span class="ax-sum">{esc(summary)}</span>' if summary else "")
            + f'<span class="ax-more">Details and {n} source{"" if n == 1 else "s"}</span></summary>'
            f'<div class="ax-body"><dl>{dl}</dl>{sources_html(r.get("sources") or [])}</div></details>')


def tiered(records: list, heading_of, href_of) -> str:
    by = collections.defaultdict(list)
    for r in records:
        by[TIER_OF.get(r["legal_status"], "unknown")].append(r)
    out = []
    for key, name, blurb, _ in TIERS:
        rs = sorted(by.get(key, []), key=heading_of)
        if not rs:
            continue
        if key == "unknown":
            lis = "".join(f'<li><a href="{href_of(r)}">{esc(heading_of(r))}</a></li>' for r in rs)
            out.append(f'<section class="ax-group"><h2><span class="ax-tier ax-t-unknown">{len(rs)}</span>{name}</h2>'
                       f'<p>{blurb}. These are listed so the gap is visible; they say nothing about whether access exists.</p>'
                       f'<ul class="ax-unknown">{lis}</ul></section>')
        else:
            out.append(f'<section class="ax-group"><h2><span class="ax-tier ax-t-{key}">{len(rs)}</span>{name}</h2>'
                       f'<p>{blurb}.</p>' + "".join(record_html(r, heading_of(r), href_of(r)) for r in rs) + "</section>")
    return "".join(out)


def repurpos_index() -> dict:
    found = {}
    for p in sorted((ROOT / "disease-intelligence").glob("*.html")):
        text = p.read_text(encoding="utf-8", errors="replace")
        if 'http-equiv="refresh"' in text[:3000]:
            continue  # redirect stubs (e.g. long-covid) forward to a different page; never link them
        m = re.search(r"<h1[^>]*>(.*?)</h1>", text, re.S)
        if m:
            title = re.sub(r"<[^>]+>", "", m.group(1)).strip()
            if title and title != "RepurpOS":
                found[norm(title)] = (title, f"/disease-intelligence/{p.name}")
                short = norm(re.sub(r"\(.*?\)", "", title))
                found.setdefault(short, (title, f"/disease-intelligence/{p.name}"))
    return found


# Condition names in the export that name the same condition as a RepurpOS page under another name.
# Reviewed by hand; only same-condition (or named-subtype) matches. Keys are norm()'d export names,
# values are disease-intelligence/ file stems.
ALIASES = {
    "treatment resistant depression": "major-depressive-disorder",
    "depression": "major-depressive-disorder",
    "bipolar depression": "bipolar-disorder",
    "generalized anxiety disorder": "anxiety",
    "cancer related anxiety": "anxiety",
    "illness related anxiety": "anxiety",
    "crohn s disease": "inflammatory-bowel-disease",
    "parkinson s disease": "parkinson-disease",
    "hemophilia b": "hemophilia",
    "chronic hepatitis b": "hepatitis-b-virus-infection",
    "chronic hepatitis c": "hepatitis-c",
    "diffuse large b cell lymphoma": "non-hodgkin-lymphoma",
    "nafld nash": "metabolic-dysfunction-associated-steatohepatitis",
    "chronic lyme off label": "lyme-disease",
}


def resolve(disease: str, rp: dict):
    """(title, href) of the RepurpOS page for an export condition name, or None."""
    hit = rp.get(norm(disease)) or rp.get(norm(re.sub(r"\(.*?\)", "", disease)))
    if hit:
        return hit
    stem = ALIASES.get(norm(disease))
    if stem:
        for t, h in rp.values():
            if h == f"/disease-intelligence/{stem}.html":
                return (t, h)
    return None


ACCESS_START, ACCESS_END = "<!-- OSMF_ACCESS_START -->", "<!-- OSMF_ACCESS_END -->"
ACCESS_RE = re.compile(r"<!-- OSMF_ACCESS_START -->.*?<!-- OSMF_ACCESS_END -->(?:\n\n    )?", re.S)
TIER_COLOR = {"available": "#16a34a", "special": "#d97706", "blocked": "#dc2626", "unknown": "#c3c8d6"}
ACCESS_CSS = (
    "<style>.osmf-access .oa-row{padding:12px 0;border-top:1px solid var(--border,#e2e5ec)}"
    ".osmf-access .oa-row:first-of-type{border-top:0}"
    ".osmf-access .oa-name{font-weight:600;font-size:1rem}.osmf-access .oa-mod{color:var(--muted,#5b6275);font-size:.8rem;margin-left:6px}"
    ".osmf-access .oa-bar{display:flex;height:8px;border-radius:4px;overflow:hidden;margin:8px 0 6px;background:#c3c8d6}"
    ".osmf-access .oa-bar i{display:block;height:100%}"
    ".osmf-access .oa-n{font-size:.85rem;color:var(--muted,#5b6275);line-height:1.5}"
    ".osmf-access .oa-n b{color:var(--text,inherit)}"
    ".osmf-access .oa-links{display:flex;flex-wrap:wrap;gap:8px 18px;margin-top:14px;font-size:.9rem}"
    ".osmf-access .oa-links a{display:inline-flex;align-items:center;min-height:44px}"
    ".osmf-access .oa-name a{display:inline-block;padding:6px 0}</style>")


def access_section(title: str, items: list) -> str:
    """items: [(proc, counts, available_names, total, href)]"""
    rows = []
    for p, c, avail, total, href in items:
        bar_html = ""
        if total:
            bar_html = ('<div class="oa-bar" role="img" aria-label="' + esc(", ".join(
                f"{c.get(k, 0)} {TIER_NAME[k].lower()}" for k in TIER_COLOR)) + '">' + "".join(
                f'<i style="width:{c.get(k, 0) * 100 / total:.2f}%;background:{col}"></i>' for k, col in TIER_COLOR.items()) + "</div>")
        where = ""
        if avail:
            shown = ", ".join(avail[:8]) + (f" and {len(avail) - 8} more" if len(avail) > 8 else "")
            where = f"<br>Available in: {esc(shown)}"
        rows.append(
            f'<div class="oa-row"><span class="oa-name"><a href="{href}">{esc(p["name"])}</a></span>'
            f'<span class="oa-mod">{esc(MODALITY.get(p.get("modality"), p.get("modality") or ""))}</span>{bar_html}'
            f'<div class="oa-n"><b>{c.get("available", 0)}</b> available · <b>{c.get("special", 0)}</b> special access only · '
            f'<b>{c.get("blocked", 0)}</b> not available · <b>{c.get("unknown", 0)}</b> no source found, of {total} jurisdictions{where}</div></div>')
    n = len(items)
    return (f"{ACCESS_START}\n{ACCESS_CSS}"
            f'<section id="legal-access" class="overview-card osmf-access"><h2>Where treatments for {esc(title)} are legal</h2>'
            f'<p class="section-sub">{n} treatment{"" if n == 1 else "s"} used for this condition '
            f'{"is" if n == 1 else "are"} tracked in the Medical Freedom Map. Each status is legal status only, backed by an official source '
            'quoted word for word on the linked page; it says nothing about whether a treatment works or is safe.</p>'
            + "".join(rows)
            + '<div class="oa-links"><a href="/access/">All treatments by country</a><a href="/medical-freedom-map.html">Open the map</a>'
              '<a href="right-to-try.html">Right to Try compendium</a></div></section>\n' + ACCESS_END)


def inject_repurpos(sections: dict) -> int:
    """Write or remove the legal-access block on every RepurpOS condition page. sections: stem -> html."""
    changed = 0
    for page in sorted((ROOT / "disease-intelligence").glob("*.html")):
        text = page.read_text(encoding="utf-8")
        new = ACCESS_RE.sub("", text) if ACCESS_START in text else text
        block = sections.get(page.stem)
        if block:
            for marker in ('<section id="alterations"', '<h2 class="section-title"', "</main>"):
                i = new.find(marker)
                if i != -1:
                    new = new[:i] + block + "\n\n    " + new[i:]
                    break
        if new != text:
            page.write_text(new, encoding="utf-8")
            changed += 1
    return changed


CARD_RE = re.compile(r'(<a class="disease-card" href="([^"]+)"[^>]*>.*?)(<p class="date">)Updated [0-9-]+(</p>)', re.S)
CARD_BADGE_RE = re.compile(r'<p class="oa-card"[^>]*>.*?</p>\s*')


def refresh_repurpos_cards(counts: dict) -> bool:
    """RepurpOS index cards: date from each condition page's own 'Updated' line (the cards had kept
    the July build date), plus a legal-access note on conditions the access pages cover."""
    idx = ROOT / "disease-intelligence" / "index.html"
    text = idx.read_text(encoding="utf-8")
    new = CARD_BADGE_RE.sub("", text)

    def fix(m):
        head, href, date_open, date_close = m.group(1), m.group(2), m.group(3), m.group(4)
        page = ROOT / "disease-intelligence" / href
        when = None
        if page.exists():
            d = re.search(r"Updated (20\d\d-\d\d-\d\d)", page.read_text(encoding="utf-8", errors="replace"))
            when = d.group(1) if d else None
        old_date = re.search(r"Updated ([0-9-]+)", m.group(0)).group(1)
        n = counts.get(Path(href).stem)
        badge = (f'<p class="oa-card" style="margin:.35rem 0 0;font-size:.8rem;font-weight:600;color:#15803d">'
                 f'Legal access: {n} treatment{"" if n == 1 else "s"} tracked by country</p>\n          ') if n else ""
        return f"{head}{badge}{date_open}Updated {when or old_date}{date_close}"

    new = CARD_RE.sub(fix, new)
    if new != text:
        idx.write_text(new, encoding="utf-8")
        return True
    return False


DISCLAIMER = ('<p class="disclaimer"><strong>Informational only.</strong> Not medical, legal or travel advice. '
              'Laws and clinic practices change; check with counsel and the official sources linked on each record before acting.</p>')


def write(path: Path, html_text: str) -> int:
    # Always rewritten, like the other generators: apply_osmf_ui.py then adds the shared chrome, so a
    # rebuild with unchanged data ends byte-identical to the committed page.
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_text, encoding="utf-8")
    return 1


# Search-led titles for procedure pages people look up as "is X legal?". Each page shows the legal
# status of the procedure in every jurisdiction in the export (29 countries, 5 US states, US federal
# law and one special economic zone), so the title asks the question the page answers. Keys are the
# page slugs; a key that matches no page stops the build.
PROC_TITLES = {
    "dmt-n-n-dimethyltryptamine-assisted-therapy-for-depression": "Is DMT Legal? DMT-Assisted Therapy Status by Country",
    "ketamine-infusion-therapy-for-depression": "Is Ketamine Therapy Legal? Ketamine Infusion Access by Country",
    "mescaline-assisted-therapy-san-pedro-for-depression-addiction": "Is Mescaline Legal? Mescaline (San Pedro) Therapy by Country",
    "mdma-assisted-psychotherapy-for-ptsd": "Is MDMA Legal? MDMA-Assisted Therapy Status by Country",
    "ayahuasca-assisted-therapy-for-depression-addiction-spiritual-growth": "Is Ayahuasca Legal? Ayahuasca Therapy Status by Country",
    "ibogaine-treatment-for-opioid-substance-use-disorder": "Is Ibogaine Legal in the US? Ibogaine Access by Country",
    "psilocybin-assisted-psychotherapy-for-treatment-resistant-depression": "Psilocybin-Assisted Therapy: Where It Is Legal, by Country",
    "medical-assistance-in-dying-maid-assisted-death": "Where Is Euthanasia Legal? Assisted Dying Laws by Country",
}

# One searched question per page, answered by one jurisdiction's record: its status and its legal
# basis, both from the export, with a link to the full record and its sources further down.
# (anchor id, question, jurisdiction name as in the export, show the access-pathway text too)
# The access-pathway text is shown only where it names no provider or clinic (the Switzerland
# record's text names an organisation, so that box shows the legal basis alone).
PROC_QUESTIONS = {
    "medical-assistance-in-dying-maid-assisted-death": [("switzerland", "Is assisted dying legal in Switzerland?", "Switzerland", False)],
    "mesenchymal-stem-cell-msc-therapy-for-autoimmune-inflammatory-conditions": [("mexico", "Is MSC stem cell therapy legal in Mexico?", "Mexico", True)],
    "nad-iv-infusion-for-mitochondrial-health-longevity": [("fda-status", "Is NAD+ IV therapy FDA-approved?", "United States - Federal", True)],
}


def questions_html(pslug: str, rs: list, jurs: dict) -> str:
    out = []
    for anchor, question, jname, show_pathway in PROC_QUESTIONS.get(pslug, []):
        r = next((x for x in rs if jurs[x["jurisdiction_id"]]["name"] == jname), None)
        if r is None:
            raise SystemExit(f"PROC_QUESTIONS: no {jname!r} record on {pslug}")
        basis = r.get("legal_basis") or ""
        pathway = (r.get("access_pathway_details") or "") if show_pathway else ""
        n = len(r.get("sources") or [])
        out.append(f'<section class="ax-group" id="{esc(anchor)}"><h2>{esc(question)}</h2>'
                   f'<p>{tier_badge(r["legal_status"])} {esc(TIER_NAME[TIER_OF.get(r["legal_status"], "unknown")])}, '
                   f'according to the {esc(jname)} record.</p>'
                   + (f"<p><strong>Legal basis:</strong> {esc(basis)}</p>" if basis else "")
                   + (f"<p><strong>How access works:</strong> {esc(pathway)}</p>" if pathway else "")
                   + f'<p class="small"><a href="#{esc(r["id"])}">The full record and its {n} source{"" if n == 1 else "s"}</a></p></section>')
    return "".join(out)


def main() -> int:
    a = json.loads(DATA.read_text(encoding="utf-8"))
    procs = {p["id"]: p for p in a["procedures"]}
    jurs = {j["id"]: j for j in a["jurisdictions"]}
    recs = [r for r in a["access_records"] if r.get("status", "active") == "active"]
    p_slug = {pid: slug(p["name"]) for pid, p in procs.items()}
    j_slug = {jid: slug(j["name"]) for jid, j in jurs.items()}
    by_p, by_j = collections.defaultdict(list), collections.defaultdict(list)
    for r in recs:
        by_p[r["procedure_id"]].append(r)
        by_j[r["jurisdiction_id"]].append(r)
    rp = repurpos_index()
    generated = a.get("generated", "")[:10]
    asof = o.fmt_date(dt.date.fromisoformat(generated)) if generated else "date not recorded"
    quotes = {}
    try:
        quotes = json.loads((VERIFY / "quote-audit-summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    head = f"<style>{CSS}</style>"
    written = 0
    crumbs_root = [("Research Tracker", f"{SITE}/"), ("Medical Freedom Map", f"{SITE}/medical-freedom-map.html"),
                   ("Access by procedure", f"{SITE}/access/")]

    def counts_of(rs):
        c = collections.Counter(TIER_OF.get(r["legal_status"], "unknown") for r in rs)
        return c

    stale = (set(PROC_TITLES) | set(PROC_QUESTIONS)) - set(p_slug.values())
    if stale:
        raise SystemExit(f"PROC_TITLES/PROC_QUESTIONS name no procedure page: {sorted(stale)}")

    # ── procedure pages ──────────────────────────────────────────────────
    for pid, p in procs.items():
        rs = by_p.get(pid, [])
        c = counts_of(rs)
        url = f"{SITE}/access/{p_slug[pid]}.html"
        dis = p.get("diseases") or []
        rlinks = []
        for d in dis:
            hit = resolve(d, rp)
            if hit and hit[1] not in [x[1] for x in rlinks]:
                rlinks.append(hit)
        related = "".join(f'<a href="{h}">{esc(t)} in RepurpOS</a>' for t, h in rlinks)
        lede = esc(p.get("description") or "")
        avail = [jurs[r["jurisdiction_id"]]["name"] for r in rs if TIER_OF.get(r["legal_status"]) == "available"]
        desc = (f"Where {p['name']} is legally available, restricted or prohibited across {len(rs)} jurisdictions, "
                f"with the source for each status.")[:300]
        body = (f'<main id="main" class="wrap">{o.breadcrumb_html(crumbs_root + [(p["name"], url)])}'
                f'<p class="small">{esc(MODALITY.get(p.get("modality"), p.get("modality") or ""))}'
                + (f' · {esc(", ".join(dis[:4]))}' if dis else "") + "</p>"
                f'<h1>{esc(p["name"])}</h1>'
                + (f'<p class="lede">{lede}</p>' if lede else "")
                + f'<div class="ax-numbers"><div><b>{c["available"]}</b><span>jurisdictions where it is available</span></div>'
                f'<div><b>{c["special"]}</b><span>special access only</span></div>'
                f'<div><b>{c["blocked"]}</b><span>not available</span></div>'
                f'<div><b>{c["unknown"]}</b><span>no source found</span></div></div>'
                + bar(c, len(rs)) + LEGEND
                + (f'<div class="ax-links">{related}<a href="/medical-freedom-map.html">Open the map</a></div>' if related else
                   '<div class="ax-links"><a href="/medical-freedom-map.html">Open the map</a></div>')
                + DISCLAIMER
                + questions_html(p_slug[pid], rs, jurs)
                + tiered(rs, lambda r: jurs[r["jurisdiction_id"]]["name"],
                         lambda r: f'/access/in/{j_slug[r["jurisdiction_id"]]}.html')
                + f'<p class="small">Records verified in October 2026 against official sources; export of {esc(asof)}. '
                  f'<a href="/access/">All procedures</a> · <a href="/data/med-freedom/access-public.json">Download the data (JSON)</a></p>'
                + "</main>")
        jl = [o.breadcrumb_jsonld(crumbs_root + [(p["name"], url)]),
              {"@context": "https://schema.org", "@type": "WebPage", "name": p["name"], "url": url, "description": desc,
               "about": {"@type": "MedicalTherapy", "name": p["name"]},
               "isPartOf": {"@type": "Dataset", "name": "Medical Freedom Map access records", "url": f"{SITE}/access/"}}]
        written += write(OUT / f"{p_slug[pid]}.html", o.page(
            title=PROC_TITLES.get(p_slug[pid], f"Where is {p['name']} available? Access by country | Medical Freedom Map"),
            description=desc, canonical=url, body=body, jsonld=jl, extra_head=head, nav_active="/access/"))

    # ── jurisdiction pages ───────────────────────────────────────────────
    for jid, j in jurs.items():
        rs = by_j.get(jid, [])
        c = counts_of(rs)
        url = f"{SITE}/access/in/{j_slug[jid]}.html"
        crumbs = crumbs_root + [(j["name"], url)]
        notes = f'<p class="lede">{esc(j["general_notes"])}</p>' if j.get("general_notes") else ""
        desc = (f"Which of {len(rs)} tracked treatments are legal in {j['name']}: approvals, off-label use, "
                f"special access and prohibitions, each with its source.")[:300]
        body = (f'<main id="main" class="wrap">{o.breadcrumb_html(crumbs)}'
                f'<p class="small">{esc(JTYPE.get(j.get("type"), j.get("type") or ""))}</p><h1>Treatment access in {esc(j["name"])}</h1>{notes}'
                f'<div class="ax-numbers"><div><b>{c["available"]}</b><span>treatments available</span></div>'
                f'<div><b>{c["special"]}</b><span>special access only</span></div>'
                f'<div><b>{c["blocked"]}</b><span>not available</span></div>'
                f'<div><b>{c["unknown"]}</b><span>no source found</span></div></div>'
                + bar(c, len(rs)) + LEGEND + DISCLAIMER
                + tiered(rs, lambda r: procs[r["procedure_id"]]["name"], lambda r: f'/access/{p_slug[r["procedure_id"]]}.html')
                + f'<p class="small"><a href="/access/">All procedures</a> · <a href="/access/#jurisdictions">All jurisdictions</a> · '
                  f'<a href="/medical-freedom-map.html">Open the map</a></p></main>')
        jl = [o.breadcrumb_jsonld(crumbs),
              {"@context": "https://schema.org", "@type": "WebPage", "name": f"Treatment access in {j['name']}", "url": url,
               "description": desc, "about": {"@type": "Place", "name": j["name"]}}]
        written += write(OUT / "in" / f"{j_slug[jid]}.html", o.page(
            title=f"Treatment access in {j['name']}: what is legal | Medical Freedom Map",
            description=desc, canonical=url, body=body, jsonld=jl, extra_head=head, nav_active="/access/"))

    # ── index / finder ───────────────────────────────────────────────────
    total = collections.Counter(TIER_OF.get(r["legal_status"], "unknown") for r in recs)
    sourced = sum(1 for r in recs if r["legal_status"] != "UNKNOWN")
    mods = collections.Counter(p.get("modality") for p in procs.values())
    chips = '<button type="button" data-m="" aria-pressed="true">All</button>' + "".join(
        f'<button type="button" data-m="{esc(m)}" aria-pressed="false">{esc(MODALITY.get(m, m))} ({n})</button>'
        for m, n in mods.most_common())
    cards = []
    for pid, p in sorted(procs.items(), key=lambda kv: kv[1]["name"].lower()):
        rs = by_p.get(pid, [])
        c = counts_of(rs)
        search = norm(" ".join([p["name"], " ".join(p.get("diseases") or []), " ".join(p.get("therapeutic_areas") or []),
                                MODALITY.get(p.get("modality"), "")]))
        cards.append(f'<a class="ax-card" href="/access/{p_slug[pid]}.html" data-m="{esc(p.get("modality") or "")}" data-s="{esc(search)}">'
                     f'<strong>{esc(p["name"])}</strong><small>{esc(MODALITY.get(p.get("modality"), ""))}</small>'
                     f'{bar(c, len(rs))}<em>Available in {c["available"]} · special access {c["special"]} · '
                     f'not available {c["blocked"]}</em></a>')
    jrows = []
    for jid, j in sorted(jurs.items(), key=lambda kv: (kv[1].get("type") != "COUNTRY", kv[1]["name"])):
        c = counts_of(by_j.get(jid, []))
        jrows.append(f'<tr><td><a href="/access/in/{j_slug[jid]}.html">{esc(j["name"])}</a></td>'
                     f'<td>{esc(JTYPE.get(j.get("type"), ""))}</td><td>{c["available"]}</td><td>{c["special"]}</td>'
                     f'<td>{c["blocked"]}</td><td>{c["unknown"]}</td></tr>')
    ledger = ""
    if quotes:
        ledger = ('<h2 id="verification">How the records were checked</h2>'
                  '<p>Every field in every record was checked against official sources in October 2026. Fields no source supported '
                  'were removed, not kept as estimates; that is why most cost and oversight fields are empty.</p><div class="ax-ledger">'
                  f'<div><b>{o.fmt_int(quotes.get("confirmed_on_page", 0))} of {o.fmt_int(quotes.get("total_quotes", 0))}</b>source quotes found word for word on the cited page</div>'
                  f'<div><b>{o.fmt_int(sourced)} of {o.fmt_int(len(recs))}</b>records with a sourced legal status</div>'
                  f'<div><b>{o.fmt_int(quotes.get("discarded", 0))}</b>quotes discarded because the page did not support them</div></div>')
    url = f"{SITE}/access/"
    body = (f'<main id="main" class="wrap">{o.breadcrumb_html(crumbs_root)}'
            '<h1>Where can patients get it?</h1>'
            '<p class="lede">Legal access to repurposed drugs, psychedelics, peptides, cell and gene therapies and more, '
            f'compared across {len(jurs)} jurisdictions. Every status links to the source that supports it, quoted word for word. '
            'Where no source could be found we say so instead of guessing.</p>'
            f'<div class="ax-numbers"><div><b>{len(procs)}</b><span>treatments and procedures</span></div>'
            f'<div><b>{len(jurs)}</b><span>jurisdictions</span></div>'
            f'<div><b>{o.fmt_int(sourced)}</b><span>access records with a sourced status</span></div>'
            f'<div><b>{o.fmt_int(quotes.get("confirmed_on_page", 0)) if quotes else "—"}</b><span>source quotes checked on the page</span></div></div>'
            + bar(total, len(recs)) + LEGEND + DISCLAIMER
            + '<h2>Find a treatment</h2><div class="ax-controls"><input type="search" id="ax-q" placeholder="Search a treatment, condition or area, e.g. psilocybin, ALS, longevity" aria-label="Search treatments">'
            f'<div class="ax-chips" role="group" aria-label="Filter by type">{chips}</div></div>'
            f'<p class="small" id="ax-count" aria-live="polite">{len(procs)} treatments</p>'
            f'<div class="ax-cards" id="ax-cards">{"".join(cards)}</div>'
            '<h2 id="jurisdictions">By jurisdiction</h2><div class="tbl-wrap"><table class="ax-tbl"><thead><tr><th>Jurisdiction</th><th>Type</th>'
            '<th>Available</th><th>Special access</th><th>Not available</th><th>No source</th></tr></thead><tbody>'
            + "".join(jrows) + "</tbody></table></div>"
            + ledger
            + '<h2>What these pages do not tell you</h2><ul><li>Whether a treatment works or is safe for you. Status here is legal status only.</li>'
              '<li>Prices. Unsourced costs were removed in the verification pass.</li>'
              '<li>Anything after the verification date. Laws change; check the linked source before you travel or act.</li></ul>'
            f'<div class="ax-links"><a href="/medical-freedom-map.html">Open the interactive map</a><a href="/maps/index.html">US state law maps</a>'
            '<a href="/disease-intelligence/right-to-try.html">Right to Try compendium</a><a href="/data/med-freedom/access-public.json">Download the data (JSON)</a></div>'
            """<script>(function(){var q=document.getElementById('ax-q'),cards=[].slice.call(document.querySelectorAll('#ax-cards .ax-card')),
chips=[].slice.call(document.querySelectorAll('.ax-chips button')),count=document.getElementById('ax-count'),m='';
function run(){var t=(q.value||'').toLowerCase().replace(/[^a-z0-9]+/g,' ').trim(),n=0;cards.forEach(function(c){
var ok=(!m||c.dataset.m===m)&&(!t||c.dataset.s.indexOf(t)!==-1);c.hidden=!ok;if(ok)n++;});
count.textContent=n+(n===1?' treatment':' treatments');}
q.addEventListener('input',run);chips.forEach(function(b){b.addEventListener('click',function(){m=b.dataset.m;
chips.forEach(function(x){x.setAttribute('aria-pressed',x===b?'true':'false');});run();});});})();</script>"""
            + "</main>")
    jl = [o.breadcrumb_jsonld(crumbs_root),
          {"@context": "https://schema.org", "@type": "Dataset", "name": "Medical Freedom Map: treatment access by jurisdiction",
           "description": f"Legal status and access routes for {len(procs)} treatments across {len(jurs)} jurisdictions, each with quoted official sources.",
           "url": url, "license": "https://creativecommons.org/licenses/by/4.0/",
           "creator": {"@type": "Organization", "name": o.ORG_NAME, "url": "https://opensourcemed.info/"},
           "dateModified": generated or None,
           "distribution": [{"@type": "DataDownload", "encodingFormat": "application/json",
                             "contentUrl": f"{SITE}/data/med-freedom/access-public.json"}]}]
    written += write(OUT / "index.html", o.page(
        title="Where can patients get it? Treatment access by country | Medical Freedom Map",
        description=f"Legal access to {len(procs)} treatments, from psychedelics to gene therapy, across {len(jurs)} jurisdictions, each status with its quoted source.",
        canonical=url, body=body, jsonld=jl, extra_head=head, og_type="website", nav_active="/access/"))
    # ── RepurpOS condition pages: where the treatments used for each condition are legal ──
    per_cond = collections.defaultdict(list)
    for pid, p in procs.items():
        for d in p.get("diseases") or []:
            hit = resolve(d, rp)
            if hit and pid not in [x[0] for x in per_cond[hit[1]]]:
                per_cond[hit[1]].append((pid, hit[0]))
    sections = {}
    for href, plist in per_cond.items():
        items = []
        for pid, _ in plist:
            rs = by_p.get(pid, [])
            avail = sorted(jurs[r["jurisdiction_id"]]["name"] for r in rs if TIER_OF.get(r["legal_status"]) == "available")
            items.append((procs[pid], counts_of(rs), avail, len(rs), f"/access/{p_slug[pid]}.html"))
        items.sort(key=lambda it: (-it[1].get("available", 0), it[0]["name"].lower()))
        stem = href.rsplit("/", 1)[1][:-5]
        sections[stem] = access_section(re.sub(r"\s*\(.*?\)\s*$", "", plist[0][1]) or plist[0][1], items)
    touched = inject_repurpos(sections)
    refresh_repurpos_cards({href.rsplit('/', 1)[1][:-5]: len(pl) for href, pl in per_cond.items()})
    print(f"access atlas: {len(procs)} procedure pages, {len(jurs)} jurisdiction pages, index; {written} written; "
          f"legal-access section on {len(sections)} RepurpOS condition pages ({touched} changed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
