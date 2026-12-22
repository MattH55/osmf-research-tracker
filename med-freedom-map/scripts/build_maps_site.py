#!/usr/bin/env python3
"""
Medical Freedom Maps -- Static Site Generator (Phase 2)
Reads all cell YAML files and generates HTML pages per the spec S4 template hierarchy.

Pages generated:
  /maps/                                           T1: layer index
  /maps/<layer-slug>/                              T1: layer hub
  /maps/<layer-slug>/where-<dim-slug>/             T2: dimension list (highest SEO)
  /maps/<layer-slug>/<state-slug>/                 T3: leaf
  /maps/states/<state-slug>/                       T4: state hub (also copied to /states/, canonical here)
  /maps/compare/                                   noindex tool
  /maps/embed.js                                   embeddable choropleth component
"""

import html
import json
from html import escape as _esc  # functions use a local named `html`
import os
import sys
import yaml
from pathlib import Path
from datetime import date
from collections import defaultdict
from typing import Any, Dict, List, Tuple, Optional

ROOT = Path(__file__).resolve().parent.parent
CELLS_DIR = ROOT / "data" / "cells"
SCHEMAS_DIR = ROOT / "schemas"
OUT_DIR = ROOT / "frontend" / "maps"

# Branding
BRAND = "Medical Freedom Maps"
ORIGIN = "https://research.opensourcemed.info"

# "Data updated" month: the latest verified_on date in the cells, set in main().
# Using the build date instead made every rebuild rewrite all ~690 pages and
# claimed an update that had not happened.
AS_OF: date = date.today()


# (layer, dimension) pairs with no verified value in any jurisdiction; set in main().
UNVERIFIED_DIMS: set = set()


def all_unverified(layer_id: str, dim_id: str) -> bool:
    return (layer_id, dim_id) in UNVERIFIED_DIMS


def as_of_month() -> str:
    return AS_OF.strftime("%B %Y")


def abs_url(path: str) -> str:
    return ORIGIN + path if path.startswith("/") else path

# State metadata (name, lat, lng) for maps
STATE_META = {
    "US-AL": {"name": "Alabama", "lat": 32.8, "lng": -86.8},
    "US-AK": {"name": "Alaska", "lat": 61.4, "lng": -149.5},
    "US-AZ": {"name": "Arizona", "lat": 33.8, "lng": -111.7},
    "US-AR": {"name": "Arkansas", "lat": 34.7, "lng": -92.4},
    "US-CA": {"name": "California", "lat": 36.8, "lng": -119.4},
    "US-CO": {"name": "Colorado", "lat": 39.0, "lng": -105.5},
    "US-CT": {"name": "Connecticut", "lat": 41.6, "lng": -72.7},
    "US-DE": {"name": "Delaware", "lat": 39.0, "lng": -75.5},
    "US-FL": {"name": "Florida", "lat": 28.0, "lng": -82.5},
    "US-GA": {"name": "Georgia", "lat": 32.7, "lng": -83.4},
    "US-HI": {"name": "Hawaii", "lat": 20.3, "lng": -157.8},
    "US-ID": {"name": "Idaho", "lat": 44.1, "lng": -114.7},
    "US-IL": {"name": "Illinois", "lat": 40.0, "lng": -89.0},
    "US-IN": {"name": "Indiana", "lat": 39.9, "lng": -86.1},
    "US-IA": {"name": "Iowa", "lat": 42.0, "lng": -93.4},
    "US-KS": {"name": "Kansas", "lat": 38.5, "lng": -98.4},
    "US-KY": {"name": "Kentucky", "lat": 37.7, "lng": -84.8},
    "US-LA": {"name": "Louisiana", "lat": 30.9, "lng": -91.8},
    "US-ME": {"name": "Maine", "lat": 44.7, "lng": -69.4},
    "US-MD": {"name": "Maryland", "lat": 39.0, "lng": -76.7},
    "US-MA": {"name": "Massachusetts", "lat": 42.2, "lng": -71.5},
    "US-MI": {"name": "Michigan", "lat": 44.0, "lng": -85.0},
    "US-MN": {"name": "Minnesota", "lat": 45.7, "lng": -93.1},
    "US-MS": {"name": "Mississippi", "lat": 32.5, "lng": -89.6},
    "US-MO": {"name": "Missouri", "lat": 38.3, "lng": -92.4},
    "US-MT": {"name": "Montana", "lat": 46.7, "lng": -110.0},
    "US-NE": {"name": "Nebraska", "lat": 41.1, "lng": -99.6},
    "US-NV": {"name": "Nevada", "lat": 38.8, "lng": -116.4},
    "US-NH": {"name": "New Hampshire", "lat": 43.6, "lng": -71.5},
    "US-NJ": {"name": "New Jersey", "lat": 40.1, "lng": -74.5},
    "US-NM": {"name": "New Mexico", "lat": 34.3, "lng": -106.0},
    "US-NY": {"name": "New York", "lat": 42.8, "lng": -75.8},
    "US-NC": {"name": "North Carolina", "lat": 35.3, "lng": -79.4},
    "US-ND": {"name": "North Dakota", "lat": 47.0, "lng": -100.3},
    "US-OH": {"name": "Ohio", "lat": 40.2, "lng": -82.9},
    "US-OK": {"name": "Oklahoma", "lat": 35.5, "lng": -97.4},
    "US-OR": {"name": "Oregon", "lat": 43.9, "lng": -120.5},
    "US-PA": {"name": "Pennsylvania", "lat": 40.9, "lng": -77.7},
    "US-RI": {"name": "Rhode Island", "lat": 41.6, "lng": -71.5},
    "US-SC": {"name": "South Carolina", "lat": 33.8, "lng": -80.9},
    "US-SD": {"name": "South Dakota", "lat": 44.3, "lng": -100.2},
    "US-TN": {"name": "Tennessee", "lat": 35.7, "lng": -86.5},
    "US-TX": {"name": "Texas", "lat": 31.1, "lng": -99.5},
    "US-UT": {"name": "Utah", "lat": 39.3, "lng": -111.7},
    "US-VT": {"name": "Vermont", "lat": 44.0, "lng": -72.6},
    "US-VA": {"name": "Virginia", "lat": 37.5, "lng": -78.6},
    "US-WA": {"name": "Washington", "lat": 47.4, "lng": -120.5},
    "US-WV": {"name": "West Virginia", "lat": 38.6, "lng": -80.5},
    "US-WI": {"name": "Wisconsin", "lat": 44.2, "lng": -89.6},
    "US-WY": {"name": "Wyoming", "lat": 42.7, "lng": -107.5},
    "US-DC": {"name": "District of Columbia", "lat": 38.9, "lng": -77.0},
}

US_STATE_ABBREV = {v["name"]: k for k, v in STATE_META.items()}

DIM_PHRASES = {
    "np_practice_authority": {"phrase": "Allow Full Practice Authority for Nurse Practitioners", "value_labels": {"full": "full practice", "reduced": "reduced practice", "restricted": "restricted practice"}},
    "pa_collaboration_required": {"phrase": "Require Physician Collaboration for PAs", "value_labels": {"true": "require collaboration", "false": "do not require collaboration"}},
    "naturopath_licensed": {"phrase": "License Naturopathic Doctors", "value_labels": {"true": "license naturopaths", "false": "do not license naturopaths"}},
    "naturopath_prescriptive_authority": {"phrase": "Grant Prescriptive Authority to Naturopaths", "value_labels": {"full": "full prescriptive authority", "limited": "limited prescriptive authority", "none": "no prescriptive authority"}},
    "cpm_midwife_licensed": {"phrase": "License Certified Professional Midwives", "value_labels": {"true": "license CPMs", "false": "do not license CPMs"}},
    "pharmacist_prescribing": {"phrase": "Allow Pharmacist Prescribing", "value_labels": {"independent": "independent prescribing", "protocol": "protocol-based prescribing", "none": "no pharmacist prescribing"}},
    "imlc_status": {"phrase": "Participate in the Interstate Medical Licensure Compact", "value_labels": {"participating": "participate", "enacted_not_implemented": "have enacted but not implemented", "pending": "have pending legislation", "none": "do not participate"}},
    "nlc_status": {"phrase": "Participate in the Nurse Licensure Compact", "value_labels": {"participating": "participate", "pending": "have pending legislation", "none": "do not participate"}},
    "psypact_status": {"phrase": "Participate in PSYPACT", "value_labels": {"participating": "participate", "pending": "have pending legislation", "none": "do not participate"}},
    "compact_effective_date": {"phrase": "Have Active Licensure Compact Effective Dates"},
    "con_program_exists": {"phrase": "Have Certificate of Need Programs", "value_labels": {"true": "have CON programs", "false": "do not have CON programs"}},
    "services_regulated_count": {"phrase": "Regulate Multiple Health Services Under CON"},
    "hospital_beds_regulated": {"phrase": "Regulate Hospital Beds Under CON", "value_labels": {"true": "regulate hospital beds", "false": "do not regulate hospital beds"}},
    "imaging_regulated": {"phrase": "Regulate Imaging Services Under CON", "value_labels": {"true": "regulate imaging", "false": "do not regulate imaging"}},
    "asc_regulated": {"phrase": "Regulate Ambulatory Surgery Centers Under CON", "value_labels": {"true": "regulate ASCs", "false": "do not regulate ASCs"}},
    "rtt_enacted": {"phrase": "Have Enacted State Right to Try Laws", "value_labels": {"true": "have state RTT laws", "false": "do not have state RTT laws"}},
    # 0 is the cells' convention for "no state RTT law" (every 0 has rtt_enacted false); never show it as a year
    "rtt_year": {"phrase": "Year State Right to Try Law Was Enacted", "value_labels": {"0": "No year recorded"}},
    "individualized_rtt": {"phrase": "Have Individualized Investigational Treatment Laws", "value_labels": {"true": "individualized treatment law", "false": "no individualized treatment law"}},
    "manufacturer_liability_shield": {"phrase": "Provide Manufacturer Liability Protection Under RTT", "value_labels": {"true": "provide liability shield", "false": "do not provide liability shield"}},
    "insurer_coverage_required": {"phrase": "Require Insurer Coverage of Investigational Treatments", "value_labels": {"true": "require coverage", "false": "do not require coverage"}},
    "unapproved_cell_therapy_permitted": {"phrase": "Permit Unapproved Cell Therapies", "value_labels": {"true": "permit cell therapies", "false": "do not explicitly permit"}},
    "disclosure_requirement": {"phrase": "Require Patient Disclosure for Cell Therapies", "value_labels": {"true": "require disclosure", "false": "do not require disclosure"}},
    "practitioner_scope_limit": {"phrase": "Limit Practitioner Scope for Cell Therapies"},
    "statute_ref": {"phrase": "Have Cell Therapy Statute References"},
    "dpc_statute_exists": {"phrase": "Have Direct Primary Care Statutes", "value_labels": {"true": "have DPC statutes", "false": "do not have DPC statutes"}},
    "declared_not_insurance": {"phrase": "Declare Direct Primary Care Not Insurance", "value_labels": {"true": "declare DPC not insurance", "false": "do not declare DPC not insurance"}},
    "board_discipline_protection": {"phrase": "Protect Physicians from Board Discipline for Off-Label Prescribing", "value_labels": {"true": "protect physicians", "false": "do not explicitly protect physicians"}},
    "pharmacist_refusal_to_fill_protection": {"phrase": "Protect Pharmacist Right to Refuse to Fill Prescriptions", "value_labels": {"true": "protect pharmacist refusal", "false": "do not protect pharmacist refusal"}},
    "pharmacist_refusal_prohibited": {"phrase": "Prohibit Pharmacist Refusal to Fill Lawful Prescriptions", "value_labels": {"true": "prohibit refusal", "false": "do not prohibit refusal"}},
    "statute_era": {"phrase": "Have Recent Off-Label Statute Activity", "value_labels": {"pre_2020": "pre-2020 statute", "2020_2023": "2020-2023 statute", "post_2023": "post-2023 statute", "none": "no statute identified"}},
    "medical_exemption": {"phrase": "Allow Medical Vaccine Exemptions", "value_labels": {"true": "allow medical exemptions", "false": "do not allow medical exemptions"}},
    "religious_exemption": {"phrase": "Allow Religious Vaccine Exemptions", "value_labels": {"true": "allow religious exemptions", "false": "do not allow religious exemptions"}},
    "philosophical_exemption": {"phrase": "Allow Philosophical Vaccine Exemptions", "value_labels": {"true": "allow philosophical exemptions", "false": "do not allow philosophical exemptions"}},
    "exemption_process": {"phrase": "Require Specific Processes for Vaccine Exemptions", "value_labels": {"form": "standard form", "notarized": "notarized form", "provider_signature": "provider signature required", "education_module": "education module required", "none": "no process specified"}},
    "state_law_beyond_federal": {"phrase": "Have Price Transparency Laws Beyond Federal Requirements", "value_labels": {"true": "have state laws", "false": "federal requirements only"}},
    "enforcement_mechanism": {"phrase": "Have Price Transparency Enforcement Mechanisms"},
    "modality_neutral": {"phrase": "Have Modality-Neutral Telehealth Policies", "value_labels": {"true": "have modality-neutral policies", "false": "do not have modality-neutral policies"}},
    "audio_only_permitted": {"phrase": "Permit Audio-Only Telehealth Visits", "value_labels": {"true": "permit audio-only", "false": "do not permit audio-only"}},
    "relationship_established_via_telehealth": {"phrase": "Allow Physician-Patient Relationship via Telehealth", "value_labels": {"true": "allow telehealth relationship", "false": "do not allow telehealth relationship"}},
    "out_of_state_registration_pathway": {"phrase": "Offer Out-of-State Telehealth Registration Pathways", "value_labels": {"true": "offer pathway", "false": "do not offer pathway"}},
    "controlled_substance_posture": {"phrase": "Have Stricter Controlled Substance Telehealth Policies", "value_labels": {"federal_baseline": "federal baseline", "stricter": "stricter than federal"}},
    "office_use_permitted": {"phrase": "Permit Office-Use Compounding", "value_labels": {"true": "permit office-use", "false": "do not permit office-use"}},
    "out_of_state_pharmacy_license_required": {"phrase": "Require Out-of-State Pharmacy Licenses for Compounding", "value_labels": {"true": "require license", "false": "do not require license"}},
    "state_503b_registration_required": {"phrase": "Require State 503B Outsourcing Facility Registration", "value_labels": {"true": "require 503B", "false": "do not require 503B"}},
    "anticipatory_compounding_limit": {"phrase": "Limit Anticipatory Compounding"},
    "treatment_availability": {"phrase": "Offer International Treatment Availability"},
    "practitioner_licensure_recognition": {"phrase": "Recognize International Practitioner Licensure"},
    "import_rules": {"phrase": "Have Pharmaceutical Import Rules"},
    "malpractice_regime": {"phrase": "Have International Malpractice Regimes"},
}

LAYER_SLUGS = {
    "scope_of_practice": "scope-of-practice",
    "licensure_compacts": "licensure-compacts",
    "certificate_of_need": "certificate-of-need",
    "right_to_try": "right-to-try",
    "regenerative_medicine": "regenerative-medicine",
    "off_label_prescribing": "off-label-prescribing",
    "direct_primary_care": "direct-primary-care",
    "vaccine_exemption": "vaccine-exemption",
    "telehealth": "telehealth",
    "compounding": "compounding",
    "price_transparency": "price-transparency",
}


# ── Search titles, headings and summary wording (SEO spec, Dec 2026, section 5.3) ──
# Every sentence built from these is filled from cell values; nothing here is a fact
# about any state on its own.

ORG = {"@type": "Organization", "name": "Open Source Medicine Foundation", "url": "https://opensourcemed.info"}
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"

# Display names for the non-US jurisdictions; their URL slugs stay the lower-case code
# (/maps/states/ae/). Names as in scripts/generate_phase567_cells.py INTERNATIONAL_COUNTRIES.
INTL_NAMES = {
    "AE": "UAE", "BS": "Bahamas", "CH": "Switzerland", "CR": "Costa Rica",
    "HN": "Honduras", "JP": "Japan", "MX": "Mexico", "SV": "El Salvador",
}

# Layer hubs: (title, h1). Title year comes from the data (latest verified_on).
LAYER_SEO = {
    "vaccine_exemption": ("Vaccine Exemption Laws by State ({year}) | {brand}", "Vaccine exemption laws by state"),
    "licensure_compacts": ("Nurse Licensure Compact and Other Licensure Compacts by State | {brand}", "Licensure compacts by state"),
    "certificate_of_need": ("Certificate of Need Laws by State ({year}) | {brand}", "Certificate of need laws by state"),
    "scope_of_practice": ("Scope of Practice by State: NP, PA and Naturopath Authority | {brand}", "Scope of practice by state"),
    "right_to_try": ("Right to Try Laws by State ({year}) | {brand}", "Right to try laws by state"),
    "price_transparency": ("Hospital Price Transparency Laws by State ({year}) | {brand}", "Hospital price transparency laws by state"),
    "telehealth": ("Telehealth Laws by State ({year}) | {brand}", "Telehealth laws by state"),
    "regenerative_medicine": ("Regenerative Medicine Laws by State ({year}) | {brand}", "Regenerative medicine laws by state"),
    "off_label_prescribing": ("Off-Label Prescribing Laws by State ({year}) | {brand}", "Off-label prescribing laws by state"),
    "direct_primary_care": ("Direct Primary Care Laws by State ({year}) | {brand}", "Direct primary care laws by state"),
    "compounding": ("Compounding Pharmacy Laws by State ({year}) | {brand}", "Compounding pharmacy laws by state"),
    "international_access": ("International Treatment Access Rules by Country ({year}) | {brand}", "International treatment access rules by country"),
}

# State x layer pages: title pattern (spec 5.3); other layers use the default.
LEAF_TITLES = {
    "vaccine_exemption": "{state} Vaccine Exemption: Requirements, Process and Sources | {brand}",
    "certificate_of_need": "{state} Certificate of Need Laws: Requirements and Sources | {brand}",
    "licensure_compacts": "{state} Licensure Compacts: NLC, IMLC and PSYPACT Status | {brand}",
    "scope_of_practice": "{state} Scope of Practice: NP, PA and Naturopath Authority | {brand}",
    "right_to_try": "{state} Right to Try Law: Status and Sources | {brand}",
    "price_transparency": "{state} Hospital Price Transparency Law: Status and Enforcement | {brand}",
}
LEAF_TITLE_DEFAULT = "{layer} in {state}: Requirements and Sources | {brand}"

# Dimension pages. h1: readable heading (replaces "States where <phrase>").
# title: spec 5.3 where given, else "Which States <phrase>? (<year>)" as before, minus the
# build month. topic: lead noun phrase for meta descriptions. short: label in summaries.
DIM_SEO = {
    "np_practice_authority": {"h1": "Nurse practitioner practice authority by state", "title": "Nurse Practitioner Full Practice Authority States ({year})", "topic": "Nurse practitioner practice authority", "short": "NP practice"},
    "pa_collaboration_required": {"h1": "Physician collaboration requirements for PAs by state", "short": "PA collaboration required"},
    "naturopath_licensed": {"h1": "Naturopathic doctor licensing by state", "short": "naturopaths licensed"},
    "naturopath_prescriptive_authority": {"h1": "Naturopathic doctor prescriptive authority by state", "title": "Which States Let Naturopathic Doctors Prescribe Medication? ({year})", "topic": "Naturopathic doctor prescriptive authority", "short": "naturopath prescribing"},
    "cpm_midwife_licensed": {"h1": "Certified professional midwife licensing by state", "short": "CPMs licensed"},
    "pharmacist_prescribing": {"h1": "Pharmacist prescribing authority by state", "short": "pharmacist prescribing"},
    "imlc_status": {"h1": "Interstate Medical Licensure Compact states", "title": "Interstate Medical Licensure Compact (IMLC) States ({year})", "topic": "Interstate Medical Licensure Compact status", "short": "IMLC"},
    "nlc_status": {"h1": "Nurse Licensure Compact states", "title": "Nurse Licensure Compact States: Which States Participate ({year})", "topic": "Nurse Licensure Compact status", "short": "NLC"},
    "psypact_status": {"h1": "PSYPACT states", "title": "PSYPACT States: Which States Participate in PSYPACT ({year})", "topic": "PSYPACT status", "short": "PSYPACT"},
    "compact_effective_date": {"h1": "Licensure compact effective dates by state", "title": "Licensure Compact Effective Dates by State ({year})", "short": "compact effective date"},
    "con_program_exists": {"h1": "States with certificate of need programs", "title": "Certificate of Need States: Which States Have CON Programs ({year})", "topic": "Certificate of need programs", "short": "CON program"},
    "services_regulated_count": {"h1": "Number of services regulated under certificate of need, by state", "title": "Number of Services Regulated Under Certificate of Need, by State ({year})", "short": "services regulated"},
    "hospital_beds_regulated": {"h1": "Certificate of need for hospital beds by state", "short": "hospital beds"},
    "imaging_regulated": {"h1": "Certificate of need for imaging services by state", "short": "imaging"},
    "asc_regulated": {"h1": "Certificate of need for ambulatory surgery centers by state", "short": "ASCs"},
    "rtt_enacted": {"h1": "States with right to try laws", "title": "Right to Try Laws by State: Which States Have Enacted Them ({year})", "topic": "State right to try laws", "short": "right to try law"},
    "rtt_year": {"h1": "Right to try law enactment year by state", "title": "Right to Try Law Enactment Year by State ({year})", "short": "year enacted"},
    "individualized_rtt": {"h1": "Individualized investigational treatment laws by state", "title": "Individualized Investigational Treatment Laws by State ({year})", "short": "individualized treatment law"},
    "manufacturer_liability_shield": {"h1": "Manufacturer liability protection under right to try, by state", "short": "manufacturer liability shield"},
    "insurer_coverage_required": {"h1": "Insurer coverage of investigational treatment under right to try, by state", "short": "insurer coverage required"},
    "unapproved_cell_therapy_permitted": {"h1": "State laws permitting unapproved stem cell therapies", "short": "unapproved cell therapy permitted"},
    "disclosure_requirement": {"h1": "Patient disclosure requirements for stem cell therapies by state", "short": "disclosure required"},
    "practitioner_scope_limit": {"h1": "Who may provide stem cell therapies, by state", "title": "Who May Provide Stem Cell Therapies, by State ({year})", "short": "practitioner scope"},
    "statute_ref": {"h1": "Stem cell therapy statutes by state", "title": "Stem Cell Therapy Statutes by State ({year})", "short": "statute"},
    "board_discipline_protection": {"h1": "Board discipline protection for off-label prescribing, by state", "short": "board discipline protection"},
    "pharmacist_refusal_to_fill_protection": {"h1": "Pharmacist right to refuse to fill prescriptions, by state", "short": "pharmacist refusal protected"},
    "pharmacist_refusal_prohibited": {"h1": "Limits on pharmacist refusal to fill lawful prescriptions, by state", "short": "pharmacist refusal prohibited"},
    "statute_era": {"h1": "Off-label prescribing statutes by era, by state", "title": "Off-Label Prescribing Statutes by Era and State ({year})", "short": "statute era"},
    "dpc_statute_exists": {"h1": "Direct primary care statutes by state", "short": "DPC statute"},
    "declared_not_insurance": {"h1": "States that declare direct primary care is not insurance", "short": "declared not insurance"},
    "medical_exemption": {"h1": "Medical vaccine exemptions by state", "topic": "Medical vaccine exemptions", "short": "medical"},
    "religious_exemption": {"h1": "Religious vaccine exemptions by state", "title": "Religious Vaccine Exemption by State ({year})", "topic": "Religious vaccine exemptions", "short": "religious"},
    "philosophical_exemption": {"h1": "Philosophical vaccine exemptions by state", "title": "Philosophical Vaccine Exemption by State ({year})", "topic": "Philosophical vaccine exemptions", "short": "philosophical"},
    "exemption_process": {"h1": "Vaccine exemption requirements by state", "title": "Vaccine Exemption Requirements by State: Form, Notarization and More ({year})", "topic": "Vaccine exemption requirements", "short": "process"},
    "state_law_beyond_federal": {"h1": "State hospital price transparency laws", "title": "States With Hospital Price Transparency Laws Beyond Federal Rules ({year})", "topic": "State hospital price transparency laws", "short": "state law beyond federal"},
    "enforcement_mechanism": {"h1": "Hospital price transparency enforcement by state", "title": "Hospital Price Transparency Enforcement by State ({year})", "short": "enforcement"},
    "modality_neutral": {"h1": "Modality-neutral telehealth laws by state", "short": "modality-neutral"},
    "audio_only_permitted": {"h1": "Audio-only telehealth by state", "short": "audio-only"},
    "relationship_established_via_telehealth": {"h1": "Establishing a patient relationship by telehealth, by state", "short": "relationship via telehealth"},
    "out_of_state_registration_pathway": {"h1": "Telehealth registration for out-of-state providers, by state", "short": "out-of-state registration"},
    "controlled_substance_posture": {"h1": "Telehealth prescribing of controlled substances by state", "short": "controlled substances"},
    "office_use_permitted": {"h1": "Office-use compounding by state", "short": "office use"},
    "out_of_state_pharmacy_license_required": {"h1": "Out-of-state pharmacy licensing for compounding, by state", "short": "out-of-state license required"},
    "state_503b_registration_required": {"h1": "State registration of 503B outsourcing facilities", "short": "503B registration required"},
    "anticipatory_compounding_limit": {"h1": "Anticipatory compounding limits by state", "short": "anticipatory compounding"},
    "treatment_availability": {"h1": "Treatment availability by country", "title": "Treatment Availability by Country ({year}) | {brand}", "short": "treatment availability"},
    "practitioner_licensure_recognition": {"h1": "Practitioner licensure rules by country", "title": "Practitioner Licensure Rules by Country ({year}) | {brand}", "short": "practitioner licensure"},
    "import_rules": {"h1": "Medicine import rules by country", "title": "Medicine Import Rules by Country ({year}) | {brand}", "short": "import rules"},
    "malpractice_regime": {"h1": "Malpractice rules by country", "title": "Malpractice Rules by Country ({year}) | {brand}", "short": "malpractice"},
}

# Verb phrases for count sentences ("Of the 50 states and DC, 28 grant ...") where the
# stored value label is not already one.
SUMMARY_VERBS = {
    "np_practice_authority": {"full": "grant nurse practitioners full practice authority", "reduced": "have reduced practice", "restricted": "have restricted practice"},
    "naturopath_prescriptive_authority": {"full": "give naturopathic doctors full prescriptive authority", "limited": "give limited prescriptive authority", "none": "give none"},
    "pharmacist_prescribing": {"independent": "allow independent pharmacist prescribing", "protocol": "allow protocol-based prescribing", "none": "allow none"},
    "exemption_process": {"form": "use a standard form", "notarized": "require a notarized form", "provider_signature": "require a provider signature", "education_module": "require an education module", "none": "specify no process"},
    "statute_era": {"pre_2020": "have a pre-2020 statute", "2020_2023": "have a 2020-2023 statute", "post_2023": "have a post-2023 statute", "none": "have no statute identified"},
    "controlled_substance_posture": {"federal_baseline": "follow the federal baseline", "stricter": "are stricter than federal rules"},
    "state_law_beyond_federal": {"true": "have state laws beyond the federal rules", "false": "rely on the federal rules only"},
    "imlc_status": {"enacted_not_implemented": "have enacted but not implemented it"},
    "individualized_rtt": {"true": "have an individualized investigational treatment law", "false": "do not"},
    "unapproved_cell_therapy_permitted": {"false": "do not explicitly permit them"},
    "board_discipline_protection": {"false": "do not explicitly protect physicians"},
}
_SINGULAR = {"have": "has", "do": "does", "are": "is", "rely": "relies", "specify": "specifies"}


def singular(verb: str) -> str:
    first, _, rest = verb.partition(" ")
    first = _SINGULAR.get(first, first if first.endswith("s") else first + "s")
    return first + (" " + rest if rest else "")


def join_list(items: List[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def plain(s) -> str:
    """One-line text from a stored field (newlines and runs of spaces collapsed)."""
    return " ".join(str(s or "").split())


def nice_date(d: date) -> str:
    return f"{d.day} {d.strftime('%B %Y')}"


def value_key(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def is_us(code: str) -> bool:
    return code.startswith("US-")


def scope_phrase(codes) -> str:
    codes = list(codes)
    if codes and all(is_us(c) for c in codes):
        return "the 50 states and DC" if len(codes) == 51 else f"{len(codes)} states"
    return f"{len(codes)} countries"


def dim_seo(dim_id: str) -> dict:
    seo = dict(DIM_SEO.get(dim_id, {}))
    seo.setdefault("h1", dim_phrase(dim_id))
    topic = seo["h1"]
    for suffix in (", by state", " by state", " by country"):
        if topic.endswith(suffix):
            topic = topic[:-len(suffix)]
            break
    seo.setdefault("topic", topic)
    seo.setdefault("short", dim_id.replace("_", " "))
    return seo


def dim_title(dim_id: str) -> str:
    seo = DIM_SEO.get(dim_id, {})
    pattern = seo.get("title") or ("Which States " + dim_phrase(dim_id) + "? ({year})")
    return pattern.format(year=AS_OF.year, brand=BRAND)


def count_parts(dim: dict, values: List[Any]) -> List[Tuple[int, str]]:
    """[(count, verb phrase)] for a bool/enum dimension, Not verified excluded."""
    dim_id = dim["id"]
    if dim.get("type") == "bool":
        keys = ["true", "false"]
    elif dim.get("type") == "enum" and dim.get("values"):
        keys = [str(v) for v in dim["values"]]
    else:
        return []
    verbs = SUMMARY_VERBS.get(dim_id, {})
    labels = DIM_PHRASES.get(dim_id, {}).get("value_labels", {})
    out = []
    for k in keys:
        n = sum(1 for v in values if v != "not_verified" and value_key(v) == k)
        if n:
            verb = verbs.get(k) or labels.get(k) or k
            out.append((n, singular(verb) if n == 1 else verb))
    return out


def faq_html_and_jsonld(items: List[Tuple[str, List[Tuple[str, Optional[str]]]]]) -> Tuple[str, dict]:
    """Visible FAQ and FAQPage JSON-LD from the same text. Each answer is a list of
    (text, href) segments; href (or None) only wraps a link around that exact text."""
    if not items:
        return "", {}
    blocks, entities = [], []
    for q, segs in items:
        answer = "".join(t for t, _ in segs)
        a_html = "".join(f'<a href="{h}">{_esc(t)}</a>' if h else _esc(t) for t, h in segs)
        blocks.append(f'<div class="faq-item"><h3 class="faq-q">{_esc(q)}</h3><p class="faq-a">{a_html}</p></div>')
        entities.append({"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": answer}})
    section = ('<section class="faq"><h2>Questions and answers</h2>'
               '<p class="meta" style="margin-top:0">Each answer restates the recorded value and its source; '
               'it is not legal advice.</p>' + "".join(blocks) + '</section>')
    return section, {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": entities}


def page_node(kind: str, title: str, canonical: str, desc: str) -> dict:
    return {"@context": "https://schema.org", "@type": kind, "name": title, "url": abs_url(canonical),
            "description": desc, "isPartOf": {"@type": "WebSite", "name": "Open Source Medicine Research Tracker",
                                              "url": ORIGIN + "/"}}


def dataset_node(name: str, desc: str, canonical: str, spatial, modified: Optional[date], variables: List[str]) -> dict:
    node = {"@context": "https://schema.org", "@type": "Dataset", "name": name, "description": desc,
            "url": abs_url(canonical), "creator": ORG, "license": LICENSE_URL, "isAccessibleForFree": True,
            "spatialCoverage": spatial, "variableMeasured": variables}
    if modified:
        node["dateModified"] = modified.isoformat()
    return node



METHOD_NOTE = ('<p class="meta">Methodology: every value was checked in October 2026 against a specific source '
               '(statute, regulator or official list, or a named tracker page), and each links to that page with a short quote. '
               'Values no source could support are shown as &ldquo;Not verified&rdquo;. Verification was AI-assisted and spot-checked; '
               'laws change, so confirm with the linked source before relying on a value. '
               '<a href="/maps/methodology.html">How values are verified</a> &middot; <a href="/corrections/">Report an error</a>.</p>')


def load_yaml(p: Path) -> dict:
    with open(p, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_layer_registry() -> dict:
    return load_yaml(SCHEMAS_DIR / "layer-registry.yaml")


def load_all_cells() -> Dict[str, Dict[str, dict]]:
    """Return {(jurisdiction, layer_id): cell_data}"""
    cells = {}
    if not CELLS_DIR.exists():
        return cells
    for f in sorted(CELLS_DIR.rglob("*.yaml")):
        cell = load_yaml(f)
        # Claims the October 2026 verification pass could not support are
        # shown as "Not verified" and excluded from counts, never as values.
        for dim in cell.get("dimensions", []):
            if dim.get("verification_status") == "unsupported":
                dim["value"] = "not_verified"
        key = (cell["jurisdiction"], cell["layer"])
        cells[key] = cell
    return cells


def latest_verified_on(cells: dict) -> Optional[date]:
    """Latest verified_on date across the given cells (None if none parse)."""
    best = None
    for cell in cells.values():
        for dim in cell.get("dimensions", []):
            try:
                d = date.fromisoformat(str(dim.get("verified_on", ""))[:10])
            except ValueError:
                continue
            best = d if best is None or d > best else best
    return best


def dim_label(dim_id: str, value) -> str:
    """Human-readable label for a dimension value."""
    if value == "not_verified":
        return "Not verified"
    phrases = DIM_PHRASES.get(dim_id, {})
    labels = phrases.get("value_labels", {})
    key = str(value).lower() if isinstance(value, bool) else str(value)
    # bool special case
    if isinstance(value, bool):
        key = "true" if value else "false"
    return labels.get(key, str(value))


def dim_phrase(dim_id: str) -> str:
    return DIM_PHRASES.get(dim_id, {}).get("phrase", dim_id.replace("_", " ").title())


def state_slug(state_code: str) -> str:
    name = STATE_META.get(state_code, {}).get("name", state_code)
    return name.lower().replace(" ", "-")


def state_name(state_code: str) -> str:
    return STATE_META.get(state_code, {}).get("name") or INTL_NAMES.get(state_code, state_code)


def layer_slug(layer_id: str) -> str:
    return LAYER_SLUGS.get(layer_id, layer_id.replace("_", "-"))


def dim_slug(dim_id: str) -> str:
    return dim_id.replace("_", "-")


# ── HTML helpers ──

def html_head(title: str, description: str, canonical: str = "", noindex: bool = False,
              breadcrumbs: List[dict] = None, extra_jsonld=None) -> str:
    robots = "noindex,follow" if noindex else "index,follow"
    canonical = abs_url(canonical) if canonical else ""
    bc_json = ""
    if breadcrumbs:
        items = []
        for i, bc in enumerate(breadcrumbs):
            item = {"@type": "ListItem", "position": i + 1, "name": bc["name"]}
            # the last crumb is the page itself: it has no link, so use the canonical
            url = bc.get("url") or (canonical if i == len(breadcrumbs) - 1 else "")
            if url:
                item["item"] = abs_url(url)
            items.append(item)
        bc_json = json.dumps({"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": items})
    extras = extra_jsonld if isinstance(extra_jsonld, list) else ([extra_jsonld] if extra_jsonld else [])
    jsonld_parts = [bc_json] + [x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in extras]
    jsonld_block = "\n".join(f'<script type="application/ld+json">\n{j}\n</script>' for j in jsonld_parts if j)
    t, d = _esc(title), _esc(description)
    social = ""
    if canonical:
        social = (f'<link rel="canonical" href="{canonical}">\n'
                  f'<meta property="og:type" content="website">\n'
                  f'<meta property="og:title" content="{t}">\n'
                  f'<meta property="og:description" content="{d}">\n'
                  f'<meta property="og:url" content="{canonical}">')
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{t}</title>
<meta name="description" content="{d}">
<meta name="robots" content="{robots}">
{social}
{jsonld_block}
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
:root{{--bg:#fff;--fg:#1a1a2e;--fg2:#555;--ac:#2563eb;--ac2:#1d4ed8;--brd:#e2e8f0;--bg2:#f8fafc;--green:#059669;--red:#dc2626;--amber:#d97706;--grey:#94a3b8;font-family:system-ui,-apple-system,sans-serif;font-size:16px;line-height:1.5;color:var(--fg);background:var(--bg)}}
*,*::before,*::after{{box-sizing:border-box;margin:0;padding:0}}
body{{max-width:1200px;margin:0 auto;padding:0 1rem}}
.disc{{background:#fef3c7;border:1px solid #f59e0b;border-radius:8px;padding:.75rem 1rem;margin-top:.5rem;font-size:.875rem}}
.hdr{{display:flex;justify-content:space-between;align-items:center;padding:1rem 0;border-bottom:2px solid var(--brd);flex-wrap:wrap;gap:.5rem}}
.hdr h1,.hdr .brand{{font-size:1.5rem;font-weight:700}}
.hdr a{{color:var(--ac);text-decoration:none;font-size:.875rem}}
.hdr a:hover{{text-decoration:underline}}
.bc{{font-size:.8125rem;color:var(--fg2);padding:.5rem 0}}
.bc a{{color:var(--ac);text-decoration:none}}
.bc a:hover{{text-decoration:underline}}
.hero{{padding:2rem 0}}
.hero h2,.hero h1{{font-size:1.75rem;margin-bottom:.5rem}}
.hero p{{color:var(--fg2);font-size:1.125rem;max-width:700px}}
.stats{{display:flex;gap:1.5rem;flex-wrap:wrap;margin:1rem 0}}
.stat{{background:var(--bg2);border:1px solid var(--brd);border-radius:8px;padding:1rem;min-width:140px;text-align:center}}
.stat .num{{font-size:1.75rem;font-weight:700;color:var(--ac)}}
.stat .lbl{{font-size:.8125rem;color:var(--fg2);margin-top:.25rem}}
.tbl{{width:100%;border-collapse:collapse;margin:1.5rem 0;font-size:.875rem}}
.tbl th,.tbl td{{text-align:left;padding:.5rem .75rem;border-bottom:1px solid var(--brd)}}
.tbl th{{background:var(--bg2);font-weight:600;position:sticky;top:0;cursor:pointer}}
.tbl tr:hover{{background:var(--bg2)}}
.tbl a{{color:var(--ac);text-decoration:none}}
.tbl a:hover{{text-decoration:underline}}
.badge{{display:inline-block;padding:.125rem .5rem;border-radius:999px;font-size:.75rem;font-weight:600}}
.badge-true,.badge-full,.badge-participating{{background:#dcfce7;color:#166534}}
.badge-false,.badge-none,.badge-restricted{{background:#fee2e2;color:#991b1b}}
.badge-reduced,.badge-limited{{background:#fef3c7;color:#92400e}}
.badge-not-verified{{background:#f1f3f9;color:#6b7194;border:1px dashed #c4c9e0}}
.amb{{display:inline-block;margin-left:.35rem;font-size:.7rem;font-weight:600;color:#a16207;background:#fff7df;border:1px solid #f5e0a3;border-radius:999px;padding:.05rem .45rem}}
.evq{{display:block;margin-top:.3rem;font-size:.78rem;color:#6b7194;font-style:italic;max-width:46ch}}
.card-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:1rem;margin:1.5rem 0}}
.card{{border:1px solid var(--brd);border-radius:8px;padding:1rem;transition:box-shadow .15s}}
.card:hover{{box-shadow:0 2px 8px rgba(0,0,0,.08)}}
.card h3{{font-size:1.1rem;margin-bottom:.25rem}}
.card h3 a{{color:var(--ac);text-decoration:none}}
.card p{{font-size:.875rem;color:var(--fg2)}}
.meta{{font-size:.8125rem;color:var(--grey);margin-top:1.5rem}}
.state-list{{columns:4 170px;list-style:none;margin:.5rem 0 1.5rem;font-size:.9rem}}
.state-list li{{margin:.15rem 0;break-inside:avoid}}
.state-list a{{color:var(--ac);text-decoration:none}}
.faq{{margin:2rem 0 1rem}}
.faq h2{{font-size:1.25rem;margin-bottom:.25rem}}
.faq-item{{margin:1rem 0;max-width:820px}}
.faq-q{{font-size:1rem;margin-bottom:.25rem}}
.faq-a{{font-size:.9rem;color:var(--fg2);overflow-wrap:anywhere}}
.faq-a a{{color:var(--ac)}}
.cta{{background:var(--bg2);border:1px solid var(--brd);border-radius:8px;padding:1rem;margin:1.5rem 0;text-align:center}}
.cta textarea{{width:100%;font-family:monospace;font-size:.8125rem;padding:.5rem;border:1px solid var(--brd);border-radius:4px;resize:none;height:80px}}
.cta button{{margin-top:.5rem;background:var(--ac);color:#fff;border:none;padding:.5rem 1rem;border-radius:4px;cursor:pointer;font-size:.875rem}}
.cta button:hover{{background:var(--ac2)}}
.map-preview{{height:300px;margin:1rem 0;border-radius:8px;overflow:hidden;border:1px solid var(--brd)}}
footer{{border-top:2px solid var(--brd);padding:1.5rem 0;margin-top:3rem;font-size:.8125rem;color:var(--fg2);text-align:center}}
footer a{{color:var(--ac)}}
html{{overflow-x:clip}}
body{{overflow-x:clip;padding-left:max(1rem,env(safe-area-inset-left));padding-right:max(1rem,env(safe-area-inset-right));padding-bottom:env(safe-area-inset-bottom)}}
img,svg,video,iframe,canvas{{max-width:100%}}
.tbl{{display:block;width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}}
.badge{{max-width:100%;white-space:normal;overflow-wrap:anywhere}}
.bc{{overflow-wrap:anywhere}}
@media(max-width:720px){{
.hdr{{align-items:flex-start}}
.hdr h1,.hdr .brand{{font-size:1.2rem}}
.hero{{padding:1.15rem 0}}
.hero h2,.hero h1{{font-size:1.35rem}}
.hero p{{font-size:1rem}}
.card-grid{{grid-template-columns:1fr}}
.stat{{min-width:0;flex:1 1 140px}}
.map-preview{{height:220px}}
.tbl th,.tbl td{{padding:.45rem .55rem;font-size:.8125rem}}
footer{{padding:1.25rem 0;margin-top:2rem}}
}}
</style>
</head>
<body>
"""


HTML_HEAD_CLOSE = """<div class="disc" id="db">
<p><strong>INFORMATIONAL PURPOSES ONLY.</strong> Not medical, legal, or travel advice. Verify with official sources before acting. See <a href="/corrections/">corrections log</a>.</p>
</div>
"""

HTML_FOOTER = """<footer>
<p><strong>DISCLAIMER:</strong> Informational aggregation, not legal or medical advice. Verify with counsel before acting.</p>
<p>Data updated: {date} | <a href="https://github.com/MattH55/osmf-research-tracker">Source Code</a> | <a href="/corrections/">Corrections</a></p>
</footer>
</body>
</html>
"""


def site_header(compare: bool = True) -> str:
    """Maps header. The brand is a <p>, not an <h1>: each page's own topic heading is its one <h1>."""
    nav = '<a href="/maps/">All Layers</a>' + (' | <a href="/maps/compare/">Compare</a>' if compare else '')
    return (f'<header class="hdr"><div><p class="brand"><a href="/maps/" style="color:var(--fg);text-decoration:none">'
            f'{BRAND}</a></p></div><nav>{nav}</nav></header>')


def breadcrumb_html(items: List[dict]) -> str:
    parts = []
    for i, item in enumerate(items):
        if i > 0:
            parts.append(" &raquo; ")
        if item.get("url"):
            parts.append(f'<a href="{item["url"]}">{item["name"]}</a>')
        else:
            parts.append(item["name"])
    return f'<div class="bc">{"".join(parts)}</div>'


# ── Page generators ──

def build_t1_index(layers_registry: dict, cells: dict):
    """Build /maps/index.html -- the top-level layer directory and the list of state profiles."""
    out_path = OUT_DIR / "index.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    today = as_of_month()
    layers = [l for l in layers_registry.get("layers", []) if any(k[1] == l["id"] for k in cells)]
    us_layers = [l for l in layers if any(k[1] == l["id"] and is_us(k[0]) for k in cells)]
    title = f"Healthcare Access Laws by State ({AS_OF.year}) | {BRAND}"
    desc = (f"Maps of {len(us_layers)} US health law topics, from vaccine exemptions and licensure compacts to "
            f"certificate of need and right to try, with a cited source for every value.")

    bc = [{"name": "Research Tracker", "url": "/"}, {"name": BRAND}]
    body = breadcrumb_html(bc)
    # Related-tools strip (was patched in by scripts/publish_med_freedom_static.py)
    related = ('<p style="margin-top:.75rem;font-size:.9rem">'
               '<a href="/medical-freedom-map.html">Procedure Access Map</a> · '
               '<a href="/disease-intelligence/right-to-try.html">Right-to-Try Disease Compendium</a> · '
               '<a href="/disease-intelligence/gene-therapy-mapper.html">Gene Therapy Mapper</a></p>')
    body += f'<section class="hero"><h1>Healthcare Access Laws by State</h1>{related}<p>{desc}</p></section>'

    # Layer cards
    body += '<div class="card-grid">'
    for layer in layers:
        lid = layer["id"]
        lslug = layer_slug(lid)
        dim_count = len(layer.get("dimensions", []))
        per = "state" if lid != "international_access" else "country"
        body += (f'<div class="card"><h3><a href="/maps/{lslug}/">{_esc(LAYER_SEO.get(lid, ("", layer["label"]))[1])}</a></h3>'
                 f'<p>{dim_count} data points per {per} &middot; Updated {today}</p></div>')
    body += '</div>'

    # State profiles (spec 5.6: the maps index links every state hub)
    juris = sorted({k[0] for k in cells}, key=state_name)
    us = [j for j in juris if is_us(j)]
    intl = [j for j in juris if not is_us(j)]
    body += '<h2 id="states" style="margin:2rem 0 .5rem">State profiles</h2><ul class="state-list">'
    body += "".join(f'<li><a href="/maps/states/{state_slug(j)}/">{_esc(state_name(j))}</a></li>' for j in us)
    body += '</ul>'
    if intl:
        body += '<h2 style="margin:1.5rem 0 .5rem">Other countries</h2><ul class="state-list">'
        body += "".join(f'<li><a href="/maps/states/{state_slug(j)}/">{_esc(state_name(j))}</a></li>' for j in intl)
        body += '</ul>'

    jsonld = [
        dataset_node(f"{BRAND} ({today})", desc, "/maps/", "United States", AS_OF,
                     [l["label"] for l in layers]),
        page_node("CollectionPage", title, "/maps/", desc),
    ]

    html = html_head(title, desc, canonical="/maps/", breadcrumbs=bc, extra_jsonld=jsonld)
    html += HTML_HEAD_CLOSE
    html += site_header()
    html += body
    html += HTML_FOOTER.format(date=today)
    write_file(out_path, html)
    print(f"  T1 index: {out_path}")


def layer_dim_values(lid: str, dim_id: str, cells: dict) -> List[Tuple[str, dict]]:
    """[(jurisdiction, dimension dict)] for one layer dimension, in jurisdiction-code order."""
    rows = []
    for (jur, cell_layer), cell in sorted(cells.items()):
        if cell_layer != lid:
            continue
        for d in cell.get("dimensions", []):
            if d["id"] == dim_id:
                rows.append((jur, d))
                break
    return rows


def dim_summary(dim: dict, rows: List[Tuple[str, dict]]) -> Tuple[str, str, str]:
    """(intro sentences, meta description, card line) for a dimension page, from the cells."""
    dim_id = dim["id"]
    seo = dim_seo(dim_id)
    values = [d.get("value") for _, d in rows]
    scope = scope_phrase(j for j, _ in rows)
    parts = count_parts(dim, values)
    nv = sum(1 for v in values if v == "not_verified")
    verified = [d.get("verified_on") for _, d in rows if d.get("value") != "not_verified" and d.get("verified_on")]
    latest = latest_verified_on({("x", i): {"dimensions": [{"verified_on": v}]} for i, v in enumerate(verified)})
    counts = join_list([f"{n} {verb}" for n, verb in parts])
    if counts:
        intro = f"Of {scope}, {counts}, according to the sources linked in the table below."
    else:
        intro = f"The table below gives the recorded value for each of {scope}, with its source and verification date."
    if nv:
        intro += (f" {nv} {'is' if nv == 1 else 'are'} shown as Not verified because no adequate source "
                  f"was found{' for any of them' if nv == len(rows) else ''}.")
    if latest:
        intro += f" Last verified {nice_date(latest)}."
    nv_meta = f"; {nv} not verified" if nv and counts else ""
    meta = ""
    if counts:
        for tail in (". Sources and verification dates for each.", ", with sources.", "."):
            meta = f"{seo['topic']} in {scope}: {counts}{nv_meta}{tail}"
            if len(meta) <= 160:
                break
    if not counts or len(meta) > 160:
        meta = f"{seo['topic']} in {scope}, with the cited source, a quoted passage and the verification date for each."
    if nv == len(rows):
        card = "Not verified for any jurisdiction"
    elif counts:
        card = counts[0].upper() + counts[1:] + (f"; {nv} not verified." if nv else ".")
    else:
        card = "Recorded rule, source and date for each"
    return intro, meta, card


def build_t1_layer(layer: dict, cells: dict):
    """Build /maps/<layer-slug>/index.html -- layer hub with summary + dimension links."""
    lid = layer["id"]
    lslug = layer_slug(lid)
    llabel = layer["label"]
    dims = layer.get("dimensions", [])
    cadence = layer.get("review_cadence_days", 365)

    out_path = OUT_DIR / lslug / "index.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Collect data for this layer
    layer_cells = {k[0]: v for k, v in cells.items() if k[1] == lid}
    juris_count = len(layer_cells)
    scope = scope_phrase(layer_cells)
    per = "country" if lid == "international_access" else "state"

    today = as_of_month()
    t_pattern, h1 = LAYER_SEO.get(lid, ("{label} Laws by State ({year}) | {brand}", f"{llabel} laws by state"))
    title = t_pattern.format(label=llabel, year=AS_OF.year, brand=BRAND)
    desc = (f"{llabel} rules for {scope}, with the cited source, a quoted passage and the verification "
            f"date for each {per}.")

    bc = [{"name": "Home", "url": "/"}, {"name": "Maps", "url": "/maps/"}, {"name": llabel}]
    body = breadcrumb_html(bc)

    body += f'''<section class="hero">
<h1>{_esc(h1)}</h1>
<p>{_esc(desc)} Data reviewed every {cadence} days; last verified {nice_date(AS_OF)}.</p>
</section>'''

    # Stats
    body += '<div class="stats">'
    body += f'<div class="stat"><div class="num">{juris_count}</div><div class="lbl">Jurisdictions</div></div>'
    body += f'<div class="stat"><div class="num">{len(dims)}</div><div class="lbl">Dimensions</div></div>'
    body += '</div>'

    # Dimension cards linking to T2 pages (anchor = the dimension page's own heading)
    body += '<h2 style="margin:1rem 0;font-size:1.17rem">Explore by topic</h2>'
    body += '<div class="card-grid">'
    for dim in dims:
        did = dim["id"]
        _, _, card = dim_summary(dim, layer_dim_values(lid, did, cells))
        body += (f'<div class="card"><h3><a href="/maps/{lslug}/where-{dim_slug(did)}/">{_esc(dim_seo(did)["h1"])}</a></h3>'
                 f'<p>{_esc(card)}</p></div>')
    body += '</div>'

    # Every state page in this layer
    body += f'<h2 style="margin:1.5rem 0 .5rem;font-size:1.17rem">{_esc(llabel)} {"by country" if per == "country" else "in each state"}</h2><ul class="state-list">'
    for jur in sorted(layer_cells, key=state_name):
        body += f'<li><a href="/maps/{lslug}/{state_slug(jur)}/">{_esc(state_name(jur))}</a></li>'
    body += '</ul>'

    # Embed CTA
    body += build_embed_cta(lslug)

    spatial = "United States" if per == "state" else [{"@type": "Country", "name": state_name(j)} for j in sorted(layer_cells)]
    jsonld = [
        dataset_node(h1[0].upper() + h1[1:], desc, f"/maps/{lslug}/", spatial, latest_verified_on(
            {k: v for k, v in cells.items() if k[1] == lid}), [dim_seo(d["id"])["topic"] for d in dims]),
        page_node("CollectionPage", title, f"/maps/{lslug}/", desc),
    ]

    html = html_head(title, desc, canonical=f"/maps/{lslug}/", breadcrumbs=bc, extra_jsonld=jsonld)
    html += HTML_HEAD_CLOSE
    html += site_header()
    html += body
    html += HTML_FOOTER.format(date=today)
    write_file(out_path, html)
    print(f"  T1 layer: {out_path}")


def nlc_faq(rows: List[Tuple[str, dict]], lslug: str) -> List[Tuple[str, List[Tuple[str, Optional[str]]]]]:
    """FAQ for /maps/licensure-compacts/where-nlc-status/ (spec 5.4), from the stored statuses."""
    def states_segs(codes):
        segs = []
        for i, c in enumerate(codes):
            if i:
                segs.append((", " if i < len(codes) - 1 else " and ", None))
            segs.append((state_name(c), f"/maps/{lslug}/{state_slug(c)}/"))
        return segs
    by = defaultdict(list)
    for jur, d in sorted(rows, key=lambda r: state_name(r[0])):
        by[value_key(d.get("value"))].append(jur)
    items = []
    part = by.get("participating", [])
    if part:
        items.append(("Which states are in the Nurse Licensure Compact?",
                      [(f"According to the sources linked on this page, {len(part)} jurisdictions participate in the "
                        f"Nurse Licensure Compact: ", None)] + states_segs(part) + [(".", None)]))
    rest = []
    for key, lead in (("pending", "Pending legislation (recorded as not yet participating): "),
                      ("none", "Not participating: "), ("not_verified", "Not verified: ")):
        if by.get(key):
            rest.append((key, lead))
    if rest:
        segs = []
        for i, (key, lead) in enumerate(rest):
            segs.append(((" " if i else "") + lead, None))
            segs += states_segs(by[key])
            segs.append((".", None))
        items.append(("Which states are not in the Nurse Licensure Compact?", segs))
    return items


def build_t2_dimension(layer: dict, dim: dict, cells: dict):
    """Build /maps/<layer>/where-<dim>/index.html -- the highest-SEO pages."""
    lid = layer["id"]
    lslug = layer_slug(lid)
    llabel = layer["label"]
    dim_id = dim["id"]
    dslug = dim_slug(dim_id)
    seo = dim_seo(dim_id)
    dim_type = dim.get("type")

    out_path = OUT_DIR / lslug / f"where-{dslug}" / "index.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    today_str = as_of_month()
    title = dim_title(dim_id)
    dim_rows = layer_dim_values(lid, dim_id, cells)
    intro, desc, _ = dim_summary(dim, dim_rows)

    bc = [
        {"name": "Home", "url": "/"},
        {"name": "Maps", "url": "/maps/"},
        {"name": llabel, "url": f"/maps/{lslug}/"},
        {"name": seo["h1"][0].upper() + seo["h1"][1:]},
    ]

    body = breadcrumb_html(bc)
    body += f'<section class="hero"><h1>{_esc(seo["h1"][0].upper() + seo["h1"][1:])}</h1><p>{_esc(intro)}</p></section>'

    rows = []
    for jur, d in dim_rows:
        value = d.get("value")
        rows.append({
            "jurisdiction": jur,
            "state_name": state_name(jur),
            "value": value,
            "label": dim_label(dim_id, value),
            "citation": d.get("citation", ""),
            "source_url": d.get("source_url", ""),
            "verified_on": d.get("verified_on", ""),
            "confidence": d.get("confidence", ""),
        })

    # Quick stats (counts exclude Not verified values)
    nv = sum(1 for r in rows if r["value"] == "not_verified")
    if dim_type == "bool" or (dim_type == "enum" and "values" in dim):
        keys = ["true", "false"] if dim_type == "bool" else [str(v) for v in dim["values"]]
        body += '<div class="stats">'
        for key in keys:
            cnt = sum(1 for r in rows if r["value"] != "not_verified" and value_key(r["value"]) == key)
            label = dim_label(dim_id, key == "true") if dim_type == "bool" else dim_label(dim_id, key)
            body += f'<div class="stat"><div class="num">{cnt}</div><div class="lbl">{_esc(label[0].upper() + label[1:])}</div></div>'
        if nv:
            body += f'<div class="stat"><div class="num">{nv}</div><div class="lbl">Not verified</div></div>'
        body += '</div>'

    # Sortable table
    body += '<div style="overflow-x:auto"><table class="tbl" id="datatable"><thead><tr>'
    body += '<th onclick="sortTable(0)">State</th>'
    body += '<th onclick="sortTable(1)">Value</th>'
    body += '<th onclick="sortTable(2)">Verified</th>'
    body += '<th>Source</th>'
    body += '</tr></thead><tbody>'

    for row in rows:
        state_s = state_slug(row["jurisdiction"])
        ver = row["verified_on"]
        label = row["label"]
        badge_class = f"badge-{str(row['value']).lower()}" if isinstance(row["value"], bool) else f"badge-{str(row['value']).lower().replace('_','-')}"
        body += f'<tr>'
        body += f'<td><a href="/maps/{lslug}/{state_s}/">{_esc(row["state_name"])}</a></td>'
        body += f'<td><span class="badge {badge_class}">{_esc(str(label))}</span></td>'
        body += f'<td>{ver}</td>'
        body += f'<td><a href="{row["source_url"]}" rel="noopener" target="_blank">Source</a></td>'
        body += '</tr>'

    body += '</tbody></table></div>'

    faq_items = nlc_faq(dim_rows, lslug) if dim_id == "nlc_status" else []
    faq_section, faq_ld = faq_html_and_jsonld(faq_items)
    body += faq_section

    # Other topics in this layer
    others = [d for d in layer.get("dimensions", []) if d["id"] != dim_id]
    if others:
        body += '<p class="meta" style="color:var(--fg2)">More on ' + _esc(llabel.lower()) + ': '
        body += " &middot; ".join(f'<a href="/maps/{lslug}/where-{dim_slug(d["id"])}/">{_esc(dim_seo(d["id"])["h1"])}</a>' for d in others)
        body += f' &middot; <a href="/maps/{lslug}/">{_esc(llabel)} overview</a></p>'

    # Embed CTA
    body += build_embed_cta(lslug, dim_id=dim_id)

    # Methods note
    body += METHOD_NOTE

    spatial = "United States" if all(is_us(j) for j, _ in dim_rows) else [{"@type": "Country", "name": state_name(j)} for j, _ in dim_rows]
    verified_rows = {("x", i): {"dimensions": [d]} for i, (_, d) in enumerate(dim_rows) if d.get("value") != "not_verified"}
    jsonld = [
        dataset_node(seo["h1"][0].upper() + seo["h1"][1:], desc, f"/maps/{lslug}/where-{dslug}/", spatial,
                     latest_verified_on(verified_rows), [seo["topic"]]),
        page_node("CollectionPage", title, f"/maps/{lslug}/where-{dslug}/", desc),
    ]
    if faq_ld:
        jsonld.append(faq_ld)

    # A dimension with no verified value at all (licensure compact_effective_date: one
    # placeholder date for every state) is not a fact anyone should land on from search.
    unverified_only = bool(rows) and all(r["value"] == "not_verified" for r in rows)
    html = html_head(title, desc, canonical=f"/maps/{lslug}/where-{dslug}/", noindex=unverified_only,
                     breadcrumbs=bc, extra_jsonld=jsonld)
    html += HTML_HEAD_CLOSE
    html += site_header()
    html += body
    html += HTML_FOOTER.format(date=today_str)

    # Sort table JS
    html += '''<script>
function sortTable(col){const t=document.getElementById("datatable"),rows=Array.from(t.querySelectorAll("tbody tr"));rows.sort((a,b)=>{const ca=a.cells[col].textContent.trim().toLowerCase(),cb=b.cells[col].textContent.trim().toLowerCase();return ca.localeCompare(cb,undefined,{numeric:true})});const tb=t.querySelector("tbody");tb.innerHTML="";rows.forEach(r=>tb.appendChild(r))}
</script>'''
    html += '</body></html>'

    write_file(out_path, html)
    print(f"  T2: {out_path}")


# ── State x layer summaries and FAQ (spec 5.3 / 5.4) ──

# Short value words for meta-description summaries.
_YES_NO = {"true": "yes", "false": "no"}
LEAF_SUMMARY_DIMS = {
    "vaccine_exemption": ["medical_exemption", "religious_exemption", "philosophical_exemption", "exemption_process"],
    "licensure_compacts": ["nlc_status", "imlc_status", "psypact_status"],
    "certificate_of_need": ["con_program_exists", "hospital_beds_regulated", "imaging_regulated", "asc_regulated"],
    "scope_of_practice": ["np_practice_authority", "pa_collaboration_required", "naturopath_prescriptive_authority"],
    "right_to_try": ["rtt_enacted", "individualized_rtt", "manufacturer_liability_shield"],
    "price_transparency": ["state_law_beyond_federal"],
}
_SUMMARY_WORDS = {
    "vaccine_exemption": {"true": "allowed", "false": "not allowed"},
    "exemption_process": {"form": "form", "notarized": "notarized form", "provider_signature": "provider signature",
                          "education_module": "education module", "none": "none specified"},
    "nlc_status": {"participating": "participating", "pending": "pending", "none": "not participating"},
    "psypact_status": {"participating": "participating", "pending": "pending", "none": "not participating"},
    "imlc_status": {"participating": "participating", "pending": "pending", "none": "not participating",
                    "enacted_not_implemented": "enacted, not implemented"},
}


def summary_word(dim_id: str, layer_id: str, value) -> str:
    if value == "not_verified":
        return "not verified"
    key = value_key(value)
    words = _SUMMARY_WORDS.get(dim_id) or (_SUMMARY_WORDS.get(layer_id) if isinstance(value, bool) else None)
    if words and key in words:
        return words[key]
    if isinstance(value, bool):
        return _YES_NO[key]
    return dim_label(dim_id, value)


def leaf_summary(layer: dict, cell: dict) -> str:
    lid = layer["id"]
    by_id = {d["id"]: d for d in cell.get("dimensions", [])}
    wanted = LEAF_SUMMARY_DIMS.get(lid) or [d["id"] for d in layer.get("dimensions", [])
                                              if d.get("type") in ("bool", "enum")][:3]
    parts = []
    for did in wanted:
        d = by_id.get(did)
        if d is None:
            continue
        parts.append(f"{dim_seo(did)['short']}: {summary_word(did, lid, d.get('value'))}")
    return "; ".join(parts)


STATE_STATEMENTS = {
    "nlc_status": {"participating": "{s} participates in the Nurse Licensure Compact.",
                   "pending": "{s} has pending Nurse Licensure Compact legislation and is not recorded as participating.",
                   "none": "{s} does not participate in the Nurse Licensure Compact."},
    "religious_exemption": {"true": "{s} allows religious exemptions from vaccine requirements.",
                            "false": "{s} does not allow religious exemptions from vaccine requirements."},
    "philosophical_exemption": {"true": "{s} allows philosophical or personal belief exemptions from vaccine requirements.",
                                "false": "{s} does not allow philosophical or personal belief exemptions from vaccine requirements."},
    "con_program_exists": {"true": "{s} has a certificate of need program.",
                           "false": "{s} does not have a certificate of need program."},
    "np_practice_authority": {"full": "{s} grants nurse practitioners full practice authority.",
                              "reduced": "{s} has reduced practice for nurse practitioners, not full practice authority.",
                              "restricted": "{s} has restricted practice for nurse practitioners, not full practice authority."},
    "naturopath_licensed": {"true": "{s} licenses naturopathic doctors.",
                            "false": "{s} does not license naturopathic doctors."},
    "naturopath_prescriptive_authority": {"full": "Naturopathic doctors in {s} have full prescriptive authority.",
                                          "limited": "Naturopathic doctors in {s} have limited prescriptive authority.",
                                          "none": "Naturopathic doctors in {s} have no prescriptive authority."},
    "rtt_enacted": {"true": "{s} has a state right to try law.",
                    "false": "No state right to try law is recorded for {s}."},
    "state_law_beyond_federal": {"true": "{s} has a hospital price transparency law that goes beyond the federal rules.",
                                 "false": "No state hospital price transparency law beyond the federal rules is recorded for {s}."},
}


def statement(dim: dict, s_name: str) -> str:
    """One sentence restating a stored value; Not verified values say so."""
    did, value = dim["id"], dim.get("value")
    if value == "not_verified":
        c = plain(dim.get("citation"))
        return (c if c.lower().startswith("not verified") else "Not verified") + "."
    tpl = STATE_STATEMENTS.get(did, {}).get(value_key(value))
    if tpl:
        return tpl.format(s=s_name)
    return f"Recorded {plain(dim_seo(did)['short'])} for {s_name}: {plain(dim_label(did, value))}."


def evidence(dim: dict, with_note: bool = False, with_link: bool = False) -> List[Tuple[str, Optional[str]]]:
    """Citation, quote, 'sources differ' note and (optionally) the official source link."""
    if dim.get("value") == "not_verified":
        return []
    segs = []
    if dim.get("citation"):
        segs.append((f" Source: {plain(dim['citation'])}.", None))
    if dim.get("evidence_quote"):
        segs.append((f" The source says: \u201c{plain(dim['evidence_quote'])}\u201d", None))
    if dim.get("note") and (with_note or dim.get("verification_status") == "ambiguous"):
        lead = " Sources differ: " if dim.get("verification_status") == "ambiguous" else " Note: "
        segs.append((lead + plain(dim["note"]), None))
    if with_link and dim.get("source_url", "").startswith("http"):
        segs += [(" Official source: ", None), (dim["source_url"], dim["source_url"])]
    return segs


def leaf_faq(lid: str, s_name: str, cell: dict) -> List[Tuple[str, List[Tuple[str, Optional[str]]]]]:
    d = {x["id"]: x for x in cell.get("dimensions", [])}
    items = []

    def add(q, segs):
        if segs:
            items.append((q, segs))

    if lid == "licensure_compacts" and "nlc_status" in d:
        add(f"Is {s_name} a compact state for nursing?", [(statement(d["nlc_status"], s_name), None)] + evidence(d["nlc_status"]))
    elif lid == "vaccine_exemption":
        if "religious_exemption" in d:
            add(f"Does {s_name} allow religious vaccine exemptions?",
                [(statement(d["religious_exemption"], s_name), None)] + evidence(d["religious_exemption"]))
        if "philosophical_exemption" in d:
            add(f"Does {s_name} allow philosophical or personal belief exemptions?",
                [(statement(d["philosophical_exemption"], s_name), None)] + evidence(d["philosophical_exemption"]))
        if "exemption_process" in d:
            ep = d["exemption_process"]
            first = (statement(ep, s_name) if ep.get("value") == "not_verified" else
                     f"The recorded exemption process for {s_name} is: {plain(dim_label('exemption_process', ep.get('value')))}.")
            add(f"What does {s_name} require for a vaccine exemption?",
                [(first, None)] + evidence(ep, with_note=True, with_link=True))
    elif lid == "certificate_of_need":
        if "con_program_exists" in d:
            add(f"Does {s_name} have a certificate of need program?",
                [(statement(d["con_program_exists"], s_name), None)] + evidence(d["con_program_exists"]))
        if d.get("con_program_exists", {}).get("value") is True:
            bits = []
            for did, label in (("hospital_beds_regulated", "hospital beds"), ("imaging_regulated", "imaging"),
                               ("asc_regulated", "ambulatory surgery centers")):
                if did in d:
                    v = d[did].get("value")
                    bits.append(f"{label}: {'not verified' if v == 'not_verified' else ('regulated' if v is True else 'not regulated')}")
            if "services_regulated_count" in d:
                v = d["services_regulated_count"].get("value")
                bits.append(f"number of services regulated: {'not verified' if v == 'not_verified' else v}")
            cites = []
            for did in ("hospital_beds_regulated", "imaging_regulated", "asc_regulated", "services_regulated_count"):
                c = plain(d.get(did, {}).get("citation"))
                if c and d.get(did, {}).get("value") != "not_verified" and c not in cites:
                    cites.append(c)
            segs = [(f"Recorded values for {s_name}: " + "; ".join(bits) + ".", None)]
            if cites:
                segs.append((" Sources: " + "; ".join(cites) + ".", None))
            add(f"What does {s_name}'s certificate of need program regulate?", segs)
    elif lid == "scope_of_practice":
        if "np_practice_authority" in d:
            add(f"Does {s_name} grant nurse practitioners full practice authority?",
                [(statement(d["np_practice_authority"], s_name), None)] + evidence(d["np_practice_authority"]))
        if "naturopath_licensed" in d or "naturopath_prescriptive_authority" in d:
            segs = []
            for did in ("naturopath_licensed", "naturopath_prescriptive_authority"):
                if did in d:
                    segs += [((" " if segs else "") + statement(d[did], s_name), None)] + evidence(d[did])
            add(f"Can a naturopathic doctor prescribe medication in {s_name}?", segs)
    elif lid == "right_to_try" and "rtt_enacted" in d:
        segs = [(statement(d["rtt_enacted"], s_name), None)]
        yr = d.get("rtt_year", {})
        if d["rtt_enacted"].get("value") is True and isinstance(yr.get("value"), int) and yr["value"] > 0:
            segs.append((f" Recorded year of enactment: {yr['value']}.", None))
        add(f"Does {s_name} have a right to try law?", segs + evidence(d["rtt_enacted"]))
    elif lid == "price_transparency" and "state_law_beyond_federal" in d:
        segs = [(statement(d["state_law_beyond_federal"], s_name), None)] + evidence(d["state_law_beyond_federal"])
        em = d.get("enforcement_mechanism")
        if em:
            segs.append((" Recorded enforcement: " + ("not verified." if em.get("value") == "not_verified"
                                                       else plain(em.get("value"))), None))
        add(f"Does {s_name} have a hospital price transparency law beyond federal rules?", segs)
    return items


def build_t3_state_leaf(layer: dict, state_code: str, cell: dict):
    """Build /maps/<layer>/<state>/index.html -- state-specific data table."""
    lid = layer["id"]
    lslug = layer_slug(lid)
    llabel = layer["label"]
    s_slug = state_slug(state_code)
    s_name = state_name(state_code)

    out_path = OUT_DIR / lslug / s_slug / "index.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    today_str = as_of_month()
    title = LEAF_TITLES.get(lid, LEAF_TITLE_DEFAULT).format(state=s_name, layer=llabel, brand=BRAND)
    summary = leaf_summary(layer, cell)
    summary = summary[:1].upper() + summary[1:]
    desc = f"{llabel} in {s_name}. {summary}. Citations, source quotes and verification dates."
    if len(desc) > 160:
        desc = f"{llabel} in {s_name}. {summary}."
    if len(desc) > 160 or not summary:
        desc = f"{llabel} in {s_name}: the recorded rules with citations, source quotes and verification dates."

    bc = [
        {"name": "Home", "url": "/"},
        {"name": "Maps", "url": "/maps/"},
        {"name": llabel, "url": f"/maps/{lslug}/"},
        {"name": s_name},
    ]

    body = breadcrumb_html(bc)
    body += f'<section class="hero"><h1>{_esc(llabel)} in {_esc(s_name)}</h1><p>{_esc(desc)}</p></section>'

    # Value table
    body += '<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>Dimension</th><th>Value</th><th>Citation</th><th>Source</th><th>Verified</th><th>Confidence</th></tr></thead><tbody>'

    for dim in cell.get("dimensions", []):
        did = dim["id"]
        dphrase = dim_phrase(did)
        value = dim.get("value")
        label = dim_label(did, value)
        citation = dim.get("citation", "")
        source_url = dim.get("source_url", "")
        verified_on = dim.get("verified_on", "")
        confidence = dim.get("confidence", "")
        badge_class = f"badge-{str(value).lower()}" if isinstance(value, bool) else f"badge-{str(value).lower().replace('_','-')}"

        body += f'<tr>'
        body += f'<td><strong>{dphrase}</strong></td>'
        amb = ' <span class="amb" title="Sources conflict or the law does not fit the category cleanly; see the note and source.">sources differ</span>' if dim.get("verification_status") == "ambiguous" else ""
        note_html = f'<span class="evq" style="font-style:normal">Note: {_esc(str(dim.get("note")))}</span>' if dim.get("note") and dim.get("verification_status") in ("ambiguous", "corrected", "unsupported") else ""
        body += f'<td><span class="badge {badge_class}">{_esc(str(label))}</span>{amb}</td>'
        quote = dim.get("evidence_quote")
        quote_html = f'<span class="evq">&ldquo;{_esc(quote)}&rdquo;</span>' if quote else ""
        body += f'<td>{_esc(citation)}{quote_html}{note_html}</td>'
        body += f'<td><a href="{source_url}" rel="noopener" target="_blank">Link</a></td>'
        body += f'<td>{verified_on}</td>'
        body += f'<td>{confidence}</td>'
        body += '</tr>'

    body += '</tbody></table></div>'

    faq_section, faq_ld = faq_html_and_jsonld(leaf_faq(lid, s_name, cell))
    body += faq_section

    # Cross-links: state profile, layer hub and the all-states page for each dimension
    compare = [d for d in layer.get("dimensions", []) if not all_unverified(lid, d["id"])]
    body += (f'<div class="cta"><p><a href="/maps/states/{s_slug}/">View full {_esc(s_name)} profile</a> (all layers) &middot; '
             f'<a href="/maps/{lslug}/">{_esc(LAYER_SEO.get(lid, ("", llabel + " laws by state"))[1])}</a> &middot; '
             f'<a href="/corrections/">Report an error on this page</a></p>')
    if compare:
        body += ('<p style="margin-top:.5rem;font-size:.875rem">Compare all '
                 + ("countries" if not is_us(state_code) else "states") + ': '
                 + " &middot; ".join(f'<a href="/maps/{lslug}/where-{dim_slug(d["id"])}/">{_esc(dim_seo(d["id"])["h1"])}</a>' for d in compare)
                 + '</p>')
    body += '</div>'
    body += METHOD_NOTE

    area = {"@type": "AdministrativeArea" if is_us(state_code) else "Country", "name": s_name}
    jsonld = [
        dataset_node(f"{llabel} in {s_name}", desc, f"/maps/{lslug}/{s_slug}/", area,
                     latest_verified_on({("x", lid): cell}), [dim_seo(d["id"])["topic"] for d in cell.get("dimensions", [])]),
        page_node("WebPage", title, f"/maps/{lslug}/{s_slug}/", desc),
    ]
    if faq_ld:
        jsonld.append(faq_ld)

    html = html_head(title, desc, canonical=f"/maps/{lslug}/{s_slug}/", breadcrumbs=bc, extra_jsonld=jsonld)
    html += HTML_HEAD_CLOSE
    html += site_header()
    html += body
    html += HTML_FOOTER.format(date=today_str)
    write_file(out_path, html)
    print(f"  T3: {out_path}")


def build_t4_state_hub(state_code: str, cells: dict, registry: dict):
    """Build /maps/states/<state>/index.html -- full state profile across all layers
    (copied to /states/<state>/ by the publish step; that copy keeps this canonical)."""
    s_slug = state_slug(state_code)
    s_name = state_name(state_code)

    out_path = OUT_DIR / "states" / s_slug / "index.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    labels = {l["id"]: l["label"] for l in registry.get("layers", [])}
    state_cells = {k[1]: v for k, v in cells.items() if k[0] == state_code}
    today_str = as_of_month()
    spec_layers = ["vaccine_exemption", "licensure_compacts", "certificate_of_need", "scope_of_practice",
                   "right_to_try", "telehealth", "price_transparency"]
    if is_us(state_code):
        title = f"{s_name} Healthcare Access Laws: Exemptions, Compacts, CON and More | {BRAND}"
        if all(l in state_cells for l in spec_layers):
            # spec 5.3 wording, shortened only where it would pass 160 characters
            for desc in (f"{s_name} at a glance: vaccine exemptions, licensure compacts, certificate of need, scope of "
                         f"practice, right to try, telehealth and price transparency, with sources.",
                         f"{s_name} at a glance: vaccine exemptions, licensure compacts, certificate of need, scope of "
                         f"practice, right to try, telehealth and more, with sources.",
                         f"{s_name} at a glance: vaccine exemptions, licensure compacts, certificate of need, scope of "
                         f"practice, right to try, telehealth and more."):
                if len(desc) <= 160:
                    break
        else:
            desc = f"{s_name} at a glance: " + join_list([labels.get(l, l).lower() for l in sorted(state_cells)]) + ", with sources."
        h1 = f"Healthcare access laws in {s_name}"
    else:
        title = f"{s_name}: International Treatment Access Rules | {BRAND}"
        desc = (f"{s_name} at a glance: treatment availability, practitioner licensure, medicine import rules "
                f"and malpractice rules, with sources and verification dates.")
        h1 = f"Healthcare access rules in {s_name}"

    bc = [{"name": "Home", "url": "/"}, {"name": "Maps", "url": "/maps/"}, {"name": f"{s_name} Profile"}]
    body = breadcrumb_html(bc)
    body += f'<section class="hero"><h1>{_esc(h1)}</h1><p>{_esc(desc)}</p></section>'

    populated = sum(1 for c in state_cells.values() if c.get("dimensions"))
    body += f'<div class="stats"><div class="stat"><div class="num">{populated}</div><div class="lbl">Layers Tracked</div></div></div>'

    for lid in sorted(state_cells.keys()):
        cell = state_cells[lid]
        llabel = labels.get(lid, lid.replace("_", " ").title())
        lslug = layer_slug(lid)
        dims = cell.get("dimensions", [])
        body += (f'<h2 style="margin:1.5rem 0 .5rem;font-size:1.17rem"><a href="/maps/{lslug}/{s_slug}/" style="color:var(--ac)">'
                 f'{_esc(llabel)} in {_esc(s_name)}</a> <span style="font-size:.8125rem;font-weight:400">'
                 f'(<a href="/maps/{lslug}/" style="color:var(--ac)">all {"countries" if not is_us(state_code) else "states"}</a>)</span></h2>')
        body += '<table class="tbl"><thead><tr><th>Dimension</th><th>Value</th><th>Verified</th><th>Source</th></tr></thead><tbody>'
        for dim in dims:
            did = dim["id"]
            dphrase = dim_phrase(did)
            value = dim.get("value")
            label = dim_label(did, value)
            badge_class = f"badge-{str(value).lower()}" if isinstance(value, bool) else f"badge-{str(value).lower().replace('_','-')}"
            body += f'<tr>'
            body += f'<td>{dphrase}</td>'
            body += f'<td><span class="badge {badge_class}">{_esc(str(label))}</span></td>'
            body += f'<td>{dim.get("verified_on", "")}</td>'
            body += f'<td><a href="{dim.get("source_url", "#")}" rel="noopener" target="_blank">Link</a></td>'
            body += '</tr>'
        body += '</tbody></table>'

    body += METHOD_NOTE

    jsonld = [page_node("WebPage", title, f"/maps/states/{s_slug}/", desc)]
    html = html_head(title, desc, canonical=f"/maps/states/{s_slug}/", breadcrumbs=bc, extra_jsonld=jsonld)
    html += HTML_HEAD_CLOSE
    html += site_header()
    html += body
    html += HTML_FOOTER.format(date=today_str)
    write_file(out_path, html)
    print(f"  T4: {out_path}")


def build_compare_page():
    """Build /compare/index.html -- noindex, tool page."""
    out_path = OUT_DIR / "compare" / "index.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    title = "Compare State Healthcare Laws | Medical Freedom Maps"
    desc = "Compare healthcare access laws side-by-side across US states."

    html = html_head(title, desc, canonical="/maps/compare/", noindex=True)
    html += HTML_HEAD_CLOSE
    html += site_header()
    html += '<section class="hero"><h1>Compare State Healthcare Laws</h1><p>Select states and layers to compare side-by-side. This tool is under development.</p></section>'
    html += '<p class="meta">Compare tool coming soon. In the meantime, browse <a href="/maps/">layer maps</a> or <a href="/maps/#states">state profiles</a>.</p>'
    html += HTML_FOOTER.format(date=as_of_month())
    write_file(out_path, html)
    print(f"  Compare: {out_path}")


def build_methodology_page():
    """/maps/methodology.html -- how every value on the maps was verified.

    Counts are read from the verification summaries written by
    scripts/apply_verification.py and scripts/apply_access_verification.py,
    so the page never states numbers the data does not back."""
    ver = ROOT / "data" / "verification"
    def load(name):
        try:
            return json.loads((ver / name).read_text(encoding="utf-8"))
        except Exception:
            return {}
    st = load("state-summary.json").get("counts", {})
    ac = load("access-summary.json").get("counts", {})
    qc_found = qc_total = 0
    for f in ver.glob("quote-check-*.json"):
        d = load(f.name)
        qc_found += len(d.get("found", []))
        qc_total += len(d.get("found", [])) + len(d.get("not_found", [])) + len(d.get("unfetchable", []))
    audit = load("quote-audit-summary.json")
    def n(d, k):
        return f"{int(d.get(k, 0)):,}"
    ls = {k.split(":")[1]: v for k, v in ac.items() if k.startswith("legal_status:")}
    title = "How the Medical Freedom Maps are verified"
    desc = "Every value on the Medical Freedom Maps was checked against a specific source with a quoted passage. Values no source supports are shown as Not verified."
    bc = [{"name": "Home", "url": "/"}, {"name": "Maps", "url": "/maps/"}, {"name": title}]
    html = html_head(title, desc, canonical="/maps/methodology.html", breadcrumbs=bc)
    html += site_header()
    html += '<main class="wrap" style="max-width:860px">'
    html += f'<h1>{title}</h1>'
    html += ('<p>In October 2026 the Open Source Medicine Foundation re-checked every value on these maps and on the '
             '<a href="/medical-freedom-map.html">Medical Freedom Arbitrage Map</a>. The earlier data had been compiled from '
             'general knowledge and secondary trackers and was labelled as verified without per-value sources. That labelling '
             'was wrong, and this pass replaces it.</p>')
    html += '<h2>The rule</h2><ul>'
    html += ('<li>A value is shown only if a specific, retrievable source states it: a statute, a regulator&rsquo;s register or decision, '
             'an official list, or a named tracker page for that exact topic. A website homepage never counts.</li>'
             '<li>Each verified value links to that page and carries a short verbatim quote from it.</li>'
             '<li>Where sources conflict or the law does not fit a category cleanly, the value is marked <em>sources differ</em> with a note.</li>'
             '<li>Where no adequate source could be found, the value is shown as <em>Not verified</em>. Nothing is guessed.</li>'
             '<li>Prices are shown only where a source gives a price for that jurisdiction; otherwise they were removed.</li></ul>')
    html += '<h2>How it was done</h2>'
    html += ('<p>Research agents (AI-assisted) looked up each claim, recorded the source URL and a verbatim quote, and gave a verdict: '
             'confirmed, corrected, ambiguous or unsupported. A script then fetched every cited page, including rendered pages, '
             'their data files and Internet Archive copies, and checked that each quote actually appears there. Quotes the script '
             'could not match were read by a second reviewer; quotes that could not be confirmed were discarded, and any value left '
             'without evidence became <em>Not verified</em>.</p>')
    html += '<h2>Results</h2><table class="tbl"><thead><tr><th>Dataset</th><th>Confirmed</th><th>Corrected</th><th>Ambiguous</th><th>Not verified</th></tr></thead><tbody>'
    if st:
        html += (f'<tr><td>State law layers (claims)</td><td>{n(st,"confirmed")}</td><td>{n(st,"corrected")}</td>'
                 f'<td>{n(st,"ambiguous")}</td><td>{int(st.get("unsupported",0)) + int(st.get("no_result",0)):,}</td></tr>')
    if ls:
        html += (f'<tr><td>Procedure &times; jurisdiction records (legal status)</td><td>{n(ls,"confirmed")}</td><td>{n(ls,"corrected")}</td>'
                 f'<td>{n(ls,"ambiguous")}</td><td>{n(ls,"unsupported")}</td></tr>')
    html += '</tbody></table>'
    if audit.get("total_quotes"):
        html += (f'<p>Quotes: {audit["total_quotes"]:,} evidence quotes were collected. {audit["auto_found"]:,} were found on the cited page '
                 f'automatically; a reviewer read the remaining {audit["audited"]:,} pages and confirmed {audit["audit_present"]:,} as written '
                 f'and corrected the wording of {audit["audit_paraphrase_corrected"]:,}. {audit["discarded"]:,} could not be confirmed and were '
                 'discarded, together with any value that depended on them.</p>')
    elif qc_total:
        html += f'<p>Automated quote check: {qc_found:,} of {qc_total:,} quotes found on the cited page before manual review.</p>'
    html += '<h2>Limits</h2><ul>'
    html += ('<li>Narrative text on each record was rewritten to contain only statements the cited sources support, but the automated '
             'check confirms the quote, not every sentence; sentence-level support rests on the reviewer&rsquo;s reading of the page.</li>'
             '<li>Many national medicine registers cannot be read automatically, so some jurisdictions have many <em>Not verified</em> values.</li>'
             '<li>Laws change. Each value shows the date it was checked. Confirm with the linked source before relying on it.</li>'
             '<li>This is research information, not legal or medical advice.</li></ul>')
    html += '<p><a href="/corrections/">Report an error</a> &middot; the full verification data, including every source and quote, is in the '
    html += '<a href="https://github.com/MattH55/osmf-research-tracker/tree/main/med-freedom-map/data/verification">public repository</a>.</p>'
    html += '</main></body></html>'
    write_file(OUT_DIR / "methodology.html", html)


def build_corrections_page():
    """Build /corrections/index.html"""
    out_path = ROOT / "frontend" / "corrections" / "index.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Load corrections log if it exists
    log_path = ROOT / "data" / "corrections" / "log.yaml"
    corrections = []
    if log_path.exists():
        log = load_yaml(log_path)
        corrections = log.get("corrections", [])

    title = "Corrections Log | Medical Freedom Maps"
    desc = "Public log of corrections submitted and resolved for Medical Freedom Maps."

    bc = [{"name": "Home", "url": "/"}, {"name": "Maps", "url": "/maps/"}, {"name": "Corrections log"}]
    html = html_head(title, desc, canonical="/corrections/", breadcrumbs=bc)
    html += HTML_HEAD_CLOSE
    html += site_header(compare=False)
    html += '<section class="hero"><h1>Corrections Log</h1><p>Every correction submitted and resolved. Transparent corrections history is a credibility asset.</p></section>'

    if corrections:
        html += '<table class="tbl"><thead><tr><th>Date</th><th>Jurisdiction</th><th>Layer</th><th>Dimension</th><th>Status</th><th>Resolved</th></tr></thead><tbody>'
        for cor in corrections:
            html += f'<tr><td>{cor.get("submitted","")}</td><td>{cor.get("jurisdiction","")}</td><td>{cor.get("layer","")}</td><td>{cor.get("dimension","")}</td><td>{cor.get("status","")}</td><td>{cor.get("resolved_on","")}</td></tr>'
        html += '</tbody></table>'
    else:
        html += '<p>No corrections submitted yet. <a href="https://github.com/MattH55/osmf-research-tracker/issues/new?template=correction.yml">Submit one</a>.</p>'

    html += HTML_FOOTER.format(date=as_of_month())
    write_file(out_path, html)
    print(f"  Corrections: {out_path}")


def build_embed_cta(layer_slug: str, dim_id: str = None) -> str:
    """Generate the 'Embed this map' UI snippet."""
    data_layer = layer_slug
    data_dim = dim_id or ""
    dim_attr = f' data-dimension="{data_dim}"' if data_dim else ""
    snippet = f'<script src="/maps/embed.js" data-layer="{data_layer}"{dim_attr}></script>'
    return f'''<div class="cta">
<h3 style="margin-bottom:.5rem">Embed This Map</h3>
<p style="font-size:.875rem;color:var(--fg2);margin-bottom:.5rem">Add an interactive map to your site. Always stays current.</p>
<textarea readonly onclick="this.select()">{snippet}</textarea>
<button onclick="navigator.clipboard.writeText(document.querySelector('.cta textarea').value)">Copy Snippet</button>
<div class="map-preview" id="embed-preview"></div>
<script src="/maps/embed.js" data-layer="{data_layer}"{dim_attr} data-target="#embed-preview"></script>
</div>'''


def build_embed_js():
    """Build /maps/embed.js -- the embeddable choropleth component."""
    out_path = OUT_DIR / "embed.js"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    js = r"""// Medical Freedom Maps -- Embeddable Choropleth Component
// Usage: <script src="/maps/embed.js" data-layer="scope-of-practice" data-dimension="np_practice_authority"></script>
// Renders in a shadow DOM. Attribution link is non-removable.
// Data is embedded at build time; no runtime API call needed.

(function(){
  var scripts = document.querySelectorAll('script[data-layer]');
  scripts.forEach(function(script) {
    var layer = script.getAttribute('data-layer');
    var dimension = script.getAttribute('data-dimension') || '';
    var target = script.getAttribute('data-target') || null;
    var container;

    if (target) {
      container = document.querySelector(target);
    } else {
      container = document.createElement('div');
      script.parentNode.insertBefore(container, script);
    }

    var shadow = container.attachShadow({mode: 'open'});
    shadow.innerHTML = '<style>' +
      ':host{display:block;font-family:system-ui,-apple-system,sans-serif;font-size:14px;line-height:1.5;max-width:800px;margin:1rem 0}' +
      '.mw{background:#fff;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden}' +
      '.mh{padding:.5rem .75rem;background:#f8fafc;border-bottom:1px solid #e2e8f0;display:flex;justify-content:space-between;align-items:center}' +
      '.mh h4{margin:0;font-size:.875rem;color:#1a1a2e}' +
      '.mh a{font-size:.75rem;color:#2563eb;text-decoration:none}' +
      '.mm{height:300px}' +
      '.ml{padding:.5rem .75rem;font-size:.75rem;color:#64748b;text-align:center;border-top:1px solid #e2e8f0}' +
      '.ml a{color:#94a3b8}' +
      '.leaflet-container{background:#f8fafc}' +
      '.legend{padding:.25rem .5rem;background:rgba(255,255,255,.9);border-radius:4px;font-size:.75rem;line-height:1.4}' +
      '.legend i{width:12px;height:12px;float:left;margin-right:4px;border-radius:2px;opacity:.85}' +
    '</style>' +
    '<div class="mw">' +
      '<div class="mh"><h4>Medical Freedom Maps</h4><a href="https://research.opensourcemed.info/maps/" target="_blank" rel="noopener">View Full Map</a></div>' +
      '<div class="mm" id="emap-' + (dimension||layer) + '"></div>' +
      '<div class="ml">Data: <a href="https://opensourcemed.info/" target="_blank" rel="noopener">OpenSourceMed.info</a> | CC BY 4.0 | Not legal advice</div>' +
    '</div>';

    // Load Leaflet CSS + JS in the shadow DOM
    var link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css';
    shadow.appendChild(link);

    var leafletScript = document.createElement('script');
    leafletScript.src = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js';
    leafletScript.onload = function() {
      initMap(shadow, layer, dimension);
    };
    shadow.appendChild(leafletScript);

    function initMap(shadow, layer, dimension) {
      var mapEl = shadow.getElementById('emap-' + (dimension||layer));
      if (!mapEl) return;
      var map = L.map(mapEl, {scrollWheelZoom: false, zoomControl: true}).setView([39.8, -98.5], 4);
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '&copy; OpenStreetMap | <a href="https://research.opensourcemed.info/maps/">OpenSourceMed Medical Freedom Maps</a>',
        maxZoom: 18
      }).addTo(map);
      // Data is injected at build time below
    }
  });
})();
"""
    write_file(out_path, js)
    print(f"  Embed JS: {out_path}")


def write_file(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def main():
    print("Building Medical Freedom Maps static site...")
    print(f"Output: {OUT_DIR}\n")

    # Load data
    registry = load_layer_registry()
    cells = load_all_cells()
    global AS_OF
    AS_OF = latest_verified_on(cells) or AS_OF
    by_dim = defaultdict(list)
    for (jur, lid), cell in cells.items():
        for d in cell.get("dimensions", []):
            by_dim[(lid, d["id"])].append(d.get("value"))
    UNVERIFIED_DIMS.update(k for k, vals in by_dim.items() if vals and all(v == "not_verified" for v in vals))

    # All layers with data present
    all_layer_ids = set()
    for (jur, layer), cell in cells.items():
        all_layer_ids.add(layer)
    registry_layers = [l for l in registry.get("layers", []) if l["id"] in all_layer_ids]

    # Collect all jurisdictions that have data
    all_juris = set()
    for (jur, layer), cell in cells.items():
        if layer in all_layer_ids:
            all_juris.add(jur)

    # ── Build pages ──

    # T1: Layer index
    build_t1_index(registry, cells)

    for layer in registry_layers:
        lid = layer["id"]

        # T1: Layer hub
        build_t1_layer(layer, cells)

        # T2: Dimension list pages
        for dim in layer.get("dimensions", []):
            build_t2_dimension(layer, dim, cells)

        # T3: State leaf pages
        for state_code in sorted(all_juris):
            key = (state_code, lid)
            if key in cells:
                build_t3_state_leaf(layer, state_code, cells[key])

    # T4: State hubs
    for state_code in sorted(all_juris):
        build_t4_state_hub(state_code, cells, registry)

    # Compare page
    build_compare_page()

    # Corrections page
    build_corrections_page()
    build_methodology_page()

    # Embed JS
    build_embed_js()

    # Print summary
    page_count = count_files(OUT_DIR)
    print(f"\nDone. {page_count} files generated in {OUT_DIR}")


def count_files(d: Path) -> int:
    if not d.exists():
        return 0
    return sum(1 for f in d.rglob("*.html") if f.is_file()) + sum(1 for f in d.rglob("*.js") if f.is_file())


if __name__ == "__main__":
    main()