#!/usr/bin/env python3
"""
Build the condition hubs: conditions/<slug>/ with five pages each, plus
conditions/index.html (Task 3 of the search-pages brief).

  conditions/<c>/                      What is <C>? Research overview
  conditions/<c>/treatments-studied/   Interventions tested in registered trials that name
                                       the condition, plus PubMed studies the agent data
                                       links to it; each row links to its agent page
  conditions/<c>/trials/               Registered trials that name the condition,
                                       recruiting first
  conditions/<c>/symptoms/             DRAFT: symptoms named in the tracker's study
                                       abstracts, each with the quoted sentence
  conditions/<c>/diagnosis/            DRAFT: sentences on diagnosis and criteria from
                                       the same abstracts, quoted
  (find-a-clinician/ needs the Task 5 data and is not built yet.)

Everything is rendered from data, with no free text about the condition except the
description paragraph carried over from the existing condition page (pots.html, ...) and,
where the file exists, the sourced sections in data/condition-sections/<c>.json (when that
file has an intro, its sourced sentences replace the carried-over description):
  data/<c>.json                                   PubMed records (the daily feed)
  clinical_trials/data/clinical_trials_current.json  registered trials
  data/therapeutic_agents.json                    agents, through scripts/build_agent_pages.py,
                                                  so study counts and evidence levels match
                                                  the agent pages
  data/condition-sections/<c>.json                overview only: an optional sourced intro (the
                                                  description at the top) and sections drafted
                                                  from cited PubMed abstracts (sentences with
                                                  numbered sources, Evidence Level tables, source
                                                  list), rendered after the page cards; a file may
                                                  hold an intro and no sections (ME/CFS)
Doses are never shown: titles and sentences that carry a dose are left out.

Trials are matched by the conditions and title the registry lists. The aggregator's
mapped_conditions only knows Long COVID and ME/CFS, so POTS, MCAS and PACVS trials sit
under "Unspecified / Overlap" there.

Robots:
  data pages    indexable if they pass scripts/lib/thin_content_gate, else noindex,follow
  drafts        noindex,follow, with an entry in data/review-queue.json
  HOLD pages    noindex,follow, with a review-queue entry giving the reason

--point-old-pages gives each old condition page (pots.html, ...) a canonical link to its
conditions/<c>/ page, so there are not two indexable copies.

Usage: python scripts/build_condition_pages.py [--dry-run] [--only pots ...] [--point-old-pages]
Then:  python scripts/apply_osmf_ui.py --only conditions/<c>/index.html ...
"""
import argparse
import html
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import build_agent_pages as AP  # noqa: E402
from scripts.lib.thin_content_gate import gate as thin_gate  # noqa: E402

ag = AP.ag
e = html.escape
SITE = AP.SITE
ORG_ID = AP.ORG_ID
OUT = ROOT / "conditions"
DATA = ROOT / "data"
REVIEW_QUEUE = DATA / "review-queue.json"
SECTIONS_DIR = DATA / "condition-sections"
TRIALS_FILE = ROOT / "clinical_trials" / "data" / "clinical_trials_current.json"
MIN_WORDS = 200
TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")
NOINDEX = '<meta name="robots" content="noindex,follow">'
DOSE_RX = AP.DOSE_RX

# Pages kept out of search until the owner decides (path -> reason). The long COVID
# treatments page was held here until the owner chose this brief's URL over the
# capture plan's /long-covid/treatment/ (2026-12-21), so no page is held now.
HOLD: dict = {}

CONDITIONS = [
    {"slug": "pots", "short": "POTS", "agent_cond": "POTS", "old": "pots.html",
     "match": "POTS, postural tachycardia or dysautonomia",
     "name": "postural orthostatic tachycardia syndrome (POTS)",
     "rx": r"\bpots\b|postural (orthostatic )?tachycardia|dysautonomi|orthostatic intolerance",
     "t_overview": "What Is POTS? Research Overview and Latest Studies",
     "t_treat": "POTS Treatment: What Has Been Studied in Trials",
     "t_trials": "POTS Clinical Trials: Recruiting and Completed Studies",
     "t_symptoms": "POTS Symptoms: What Studies Report",
     "t_diagnosis": "How POTS Is Diagnosed: What Studies Report"},
    {"slug": "mcas", "short": "MCAS", "agent_cond": "MCAS", "old": "mcas.html",
     "match": "MCAS or mast cell activation",
     "name": "mast cell activation syndrome (MCAS)",
     "rx": r"\bmcas\b|mast cell activation",
     "t_overview": "What Is MCAS? Research Overview and Latest Studies",
     "t_treat": "MCAS Treatment: What Has Been Studied in Trials",
     "t_trials": "MCAS Clinical Trials: Recruiting and Completed Studies",
     "t_symptoms": "MCAS Symptoms: What Studies Report",
     "t_diagnosis": "How MCAS Is Diagnosed: What Studies Report"},
    {"slug": "me-cfs", "short": "ME/CFS", "agent_cond": "ME/CFS", "old": "me-cfs.html",
     "match": "ME/CFS or chronic fatigue syndrome",
     "name": "myalgic encephalomyelitis / chronic fatigue syndrome (ME/CFS)",
     "rx": r"\bme ?/ ?cfs\b|chronic fatigue syndrome|myalgic encephalomyelitis|\bcfs\b|systemic exertion intolerance",
     "mapped": "ME/CFS",
     # Overview cards that link to a section of another overview (owner, 2026-12-22).
     "see_also": [("/conditions/long-covid/#me-cfs", "Long COVID and ME/CFS",
                   "On the long COVID overview: how often people meet ME/CFS criteria after COVID-19")],
     "t_overview": "What Is ME/CFS? Research Overview and Latest Studies",
     "t_treat": "Chronic Fatigue Syndrome Treatment: Studies and Trials",
     "t_trials": "ME/CFS Clinical Trials: Recruiting and Completed Studies",
     "t_symptoms": "ME/CFS Symptoms: What Studies Report",
     "t_diagnosis": "How ME/CFS Is Diagnosed: What Studies Report"},
    {"slug": "long-covid", "short": "Long COVID", "agent_cond": "Long COVID", "old": "long-covid.html",
     "match": "long COVID, PASC or post-COVID condition",
     "name": "long COVID (post-COVID-19 condition, PASC)",
     "rx": r"long[- ]?covid|post[- ]acute (sequelae|covid)|\bpasc\b|post[- ]covid|long[- ]haul",
     "mapped": "Long COVID / PASC",
     "t_overview": "What Is Long COVID? Research Overview and Latest Studies",
     "t_treat": "Long COVID Treatment: What Has Been Studied in Trials",
     "t_trials": "Long COVID Clinical Trials: Recruiting and Completed",
     "t_symptoms": "Long COVID Symptoms: What Studies Report",
     "t_diagnosis": "How Long COVID Is Diagnosed: What Studies Report"},
    {"slug": "pacvs", "short": "PACVS", "agent_cond": "PACVS", "old": "pacvs.html",
     "match": "PACVS or post-vaccination syndrome",
     "name": "post-acute COVID-19 vaccination syndrome (PACVS)",
     "rx": r"\bpacvs\b|post[- ]?vaccinat\w*[- ]syndrome|post[- ]acute covid[- ]?19 vaccinat|long[- ]?vax",
     "t_overview": "What Is PACVS? Research Overview and Latest Studies",
     "t_treat": "PACVS Treatment: What Has Been Studied",
     "t_trials": "PACVS Clinical Trials: Registered Studies",
     "t_symptoms": "PACVS Symptoms: What Studies Report",
     "t_diagnosis": "How PACVS Is Diagnosed: What Studies Report"},
    {"slug": "other-post-viral", "short": "Post-viral syndrome", "agent_cond": AP.OTHER_PV,
     "old": "other-post-viral.html",
     "match": "post-viral or post-infectious illness, mononucleosis or Epstein-Barr virus",
     "name": "post-viral and post-infectious syndromes",
     "rx": r"post[- ]?viral|post[- ]?infecti|q[- ]?fever fatigue|post[- ]dengue|post[- ]ebola|"
           r"mononucleosis|glandular fever|epstein[- ]barr",
     "t_overview": "What Is Post-Viral Syndrome? Research Overview",
     "t_treat": "Post-Viral Syndrome Treatment: What Has Been Studied",
     "t_trials": "Post-Viral Syndrome Clinical Trials",
     "t_symptoms": "Post-Viral Syndrome Symptoms: What Studies Report",
     "t_diagnosis": "How Post-Viral Syndrome Is Diagnosed: What Studies Report"},
]

PAGES = [  # (key, path suffix, nav label)
    ("overview", "", "Overview"),
    ("treat", "treatments-studied/", "Treatments studied"),
    ("trials", "trials/", "Clinical trials"),
    ("symptoms", "symptoms/", "Symptoms"),
    ("diagnosis", "diagnosis/", "Diagnosis"),
]
DRAFT_PAGES = {"symptoms", "diagnosis"}
# Data floor for indexing, on top of the thin-content gate (whose word count includes the
# fixed method text): fewer rows than this and the page stays noindex until the data grows.
MIN_TREATMENTS, MIN_TREATMENT_TRIALS, MIN_TRIALS = 10, 3, 5

# Intervention types that are treatments. DIAGNOSTIC_TEST and OTHER (placebo, usual
# care, sample collection, questionnaires) are left out.
TREAT_TYPES = {"DRUG", "BIOLOGICAL", "DIETARY_SUPPLEMENT", "DEVICE", "BEHAVIORAL", "PROCEDURE",
               "COMBINATION_PRODUCT", "GENETIC"}
TYPE_LABEL = {"DRUG": "Drug", "BIOLOGICAL": "Biologic", "DIETARY_SUPPLEMENT": "Supplement", "DEVICE": "Device",
              "BEHAVIORAL": "Behavioural", "PROCEDURE": "Procedure", "COMBINATION_PRODUCT": "Combination product",
              "GENETIC": "Genetic"}
COMPARATOR_ONLY = {"PLACEBO_COMPARATOR", "SHAM_COMPARATOR", "NO_INTERVENTION"}
NOT_TREATMENT_RX = re.compile(
    r"placebo|\bsham\b|standard (of )?care|usual care|no intervention|control group|wait[- ]?list|"
    r"sample collection|blood (draw|sample)|questionnaire|survey|assessment|measur|testing|\btest\b|"
    r"examination|biopsy|imaging|\bmri\b|\bpet\b|\bscan\b|observation|evaluation|monitor|\btests?\b|"
    r"\bstudy\b|baseline|blood flow|hyperemia|\bstand\b|tilt|recording|sampling|\bprobe\b|tracer|clamp|"
    r"microdialysis|microneurography|echocardiogra|ultrasound|\becg\b|holter|follow[- ]?ups?\b|phone calls?|"
    r"transfer package|\bcourse\b|education|leaflet|booklet", re.I)

SYMPTOMS = [
    ("Fatigue", r"\bfatigue\b"),
    ("Post-exertional malaise", r"post[- ]exertional (malaise|symptom)|\bPEM\b"),
    ("Brain fog or cognitive problems", r"brain fog|cognitive (impairment|dysfunction|symptoms|complaints|deficits)"),
    ("Dizziness or lightheadedness", r"dizziness|light[- ]?headed"),
    ("Fast heart rate or palpitations", r"palpitation|tachycardia"),
    ("Fainting or near-fainting", r"\bsyncope\b|pre-?syncope|fainting"),
    ("Orthostatic intolerance", r"orthostatic intolerance"),
    ("Exercise intolerance", r"exercise intolerance"),
    ("Headache", r"headache|migraine"),
    ("Shortness of breath", r"dyspn(o)?ea|shortness of breath|breathlessness"),
    ("Chest pain", r"chest pain"),
    ("Sleep problems", r"unrefreshing sleep|sleep (disturbance|problems|disorder|quality)|insomnia"),
    ("Muscle or joint pain", r"myalgia|arthralgia|muscle pain|joint pain|widespread pain"),
    ("Gut symptoms", r"gastrointestinal (symptoms|complaints|dysfunction)|nausea|abdominal pain|diarrh(o)?ea|bloating"),
    ("Flushing", r"flushing"),
    ("Itching or hives", r"pruritus|itching|urticaria|hives"),
    ("Anaphylaxis-like reactions", r"anaphyla"),
    ("Loss of smell or taste", r"anosmia|ageusia|loss of (smell|taste)|olfactory dysfunction"),
    ("Anxiety or low mood", r"\banxiety\b|\bdepressi(on|ve)\b"),
    ("Numbness, tingling or nerve pain", r"neuropath|paresthesi|numbness|tingling|small[- ]fib(er|re)"),
    ("Tinnitus", r"tinnitus"),
    ("Cough", r"\bcough\b"),
    ("Fever", r"\bfever\b"),
    ("Hair loss", r"hair loss|alopecia"),
]
DIAG_RX = re.compile(
    r"diagnos|criteria|case definition|tilt[- ]table|active stand|head[- ]up tilt|tryptase|"
    r"consensus|biomarker|\bscreening\b", re.I)

EXTRA_CSS = """<style>
/* Condition hubs (Task 3), on top of the agent-page styles */
.cd-nav{display:flex;flex-wrap:wrap;gap:8px;margin:22px 0 0}
.cd-nav a,.cd-nav span{display:inline-block;padding:7px 14px;border-radius:999px;border:1px solid rgba(255,255,255,.24);color:#fff;font-size:14px;font-weight:600;text-decoration:none}
.cd-nav a:hover{background:rgba(255,255,255,.08)}
.cd-nav span[aria-current]{background:#fff;color:var(--ui-ink,#0e1444)}
.cd-answer{font-size:17px;line-height:1.7;max-width:70ch;margin:0 0 18px;color:var(--ui-ink-2,#2a3160)}
.cd-quote{margin:6px 0 0;padding-left:12px;border-left:3px solid var(--ui-line-2,#d5d9ea);font-size:14.5px;line-height:1.6}
.cd-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:14px;margin:12px 0 0}
.cd-card{display:block;background:#fff;border:1px solid var(--ui-line,#e6e8f2);border-radius:var(--ui-radius,14px);box-shadow:var(--ui-shadow-1);padding:16px 18px;text-decoration:none;color:inherit}
.cd-card b{display:block;color:var(--ui-ink,#0e1444);font-size:16px;margin-bottom:4px}
.cd-card span{font-size:13.5px;color:var(--ui-muted,#6b7194)}
.cd-draft{background:#fdecec;border-bottom:1px solid #f1b8b8;color:#8a1f1f;font-size:14px;font-weight:600;line-height:1.5;padding:10px 0}
</style>"""

# Only on overviews that render data/condition-sections/<c>.json, so other pages stay unchanged.
SECTIONS_CSS = """<style>
/* Sourced overview sections: citation markers, Evidence Level tables, source list */
.cd-text p{font-size:16px;line-height:1.7;max-width:72ch;margin:0 0 14px}
.cd-cite{font-size:.82em;white-space:nowrap;color:var(--ui-muted,#6b7194)}
.cd-ev-wrap{overflow-x:auto;margin:6px 0 4px}
.cd-ev{width:100%;min-width:640px;border-collapse:collapse;background:#fff;font-size:14px;line-height:1.5}
.cd-ev caption{text-align:left;font-weight:700;color:var(--ui-ink,#0e1444);padding:0 0 8px}
.cd-ev th,.cd-ev td{border:1px solid var(--ui-line,#e6e8f2);padding:8px 10px;text-align:left;vertical-align:top}
.cd-ev thead th{background:var(--ui-bg-2,#f4f5fb);font-size:13px}
.cd-sources{font-size:14px;line-height:1.55;padding-left:24px;margin:8px 0 0}
.cd-sources li{margin:0 0 8px}
</style>"""


# --------------------------------------------------------------------------- data
def load_studies(slug: str) -> list:
    path = DATA / f"{slug}.json"
    if not path.exists():
        return []
    studies = json.loads(path.read_text(encoding="utf-8")).get("studies", [])
    seen, out = set(), []
    for s in studies:
        if s.get("pmid") and s["pmid"] not in seen:
            seen.add(s["pmid"])
            out.append(s)
    out.sort(key=lambda s: s.get("pub_date") or "", reverse=True)
    return out


def load_trials() -> list:
    return json.loads(TRIALS_FILE.read_text(encoding="utf-8")).get("trials", [])


def trial_matches(t: dict, cond: dict) -> bool:
    if cond.get("mapped") and cond["mapped"] in (t.get("mapped_conditions") or []):
        return True
    text = " ".join([t.get("title") or ""] + list(t.get("conditions_raw") or []))
    return re.search(cond["rx"], text, re.I) is not None


def status_key(t: dict) -> tuple:
    st = t.get("status")
    return (AP.STATUS_ORDER.index(st) if st in AP.STATUS_ORDER else 99,
            "".join(chr(255 - ord(ch)) for ch in (t.get("start_date") or "0000")), t.get("nct_id", ""))


def clean_intervention(name: str) -> str:
    name = re.sub(r"\s*\([^)]*\)", "", name or "").strip()
    name = re.split(r"\s\d+(\.\d+)?\s?%", name)[0].strip()
    m = DOSE_RX.search(name)
    if m:
        name = re.split(r"\s\d", name[:m.start()].strip())[0].strip()
    return name.strip(" ,;:-")


def trial_interventions(t: dict) -> list:
    """[(display name, type)] for the treatment arms of a trial."""
    out = []
    for it in t.get("interventions_typed") or []:
        typ = (it.get("type") or "").upper()
        roles = set(it.get("arm_roles") or [])
        raw = it.get("name") or ""
        if typ not in TREAT_TYPES or (roles and roles <= COMPARATOR_ONLY) or NOT_TREATMENT_RX.search(raw):
            continue
        name = clean_intervention(raw)
        if len(name) < 3 or name.lower() in ag.TRIAL_SKIP_AGENTS:
            continue
        out.append((ag.normalize_agent(name), typ))
    return out


def first_sentence_with(text: str, rx) -> str:
    for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", text or ""):
        sent = sent.strip()
        if 30 <= len(sent) <= 420 and rx.search(sent) and not DOSE_RX.search(sent):
            return sent
    return ""


def old_description(cond: dict) -> str:
    """The description paragraph of the existing condition page, without its first
    sentence when that sentence only describes the feed."""
    src = (ROOT / cond["old"]).read_text(encoding="utf-8")
    m = re.search(r'<p class="condition-desc">(.*?)</p>', src, re.S)
    if not m:
        sys.exit(f"no condition-desc paragraph in {cond['old']}")
    text = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
    text = re.sub(r"\s+", " ", text)
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    if sents and re.search(r"automated (collection|feed|selection)|this page shows|^research on", sents[0], re.I):
        sents = sents[1:]
    return " ".join(sents)


# --------------------------------------------------------------------------- html bits
def url_for(cond: dict, key: str) -> str:
    suffix = dict((k, p) for k, p, _ in PAGES)[key]
    return f"{SITE}/conditions/{cond['slug']}/{suffix}"


def rel_for(cond: dict, key: str) -> str:
    return url_for(cond, key)[len(SITE):]


def cond_nav(cond: dict, current: str) -> str:
    items = []
    for key, _, label in PAGES:
        if key == current:
            items.append(f'<span aria-current="page">{e(label)}</span>')
        else:
            items.append(f'<a href="{rel_for(cond, key)}">{e(label)}</a>')
    return f'<nav class="cd-nav" aria-label="{e(cond["short"])} pages">{"".join(items)}</nav>'


def json_ld(cond: dict, key: str, title: str, desc: str, crumb: str, citations: list | None = None) -> str:
    url = url_for(cond, key)
    page = {"@type": "MedicalWebPage", "@id": url + "#webpage", "url": url, "name": title,
            "description": desc, "inLanguage": "en", "isPartOf": {"@id": SITE + "/#website"},
            "publisher": {"@id": ORG_ID}, "dateModified": TODAY,
            "about": {"@type": "MedicalCondition", "name": cond["name"]},
            "breadcrumb": {"@id": url + "#breadcrumb"}}
    if citations:
        page["citation"] = citations
    items = [{"@type": "ListItem", "position": 1, "name": "Research tracker", "item": SITE + "/"},
             {"@type": "ListItem", "position": 2, "name": "Conditions", "item": SITE + "/conditions/"},
             {"@type": "ListItem", "position": 3, "name": cond["short"], "item": url_for(cond, "overview")}]
    if key != "overview":
        items.append({"@type": "ListItem", "position": 4, "name": crumb, "item": url})
    graph = [{"@type": "WebSite", "@id": SITE + "/#website", "url": SITE + "/",
              "name": "Open Source Medicine — Research Tracker", "publisher": {"@id": ORG_ID}, "inLanguage": "en"},
             page, {"@type": "BreadcrumbList", "@id": url + "#breadcrumb", "itemListElement": items}]
    body = json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False, indent=1)
    return '<script type="application/ld+json">\n' + body.replace("</", "<\\/") + "\n</script>"


def page(cond: dict, key: str, title: str, desc: str, h1: str, eyebrow: str, answer: str,
         sections: str, stats: list, robots: str, draft: bool, extra_css: str = "",
         citations: list | None = None) -> str:
    crumb = dict((k, lab) for k, _, lab in PAGES)[key]
    crumbs = (f'<a href="/index.html">Research tracker</a><span aria-hidden="true">›</span>'
              f'<a href="/conditions/">Conditions</a><span aria-hidden="true">›</span>')
    if key == "overview":
        crumbs += f'<span aria-current="page">{e(cond["short"])}</span>'
    else:
        crumbs += (f'<a href="{rel_for(cond, "overview")}">{e(cond["short"])}</a><span aria-hidden="true">›</span>'
                   f'<span aria-current="page">{e(crumb)}</span>')
    banner = (f'<div class="cd-draft" role="note"><div class="ag-wrap">Draft awaiting review. This page is not '
              f'in search results yet.</div></div>') if draft else ""
    stat_html = "".join(f'<div class="ag-stat"><b>{e(str(v))}</b><span>{e(k)}</span></div>' for k, v in stats)
    body = f"""<nav class="osmf-crumbs ag-crumbs" aria-label="Breadcrumb"><div class="ag-wrap">{crumbs}</div></nav>
<div class="ag-status" role="note"><div class="ag-wrap">{AP.STATUS_BANNER}</div></div>
{banner}
<header class="hero ag-hero"><div class="ag-wrap">
<span class="osmf-eyebrow">{e(eyebrow)}</span>
<h1>{e(h1)}</h1>
<div class="ag-stats">{stat_html}</div>
{cond_nav(cond, key)}
</div></header>
<main class="ag-main"><div class="ag-wrap">
<p class="cd-answer">{answer}</p>
{sections}
</div></main>"""
    head = AP.page_head(title, desc, url_for(cond, key), robots, json_ld(cond, key, title, desc, crumb, citations))
    head = head.replace("</head>", EXTRA_CSS + extra_css + "\n</head>", 1)
    return f"<!DOCTYPE html>\n<html lang=\"en\">\n{head}\n<body>\n{body}\n</body>\n</html>\n"


def section(sid: str, h2: str, sub: str, inner: str) -> str:
    sub_html = f'<p class="ag-sub">{sub}</p>' if sub else ""
    return f'<section class="ag-section" id="{sid}">\n<h2>{e(h2)}</h2>\n{sub_html}\n{inner}\n</section>'


def study_li(s: dict, extra: str = "") -> str:
    title = s.get("title") or ""
    if DOSE_RX.search(title):
        title = "Title on PubMed"
    meta = " · ".join(x for x in ((s.get("journal") or "").strip(), (s.get("pub_date") or "")[:10]) if x)
    return (f'<li><span class="ag-ref-title">{e(title)}</span>{extra}'
            f'<span class="ag-muted"><a href="https://pubmed.ncbi.nlm.nih.gov/{e(s["pmid"])}/" rel="noopener">'
            f'PMID {e(s["pmid"])}</a>{" · " + e(meta) if meta else ""}</span></li>')


def method_section(extra: str = "") -> str:
    return section("method", "How this page is made", "",
                   "<p>Everything on this page is rendered from the tracker's data: PubMed records in "
                   "the daily feed, registered trials from ClinicalTrials.gov, and the "
                   '<a href="/data/therapeutic_agents.json">therapeutic agents</a> file. Trials are matched to '
                   "a condition by the conditions and title the registry lists. Doses are not shown, and "
                   "sentences that carry a dose are left out. Nothing here is medical advice.</p>" + extra)


def plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def join_names(names: list) -> str:
    names = [e(n) for n in names]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


# ------------------------------------------------------------- sourced overview sections
def load_condition_sections(slug: str) -> dict | None:
    """data/condition-sections/<slug>.json, or None when the condition has none."""
    path = SECTIONS_DIR / f"{slug}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def cite_html(nums: list) -> str:
    """Numbered markers such as [1, 2], each linking to its entry in the source list."""
    if not nums:
        return ""
    return '<span class="cd-cite">[' + ", ".join(f'<a href="#src-{n}">{n}</a>' for n in nums) + "]</span>"


def sourced_sentence(s: dict) -> str:
    text = e(s["text"])
    link = s.get("link")
    if link:
        anchor = e(link["anchor"])
        text = text.replace(anchor, f'<a href="{e(link["href"])}">{anchor}</a>', 1)
    marker = cite_html(s.get("cite", []))
    return f"{text} {marker}" if marker else text


def evidence_table(block: dict) -> str:
    head = "".join(f'<th scope="col">{h}</th>' for h in
                   ("Evidence type", "What was studied", "Who", "What was found", "Limits", "Sources"))
    rows = []
    for r in block["rows"]:
        cells = "".join(f"<td>{e(r[k]) if r[k] else '—'}</td>" for k in ("studied", "who", "found", "limits"))
        rows.append(f'<tr><th scope="row">{e(r["type"])}</th>{cells}<td>{cite_html(r["cite"]) or "—"}</td></tr>')
    return (f'<div class="cd-ev-wrap cd-evidence-level"><table class="cd-ev"><caption>{e(block["caption"])}'
            f'</caption><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def sourced_sections(cs: dict) -> str:
    out = []
    for sec in cs["sections"]:
        inner = []
        for block in sec["blocks"]:
            if block["type"] == "p":
                inner.append("<p>" + " ".join(sourced_sentence(s) for s in block["sentences"]) + "</p>")
            else:
                inner.append(evidence_table(block))
        out.append(section(sec["id"], sec["heading"], "", '<div class="cd-text">' + "\n".join(inner) + "</div>"))
    return "\n".join(out)


def source_title(s: dict) -> str:
    """A source's title as shown in the source list and the JSON-LD; one that carries a dose is replaced."""
    return s["title"] if not DOSE_RX.search(s["title"]) else "Title on PubMed."


def source_list(cs: dict) -> str:
    lis = []
    for s in cs["sources"]:
        title = source_title(s)
        doi =(f' · <a href="https://doi.org/{e(s["doi"])}" rel="noopener">doi:{e(s["doi"])}</a>'
               if s.get("doi") else "")
        lis.append(f'<li id="src-{s["n"]}">{e(s["authors"])} ({e(s["year"])}). {e(title)} <i>{e(s["journal"])}</i>. '
                   f'{e(s["publication_types"])}. <span class="ag-muted"><a href="https://pubmed.ncbi.nlm.nih.gov/'
                   f'{e(s["pmid"])}/" rel="noopener">PMID {e(s["pmid"])}</a>{doi}</span></li>')
    # A file with an intro and no sections (ME/CFS) lists the sources of the description at the top.
    heading = "Sources for the sections above" if cs["sections"] else "Sources for the description at the top"
    return section("primary-sources", heading,
                   f"Numbered in the order they are first cited. PubMed records retrieved {e(cs['retrieved'])}.",
                   f'<ol class="cd-sources">{"".join(lis)}</ol>')


def source_citations(cs: dict) -> list:
    """JSON-LD citation entries for the numbered sources."""
    out = []
    for s in cs["sources"]:
        c = {"@type": "ScholarlyArticle", "name": source_title(s), "datePublished": s["year"],
             "url": f"https://pubmed.ncbi.nlm.nih.gov/{s['pmid']}/"}
        if s.get("doi"):
            c["sameAs"] = f"https://doi.org/{s['doi']}"
        out.append(c)
    return out


def sections_method(cs: dict) -> str:
    first, last = cs["sections"][0]["heading"], cs["sections"][-1]["heading"]
    if cs.get("searches"):
        trace = ("the searches the sections report are described with their run date and record count, and every "
                 "number comes from a cited source or a logged search")
    else:
        trace = "and every number comes from a cited source"
    return (f"<p>The sections from “{e(first)}” to “{e(last)}” are not from the daily feed: they were written for "
            "this page from the abstracts of the numbered sources, found through PubMed searches run on "
            f"{e(cs['searched'])}. Sentences drawn from those sources cite them by number, {trace}. Sentences that "
            "begin “Our reading” are our synthesis of the cited sources rather than the finding of any one study. "
            "The Evidence Level tables show what kind of study each claim rests on.</p>")


# --------------------------------------------------------------------------- pages
def build_treatments(cond, trials, studies_by_agent, slug_map, flagged):
    rows = {}
    for t in trials:
        for name, typ in trial_interventions(t):
            r = rows.setdefault(name, {"name": name, "types": set(), "trials": {}, "studies": 0})
            r["types"].add(typ)
            r["trials"][t["nct_id"]] = t
    for name, n in studies_by_agent.items():
        r = rows.setdefault(name, {"name": name, "types": set(), "trials": {}, "studies": 0})
        r["studies"] = n
    out = []
    for r in rows.values():
        trs = list(r["trials"].values())
        high = any("3" in (t.get("phase") or "") or "4" in (t.get("phase") or "") for t in trs)
        best = max(trs, key=lambda t: AP.PHASE_RANK.get(t.get("phase", ""), 0)) if trs else None
        r["level"] = ag.determine_evidence_level(r["studies"], len(trs), high)
        r["phase"] = AP.PHASE_LABEL.get(best.get("phase", ""), "") if best else ""
        r["recruiting"] = sum(1 for t in trs if t.get("status") in ("RECRUITING", "ENROLLING_BY_INVITATION"))
        r["slug"] = slug_map.get(r["name"]) if r["name"] not in flagged else None
        out.append(r)
    lv = {k: i for i, k in enumerate(AP.LEVEL_ORDER)}
    out.sort(key=lambda r: (-lv.get(r["level"], -1), -len(r["trials"]), -r["studies"], r["name"].lower()))
    return out


def treatments_page(cond, rows, trials, studies, robots, draft):
    n_trials = len({nct for r in rows for nct in r["trials"]})
    top = [r["name"] for r in rows if r["trials"]][:3] or [r["name"] for r in rows][:3]
    with_trials = sum(1 for r in rows if r["trials"])
    answer = (f"{plural(len(rows), 'drug, supplement, device or therapy has', 'drugs, supplements, devices and therapies have')} "
              f"been tested in {plural(n_trials, 'registered trial', 'registered trials')} that name "
              f"{e(cond['match'])}, or studied in PubMed records the tracker links to {e(cond['short'])}.")
    if top:
        answer += f" The most-tested in trials: {join_names(top)}."
    answer += (" A listing means a treatment was studied, not that it helps: open the trial or study for its "
               "results, and talk to a clinician about any treatment.")
    trs = []
    for r in rows:
        link = (f'<a href="/agents/{e(r["slug"])}/">{e(r["name"])} for {e(cond["short"])}</a>'
                if r["slug"] else e(r["name"]))
        types = ", ".join(sorted(TYPE_LABEL.get(t, t.title()) for t in r["types"])) or "Not recorded"
        ncts = ", ".join(f'<a href="https://clinicaltrials.gov/study/{e(n)}" rel="noopener">{e(n)}</a>'
                         for n in list(r["trials"])[:4])
        more = f' <span class="ag-muted">+{len(r["trials"]) - 4} more</span>' if len(r["trials"]) > 4 else ""
        trs.append(f'<tr><td>{link}</td><td>{e(types)}</td><td>{len(r["trials"])}</td>'
                   f'<td>{r["studies"]}</td><td class="ag-nowrap">{e(r["phase"]) or "—"}</td>'
                   f'<td class="ag-nowrap">{AP.level_html(r["level"])}</td><td>{ncts}{more}</td></tr>')
    table = (f'<div class="ag-table-wrap"><table class="ag-table ag-table--plain">'
             f'<thead><tr><th scope="col">Treatment studied</th><th scope="col">Type</th><th scope="col">Trials</th>'
             f'<th scope="col">Studies</th><th scope="col">Highest phase</th><th scope="col">Evidence level</th>'
             f'<th scope="col">Trial records</th></tr></thead><tbody>{"".join(trs)}</tbody></table></div>')
    recent = "".join(study_li(s) for s in studies[:5])
    sections = (section("treatments", f"Treatments studied for {cond['short']}",
                        f"{plural(len(rows), 'entry', 'entries')}; {with_trials:,} with at least one registered trial. "
                        "Sorted by evidence level, then by number of trials.", table)
                + (section("recent-studies", f"Recent studies on {cond['short']}",
                           "The newest PubMed records in the tracker's feed for this condition.",
                           f'<ul class="ag-refs">{recent}</ul>') if recent else "")
                + method_section(
                    "<p>The evidence level counts the records linked to a treatment for this condition. It does not "
                    "rate study quality or results. Moderate: at least one phase 3 or phase 4 trial, or at least 2 "
                    "trials and 5 studies. Preliminary: at least one trial, or at least 3 studies. Anecdotal: 1 or 2 "
                    "studies and no trial. Placebo, sham, usual-care, diagnostic and measurement arms are not counted "
                    "as treatments.</p>"))
    desc = (f"{len(rows):,} treatments studied for {cond['short']}: drugs, supplements, devices and therapies in "
            f"{n_trials:,} registered trials and PubMed studies, with phase and evidence level.")
    return page(cond, "treat", cond["t_treat"], desc, f"{cond['short']} treatments studied", "Treatments studied",
                answer, sections, [("Treatments", len(rows)), ("Trials", n_trials),
                                   ("Recruiting", sum(1 for t in trials if t.get("status") in ("RECRUITING", "ENROLLING_BY_INVITATION")))],
                robots, draft)


def trials_page(cond, trials, studies, robots, draft):
    rec = [t for t in trials if t.get("status") in ("RECRUITING", "ENROLLING_BY_INVITATION")]
    nyr = [t for t in trials if t.get("status") == "NOT_YET_RECRUITING"]
    done = [t for t in trials if t.get("status") == "COMPLETED"]
    answer = (f"{plural(len(trials), 'trial', 'trials')} on ClinicalTrials.gov name {e(cond['match'])} as a "
              f"condition or in the title. {plural(len(rec), 'is', 'are')} recruiting now, {len(nyr):,} not yet recruiting and "
              f"{len(done):,} completed. Recruiting trials are listed first; each links to its registry record, "
              f"where eligibility and contacts are given.")
    trs = []
    for t in trials:
        nct, st, ph = t.get("nct_id", ""), t.get("status", ""), t.get("phase", "")
        s_label, s_kind = AP.STATUS_LABEL.get(st, (st.replace("_", " ").capitalize(), ""))
        names = sorted({n for n, _ in trial_interventions(t)})
        title = t.get("title") or ""
        if DOSE_RX.search(title):
            title = "Title on ClinicalTrials.gov"
        enr = t.get("enrollment")
        trs.append(f'<tr><td><a href="https://clinicaltrials.gov/study/{e(nct)}" rel="noopener">{e(nct)}</a></td>'
                   f'<td>{e(title)}</td><td class="ag-nowrap">{AP.pill(s_label, s_kind) if st else ""}</td>'
                   f'<td class="ag-nowrap">{AP.pill(AP.PHASE_LABEL.get(ph, ph)) if ph else ""}</td>'
                   f'<td>{e(", ".join(names[:4])) or "<span class=ag-muted>Not a treatment trial</span>"}</td>'
                   f'<td class="ag-nowrap">{e((t.get("start_date") or "")[:7])}</td>'
                   f'<td>{e(str(enr)) if enr not in (None, "") else ""}</td></tr>')
    table = (f'<div class="ag-table-wrap"><table class="ag-table">'
             f'<thead><tr><th scope="col">NCT ID</th><th scope="col">Title</th><th scope="col">Status</th>'
             f'<th scope="col">Phase</th><th scope="col">Treatments tested</th><th scope="col">Start</th>'
             f'<th scope="col">Enrolment</th></tr></thead><tbody>{"".join(trs)}</tbody></table></div>')
    recent = "".join(study_li(s) for s in studies[:5])
    sections = (section("trials", f"{cond['short']} trials", "Recruiting first, then by start date, newest first.", table)
                + (section("recent-studies", f"Recent studies on {cond['short']}",
                           "The newest PubMed records in the tracker's feed for this condition.",
                           f'<ul class="ag-refs">{recent}</ul>') if recent else "")
                + method_section("<p>Status, phase and dates are as the registry reported them on the date of the "
                                 "tracker's last trial update. Check the registry record before acting on any of it."
                                 "</p>"))
    desc = (f"{len(trials):,} {cond['short']} clinical trials from ClinicalTrials.gov: {len(rec):,} recruiting, "
            f"{len(done):,} completed. Phase, status, start date and treatments tested.")
    return page(cond, "trials", cond["t_trials"], desc, f"{cond['short']} clinical trials", "Clinical trials", answer,
                sections, [("Trials", len(trials)), ("Recruiting", len(rec)), ("Completed", len(done))], robots, draft)


def symptoms_page(cond, studies, robots, draft):
    rows = []
    for label, rx in SYMPTOMS:
        crx = re.compile(rx, re.I)
        hits = []
        for s in studies:
            q = first_sentence_with(s.get("abstract") or "", crx)
            if q:
                hits.append((s, q))
        if hits:
            rows.append((label, hits))
    rows.sort(key=lambda r: -len(r[1]))
    dates = sorted((s.get("pub_date") or "")[:10] for s in studies if s.get("pub_date"))
    span = f" published {dates[0]} to {dates[-1]}" if dates else ""
    top = [f"{lab.lower()} ({len(h)})" for lab, h in rows[:3]]
    answer = (f"Across the {plural(len(studies), 'PubMed abstract', 'PubMed abstracts')} in the tracker's "
              f"{e(cond['short'])} research feed{e(span)}, the symptoms named most often are {join_names(top) or 'not recorded'}. "
              "Each entry quotes the sentence that names the symptom. The counts show how many abstracts mention it, "
              "not how common it is in patients.")
    blocks = []
    for label, hits in rows:
        lis = "".join(study_li(s, f'<span class="cd-quote">“{e(q)}”</span>') for s, q in hits[:4])
        more = f'<p class="ag-muted">{len(hits) - 4} more abstracts mention it.</p>' if len(hits) > 4 else ""
        blocks.append(section("s-" + re.sub(r"[^a-z]+", "-", label.lower()).strip("-"), label,
                              plural(len(hits), "abstract names it", "abstracts name it"),
                              f'<ul class="ag-refs">{lis}</ul>{more}'))
    desc = (f"{cond['short']} symptoms named in {len(studies):,} recent PubMed abstracts, with the quoted sentence and "
            "a link to each study.")
    return page(cond, "symptoms", cond["t_symptoms"], desc, f"{cond['short']} symptoms named in research", "Symptoms",
                answer, "".join(blocks) + method_section(), [("Abstracts", len(studies)), ("Symptoms named", len(rows))],
                robots, draft)


def diagnosis_page(cond, studies, trials, robots, draft):
    hits = []
    for s in studies:
        q = first_sentence_with((s.get("title") or "") + ". " + (s.get("abstract") or ""), DIAG_RX)
        if q:
            hits.append((s, q))
    diag_trials = [t for t in trials if any((it.get("type") or "").upper() == "DIAGNOSTIC_TEST"
                                            for it in t.get("interventions_typed") or [])]
    answer = (f"Of the {plural(len(studies), 'PubMed abstract', 'PubMed abstracts')} in the tracker's "
              f"{e(cond['short'])} research feed, {len(hits):,} discuss diagnosis, criteria or testing; their sentences are quoted below with links, "
              f"so you can read how each study defines or tests for {e(cond['short'])}. "
              f"{plural(len(diag_trials), 'registered trial tests', 'registered trials test')} a diagnostic method. "
              "This page does not set out criteria of its own.")
    lis = "".join(study_li(s, f'<span class="cd-quote">“{e(q)}”</span>') for s, q in hits)
    sections = section("studies", "What the studies say about diagnosis",
                       "One sentence from each abstract that mentions diagnosis, criteria or testing.",
                       f'<ul class="ag-refs">{lis}</ul>') if hits else ""
    if diag_trials:
        trs = "".join(
            f'<tr><td><a href="https://clinicaltrials.gov/study/{e(t["nct_id"])}" rel="noopener">{e(t["nct_id"])}</a></td>'
            f'<td>{e(t.get("title") or "")}</td><td>{e(", ".join(sorted({clean_intervention(it.get("name") or "") for it in t.get("interventions_typed") or [] if (it.get("type") or "").upper() == "DIAGNOSTIC_TEST"})))}</td></tr>'
            for t in diag_trials)
        sections += section("diagnostic-trials", "Trials testing diagnostic methods", "",
                            f'<div class="ag-table-wrap"><table class="ag-table ag-table--plain"><thead><tr>'
                            f'<th scope="col">NCT ID</th><th scope="col">Title</th><th scope="col">Method tested</th>'
                            f'</tr></thead><tbody>{trs}</tbody></table></div>')
    desc = f"How {cond['short']} is diagnosed in research: quoted sentences on criteria and testing from {len(hits):,} studies."
    return page(cond, "diagnosis", cond["t_diagnosis"], desc, f"How {cond['short']} is diagnosed in research",
                "Diagnosis", answer, sections + method_section(),
                [("Studies quoted", len(hits)), ("Diagnostic trials", len(diag_trials))], robots, draft)


def overview_page(cond, studies, trials, n_treat, robots, draft):
    cs = load_condition_sections(cond["slug"])
    intro = cs.get("intro") if cs else None
    # A sections file with an intro supplies the description at the top, with its source markers;
    # other conditions keep the description carried over from their research feed page.
    desc_html = " ".join(sourced_sentence(s) for s in intro) if intro else e(old_description(cond))
    dates = sorted((s.get("pub_date") or "")[:10] for s in studies if s.get("pub_date"))
    rec = sum(1 for t in trials if t.get("status") in ("RECRUITING", "ENROLLING_BY_INVITATION"))
    journals = Counter((s.get("journal") or "").strip() for s in studies if s.get("journal"))
    facts = (f"The tracker's {e(cond['short'])} research feed holds {plural(len(studies), 'PubMed study', 'PubMed studies')}"
             + (f" published {e(dates[0])} to {e(dates[-1])}" if dates else "")
             + f". It also lists {plural(len(trials), 'registered trial', 'registered trials')} ({rec:,} recruiting) "
             f"and {plural(n_treat, 'treatment', 'treatments')} studied.")
    answer = f"{desc_html} {facts}"
    cards = []
    for key, _, label in PAGES[1:]:
        note = {"treat": f"{n_treat:,} drugs, supplements, devices and therapies",
                "trials": f"{len(trials):,} registered trials, recruiting first",
                "symptoms": "Symptoms named in study abstracts (draft)",
                "diagnosis": "How studies define and test for it (draft)"}[key]
        cards.append(f'<a class="cd-card" href="{rel_for(cond, key)}"><b>{e(label)}</b><span>{e(note)}</span></a>')
    for href, label, note in cond.get("see_also", []):
        cards.append(f'<a class="cd-card" href="{e(href)}"><b>{e(label)}</b><span>{e(note)}</span></a>')
    lis = "".join(study_li(s) for s in studies)
    jl = "; ".join(f"{e(j)} ({n})" for j, n in journals.most_common(3))
    sourced = (sourced_sections(cs) + "\n" + source_list(cs)) if cs else ""
    sections = (section("pages", f"{cond['short']}: more pages", "", f'<div class="cd-cards">{"".join(cards)}</div>')
                + sourced
                + section("studies", f"Latest {cond['short']} research",
                          f"{plural(len(studies), 'study', 'studies')} from PubMed, newest first."
                          + (f" Journals with the most: {jl}." if jl else ""),
                          f'<ul class="ag-refs">{lis}</ul>'
                          f'<p class="ag-muted">Search the full feed on the <a href="/{e(cond["old"])}">'
                          f'{e(cond["short"])} research feed</a>.</p>')
                + method_section(("<p>The description at the top was written for this page from the numbered "
                                  "sources, apart from its closing counts of studies, trials and treatments, "
                                  "which come from the tracker's data.</p>" if intro else
                                  "<p>The description at the top is carried over from the tracker's "
                                  f'<a href="/{e(cond["old"])}">{e(cond["short"])} research feed</a>.</p>')
                                 + (sections_method(cs) if cs and cs["sections"] else "")))
    desc = (f"What is {cond['short']}? {cond['name'][0].upper() + cond['name'][1:]}: research overview with "
            f"{len(studies):,} recent studies, {len(trials):,} clinical trials and treatments studied.")
    return page(cond, "overview", cond["t_overview"], desc, f"What is {cond['short']}?", "Condition research",
                answer, sections, [("Studies", len(studies)), ("Trials", len(trials)), ("Recruiting", rec)],
                robots, draft, SECTIONS_CSS if cs else "", source_citations(cs) if cs else None)


def index_page(summary: list) -> str:
    cards = "".join(
        f'<a class="cd-card" href="/conditions/{e(c["slug"])}/"><b>{e(c["short"])}</b>'
        f'<span>{s:,} studies · {t:,} trials · {n:,} treatments studied</span></a>'
        for c, s, t, n in summary)
    title = "Post-Viral Conditions: Research, Treatments and Trials"
    desc = ("Research hubs for POTS, MCAS, ME/CFS, long COVID, PACVS and other post-viral syndromes: studies, "
            "treatments studied and clinical trials, rendered from data.")
    url = f"{SITE}/conditions/"
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebSite", "@id": SITE + "/#website", "url": SITE + "/",
         "name": "Open Source Medicine — Research Tracker", "publisher": {"@id": ORG_ID}, "inLanguage": "en"},
        {"@type": "CollectionPage", "@id": url + "#webpage", "url": url, "name": title, "description": desc,
         "inLanguage": "en", "isPartOf": {"@id": SITE + "/#website"}, "publisher": {"@id": ORG_ID},
         "breadcrumb": {"@id": url + "#breadcrumb"}},
        {"@type": "BreadcrumbList", "@id": url + "#breadcrumb", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Research tracker", "item": SITE + "/"},
            {"@type": "ListItem", "position": 2, "name": "Conditions", "item": url}]}]}
    ld_html = ('<script type="application/ld+json">\n'
               + json.dumps(ld, ensure_ascii=False, indent=1).replace("</", "<\\/") + "\n</script>")
    head = AP.page_head(title, desc, url, "", ld_html).replace("</head>", EXTRA_CSS + "\n</head>", 1)
    body = f"""<nav class="osmf-crumbs ag-crumbs" aria-label="Breadcrumb"><div class="ag-wrap">
<a href="/index.html">Research tracker</a><span aria-hidden="true">›</span><span aria-current="page">Conditions</span>
</div></nav>
<header class="hero ag-hero"><div class="ag-wrap">
<span class="osmf-eyebrow">Conditions</span>
<h1>Post-viral conditions</h1>
</div></header>
<main class="ag-main"><div class="ag-wrap">
<p class="cd-answer">Each condition has a research overview, a table of treatments studied, its registered clinical trials, and draft pages on symptoms and diagnosis. Every page is rendered from the tracker's data.</p>
<div class="cd-cards">{cards}</div>
</div></main>"""
    return f"<!DOCTYPE html>\n<html lang=\"en\">\n{head}\n<body>\n{body}\n</body>\n</html>\n"


# --------------------------------------------------------------------------- old pages
CANON_TAG = re.compile(r'<link\b(?=[^>]*\brel\s*=\s*["\']?canonical\b)[^>]*>', re.I)
OG_URL = re.compile(r'<meta\b(?=[^>]*\bproperty\s*=\s*["\']og:url["\'])[^>]*>', re.I)


def point_old_page(cond: dict, dry: bool) -> str:
    path = ROOT / cond["old"]
    src = path.read_text(encoding="utf-8")
    target = url_for(cond, "overview")
    tag = f'<link rel="canonical" href="{target}">'
    head, rest = src.split("</head>", 1)
    if CANON_TAG.search(head):
        new_head = CANON_TAG.sub(tag, head, count=1)
    else:
        new_head = head + tag + "\n"
    new_head = OG_URL.sub(f'<meta property="og:url" content="{target}">', new_head, count=1)
    new = new_head + "</head>" + rest
    if new != src and not dry:
        path.write_text(new, encoding="utf-8")
    return "changed" if new != src else "unchanged"


# --------------------------------------------------------------------------- review queue
def update_review_queue(entries: dict, built_prefixes: list, dry: bool) -> None:
    """Add or refresh this script's entries; drop its stale entries for the conditions
    built in this run (a page that now passes the gate leaves the queue)."""
    queue = []
    if REVIEW_QUEUE.exists():
        queue = json.loads(REVIEW_QUEUE.read_text(encoding="utf-8"))
    queue = [q for q in queue if not (q.get("source") == "build_condition_pages.py"
                                      and q["path"].startswith(tuple(built_prefixes))
                                      and q["path"] not in entries)]
    by_path = {q["path"]: q for q in queue}
    for path, reason in entries.items():
        q = by_path.get(path)
        if q:
            q["reason"] = reason
        else:
            queue.append({"path": path, "status": "pending", "added": TODAY, "reason": reason,
                          "source": "build_condition_pages.py"})
    queue.sort(key=lambda q: q["path"])
    if not dry:
        REVIEW_QUEUE.write_text(json.dumps(queue, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- main
def main() -> None:
    ap_ = argparse.ArgumentParser(description="Build the condition hub pages.")
    ap_.add_argument("--dry-run", "-n", action="store_true")
    ap_.add_argument("--only", nargs="*", help="condition slugs to build (the index is skipped)")
    ap_.add_argument("--point-old-pages", action="store_true",
                     help="give pots.html etc. a canonical link to conditions/<c>/")
    args = ap_.parse_args()

    slug_map = AP.load_agent_slugs()
    flagged = AP.load_flagged_names()
    agents = json.loads(AP.AGENTS_FILE.read_text(encoding="utf-8")).get("agents", [])
    valid = [a for a in agents if a.get("Therapeutic Agent") not in flagged]
    evidence = AP.Evidence()
    studies_per_cond = defaultdict(dict)       # agent condition label -> {agent name: n studies}
    for a in valid:
        ev = evidence.for_agent(a)
        for r in AP.condition_rows(a, ev):
            if r["studies"]:
                studies_per_cond[r["condition"]][a["Therapeutic Agent"]] = r["studies"]
    all_trials = load_trials()

    only = set(args.only or [])
    queue, summary = {}, []
    for cond in CONDITIONS:
        if only and cond["slug"] not in only:
            continue
        studies = load_studies(cond["slug"])
        trials = sorted((t for t in all_trials if trial_matches(t, cond)), key=status_key)
        rows = build_treatments(cond, trials, studies_per_cond.get(cond["agent_cond"], {}), slug_map, flagged)
        summary.append((cond, len(studies), len(trials), len(rows)))
        built = {
            "overview": lambda r, d: overview_page(cond, studies, trials, len(rows), r, d),
            "treat": lambda r, d: treatments_page(cond, rows, trials, studies, r, d),
            "trials": lambda r, d: trials_page(cond, trials, studies, r, d),
            "symptoms": lambda r, d: symptoms_page(cond, studies, r, d),
            "diagnosis": lambda r, d: diagnosis_page(cond, studies, trials, r, d),
        }
        for key, suffix, _ in PAGES:
            rel = f"conditions/{cond['slug']}/{suffix}"
            draft = key in DRAFT_PAGES
            robots = NOINDEX if (draft or rel in HOLD) else ""
            note = ""
            n_treat_trials = len({n for r in rows for n in r["trials"]})
            floor = {"treat": (len(rows) < MIN_TREATMENTS or n_treat_trials < MIN_TREATMENT_TRIALS,
                               f"only {plural(len(rows), 'treatment', 'treatments')} and {plural(n_treat_trials, 'trial', 'trials')} in the data"),
                     "trials": (len(trials) < MIN_TRIALS, f"only {plural(len(trials), 'trial', 'trials')} in the data")}.get(key)
            if not robots and floor and floor[0]:
                robots = NOINDEX
                note = f"noindex (data floor: {floor[1]})"
                queue[rel] = f"Data floor: {floor[1]}. Indexes on its own when the data grows."
            html_out = built[key](robots, draft)
            if not robots:
                res = thin_gate(html_out, min_words=MIN_WORDS, corpus_dir=None)
                if not res.indexable:
                    html_out = built[key](NOINDEX, draft)
                    note = "noindex (thin-content gate: " + "; ".join(res.reasons) + ")"
                    queue[rel] = "Thin-content gate: " + "; ".join(res.reasons) + ". Indexes on its own when the data grows."
            if draft:
                queue[rel] = ("Drafted page (brief rule): sentences are quoted from study abstracts in the tracker's "
                              "feed; review before indexing.")
                note = "draft, noindex"
            if rel in HOLD:
                queue[rel] = HOLD[rel]
                note = "held, noindex"
            out = ROOT / rel / "index.html"
            print(f"  {rel:48} {note}")
            if not args.dry_run:
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(html_out, encoding="utf-8")
        if args.point_old_pages:
            print(f"  {cond['old']:48} canonical -> /conditions/{cond['slug']}/: {point_old_page(cond, args.dry_run)}")

    if not only:
        if not args.dry_run:
            OUT.mkdir(parents=True, exist_ok=True)
            (OUT / "index.html").write_text(index_page(summary), encoding="utf-8")
        print("  conditions/index.html")
    update_review_queue(queue, [f"conditions/{c['slug']}/" for c, *_ in summary], args.dry_run)
    print(f"\n{len(summary)} conditions; review queue: {len(queue)} page(s)")
    for c, s, t, n in summary:
        print(f"  {c['short']:22} studies={s:4} trials={t:4} treatments={n:4}")


if __name__ == "__main__":
    main()
