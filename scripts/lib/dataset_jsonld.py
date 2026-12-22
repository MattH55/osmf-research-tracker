#!/usr/bin/env python3
"""
Ticket 3 helper — generate schema.org Dataset JSON-LD blocks for cohort pages.

Real field names confirmed from data/cohorts/*.json and data/pais-cohort.schema.json.
Do NOT use the strategy doc's assumed names — use the field mapping below.

Every value comes from the cohort record, the measure reference or the repository LICENSE.
Keys the records cannot support are left out, not inferred:
  - spatialCoverage: the cohort schema has no location field, and a pathogen's endemic
    range is not where a study ran.
  - temporalCoverage: the schema records no data-collection period. Publication years
    are not that period, and outbreak_event is free text.
  - about: the pathogen reference has no condition name, and "Post-<pathogen> syndrome"
    is not a recognised condition for most records (vaccines, unknown or mixed triggers).

The live cohort pages carry Dataset JSON-LD written by scripts/build_pais_cohorts.py,
not by this module; only scripts/apply_seo_gating.py calls it.

Exports:
  build_dataset_jsonld(cohort_record, pmap, mmap) -> dict
  to_jsonld_script(jsonld_dict) -> HTML <script> tag string
  build_corpus_jsonld(cohorts_count, observation_count, pathogen_names) -> dict
"""

import json
from typing import Optional, Dict, Any, List

SITE = "https://research.opensourcemed.info"
# Data licence stated in the repository LICENSE file.
CC_BY = "https://creativecommons.org/licenses/by/4.0/"
# The same organisation entity as OSMF_ORG in scripts/build_pais_cohorts.py.
OSMF_ORG = {"@type": "Organization", "@id": "https://opensourcemed.info/#org",
            "name": "Open Source Medicine Foundation", "url": "https://opensourcemed.info"}


def build_dataset_jsonld(
    d: Dict[str, Any],
    pmap: Dict[str, Dict[str, Any]],
    mmap: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a schema.org Dataset JSON-LD dict from a cohort record.

    Args:
        d: Cohort data dict (from data/cohorts/*.json).
        pmap: Pathogen lookup map {id: {name, class, ...}}. Kept for callers; no value
            is taken from it (see the module docstring).
        mmap: Measure lookup map {_by_id: {id: measure}} for outcome labels.

    Returns a dict ready for json.dumps() into a <script type="application/ld+json"> block.
    Omits optional keys when data is missing rather than fabricating values.
    """
    # --- Required keys ---
    cohort_id = d.get("id", "unknown")
    cohort_name = d.get("name", cohort_id)

    jsonld = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": cohort_name,
        "description": _build_description(d),
        "license": CC_BY,
        "creator": dict(OSMF_ORG),
        "distribution": [
            {
                "@type": "DataDownload",
                "encodingFormat": "application/json",
                "contentUrl": f"{SITE}/data/cohorts/{cohort_id}.json",
            },
            {
                "@type": "DataDownload",
                "encodingFormat": "text/csv",
                "contentUrl": f"{SITE}/data/pais-cohorts.csv",
            },
        ],
        "url": f"{SITE}/pais-cohorts/{cohort_id}.html",
    }

    # --- Variables measured: from observations[].measure_id ---
    if mmap and d.get("observations"):
        by_id = mmap.get("_by_id", {})
        variables = []
        seen = set()
        for obs in d["observations"]:
            mid = obs.get("measure_id")
            if mid and mid not in seen:
                label = by_id.get(mid, {}).get("label", mid)
                variables.append(label)
                seen.add(mid)
        if variables:
            jsonld["variableMeasured"] = variables

    # --- Primary citation ---
    primary = _find_primary_citation(d)
    if primary:
        jsonld["citation"] = primary

    # --- Keywords ---
    keywords = []
    if d.get("pathogen_class"):
        keywords.append(d["pathogen_class"])
    if d.get("design"):
        keywords.append(d["design"].replace("_", " "))
    if d.get("biobank_status"):
        keywords.append(f"biobank: {d['biobank_status']}")
    if keywords:
        jsonld["keywords"] = ", ".join(keywords)

    return jsonld


def _build_description(d: Dict[str, Any]) -> str:
    """Build a description from the record's own fields (150+ characters where they allow).

    The design is the record's own label: many records are case-control, cross-sectional,
    survey or registry-linkage studies, so the description does not call them cohort studies.
    """
    parts = []
    name = (d.get("name") or "").rstrip(".")
    if name:
        parts.append(name)

    design = (d.get("design") or "").replace("_", " ")
    if design:
        parts.append(f"Design: {design}")

    if d.get("n_enrolled"):
        parts.append(f"Enrolled: {d['n_enrolled']}")
    if d.get("n_analysed"):
        parts.append(f"Analysed: {d['n_analysed']}")

    pub_count = len(d.get("publications", []))
    if pub_count:
        parts.append(f"Publications: {pub_count}")

    obs_count = len(d.get("observations", []))
    if obs_count:
        parts.append(f"Observations: {obs_count}")

    desc = ". ".join(parts) + "."
    if len(desc) < 150:
        # Add further record fields to reach the length target
        if d.get("recruitment_source"):
            desc += f" Recruitment: {d['recruitment_source'].replace('_', ' ')}."
        if d.get("max_followup_months"):
            desc += f" Follow-up: up to {d['max_followup_months']} months."
    return desc


def _find_primary_citation(d: Dict[str, Any]) -> Optional[str]:
    """Find the primary cohort paper (is_primary_cohort_paper: true) and return its DOI/PMID."""
    for pub in d.get("publications", []):
        if pub.get("is_primary_cohort_paper"):
            doi = pub.get("doi")
            if doi:
                return f"https://doi.org/{doi}"
            pmid = pub.get("pmid")
            if pmid:
                return f"PMID:{pmid}"
    return None


def to_jsonld_script(jsonld_dict: Dict[str, Any]) -> str:
    """Render a JSON-LD dict as an HTML <script> tag."""
    json_str = json.dumps(jsonld_dict, ensure_ascii=False, indent=2)
    return f'<script type="application/ld+json">\n{json_str}\n</script>'


def build_corpus_jsonld(
    cohorts_count: int,
    observation_count: int,
    pathogen_names: List[str],
) -> Dict[str, Any]:
    """Build a corpus-level Dataset JSON-LD for pais-cohorts.html.

    pathogen_names: names of the reference entries (pathogens, vaccines or other triggers)
    that have at least one cohort, used for keywords only.
    """
    return {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "OSMF PAIS Cohort Database",
        "description": (
            f"A curated catalogue of {cohorts_count} cohorts studying post-acute infection "
            f"and related syndromes, with {observation_count} structured observations. "
            "Cohort records give design, sample size, outcomes, biospecimen availability "
            "and citations where these are reported. Licensed under CC BY 4.0."
        ),
        "license": CC_BY,
        "creator": dict(OSMF_ORG),
        "url": f"{SITE}/pais-cohorts.html",
        "distribution": [
            {
                "@type": "DataDownload",
                "encodingFormat": "application/json",
                "contentUrl": f"{SITE}/data/pais-cohorts-index.json",
            },
            {
                "@type": "DataDownload",
                "encodingFormat": "text/csv",
                "contentUrl": f"{SITE}/data/pais-cohorts.csv",
            },
        ],
        "keywords": ", ".join(pathogen_names[:10]),
    }
