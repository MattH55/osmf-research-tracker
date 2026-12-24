#!/usr/bin/env python3
"""
Build the per-agent pages (agents/<slug>/index.html) and the agents/ hub.

Each page opens with an answer, rendered only from data (no free text):
  summary      conditions studied, trials and studies per condition, highest
               evidence level, last update
  studied for  condition -> trials -> studies -> designs recorded -> evidence
               level -> that condition's treatments-studied page
  trials       every registered trial linked to the agent
  studies      PubMed records (title, PMID) and PACVS evidence-map entries
               (condition, design, source link)
  related      agents sharing a condition and a mechanism-class tag

Left out on purpose:
  dosing        never rendered, even where the data has it
  mechanism     the data has no cited mechanism; "Proposed Mechanism" holds
                registry tags (enrollment, sponsor type)
  safety/notes  generic boilerplate, the same on every agent
  findings      evidence-map findings and therapy names carry doses

Evidence level is the aggregator's data-volume rule
(aggregate_therapeutic_agents.determine_evidence_level), applied per condition
to the full trial list. The data file keeps only 5 trials per agent, so its own
"Evidence Level" can be lower; the page shows the highest per-condition level.

Reads:
  data/therapeutic_agents.json            agents, conditions, PubMed studies
  data/vocab/agent-slugs.json             slug map
  data/vocab/agent-slugs-flagged.json     dosing artifacts to skip
  data/vocab/disease-slugs.yaml           disease-intelligence links
  clinical_trials/data/clinical_trials_current.json  (via load_trials)
  clinical_trials/PACVS_Evidence_Map.csv  designs and sources
  data/*.json                             PubMed records, for study conditions
  data/agent-audit.csv                    keeps flagged pages out of "related"

Writes:
  agents/<slug>/index.html, agents/index.html

The robots and canonical tags already on a page are kept (decisions applied by
scripts/audit_agents.py --apply); everything else in <head> is rebuilt.

Usage: python scripts/build_agent_pages.py [--dry-run] [--only SLUG ...]
Then:  python scripts/apply_osmf_ui.py --only agents/<slug>/index.html ...
       (the daily workflow runs apply_osmf_ui.py over every page anyway)
"""
import argparse
import csv
import html
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS_FILE = ROOT / "data" / "therapeutic_agents.json"
SLUGS_FILE = ROOT / "data" / "vocab" / "agent-slugs.json"
FLAGGED_FILE = ROOT / "data" / "vocab" / "agent-slugs-flagged.json"
DISEASE_SLUGS = ROOT / "data" / "vocab" / "disease-slugs.yaml"
EVIDENCE_MAP = ROOT / "clinical_trials" / "PACVS_Evidence_Map.csv"
AUDIT_FILE = ROOT / "data" / "agent-audit.csv"
AGENTS_DIR = ROOT / "agents"
INDEX_FILE = AGENTS_DIR / "index.html"
SITE = "https://research.opensourcemed.info"
ORG_ID = "https://opensourcemed.info/#org"

sys.path.insert(0, str(ROOT))
import yaml
import aggregate_therapeutic_agents as ag
from scripts.lib.thin_content_gate import gate as thin_gate

MIN_WORDS_AGENT = 200
STATUS_BANNER = "Investigational evidence summary. Not medical advice. Not endorsed by any health authority."
NON_TREATMENT_ISSUES = {"imaging_tracer", "schedule_or_dose_arm", "fragment", "comparator_arm",
                        "test_or_measurement", "no_data_record"}
LEVEL_ORDER = ["Theoretical", "Anecdotal", "Preliminary", "Moderate"]
NOT_MECHANISM = ("Enrollment", "Sponsor Type", "Unknown / General", "Repurposed Drug")
DOSE_RX = re.compile(r"\b\d+(\.\d+)?\s?(mg|mcg|µg|g|iu|ml|units?)\b|mg/kg", re.I)

OTHER_PV = next(k for k in ag.CONDITION_NORMALIZE_MAP if k.startswith("Other Post-Viral"))
CONDITION_LABEL = {OTHER_PV: "Other post-viral illness", "Unspecified / Overlap": "Post-viral, condition not specified"}
CONDITION_PAGE = {
    "Long COVID": "/therapeutic-agents-long-covid.html",
    "ME/CFS": "/therapeutic-agents-me-cfs.html",
    "MCAS": "/therapeutic-agents-mcas.html",
    "POTS": "/therapeutic-agents-pots.html",
    "PACVS": "/therapeutic-agents-pacvs.html",
}
# Agent and condition pairs people search for together (DataForSEO, US,
# Dec 2026), such as "midodrine for pots" and "ldn for long covid". A page's
# title names the condition only when its own "Studied for" table shows
# records for that condition; otherwise the standard title stays.
SEARCHED_CONDITION = {
    "ivabradine": "POTS",
    "midodrine": "POTS",
    "fludrocortisone": "POTS",
    "pyridostigmine": "POTS",
    "cromolyn-sodium": "MCAS",
    "ketotifen": "MCAS",
    "low-dose-naltrexone-ldn": "Long COVID",
    "metformin": "Long COVID",
    "paxlovid-nirmatrelvir-ritonavir": "Long COVID",
}
PHASE_RANK = {"PHASE4": 6, "PHASE3": 5, "PHASE2": 4, "PHASE1": 3, "EARLY_PHASE1": 2, "NA": 1}
PHASE_LABEL = {"PHASE4": "Phase 4", "PHASE3": "Phase 3", "PHASE2": "Phase 2", "PHASE1": "Phase 1",
               "EARLY_PHASE1": "Early phase 1", "NA": "No drug phase"}
STATUS_LABEL = {
    "RECRUITING": ("Recruiting", "ok"), "ENROLLING_BY_INVITATION": ("Enrolling by invitation", "ok"),
    "ACTIVE_NOT_RECRUITING": ("Active, not recruiting", "down"), "NOT_YET_RECRUITING": ("Not yet recruiting", "down"),
    "COMPLETED": ("Completed", ""), "UNKNOWN": ("Unknown status", "warn"),
    "TERMINATED": ("Terminated", "up"), "WITHDRAWN": ("Withdrawn", "up"), "SUSPENDED": ("Suspended", "up"),
}
STATUS_ORDER = ["RECRUITING", "ENROLLING_BY_INVITATION", "NOT_YET_RECRUITING", "ACTIVE_NOT_RECRUITING",
                "COMPLETED", "UNKNOWN", "SUSPENDED", "TERMINATED", "WITHDRAWN"]
SCHEMA_TYPE = {"Drug (Pharmaceutical)": "Drug", "Biologic / Immunotherapy": "Drug",
               "Supplement / Nutraceutical": "DietarySupplement", "Medical Device": "MedicalDevice",
               "Behavioral / Protocol / Exercise": "MedicalTherapy"}
PUBCHEM_TYPES = {"Drug (Pharmaceutical)", "Biologic / Immunotherapy", "Supplement / Nutraceutical"}

CSS = """<style>
/* Agent hub pages (Template C). Built on css/osmf-ui.css, which every page
   loads last via scripts/apply_osmf_ui.py; the fallbacks keep the page
   readable if that stylesheet is missing. */
:root{--ag-wrap:1200px;--ag-gutter:clamp(16px,3.2vw,32px)}
*{box-sizing:border-box}
body{margin:0;font:16px/1.6 var(--ui-font,'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif);background:#fff;color:var(--ui-text,#3d4466)}
.ag-wrap{max-width:var(--ag-wrap);margin:0 auto;padding:0 var(--ag-gutter)}
.ag-crumbs{padding:14px 0;border-bottom:1px solid var(--ui-line,#e6e8f2);background:#fff}
.ag-crumbs .ag-wrap{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px}
.ag-crumbs span[aria-hidden]{color:var(--ui-faint,#9aa0bd)}
.ag-crumbs [aria-current]{color:var(--ui-ink-2,#2a3160);font-weight:500}
.ag-hero{padding:56px 0 52px}
.ag-hero h1{font-size:clamp(32px,4.8vw,54px);margin:18px 0 10px;max-width:22ch;overflow-wrap:anywhere}
.ag-hero .ag-aka{margin:0 0 4px;font-size:15px}
.ag-hero .ag-lede{margin:0;font-size:clamp(15.5px,1.6vw,18px);line-height:1.65;max-width:62ch}
.ag-stats{display:flex;flex-wrap:wrap;gap:18px 48px;margin-top:30px;padding-top:24px;border-top:1px solid rgba(255,255,255,.12)}
.ag-stat{display:grid;gap:6px}
.ag-stat b{font-family:var(--ui-display,Georgia,serif);font-weight:500;font-size:clamp(26px,3vw,36px);letter-spacing:-.02em;line-height:1;color:#fff}
.ag-stat span{font-size:11.5px;font-weight:600;letter-spacing:.1em;text-transform:uppercase;color:rgba(214,219,245,.75)}
.ag-hero-links{display:flex;flex-wrap:wrap;gap:10px;margin-top:28px}
.ag-hero .ag-btn{display:inline-flex;align-items:center;gap:8px;padding:9px 16px;border-radius:999px;border:1px solid rgba(255,255,255,.24);color:#fff;font-size:14px;font-weight:600;text-decoration:none}
.ag-hero .ag-btn:hover{background:rgba(255,255,255,.08)}
.ag-main{padding:48px 0 8px}
.ag-layout{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:40px;align-items:start}
@media(max-width:960px){.ag-layout{grid-template-columns:minmax(0,1fr)}}
.ag-section{margin:0 0 48px}
.ag-section:last-child{margin-bottom:0}
.ag-section h2{font-size:22px;font-weight:700;letter-spacing:-.015em;color:var(--ui-ink,#0e1444);margin:0 0 6px}
.ag-section .ag-sub{margin:0 0 18px;font-size:14px;color:var(--ui-muted,#6b7194)}
.ag-facts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin:18px 0 0}
@media(max-width:640px){.ag-facts{grid-template-columns:minmax(0,1fr)}}
.ag-fact{background:#fff;border:1px solid var(--ui-line,#e6e8f2);border-radius:var(--ui-radius,14px);box-shadow:var(--ui-shadow-1);padding:18px 20px;margin:0}
.ag-fact--wide{grid-column:1/-1}
.ag-fact dt{font-size:11.5px;font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:var(--ui-muted,#6b7194);margin:0 0 8px}
.ag-fact dd{margin:0;font-size:15px;line-height:1.65;color:var(--ui-ink-2,#2a3160);overflow-wrap:anywhere}
.ag-level{display:inline-flex;align-items:center;gap:8px;font-weight:650}
.ag-level::before{content:"";width:8px;height:8px;border-radius:50%;background:currentColor}
.ag-level--moderate{color:var(--ui-ok,#047857)}
.ag-level--preliminary{color:var(--ui-warn,#a16207)}
.ag-level--anecdotal{color:var(--ui-up,#c2410c)}
.ag-note{margin-top:14px}
.ag-table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;border:1px solid var(--ui-line,#e6e8f2);border-radius:var(--ui-radius,14px);box-shadow:var(--ui-shadow-1);background:#fff}
.ag-table{width:100%;min-width:560px;border-collapse:collapse;font-size:14px}
.ag-table th{text-align:left;font-size:11.5px;letter-spacing:.08em;text-transform:uppercase;font-weight:700;color:var(--ui-muted,#6b7194);background:var(--ui-bg-soft,#f7f8fc);padding:11px 14px;border-bottom:1px solid var(--ui-line,#e6e8f2);white-space:nowrap}
.ag-table td{padding:13px 14px;border-bottom:1px solid var(--ui-line,#e6e8f2);vertical-align:top;color:var(--ui-ink-2,#2a3160);line-height:1.5}
.ag-table tr:last-child td{border-bottom:0}
.ag-table td:first-child{white-space:nowrap;font-weight:600}
.ag-table td:first-child a{font-family:var(--ui-mono,ui-monospace,monospace);font-size:13px}
.ag-table td.ag-nowrap{white-space:nowrap}
.ag-refs{list-style:none;margin:0;padding:0;background:#fff;border:1px solid var(--ui-line,#e6e8f2);border-radius:var(--ui-radius,14px);box-shadow:var(--ui-shadow-1)}
.ag-refs li{padding:12px 18px;border-top:1px solid var(--ui-line,#e6e8f2);font-size:14.5px;color:var(--ui-ink-2,#2a3160)}
.ag-refs li:first-child{border-top:0}
.ag-refs a{font-family:var(--ui-mono,ui-monospace,monospace);font-size:13.5px}
.ag-aside{display:grid;gap:18px;position:sticky;top:calc(var(--ui-header-h,68px) + 20px)}
@media(max-width:960px){.ag-aside{position:static}}
.ag-aside .osmf-card h2{font-size:12px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--ui-muted,#6b7194);margin:0 0 12px}
.ag-aside .osmf-card p{margin:0 0 10px;font-size:14px;line-height:1.6}
.ag-aside .osmf-card p:last-child{margin-bottom:0}
.ag-conds{display:flex;flex-wrap:wrap;gap:8px}
.ag-conds a.osmf-pill{text-decoration:none;color:var(--ui-link,#2f45c4);background:#fff;border-color:var(--ui-line-2,#d5d9ea)}
.ag-conds a.osmf-pill:hover{border-color:var(--ui-link,#2f45c4)}
.ag-conds .osmf-pill{display:inline-block;white-space:normal;line-height:1.45;padding:5px 11px;border-radius:10px}
.ag-muted{color:var(--ui-muted,#6b7194);font-size:13px}
.ag-note-foot{margin:0}
/* index */
.ag-tools{position:sticky;top:var(--ui-header-h,68px);z-index:20;background:rgba(255,255,255,.94);-webkit-backdrop-filter:saturate(180%) blur(12px);backdrop-filter:saturate(180%) blur(12px);border-bottom:1px solid var(--ui-line,#e6e8f2);padding:14px 0}
.ag-tools .ag-wrap{display:flex;align-items:center;gap:14px}
.ag-tools .ag-search{flex:1;max-width:520px;width:100%;font:inherit;font-size:15px;color:var(--ui-ink,#0e1444);border:1px solid var(--ui-line-2,#d5d9ea);border-radius:12px;padding:11px 14px 11px 40px;min-height:46px;background:#fff url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%236b7194' stroke-width='2' stroke-linecap='round'%3E%3Ccircle cx='11' cy='11' r='7'/%3E%3Cpath d='M20 20l-3.5-3.5'/%3E%3C/svg%3E") no-repeat 14px center}
.ag-tools .ag-search:focus{outline:none;border-color:#8090ea;box-shadow:0 0 0 4px rgba(47,69,196,.12)}
.ag-count{margin-left:auto;font-size:13px;font-weight:600;color:var(--ui-muted,#6b7194);white-space:nowrap}
@media(max-width:640px){.ag-tools{position:static}.ag-count{display:none}}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:16px;padding:36px 0 8px}
.card{display:flex;flex-direction:column;gap:8px;background:#fff;border:1px solid var(--ui-line,#e6e8f2);border-radius:var(--ui-radius,14px);box-shadow:var(--ui-shadow-1);padding:18px 20px;text-decoration:none;color:inherit;transition:transform .2s,box-shadow .2s,border-color .2s;min-width:0}
.card:hover{transform:translateY(-2px);box-shadow:var(--ui-shadow-2);border-color:var(--ui-line-2,#d5d9ea)}
.card h3{margin:0;font-size:16px;font-weight:650;line-height:1.35;letter-spacing:-.01em;color:var(--ui-ink,#0e1444);overflow-wrap:anywhere}
.card .meta{margin:0;font-size:13px;line-height:1.5;color:var(--ui-muted,#6b7194)}
.card .ag-card-pills{display:flex;flex-wrap:wrap;gap:6px;margin-top:auto;padding-top:4px}
.ag-foot{margin:40px 0 0;padding-top:20px;border-top:1px solid var(--ui-line,#e6e8f2);font-size:13px;color:var(--ui-muted,#6b7194);text-align:center}
/* status banner, summary and study list (Task 2 template) */
.ag-status{background:#fff7e6;border-bottom:1px solid #f3d9a4;color:#7a4b00;font-size:14px;font-weight:600;line-height:1.5;padding:10px 0}
.ag-summary{margin-top:0}
.ag-summary dd b{font-size:18px;color:var(--ui-ink,#0e1444)}
.ag-section > p{max-width:70ch;margin:0 0 12px;line-height:1.65}
.ag-table--plain td:first-child{white-space:normal}
.ag-refs .ag-ref-title{display:block;margin-bottom:4px}
.ag-refs .ag-muted a{font-size:13px;overflow-wrap:anywhere;word-break:break-all}
.ag-aside .osmf-card p.ag-muted{font-size:13px}
</style>"""

e = html.escape


# --------------------------------------------------------------------------- data
def load_agent_slugs() -> dict:
    with open(SLUGS_FILE, "r", encoding="utf-8") as f:
        return {s["display_name"]: s["slug"] for s in json.load(f)}


def load_flagged_names() -> set:
    if not FLAGGED_FILE.exists():
        return set()
    with open(FLAGGED_FILE, "r", encoding="utf-8") as f:
        return {a["display_name"] for a in json.load(f)}


def load_disease_slug_map() -> dict:
    """{name or slug: slug} for disease-intelligence pages."""
    with open(DISEASE_SLUGS, "r", encoding="utf-8") as f:
        entries = yaml.safe_load(f)
    name_to_slug = {}
    for en in entries:
        if en.get("alias_of"):
            continue
        slug = en["slug"]
        name_to_slug[slug.replace("-", " ")] = slug
        name_to_slug[en.get("canonical_label", "").lower().strip()] = slug
        name_to_slug[slug] = slug
    return name_to_slug


def load_audit_exclusions() -> set:
    """Slugs kept out of related-agent lists: non-treatment flags and pages
    marked to merge into another."""
    out = set()
    if AUDIT_FILE.exists():
        with AUDIT_FILE.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r["issue"] in NON_TREATMENT_ISSUES or r["suggested_action"].startswith("merge into"):
                    out.add(r["slug"])
    return out


def condition_label(c: str) -> str:
    return CONDITION_LABEL.get(c, c)


def condition_url(c: str, disease_map: dict) -> str:
    if c in CONDITION_PAGE:
        return CONDITION_PAGE[c]
    key = c.strip().lower()
    slug = disease_map.get(key) or disease_map.get(key.replace(" ", "-"))
    return f"/disease-intelligence/{slug}.html" if slug else ""


class Evidence:
    """Full trial and study lists per agent, rebuilt with the aggregator's own
    functions so the counts match how the agent list was made."""

    def __init__(self):
        self.trials = defaultdict(dict)          # agent -> {nct: trial}
        for t in ag.load_trials():
            for raw in t.get("agents", []):
                if raw.lower().strip() in ag.TRIAL_SKIP_AGENTS:
                    continue
                self.trials[ag.normalize_agent(raw)][t["nct_id"]] = t
        self.lit = {}                            # pmid -> [conditions]
        for s in ag.load_literature():
            if s.get("pmid"):
                self.lit.setdefault(s["pmid"], set()).update(ag.normalize_condition(c) for c in s["conditions"])
        self.map_rows = defaultdict(list)        # agent -> evidence-map rows
        if EVIDENCE_MAP.exists():
            with EVIDENCE_MAP.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    raw = (row.get("Therapy") or "").strip()
                    if raw and raw.lower() not in ag.NON_THERAPEUTIC:
                        self.map_rows[ag.normalize_agent(raw)].append(row)

    def for_agent(self, agent: dict) -> dict:
        name = agent["Therapeutic Agent"]
        trials = dict(self.trials.get(name, {}))
        for t in agent.get("trials", []):       # anything the aggregator kept that we missed
            trials.setdefault(t["nct_id"], t)
        trials = sorted(trials.values(), key=lambda t: (
            STATUS_ORDER.index(t.get("status")) if t.get("status") in STATUS_ORDER else 99,
            -int((t.get("start_date") or "0000")[:4] or 0), t["nct_id"]))
        studies, seen = [], set()
        for s in agent.get("studies", []):
            if s.get("pmid") and s["pmid"] not in seen:   # the data repeats some records
                seen.add(s["pmid"])
                conds = sorted(self.lit.get(s["pmid"], set()))
                studies.append({"kind": "pubmed", "pmid": s["pmid"], "title": s.get("title", ""),
                                "year": (s.get("pub_date") or "")[:4], "conditions": conds})
        for row in self.map_rows.get(name, []):
            src = (row.get("DOI / Source") or "").strip()
            if src and src in seen:
                continue
            seen.add(src)
            studies.append({"kind": "map", "source": src,
                            "design": (row.get("Evidence Type") or "").strip(),
                            "conditions": [ag.normalize_condition(row.get("Primary Condition", ""))]})
        return {"trials": trials, "studies": studies}


def trial_conditions(t: dict) -> list:
    return sorted({ag.normalize_condition(c) for c in t.get("mapped_conditions", [])}) or ["Unspecified / Overlap"]


def condition_rows(agent: dict, ev: dict) -> list:
    conds = list(dict.fromkeys(agent.get("Primary Conditions", [])))
    for t in ev["trials"]:
        for c in trial_conditions(t):
            if c not in conds:
                conds.append(c)
    for s in ev["studies"]:
        for c in s["conditions"]:
            if c not in conds:
                conds.append(c)
    rows = []
    for c in conds:
        trials = [t for t in ev["trials"] if c in trial_conditions(t)]
        studies = [s for s in ev["studies"] if c in s["conditions"]]
        high = any("3" in (t.get("phase") or "") or "4" in (t.get("phase") or "") for t in trials)
        level = ag.determine_evidence_level(len(studies), len(trials), high) if trials or studies else "Not set"
        designs = []
        if trials:
            best = max(trials, key=lambda t: PHASE_RANK.get(t.get("phase", ""), 0))
            ph = best.get("phase", "")
            designs.append(f"{PHASE_LABEL[ph]} trial" if ph in PHASE_LABEL and ph != "NA" else "Registered trial, no drug phase")
        for s in studies:
            if s["kind"] == "map" and s["design"] and not DOSE_RX.search(s["design"]) and s["design"] not in designs:
                designs.append(s["design"])
        if not trials and not studies:
            designs.append("No linked trial or study names this condition")
        elif not designs:
            designs.append("Published article, design not recorded")
        rows.append({"condition": c, "trials": len(trials), "studies": len(studies), "level": level,
                     "designs": designs[:3]})
    order = {c: i for i, c in enumerate(conds)}
    rows.sort(key=lambda r: (-(r["trials"] + r["studies"]), order[r["condition"]]))
    return rows


def highest_level(rows: list, ev: dict) -> str:
    """The rule applied to all of the agent's records, or the best
    per-condition level if that is higher (it never is, but stay safe)."""
    trials, studies = ev["trials"], ev["studies"]
    high = any("3" in (t.get("phase") or "") or "4" in (t.get("phase") or "") for t in trials)
    levels = [ag.determine_evidence_level(len(studies), len(trials), high)]
    levels += [r["level"] for r in rows if r["level"] in LEVEL_ORDER]
    return max(levels, key=LEVEL_ORDER.index)


def last_update(ev: dict) -> str:
    dates = [t.get("last_updated") or "" for t in ev["trials"]]
    dates = [d for d in dates if re.match(r"\d{4}-\d{2}-\d{2}$", d)]
    return max(dates) if dates else ""


def mechanism_tags(agent: dict) -> set:
    return {m for m in agent.get("mechanisms", []) if not m.startswith(NOT_MECHANISM)}


def agent_types(agent: dict) -> set:
    return {t for t in agent.get("types", []) if t != "Other / Unclassified"}


# --------------------------------------------------------------------------- html bits
def pill(text: str, kind: str = "") -> str:
    mod = f" osmf-pill--{kind}" if kind else ""
    return f'<span class="osmf-pill{mod}">{e(text)}</span>'


def level_html(level: str) -> str:
    return f'<span class="ag-level ag-level--{level.lower().split()[0]}">{e(level)}</span>'


def plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def per_condition(rows: list, key: str) -> str:
    parts = [f"{e(condition_label(r['condition']))} {r[key]}" for r in rows if r[key]]
    return " · ".join(parts)


ROBOTS_RX = re.compile(r"<meta\b(?=[^>]*\bname\s*=\s*['\"]?robots\b)[^>]*>", re.I)
CANON_RX = re.compile(r"<link\b(?=[^>]*\brel\s*=\s*['\"]?canonical\b)[^>]*\bhref\s*=\s*['\"]([^'\"]+)['\"][^>]*>", re.I)


def head_decisions(page_path: Path, slug: str) -> tuple:
    """(robots tag or "", canonical URL, page existed) from the published page.
    A noindex or a canonical to another page was set on purpose (audit_agents.py
    --apply, or an earlier build) and is kept."""
    self_url = f"{SITE}/agents/{slug}/"
    if not page_path.exists():
        return "", self_url, False
    src = page_path.read_text(encoding="utf-8")
    head = src.split("</head>", 1)[0]
    m = ROBOTS_RX.search(head)
    robots = m.group(0) if m and "noindex" in m.group(0).lower() else ""
    c = CANON_RX.search(head)
    canonical = c.group(1) if c else self_url
    if canonical.rstrip("/").removesuffix("/index.html").rstrip("/") == self_url.rstrip("/"):
        canonical = self_url
    return robots, canonical, True


def json_ld(name: str, slug: str, title: str, desc: str, agent: dict, modified: str) -> str:
    url = f"{SITE}/agents/{slug}/"
    about = {"@type": next((SCHEMA_TYPE[t] for t in agent.get("types", []) if t in SCHEMA_TYPE), "MedicalEntity"),
             "name": name}
    aliases = [a for a in agent.get("aliases", []) if a and a != name]
    if aliases:
        about["alternateName"] = aliases
    page = {"@type": "MedicalWebPage", "@id": url + "#webpage", "url": url, "name": title,
            "description": desc, "inLanguage": "en", "isPartOf": {"@id": SITE + "/#website"},
            "publisher": {"@id": ORG_ID}, "about": about, "breadcrumb": {"@id": url + "#breadcrumb"}}
    if modified:
        page["dateModified"] = modified
    graph = [
        {"@type": "WebSite", "@id": SITE + "/#website", "url": SITE + "/",
         "name": "Open Source Medicine — Research Tracker", "publisher": {"@id": ORG_ID}, "inLanguage": "en"},
        page,
        {"@type": "BreadcrumbList", "@id": url + "#breadcrumb", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Research tracker", "item": SITE + "/"},
            {"@type": "ListItem", "position": 2, "name": "Therapeutic agents", "item": SITE + "/agents/"},
            {"@type": "ListItem", "position": 3, "name": name, "item": url}]},
    ]
    body = json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False, indent=1)
    return '<script type="application/ld+json">\n' + body.replace("</", "<\\/") + "\n</script>"


def page_head(title: str, desc: str, canonical: str, robots: str, ld: str) -> str:
    robots = robots or '<meta name="robots" content="index, follow, max-image-preview:large">'
    t, d = e(title), e(desc)
    return f"""<head>
{robots}
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>{t}</title>
<meta name="description" content="{d}">
<link rel="canonical" href="{e(canonical)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Open Source Medicine — Research Tracker">
<meta property="og:title" content="{t}">
<meta property="og:description" content="{d}">
<meta property="og:url" content="{e(canonical)}">
<meta property="og:image" content="https://opensourcemed.info/favicon.png">
<meta name="twitter:card" content="summary">
<meta name="twitter:title" content="{t}">
<meta name="twitter:description" content="{d}">
<meta name="twitter:image" content="https://opensourcemed.info/favicon.png">
{ld}
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">
{CSS}
</head>"""


# --------------------------------------------------------------------------- page
def build_agent_page(agent: dict, slug: str, ev: dict, related: list, disease_map: dict,
                     robots: str, canonical: str) -> str:
    name = agent.get("Therapeutic Agent", "Unknown agent")
    rows = condition_rows(agent, ev)
    trials, studies = ev["trials"], ev["studies"]
    level = highest_level(rows, ev)
    updated = last_update(ev)
    conds = [condition_label(r["condition"]) for r in rows]
    aliases = [a for a in agent.get("aliases", []) if a and a.lower() != name.lower() and not DOSE_RX.search(a)]

    title = f"{name}: conditions studied, trials and evidence | OSMF"
    searched = SEARCHED_CONDITION.get(slug)
    if searched and any(condition_label(r["condition"]) == searched and (r["trials"] or r["studies"]) for r in rows):
        title = f"{name} for {searched}: what has been studied | OSMF"
    cond_text = ", ".join(conds[:3]) + (" and others" if len(conds) > 3 else "")
    desc = (f"{name} in post-viral illness research: {plural(len(trials), 'registered trial', 'registered trials')} "
            f"and {plural(len(studies), 'published study', 'published studies')} for {cond_text}. "
            f"Evidence level {level} (OSMF data rule).")

    # summary
    summary = f"""<dl class="ag-facts ag-summary">
<div class="ag-fact ag-fact--wide"><dt>Studied for</dt><dd>{e(", ".join(conds)) or "No mapped conditions"}</dd></div>
<div class="ag-fact"><dt>Registered trials</dt><dd><b>{len(trials)}</b>{(" <span class='ag-muted'>(" + per_condition(rows, "trials") + ")</span>") if trials else ""}</dd></div>
<div class="ag-fact"><dt>Published studies</dt><dd><b>{len(studies)}</b>{(" <span class='ag-muted'>(" + per_condition(rows, "studies") + ")</span>") if studies else ""}</dd></div>
<div class="ag-fact"><dt>Evidence level</dt><dd>{level_html(level)} <a class="ag-muted" href="#method">how it is set</a></dd></div>
<div class="ag-fact"><dt>Last updated</dt><dd>{e(updated) + " <span class='ag-muted'>(newest trial registry update)</span>" if updated else "Not recorded"}</dd></div>
</dl>"""

    # studied-for table
    body_rows = []
    for r in rows:
        url = condition_url(r["condition"], disease_map)
        link = f'<a href="{url}">Treatments studied for {e(condition_label(r["condition"]))}</a>' if url else '<span class="ag-muted">No page yet</span>'
        designs = "<br>".join(e(d) for d in r["designs"]) or '<span class="ag-muted">Not recorded</span>'
        body_rows.append(f'<tr><td>{e(condition_label(r["condition"]))}</td><td>{r["trials"]}</td><td>{r["studies"]}</td>'
                         f'<td>{designs}</td><td class="ag-nowrap">{level_html(r["level"])}</td><td>{link}</td></tr>')
    studied_for = f"""<section class="ag-section" id="studied-for">
<h2>Studied for</h2>
<p class="ag-sub">Conditions linked to {e(name)} in the tracker's data, with the trials and studies behind each.</p>
<div class="ag-table-wrap"><table class="ag-table ag-table--plain">
<thead><tr><th scope="col">Condition</th><th scope="col">Trials</th><th scope="col">Studies</th><th scope="col">Designs recorded</th><th scope="col">Evidence level</th><th scope="col">Condition page</th></tr></thead>
<tbody>{''.join(body_rows)}</tbody></table></div>
</section>"""

    # trials
    trials_html = ""
    if trials:
        trs = []
        for t in trials:
            nct, st, ph = t.get("nct_id", ""), t.get("status", ""), t.get("phase", "")
            s_label, s_kind = STATUS_LABEL.get(st, (st.replace("_", " ").capitalize(), ""))
            nct_html = f'<a href="https://clinicaltrials.gov/study/{e(nct)}" rel="noopener">{e(nct)}</a>'
            tconds = ", ".join(condition_label(c) for c in trial_conditions(t))
            trs.append(f'<tr><td>{nct_html}</td><td>{e(t.get("title", ""))}</td><td>{e(tconds)}</td>'
                       f'<td class="ag-nowrap">{pill(PHASE_LABEL.get(ph, ph)) if ph else ""}</td>'
                       f'<td class="ag-nowrap">{pill(s_label, s_kind) if st else ""}</td>'
                       f'<td class="ag-nowrap">{e((t.get("start_date") or "")[:7])}</td></tr>')
        trials_html = f"""<section class="ag-section" id="trials">
<h2>Registered trials</h2>
<p class="ag-sub">{plural(len(trials), "trial", "trials")} on ClinicalTrials.gov that include {e(name)} as an intervention.</p>
<div class="ag-table-wrap"><table class="ag-table">
<thead><tr><th scope="col">NCT ID</th><th scope="col">Title</th><th scope="col">Condition</th><th scope="col">Phase</th><th scope="col">Status</th><th scope="col">Start</th></tr></thead>
<tbody>{''.join(trs)}</tbody></table></div>
</section>"""

    # studies
    studies_html = ""
    if studies:
        lis = []
        for s in studies:
            cl = ", ".join(condition_label(c) for c in s["conditions"])
            if s["kind"] == "pubmed":
                title_txt = s["title"] if not DOSE_RX.search(s["title"]) else "Title on PubMed"
                meta = " · ".join(x for x in (s["year"], cl) if x)
                lis.append(f'<li><span class="ag-ref-title">{e(title_txt)}</span>'
                           f'<span class="ag-muted"><a href="https://pubmed.ncbi.nlm.nih.gov/{e(s["pmid"])}/" rel="noopener">PMID {e(s["pmid"])}</a>'
                           f'{" · " + e(meta) if meta else ""}</span></li>')
            else:
                src = s["source"]
                link = (f'<a href="{e(src)}" rel="noopener">{e(re.sub(r"^https?://(dx\.)?(doi\.org/)?", "", src))}</a>'
                        if src.startswith("http") else e(src or "Source not recorded"))
                design = s["design"] if s["design"] and not DOSE_RX.search(s["design"]) else "Design not recorded"
                lis.append(f'<li><span class="ag-ref-title">{e(design)}</span>'
                           f'<span class="ag-muted">PACVS evidence map · {e(cl)} · {link}</span></li>')
        studies_html = f"""<section class="ag-section" id="studies">
<h2>Published studies</h2>
<p class="ag-sub">PubMed records and PACVS evidence-map entries linked to {e(name)}. Open each source for its findings.</p>
<ul class="ag-refs">{''.join(lis)}</ul>
</section>"""

    # related
    related_html = ""
    if related:
        basis, items = related[0][0], related
        links = "".join(f'<a class="osmf-pill" href="/agents/{e(s)}/">{e(n)}</a>' for _, s, n in items)
        related_html = f"""<div class="osmf-card">
<h2>Related agents</h2>
<p class="ag-muted">{e(basis)}</p>
<div class="ag-conds">{links}</div>
</div>"""

    pubchem = agent.get("PubChem", "")
    pubchem_html = ""
    if pubchem.startswith("https://pubchem.ncbi.nlm.nih.gov/") and agent_types(agent) & PUBCHEM_TYPES:
        pubchem_html = f'<div class="ag-hero-links"><a class="ag-btn" href="{e(pubchem)}" rel="noopener">Search PubChem ↗</a></div>'

    method = f"""<section class="ag-section" id="method">
<h2>How this page is made</h2>
<p>Everything above is rendered from the tracker's data: <a href="/data/therapeutic_agents.json">therapeutic agents</a>, registered trials from ClinicalTrials.gov, PubMed records, and the <a href="/clinical_trials/PACVS_Evidence_Map.csv">PACVS evidence map</a>. Doses are not shown.</p>
<p>The evidence level counts the records linked to an agent. It does not rate study quality or results. The headline level counts all of the agent's records; the table counts the records for each condition. Moderate: at least one phase 3 or phase 4 trial, or at least 2 trials and 5 studies. Preliminary: at least one trial, or at least 3 studies. Anecdotal: 1 or 2 studies and no trial.</p>
</section>"""

    hero_aliases = f'<p class="ag-aka">Also known as: {e(", ".join(aliases))}</p>' if aliases else ""
    body = f"""<nav class="osmf-crumbs ag-crumbs" aria-label="Breadcrumb"><div class="ag-wrap">
<a href="/index.html">Research tracker</a><span aria-hidden="true">›</span><a href="/agents/">All agents</a><span aria-hidden="true">›</span><span aria-current="page">{e(name)}</span>
</div></nav>
<div class="ag-status" role="note"><div class="ag-wrap">{STATUS_BANNER}</div></div>
<header class="hero ag-hero"><div class="ag-wrap">
<span class="osmf-eyebrow">Therapeutic agent</span>
<h1>{e(name)}</h1>
{hero_aliases}
<div class="ag-stats">
<div class="ag-stat"><b>{e(level)}</b><span>Evidence level</span></div>
<div class="ag-stat"><b>{len(trials)}</b><span>Registered trials</span></div>
<div class="ag-stat"><b>{len(studies)}</b><span>Published studies</span></div>
<div class="ag-stat"><b>{len(rows)}</b><span>Conditions</span></div>
</div>
{pubchem_html}
</div></header>

<main class="ag-main"><div class="ag-wrap ag-layout">
<div class="ag-content">
<section class="ag-section" id="summary">
<h2>Summary</h2>
{summary}
</section>
{studied_for}
{trials_html}
{studies_html}
{method}
</div>

<aside class="ag-aside">
{related_html}
<div class="osmf-card">
<h2>About this page</h2>
<p class="ag-note-foot">{STATUS_BANNER}</p>
<p><a href="/therapeutic-agents.html">Therapeutics Atlas</a> · <a href="/agents/">All agents</a></p>
</div>
</aside>
</div></main>"""

    ld = json_ld(name, slug, title, desc, agent, updated)
    return f"""<!DOCTYPE html>
<html lang="en">
{page_head(title, desc, canonical, robots, ld)}
<body>
{body}
</body>
</html>"""


def related_agents(agent: dict, pool: list, exclude: set, limit: int = 8) -> list:
    """Agents sharing a condition and a mechanism-class tag; failing that, a
    condition and an agent type. Pages with studies first."""
    name = agent["Therapeutic Agent"]
    conds, mechs, types = set(agent.get("Primary Conditions", [])), mechanism_tags(agent), agent_types(agent)
    tiers = [("Share a condition and a mechanism class with this agent.", lambda o: mechs & o["mechs"]),
             ("Share a condition and an agent type with this agent.", lambda o: types & o["types"])]
    for basis, test in tiers:
        found = [o for o in pool if o["name"] != name and o["slug"] not in exclude
                 and conds & o["conds"] and test(o)]
        if found:
            found.sort(key=lambda o: (-o["has_studies"], -len(conds & o["conds"]), -o["n_trials"], o["name"]))
            return [(basis, o["slug"], o["name"]) for o in found[:limit]]
    return []


# --------------------------------------------------------------------------- index
def build_index_page(cards_data: list) -> str:
    cards = []
    for c in cards_data:
        conds = ", ".join(c["conds"][:3]) or "No mapped conditions"
        kind = {"Moderate": "ok", "Preliminary": "warn", "Anecdotal": "up"}.get(c["level"], "")
        cards.append(f"""<a class="card" href="/agents/{e(c['slug'])}/">
<h3>{e(c['name'])}</h3>
<p class="meta">Conditions: {e(conds)}</p>
<div class="ag-card-pills">{pill("Evidence: " + c['level'], kind)}{pill("Trials: " + str(c['n_trials']))}</div>
</a>""")
    n_trials = len({nct for c in cards_data for nct in c["ncts"]})
    n_moderate = sum(1 for c in cards_data if c["level"] == "Moderate")
    title = "Therapeutic agents: conditions studied, trials and evidence | OSMF"
    desc = (f"Browse {len(cards)} agents studied for post-viral illness, with registered trials, published "
            "studies and an evidence level for each condition. From the Open Source Medicine Foundation research tracker.")
    robots, canonical, _ = head_decisions(INDEX_FILE, "")
    canonical = f"{SITE}/agents/"
    ld = ('<script type="application/ld+json">\n' + json.dumps({"@context": "https://schema.org", "@graph": [
        {"@type": "CollectionPage", "@id": canonical + "#webpage", "url": canonical, "name": title,
         "description": desc, "inLanguage": "en", "isPartOf": {"@id": SITE + "/#website"},
         "publisher": {"@id": ORG_ID}}]}, ensure_ascii=False, indent=1) + "\n</script>")
    return f"""<!DOCTYPE html>
<html lang="en">
{page_head(title, desc, canonical, robots, ld)}
<body>
<nav class="osmf-crumbs ag-crumbs" aria-label="Breadcrumb"><div class="ag-wrap">
<a href="/index.html">Research tracker</a><span aria-hidden="true">›</span><span aria-current="page">Therapeutic agents</span>
</div></nav>
<div class="ag-status" role="note"><div class="ag-wrap">{STATUS_BANNER}</div></div>
<header class="hero ag-hero"><div class="ag-wrap">
<span class="osmf-eyebrow">Evidence database</span>
<h1>Therapeutic Agent Database</h1>
<p class="lede ag-lede">{len(cards)} agents studied for post-viral illness, each with its registered trials, published studies and conditions. Includes repurposed drugs, supplements, devices and rehabilitation approaches. Not medical advice.</p>
<div class="ag-stats">
<div class="ag-stat"><b>{len(cards)}</b><span>Agents</span></div>
<div class="ag-stat"><b>{n_trials}</b><span>Linked trials</span></div>
<div class="ag-stat"><b>{n_moderate}</b><span>Moderate evidence level</span></div>
</div>
</div></header>
<div class="ag-tools"><div class="ag-wrap">
<input id="search" class="ag-search" type="search" placeholder="Search by agent name or condition..." aria-label="Search agents" oninput="filterCards()">
<span class="ag-count" id="ag-count" aria-live="polite">{len(cards)} agents</span>
</div></div>
<main class="ag-wrap">
<div class="grid" id="grid">{''.join(cards)}</div>
<p class="ag-foot">Generated from the tracker's structured data. CC BY 4.0. Not medical advice.</p>
</main>
<script>
function filterCards() {{
  const q = document.getElementById('search').value.toLowerCase();
  let n = 0;
  document.querySelectorAll('.card').forEach(c => {{
    const show = c.textContent.toLowerCase().includes(q);
    c.style.display = show ? '' : 'none';
    if (show) n++;
  }});
  const el = document.getElementById('ag-count');
  if (el) el.textContent = n + (n === 1 ? ' agent' : ' agents');
}}
</script>
</body>
</html>"""


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Build the agent pages.")
    ap.add_argument("--dry-run", "-n", action="store_true")
    ap.add_argument("--only", nargs="*", help="slugs to write (the index is skipped)")
    args = ap.parse_args()

    slug_map = load_agent_slugs()
    flagged = load_flagged_names()
    disease_map = load_disease_slug_map()
    exclude = load_audit_exclusions()
    all_agents = json.loads(AGENTS_FILE.read_text(encoding="utf-8")).get("agents", [])
    valid = [a for a in all_agents if a.get("Therapeutic Agent") not in flagged and a.get("Therapeutic Agent") in slug_map]
    print(f"Total agents: {len(all_agents)}, Flagged: {len(flagged)}, Valid: {len(valid)}")

    evidence = Evidence()
    built = {}
    for a in valid:
        ev = evidence.for_agent(a)
        rows = condition_rows(a, ev)
        built[a["Therapeutic Agent"]] = (ev, rows)
    pool = [{"name": a["Therapeutic Agent"], "slug": slug_map[a["Therapeutic Agent"]],
             "conds": set(a.get("Primary Conditions", [])), "mechs": mechanism_tags(a), "types": agent_types(a),
             "has_studies": bool(built[a["Therapeutic Agent"]][0]["studies"]),
             "n_trials": len(built[a["Therapeutic Agent"]][0]["trials"])} for a in valid]

    AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    only = set(args.only or [])
    generated = noindexed = 0
    for a in valid:
        name = a["Therapeutic Agent"]
        slug = slug_map[name]
        if only and slug not in only:
            continue
        ev, _ = built[name]
        page_path = AGENTS_DIR / slug / "index.html"
        robots, canonical, existed = head_decisions(page_path, slug)
        page_html = build_agent_page(a, slug, ev, related_agents(a, pool, exclude), disease_map, robots, canonical)
        # Thin-content gate for new pages only: a published page keeps the
        # robots decision already on it.
        result = thin_gate(page_html, min_words=MIN_WORDS_AGENT, corpus_dir=None)
        if not existed and not result.indexable:
            page_html = page_html.replace("<head>\n", '<head>\n<meta name="robots" content="noindex,follow">\n', 1)
            noindexed += 1
        if args.dry_run:
            print(f"  [dry-run] {slug}: words={result.word_count} indexable={result.indexable}")
        else:
            page_path.parent.mkdir(parents=True, exist_ok=True)
            page_path.write_text(page_html, encoding="utf-8")
        generated += 1

    if not only:
        cards = []
        for a in valid:
            ev, rows = built[a["Therapeutic Agent"]]
            cards.append({"name": a["Therapeutic Agent"], "slug": slug_map[a["Therapeutic Agent"]],
                          "conds": [condition_label(r["condition"]) for r in rows], "level": highest_level(rows, ev),
                          "n_trials": len(ev["trials"]), "ncts": [t["nct_id"] for t in ev["trials"]]})
        if args.dry_run:
            print(f"  [dry-run] would write agents/index.html ({len(cards)} agents)")
        else:
            INDEX_FILE.write_text(build_index_page(cards), encoding="utf-8")

    print(f"\nGenerated: {generated} agent pages, {noindexed} new pages noindexed by the thin-content gate"
          + ("" if only else ", 1 index page"))


if __name__ == "__main__":
    main()
