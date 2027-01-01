#!/usr/bin/env python3
"""
Generate one HTML page per disease showing:
  - Disease overview card (remission rates, primary barrier, from CSV)
  - Biomarker → therapeutic agent table (from pipeline JSON results)
  - Clinical trials section (from ClinicalTrials.gov v2 API, live fetch)

Output: research-tracker/chronic-disease-interventions/{slug}.html

Usage:
    # From research-tracker/ directory:
    python -m biomarker_pipeline.generate_disease_pages
    python -m biomarker_pipeline.generate_disease_pages --skip-trials
"""
import argparse
import csv
import json
import logging
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from disease_pipeline.adapters.burden.loader import get_burden_for_slug
from disease_pipeline.adapters.remission.hero import hero_burden_html, hero_remission_html, link_pmids
from disease_pipeline.light_theme import LIGHT_CSS, restyle_html
from disease_pipeline.site_nav import GOOGLE_ANALYTICS_SNIPPET

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

DB100_PATH   = Path(__file__).parent.parent / "disease_pipeline" / "seeds" / "disease_db_100.json"
CSV_PATH     = Path(__file__).parent.parent / "cure_vs_chronic_50.csv"  # legacy fallback
RESULTS_DIR  = Path(__file__).parent / "results" / "biomarkers"
DISEASE_AGENTS_DIR = Path(__file__).parent / "results" / "disease_agents"
ATLAS_DATA_DIR = Path(__file__).parent.parent / "data" / "biomarkers"
OUTPUT_DIR   = Path(__file__).parent.parent / "chronic-disease-interventions"

CT_API       = "https://clinicaltrials.gov/api/v2/studies"
NOW_ISO      = datetime.now(timezone.utc).strftime("%Y-%m-%d")

# Evidence tier badge colours
TIER_COLOUR = {
    "clinical":     "#22c55e",   # green
    "mechanistic":  "#4a9eff",   # blue
    "correlative":  "#f59e0b",   # amber
}

TIER_LABEL = {
    "clinical":     "Clinical",
    "mechanistic":  "Mechanistic",
    "correlative":  "Correlative",
}

DIRECTION_SYMBOL = {
    "inhibits":   "↓",
    "decreases":  "↓",
    "activates":  "↑",
    "increases":  "↑",
    "modulates":  "~",
    "unclear":    "?",
}


# ── helpers ──────────────────────────────────────────────────────────────────

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


# Manifest slugs that differ from the page file names already indexed by
# search engines. Both the output file and the canonical URL use the override
# so a regeneration never creates a competing duplicate.
PAGE_SLUG_OVERRIDES = {
    "alzheimers-disease-and-other-dementias": "alzheimer-s-disease-and-other-dementias",
    "migraine-disorder": "migraine",
    "psoriasis-vulgaris": "psoriasis",
    "psoriasis-plaque": "psoriasis",
    "psoriasis-nail-palmoplantar": "psoriasis",
    # Legacy cure_vs_chronic_50.csv slugs (the CSV fallback in main()). The first publish wrote
    # pages under them that duplicate the disease_db_100 pages, which have more inbound links and
    # are kept; the legacy pages canonicalise to them.
    "chronic-fatigue-syndrome-me-cfs": "myalgic-encephalomyelitis-chronic-fatigue-syndrome",
    "peripheral-artery-disease": "peripheral-arterial-disease",
}


def page_slug(slug: str) -> str:
    return PAGE_SLUG_OVERRIDES.get(slug, slug)


def _load_db100_rows() -> list[dict]:
    """Load remission overview rows from disease_db_100.json."""
    if not DB100_PATH.exists():
        return []
    try:
        from disease_pipeline.adapters.remission.db100 import db100_row_for_page
        from disease_pipeline.adapters.remission.slug_map import slug_for_label
    except ImportError:
        log.warning("disease_pipeline not importable — cannot load disease_db_100")
        return []

    payload = json.loads(DB100_PATH.read_text(encoding="utf-8"))
    rows: list[dict] = []
    for entry in payload.get("diseases", []):
        label = (entry.get("disease") or "").strip()
        if not label:
            continue
        slug = slug_for_label(label)
        row = db100_row_for_page(slug)
        if not row:
            row = {
                "disease": label,
                "spontaneous_remission_rate": entry.get("spontaneous_remission_rate", ""),
                "best_intervention_remission_rate": entry.get("best_intervention_remission_rate", ""),
                "gap_size": entry.get("gap_size", ""),
                "primary_barrier": entry.get("barrier_type", ""),
                "barrier_detail": entry.get("barrier_detail", ""),
                "notes": entry.get("barrier_detail", ""),
            }
        row["disease"] = label
        row["_slug"] = slug
        rows.append(row)
    return rows


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _query_terms(label: str) -> list[str]:
    """Search terms to try in order: full label, label without parentheses,
    first slash-alternative, then each parenthetical (e.g. "PACVS")."""
    terms = [label]
    bare = re.sub(r"\s*\([^)]*\)", "", label).strip()
    terms.append(bare)
    terms.append(bare.split(" / ")[0].strip())
    for inner in re.findall(r"\(([^)]*)\)", label):
        terms.extend(t.strip() for t in inner.split("/"))
    # British spellings rarely match the registry
    terms += [t.replace("oe", "e").replace("ae", "e") for t in list(terms) if "oe" in t or "ae" in t]
    seen, out = set(), []
    for t in terms:
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def _fetch_trials(disease_name: str, max_results: int = 15) -> list[dict]:
    """Drug/biologic treatment trials whose main condition matches the page.

    The plain query.cond search below returned registry noise (mitral-valve
    and infant-feeding studies on the GERD page, caregiver and imaging
    studies on Alzheimer's), so the shared filter in
    scripts/disease_page_quality.py is used; the old search is the fallback
    if that module cannot be loaded."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "disease_page_quality", Path(__file__).resolve().parent.parent / "scripts" / "disease_page_quality.py")
        dpq = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dpq)
        return dpq.fetch_drug_trials(disease_name, max_results)
    except Exception as e:  # pragma: no cover - fallback keeps the generator usable
        log.warning("shared trial filter unavailable (%s); using unfiltered search", e)
    best: list[dict] = []
    best_term = disease_name
    for term in _query_terms(disease_name):
        studies = _fetch_trials_for_term(term, max_results)
        if len(studies) > len(best):
            best, best_term = studies, term
        if len(best) >= max_results:
            break
    if best and best_term != disease_name:
        log.info("  trials found with search term %r", best_term)
    return best


def _fetch_trials_for_term(disease_name: str, max_results: int = 15) -> list[dict]:
    params = {
        "query.cond": disease_name,
        "filter.overallStatus": "RECRUITING,ACTIVE_NOT_RECRUITING,COMPLETED",
        "format": "json",
        "pageSize": str(max_results),
        "sort": "LastUpdatePostDate:desc",
    }
    url = CT_API + "?" + urllib.parse.urlencode(params)
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "OSMF-BiomarkerPipeline/0.1 (research@opensourcemed.info)"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
        studies = []
        for s in data.get("studies", []):
            proto = s.get("protocolSection", {})
            ident = proto.get("identificationModule", {})
            status = proto.get("statusModule", {})
            design = proto.get("designModule", {})
            desc   = proto.get("descriptionModule", {})
            studies.append({
                "nct_id":    ident.get("nctId", ""),
                "title":     ident.get("briefTitle", ""),
                "status":    status.get("overallStatus", ""),
                "phase":     ", ".join(design.get("phases", [])) or "N/A",
                "start":     (status.get("startDateStruct") or {}).get("date", ""),
                "summary":   (desc.get("briefSummary", "") or "")[:300].replace("\n", " "),
            })
        return studies
    except Exception as e:
        log.warning("ClinicalTrials.gov fetch failed for '%s': %s", disease_name, e)
        return []


def _load_pipeline_results(disease: str) -> dict[str, dict]:
    """Return {gene: pipeline_output_dict} for a disease. Empty dict if not yet run."""
    slug = _slug(disease)
    disease_dir = RESULTS_DIR / slug
    results: dict[str, dict] = {}
    if not disease_dir.exists():
        return results
    for json_file in sorted(disease_dir.glob("*.json")):
        gene = json_file.stem
        try:
            results[gene] = json.loads(json_file.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning("Could not load %s: %s", json_file, e)
    return results


def _status_badge(status: str) -> str:
    colour = {
        "RECRUITING":             "#22c55e",
        "ACTIVE_NOT_RECRUITING":  "#4a9eff",
        "COMPLETED":              "#94a3b8",
        "TERMINATED":             "#ef4444",
        "WITHDRAWN":              "#ef4444",
    }.get(status.upper(), "#94a3b8")
    label = status.replace("_", " ").title()
    return f'<span style="background:{colour};color:#fff;padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:600">{_esc(label)}</span>'


# ── HTML builder ─────────────────────────────────────────────────────────────

def _biomarker_section(gene: str, data: dict) -> str:
    agents = data.get("agents", [])
    bm     = data.get("biomarker", {})
    uniprot = bm.get("uniprot_id", "")
    ensembl = bm.get("ensembl_id", "")

    ext_links = ""
    if uniprot:
        ext_links += f'<a href="https://www.uniprot.org/uniprot/{_esc(uniprot)}" target="_blank" rel="noopener" class="ext-link">UniProt</a> '
    if ensembl:
        ext_links += f'<a href="https://www.ensembl.org/id/{_esc(ensembl)}" target="_blank" rel="noopener" class="ext-link">Ensembl</a> '
    ext_links += f'<a href="https://dgidb.org/genes/{_esc(gene)}" target="_blank" rel="noopener" class="ext-link">DGIdb</a> '
    ext_links += f'<a href="https://platform.opentargets.org/target/{_esc(ensembl or gene)}" target="_blank" rel="noopener" class="ext-link">Open Targets</a>'

    if not agents:
        return f"""
        <div class="gene-card" id="gene-{_esc(gene)}">
          <div class="gene-header">
            <h3>{_esc(gene)}</h3>
            <div class="ext-links">{ext_links}</div>
          </div>
          <p class="no-data">Pipeline results not yet available for this target. Run the pipeline to populate.</p>
        </div>"""

    rows_html = ""
    for a in agents[:40]:
        tier   = a.get("evidence_tier", "correlative")
        colour = TIER_COLOUR.get(tier, "#94a3b8")
        label  = TIER_LABEL.get(tier, tier)
        direc  = a.get("direction_of_effect", "unclear")
        sym    = DIRECTION_SYMBOL.get(direc, "?")
        name   = _esc(a.get("agent_name", ""))
        potency = ""
        pdata  = a.get("potency") or {}
        if pdata.get("value") and pdata.get("measure"):
            potency = f'{pdata["value"]} {pdata.get("unit","") or ""} ({_esc(pdata["measure"])})'

        # Source link (first DGIdb or ChEMBL source with a URL)
        src_link = ""
        for src in (a.get("sources") or []):
            if src.get("url"):
                src_db = _esc(src.get("database") or "Source")
                src_link = f'<a href="{_esc(src["url"])}" target="_blank" rel="noopener">{src_db}</a>'
                break
            if src.get("pubmed_id"):
                pmid = _esc(src["pubmed_id"])
                src_link = f'<a href="https://pubmed.ncbi.nlm.nih.gov/{pmid}/" target="_blank" rel="noopener">PubMed&nbsp;{pmid}</a>'
                break

        rows_html += f"""
          <tr>
            <td class="agent-name">{name}</td>
            <td class="direction">{sym} <span class="dir-text">{_esc(direc)}</span></td>
            <td><span class="tier-badge" style="background:{colour}">{label}</span></td>
            <td class="potency">{potency}</td>
            <td class="source-link">{src_link}</td>
          </tr>"""

    total = len(agents)
    shown = min(40, total)
    more_note = f'<p class="more-note">Showing top {shown} of {total} agents ranked by evidence tier.</p>' if total > 40 else ""

    return f"""
    <div class="gene-card" id="gene-{_esc(gene)}">
      <div class="gene-header">
        <h3>{_esc(gene)}</h3>
        <div class="ext-links">{ext_links}</div>
      </div>
      <div class="table-wrap">
        <table class="agents-table">
          <thead>
            <tr>
              <th>Therapeutic Agent</th>
              <th>Effect Direction</th>
              <th>Evidence Tier</th>
              <th>Potency</th>
              <th>Source</th>
            </tr>
          </thead>
          <tbody>{rows_html}</tbody>
        </table>
      </div>
      {more_note}
    </div>"""


def _trials_section(trials: list[dict]) -> str:
    if not trials:
        return '<p class="no-data">No recent clinical trials found on ClinicalTrials.gov for this condition.</p>'
    cards = ""
    for t in trials:
        nct   = _esc(t["nct_id"])
        title = _esc(t["title"])
        phase = _esc(t["phase"])
        start = _esc(t.get("start", ""))
        summ  = _esc(t.get("summary", ""))
        badge = _status_badge(t.get("status", ""))
        url   = f"https://clinicaltrials.gov/study/{nct}"
        cards += f"""
        <div class="trial-card">
          <div class="trial-header">
            <a href="{url}" target="_blank" rel="noopener" class="trial-title">{title}</a>
            {badge}
          </div>
          <div class="trial-meta">
            <span class="trial-nct">{nct}</span>
            <span class="trial-phase">Phase: {phase}</span>
            {f'<span class="trial-start">Started: {start}</span>' if start else ""}
          </div>
          {f'<p class="trial-summary">{summ}{"..." if len(t.get("summary","")) >= 300 else ""}</p>' if summ else ""}
        </div>"""
    return cards


def _load_disease_agents(disease: str) -> list[dict]:
    """Load disease-level agent discovery results (search FROM the disease
    directly via ClinicalTrials.gov interventions + Open Targets disease
    knownDrugs), produced by run_disease_agent_discovery.py. Distinct from
    _load_pipeline_results(), which is gene-first and only finds agents
    interacting with the disease's ~10-15 curated genes."""
    path = DISEASE_AGENTS_DIR / f"{_slug(disease)}.json"
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("candidates", [])
    except Exception as e:
        log.warning("Could not load disease agents for %s: %s", disease, e)
        return []


_PHASE_LABELS = {
    "PRECLINICAL": "Preclinical", "IND": "IND", "EARLY_PHASE_1": "Early Phase 1",
    "PHASE_1": "Phase 1", "PHASE_1_2": "Phase 1/2", "PHASE_2": "Phase 2",
    "PHASE_2_3": "Phase 2/3", "PHASE_3": "Phase 3", "PREAPPROVAL": "Pre-approval",
    "APPROVAL": "Approved", "UNKNOWN": "Unknown",
}


def _disease_agents_section(candidates: list[dict], gene_first_names: set[str]) -> str:
    if not candidates:
        return (
            '<p class="no-data pending">Not yet run. '
            '<code>python -m biomarker_pipeline.run_disease_agent_discovery --disease "...''"</code></p>'
        )

    # Highlight agents this disease's curated gene panel wouldn't have found —
    # the whole point of searching from the disease instead of a gene list.
    def _norm(name: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", name.lower())

    rows_html = ""
    try:  # placebo / vehicle / device / procedure arms are not medicines
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "disease_page_quality", Path(__file__).resolve().parent.parent / "scripts" / "disease_page_quality.py")
        dpq = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dpq)
        candidates = [c for c in candidates if not dpq.is_non_drug(c.get("agent_name", ""))]
    except Exception as e:  # pragma: no cover
        log.warning("NON_DRUG filter unavailable: %s", e)
    shown = [c for c in candidates if c.get("approval_status") == "Approved" or c.get("trial_evidence")][:60]
    for c in shown:
        name = _esc(c["agent_name"])
        is_new = _norm(c["agent_name"]) not in gene_first_names
        new_badge = '<span style="background:#f59e0b;color:#1a1200;padding:2px 8px;border-radius:4px;font-size:0.72rem;font-weight:700;margin-left:0.4rem">NOT in gene-target list</span>' if is_new else ""
        phase = _PHASE_LABELS.get(c.get("max_phase") or "", c.get("max_phase") or "")
        approved = '<span style="color:#22c55e;font-weight:600">Approved</span>' if c.get("approval_status") == "Approved" else _esc(phase)
        n_trials = len(c.get("trial_evidence") or [])
        sources = ", ".join(_esc(s) for s in c.get("sources", []))
        trial_links = " ".join(
            f'<a href="https://clinicaltrials.gov/study/{_esc(e["nct_id"])}" target="_blank" rel="noopener" class="ext-link">{_esc(e["nct_id"])}</a>'
            for e in (c.get("trial_evidence") or [])[:3]
        )
        rows_html += f"""
        <div class="gene-card" style="padding:0.9rem 1.2rem">
          <div class="gene-header" style="margin-bottom:0.3rem">
            <h3 style="font-size:1rem">{name}{new_badge}</h3>
          </div>
          <p style="font-size:0.82rem;color:#8892a4;margin:0">
            {approved} &middot; {n_trials} trial{"s" if n_trials != 1 else ""} &middot; source: {sources}
            {f'<br>{trial_links}' if trial_links else ""}
          </p>
        </div>"""

    n_new = sum(1 for c in shown if _norm(c["agent_name"]) not in gene_first_names)
    summary = f'<p class="section-sub">{len(shown)} agents shown (approved or with trial evidence) &mdash; {n_new} not found by the gene-target search above.</p>'
    return summary + rows_html


def build_page(
    disease: str,
    csv_row: dict,
    pipeline_data: dict[str, dict],
    trials: list[dict],
    disease_agents: list[dict] | None = None,
) -> str:
    slug     = page_slug(_slug(disease))
    title    = _esc(disease)
    page_url = f"https://research.opensourcemed.info/chronic-disease-interventions/{slug}.html"

    spont  = _esc(csv_row.get("spontaneous_remission_rate", ""))
    best   = _esc(csv_row.get("best_intervention_remission_rate", ""))
    gap    = _esc(csv_row.get("gap_size", ""))
    barrier= _esc(csv_row.get("primary_barrier", ""))
    notes  = _esc(csv_row.get("notes", ""))
    hero_remission = hero_remission_html(csv_row, detail_anchor="#remission")
    hero_burden = hero_burden_html(get_burden_for_slug(slug, disease))

    gene_sections = ""
    if pipeline_data:
        gene_sections = "\n".join(_biomarker_section(gene, data) for gene, data in sorted(pipeline_data.items()))
    else:
        gene_sections = '<p class="no-data pending">Pipeline results not yet available. Run: <code>python -m biomarker_pipeline.run_for_diseases --skip-llm</code></p>'

    trials_html = _trials_section(trials)

    # Build gene index chips
    gene_chips = ""
    if pipeline_data:
        for gene in sorted(pipeline_data.keys()):
            n = len(pipeline_data[gene].get("agents", []))
            gene_chips += f'<a href="#gene-{_esc(gene)}" class="gene-chip">{_esc(gene)} <span class="chip-count">{n}</span></a>'

    gene_first_names = {
        re.sub(r"[^a-z0-9]+", "", (a.get("agent_name", "")).lower())
        for data in pipeline_data.values()
        for a in data.get("agents", [])
    }
    disease_agents_html = _disease_agents_section(disease_agents or [], gene_first_names)

    atlas_crosslink = ""
    if (ATLAS_DATA_DIR / f"{slug}.json").exists():
        atlas_crosslink = f"""
    <span>/</span>
    <a href="../{slug}-biomarkers.html">Biomarker Atlas &rarr;</a>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
{GOOGLE_ANALYTICS_SNIPPET}
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title} — Biomarkers &amp; Therapeutic Agents | OSMF</title>
  <meta name="description" content="Pharmacologically actionable biomarkers and therapeutic agents for {title}, with evidence tiers from DGIdb, Open Targets, ChEMBL, and peer-reviewed literature. Clinical trials from ClinicalTrials.gov.">
  <link rel="canonical" href="{page_url}">
  <meta property="og:type" content="article">
  <meta property="og:title" content="{title} — Biomarkers &amp; Therapeutic Agents | OSMF">
  <meta property="og:url" content="{page_url}">
  <meta property="og:site_name" content="Open Source Medicine Foundation">
  <meta name="twitter:card" content="summary_large_image">
  <link rel="icon" href="../favicon.png" type="image/png">
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">
  <style>
{LIGHT_CSS}  </style>
</head>
<body>

<nav>
  <div class="nav-container">
    <a href="https://opensourcemed.info" class="nav-brand">
      Open Source <span>Medicine</span>
      <span class="nav-brand-sub">Research Tracker</span>
    </a>
    <ul class="nav-links">
      <li><a href="../index.html">All Conditions</a></li>
      <li><a href="../biomarker-atlas.html">Biomarker Atlas</a></li>
      <li><a href="../clinical_trials.html">Clinical Trials</a></li>
      <li><a href="../agents.html">Agents</a></li>
      <li><a href="https://opensourcemed.info/campaign.html" class="nav-support">Support Us</a></li>
    </ul>
  </div>
</nav>

<section class="page-hero">
  <div class="hero-eyebrow">Biomarker &amp; Intervention Discovery</div>
  <h1>{title}</h1>
  <p>Pharmacologically actionable gene targets, therapeutic agents ranked by evidence tier, and active clinical trials.</p>
  {hero_burden}
  {hero_remission}
</section>

<main>
  <div class="breadcrumb">
    <a href="../index.html">Research Tracker</a>
    <span>/</span>
    <a href="index.html">Chronic Disease Interventions</a>
    <span>/</span>
    <span>{title}</span>{atlas_crosslink}
  </div>

  <!-- Disease overview -->
  <div class="overview-card" id="remission">
    <h2>Remission &amp; chronicity</h2>
    <div class="remission-grid">
      <div class="rem-cell">
        <div class="label">Spontaneous remission</div>
        <div class="value">{spont or "Not established"}</div>
      </div>
      <div class="rem-cell">
        <div class="label">Best-intervention remission</div>
        <div class="value">{link_pmids(best) or "—"}</div>
      </div>
      <div class="rem-cell">
        <div class="label">Gap size</div>
        <div class="value">{gap or "—"}</div>
      </div>
      <div class="rem-cell">
        <div class="label">Primary barrier</div>
        <div class="value">{barrier or "—"}</div>
      </div>
    </div>
    {f'<div class="barrier-note">{notes}</div>' if notes else ""}
  </div>

  <!-- Biomarker targets -->
  <div class="section-title">Biomarker Targets &amp; Therapeutic Agents</div>
  <p class="section-sub">
    Gene targets queried against DGIdb, Open Targets, ChEMBL, PubMed, and Europe PMC.
    Agents ranked: <span style="color:#22c55e">&#9679; Clinical</span> &gt;
    <span style="color:#4a9eff">&#9679; Mechanistic</span> &gt;
    <span style="color:#f59e0b">&#9679; Correlative</span>.
  </p>

  {f'<div class="gene-index">{gene_chips}</div>' if gene_chips else ""}

  {gene_sections}

  <hr class="section-divider">

  <!-- Clinical trials -->
  <div class="section-title">Clinical Trials</div>
  <p class="section-sub">
    Recruiting and recently completed trials from <a href="https://clinicaltrials.gov" target="_blank" rel="noopener">ClinicalTrials.gov</a>.
    Data retrieved {NOW_ISO}.
  </p>
  {trials_html}

  <hr class="section-divider">

  <!-- Disease-level agent search (not gene-first) -->
  <div class="section-title">Agents Found By Disease-Level Search</div>
  <p class="section-sub">
    Searched directly from &ldquo;{title}&rdquo; via ClinicalTrials.gov interventions and Open Targets'
    disease&rarr;drug data &mdash; independent of the {len(pipeline_data)}-gene target panel above.
    This surfaces agents whose mechanism doesn't route through a curated gene (combination
    therapies, standard-of-care drugs, targets outside the panel).
  </p>
  {disease_agents_html}

</main>

<footer>
  <p>
    Generated by the <a href="https://opensourcemed.info">Open Source Medicine Foundation</a>
    Biomarker Pipeline &mdash; {NOW_ISO}.
    Data sources: DGIdb, Open Targets, ChEMBL, PubMed, ClinicalTrials.gov.
    Not medical advice.
  </p>
</footer>

</body>
</html>"""


# ── Main ─────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Generate per-disease HTML pages")
    parser.add_argument("--skip-trials", action="store_true", help="Skip ClinicalTrials.gov fetch")
    parser.add_argument("--disease", default=None, help="Generate only this disease (exact CSV name)")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    rows = _load_db100_rows()
    if rows:
        log.info("Loaded %d diseases from disease_db_100.json", len(rows))
    elif CSV_PATH.exists():
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            rows = [row for row in csv.DictReader(f) if row.get("disease", "").strip()]
        log.info("Loaded %d diseases from legacy CSV", len(rows))
    else:
        log.error("No disease_db_100.json or CSV found")
        sys.exit(1)

    for row in rows:
        disease = row["disease"].strip()
        if args.disease and disease.lower() != args.disease.lower():
            continue

        log.info("Generating page for: %s", disease)
        slug = page_slug(row.get("_slug") or _slug(disease))

        pipeline_data = _load_pipeline_results(disease)
        log.info("  Pipeline results: %d genes loaded", len(pipeline_data))

        disease_agents = _load_disease_agents(disease)
        log.info("  Disease-level agents: %d candidates loaded", len(disease_agents))

        if args.skip_trials:
            trials = []
        else:
            log.info("  Fetching clinical trials...")
            trials = _fetch_trials(disease)
            log.info("  Found %d trials", len(trials))
            time.sleep(0.5)  # courteous delay

        html = restyle_html(build_page(disease, row, pipeline_data, trials, disease_agents))
        out_path = OUTPUT_DIR / f"{slug}.html"
        out_path.write_text(html, encoding="utf-8")
        log.info("  Written: %s", out_path)

    # chronic-disease-interventions/index.html is now hand-maintained
    # (category-grouped, shared tracker.css chrome — see research-tracker
    # nav/IA workstream) and no longer generated by this script.
    # _build_index() still exists below for reference but is never called
    # automatically; regenerating it would silently replace that hand-built
    # index with the old flat, uncategorized grid.
    log.info("Done. Pages in: %s", OUTPUT_DIR)


def _build_index(rows: list[dict]) -> None:
    cards = ""
    for row in rows:
        disease = row["disease"].strip()
        slug    = page_slug(_slug(disease))
        best    = _esc(row.get("best_intervention_remission_rate", "") or "")[:80]
        barrier = _esc(row.get("primary_barrier", "") or "")
        gene_dir = RESULTS_DIR / slug
        n_genes = len(list(gene_dir.glob("*.json"))) if gene_dir.exists() else 0
        n_agents = 0
        if gene_dir.exists():
            for jf in gene_dir.glob("*.json"):
                try:
                    n_agents += len(json.loads(jf.read_text(encoding="utf-8")).get("agents", []))
                except Exception:
                    pass
        status_badge = f'<span style="background:#22c55e;color:#fff;padding:2px 8px;border-radius:4px;font-size:0.75rem">{n_genes} genes · {n_agents} agents</span>' if n_genes else '<span style="color:#8892a4;font-size:0.8rem">Pipeline not yet run</span>'
        cards += f"""
      <a href="{_esc(slug)}.html" class="disease-card">
        <div class="disease-name">{_esc(disease)}</div>
        <div class="disease-meta">{status_badge}</div>
        <div class="disease-best">{best}</div>
        <div class="disease-barrier" style="color:#8892a4;font-size:0.8rem;margin-top:0.4rem">{barrier}</div>
      </a>"""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
{GOOGLE_ANALYTICS_SNIPPET}
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Chronic Disease Interventions | OSMF Biomarker Pipeline</title>
  <link rel="icon" href="../favicon.png" type="image/png">
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ background: #0a0e1a; color: #e1e4e8; font-family: 'Inter', sans-serif; }}
    nav {{ background: rgba(10,14,26,0.97); border-bottom: 1px solid #2a3050; padding: 0 1.5rem; height: 60px; display: flex; align-items: center; justify-content: space-between; }}
    .brand {{ font-weight: 700; color: #e1e4e8; font-size: 0.95rem; }}
    .brand span {{ color: #4a9eff; }}
    main {{ max-width: 1100px; margin: 0 auto; padding: 3rem 1.5rem; }}
    h1 {{ font-size: 2rem; margin-bottom: 0.5rem; }}
    .sub {{ color: #8892a4; margin-bottom: 2.5rem; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 1rem; }}
    .disease-card {{ background: #1a1f35; border: 1px solid #2a3050; border-radius: 12px; padding: 1.5rem; text-decoration: none; color: #e1e4e8; display: block; transition: border-color 0.2s; }}
    .disease-card:hover {{ border-color: #4a9eff; text-decoration: none; }}
    .disease-name {{ font-size: 1.05rem; font-weight: 700; margin-bottom: 0.5rem; color: #e1e4e8; }}
    .disease-meta {{ margin-bottom: 0.5rem; }}
    .disease-best {{ font-size: 0.82rem; color: #22c55e; line-height: 1.4; }}
  </style>
</head>
<body>
<nav>
  <span class="brand">Open Source <span>Medicine</span> — Chronic Disease Interventions</span>
  <a href="../index.html" style="color:#8892a4;font-size:0.85rem">← Research Tracker</a>
</nav>
<main>
  <h1>Chronic Disease Interventions</h1>
  <p class="sub">Biomarker targets and therapeutic agents for 8 chronic diseases, generated by the OSMF pipeline. Data: DGIdb · Open Targets · ChEMBL · PubMed · ClinicalTrials.gov</p>
  <div class="grid">{cards}</div>
</main>
</body>
</html>"""
    out = OUTPUT_DIR / "index.html"
    out.write_text(html, encoding="utf-8")
    log.info("Index written: %s", out)


if __name__ == "__main__":
    main()
