#!/usr/bin/env python3
"""Audit the agent pages (agents/<slug>/index.html) before they are promoted.

Flags, per page:
  imaging_tracer        a PET/SPECT tracer or scan, not a treatment
  schedule_or_dose_arm  a schedule ("a 3-day course") or one dose arm of a trial
  fragment              a word or phrase cut from a trial record, not an agent
  comparator_arm        usual care, waiting list or a placebo filler
  test_or_measurement   a test, sample or measurement done in a trial
  near_duplicate        slug, name or content-word similarity above 0.85
  zero_linked_studies   no published study reference (trials alone do not count)
  no_data_record        the page has no entry in data/therapeutic_agents.json

Writes data/agent-audit.csv: slug, issue, suggested_action (keep / merge into X /
noindex), then detail, name, trials, studies, conditions and approved.

Nothing is deleted, merged or noindexed by the audit. To act on a row, set its
`approved` cell to "yes" (edit suggested_action first if you want a different
action) and run with --apply:
  noindex        sets <meta name="robots" content="noindex, follow">
  merge into X   sets <link rel="canonical"> to /agents/X/ (GitHub Pages cannot
                 send a 301, so the kept page is named by canonical instead)
The pages' generator (build_agent_pages.py) carries each page's <head> over
when it regenerates, so an applied decision stays. Rerunning the audit keeps
every approved row and any action edited on it.

Usage:
  python scripts/audit_agents.py            # write data/agent-audit.csv
  python scripts/audit_agents.py --apply    # apply the approved rows
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS_DIR = ROOT / "agents"
AGENTS_FILE = ROOT / "data" / "therapeutic_agents.json"
SLUGS_FILE = ROOT / "data" / "vocab" / "agent-slugs.json"
OUT = ROOT / "data" / "agent-audit.csv"
SITE = "https://research.opensourcemed.info"
THRESHOLD = 0.85
FIELDS = ["slug", "issue", "suggested_action", "detail", "name", "trials", "studies", "conditions", "approved"]
YES = {"yes", "y", "true", "approved", "x", "1"}

# ---------------------------------------------------------------- classifiers
# Each rule is (issue, regex on the slug, detail). The first match per issue wins.
ISOTOPE = r"(^|-)(11c|18f|68ga|64cu|89zr|zr-89|99mtc|123i|124i|15o|13n)"
RULES = [
    ("imaging_tracer", re.compile(r"(^|-)(pet|petct|petmri|spect|scintigraphy)(-|$)"), "PET/SPECT imaging, not a treatment"),
    ("imaging_tracer", re.compile(r"(^|-)pet-scan$|ff-arag|labeled|^\d+c[a-z]"), "imaging tracer, not a treatment"),
    ("imaging_tracer", re.compile(ISOTOPE), "radiolabelled tracer, not a treatment"),
    ("schedule_or_dose_arm", re.compile(r"(^|-)(\d+|one|two|three)-(day|days|week|weeks|month|months)-course$|(^|-)(a|one)-(\d+-)?day-course$"), "a course or schedule, not an agent"),
    ("schedule_or_dose_arm", re.compile(r"-for-\d+-cycles$|-on-days-\d|-dose-\d+$|-(high|low)-dose$|-(high|low)-intensity$"), "one schedule or dose arm of a trial"),
    ("fragment", re.compile(r"^to-measure-|^effect-on-|^(active|behavioral|device|genetic|cytokines|hg|fmg|pulley)$"), "a word or phrase cut from a trial record"),
    ("fragment", re.compile(r"^(intervention-group|assigned-interventions|experimental-product|experimental-tests|dietary-supplement-experimental|mind-body-intervention-1)$"), "a trial-arm label, not a named agent"),
    ("comparator_arm", re.compile(r"^(?!.*-plus-usual-)(.*-)?(usual|as-usual|sham|placebo)(-|$)|standard-of-care|standard-treatment|waiting-(list|group)|^no-physical-exercise$|^routine-daily-activity$"), "usual care, waiting list or sham comparator"),
    ("comparator_arm", re.compile(r"^(maltodextrin|microcrystalline-cellulose|white-rice-flour|lactose-capsula|isomaltose-and-magnesium-stearate|normal-saline)$"), "a common placebo filler; check the trial arm before keeping"),
    ("test_or_measurement", re.compile(r"^(?!.*pilot-test)(.*-)?(test|tests|testing|screening|biopsy|harvest|collection|samples|analysis|diary|assessment|evaluation|actigraphy|spectroscopy)(-|$)"), "a test or measurement used in a trial"),
    ("test_or_measurement", re.compile(r"^(compass-31|splenic-ultrasound|graded-dobutamine-infusions|graded-phenylephrine-injections|l-nmma-trimethaphan|thermal-pain-stimulation|physical-fatigue|physical-effort-stimulation|symptom-monitoring)$|^psychosocial-challenge|^portable-mask-for|^posture-study"), "a test or challenge procedure used in a trial"),
]

# ----------------------------------------------------------------- similarity
STOP = {"a", "an", "and", "the", "of", "for", "in", "with", "on", "to", "by", "plus"}
CONDITION_WORDS = {"long", "covid", "covid19", "19", "post", "pasc", "chronic", "fatigue", "syndrome", "pacs"}
FORM_WORDS = {"hcl", "hydrochloride", "bromide", "oral", "tablet", "tablets", "injection", "capsule",
              "capsules", "monohydrate", "treatment", "agent", "mrna"}
SPELLING = {"behavioural": "behavioral", "behaviour": "behavior", "programe": "program",
            "programme": "program", "physiothreapy": "physiotherapy", "transcraneal": "transcranial"}


def content_tokens(text: str) -> frozenset:
    words = re.findall(r"[a-z0-9]+", text.lower())
    out = set()
    for w in words:
        w = SPELLING.get(w, w)
        if w in STOP or w in CONDITION_WORDS or w in FORM_WORDS:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return frozenset(out)


def norm_name(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def is_variant(x: str, y: str) -> bool:
    """Two words that are spellings or forms of one word: behavior/behavioral,
    stimulation/stimulator, d/d3. Not prednisone/prednisolone or manual/neural."""
    if len(x) > len(y):
        x, y = y, x
    if y.startswith(x) and len(y) - len(x) <= 2:
        return True
    n = 0
    while n < len(x) and x[n] == y[n]:
        n += 1
    return n >= 6 and len(x) - n <= 3 and len(y) - n <= 3


def compatible(a: dict, b: dict) -> bool:
    """A pair is a possible duplicate only if every word that differs has a
    variant on the other side. An extra word (no-, home-based, not-) or a
    different word (manual vs neural, low vs high) means a different page."""
    if a["slug"].replace("-", "") == b["slug"].replace("-", ""):
        return True  # cardio-pulmonary vs cardiopulmonary
    da, db = a["tokens"] - b["tokens"], b["tokens"] - a["tokens"]
    if len(da) != len(db):
        return False
    return all(any(is_variant(x, y) for y in db) for x in da)


def similarity(a: dict, b: dict) -> tuple[float, str]:
    best, how = 0.0, ""
    if not compatible(a, b):
        return best, how
    for label, x, y in (("slug", a["slug"], b["slug"]), ("name", a["norm"], b["norm"])):
        sm = SequenceMatcher(None, x, y)
        if sm.real_quick_ratio() <= THRESHOLD or sm.quick_ratio() <= THRESHOLD:
            continue
        r = sm.ratio()
        if r > best:
            best, how = r, f"{label} similarity {r:.2f}"
    ta, tb = a["tokens"], b["tokens"]
    if ta and tb:
        j = len(ta & tb) / len(ta | tb)
        if j > best:
            best, how = j, f"content words {j:.2f}"
    return best, how


# ----------------------------------------------------------------------- data
def load_pages() -> list[dict]:
    names = {}
    if SLUGS_FILE.exists():
        names = {s["slug"]: s["display_name"] for s in json.loads(SLUGS_FILE.read_text(encoding="utf-8"))}
    data = json.loads(AGENTS_FILE.read_text(encoding="utf-8")).get("agents", [])
    by_name = {a.get("Therapeutic Agent", ""): a for a in data}
    pages = []
    for d in sorted(p for p in AGENTS_DIR.iterdir() if (p / "index.html").is_file()):
        slug = d.name
        name = names.get(slug, "")
        rec = by_name.get(name)
        if not name:
            m = re.search(r"<h1[^>]*>(.*?)</h1>", (d / "index.html").read_text(encoding="utf-8"), re.S)
            name = re.sub(r"<[^>]+>", "", m.group(1)).strip() if m else slug
        trials = len(rec.get("trials", [])) if rec else 0
        refs = [s for s in (rec or {}).get("Key Studies / References", []) if s and s != "See linked studies"]
        studies = max(len((rec or {}).get("studies", [])), len(refs))
        conds = (rec or {}).get("Primary Conditions", [])
        pages.append({"slug": slug, "name": name, "rec": rec, "trials": trials, "studies": studies,
                      "conditions": "; ".join(conds), "norm": norm_name(name),
                      "tokens": content_tokens(slug.replace("-", " ") + " " + name)})
    return pages


def classify(page: dict) -> list[tuple[str, str]]:
    found, seen = [], set()
    for issue, rx, detail in RULES:
        if issue not in seen and rx.search(page["slug"]):
            found.append((issue, detail))
            seen.add(issue)
    return found


def duplicate_clusters(pages: list[dict]) -> tuple[dict, dict]:
    """Union-find over pairs above THRESHOLD. Returns (parent map, pair notes)."""
    parent = {p["slug"]: p["slug"] for p in pages}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    notes: dict[str, list[str]] = {}
    for i, a in enumerate(pages):
        for b in pages[i + 1:]:
            score, how = similarity(a, b)
            if score > THRESHOLD:
                parent[find(a["slug"])] = find(b["slug"])
                notes.setdefault(a["slug"], []).append(f'{b["slug"]} ({how})')
                notes.setdefault(b["slug"], []).append(f'{a["slug"]} ({how})')
    clusters: dict[str, list[str]] = {}
    for s in parent:
        if s in notes:
            clusters.setdefault(find(s), []).append(s)
    return clusters, notes


def audit() -> list[dict]:
    pages = load_pages()
    by_slug = {p["slug"]: p for p in pages}
    rows = []

    def row(p, issue, action, detail):
        rows.append({"slug": p["slug"], "issue": issue, "suggested_action": action, "detail": detail,
                     "name": p["name"], "trials": p["trials"], "studies": p["studies"],
                     "conditions": p["conditions"], "approved": ""})

    for p in pages:
        for issue, detail in classify(p):
            row(p, issue, "noindex", detail)
        if p["rec"] is None:
            row(p, "no_data_record", "noindex", "slug is in data/vocab/agent-slugs.json but the agent is no longer in data/therapeutic_agents.json, so the page is not regenerated" if p["name"] != p["slug"] else "no entry in data/vocab/agent-slugs.json or data/therapeutic_agents.json")
        if p["studies"] == 0:
            # Owner decision 2026-12-20: a page linking only to registered trials,
            # with no published study reference, counts as having no linked studies.
            row(p, "zero_linked_studies", "noindex",
                f"no published study references in data; {p['trials']} linked trial(s)")

    clusters, notes = duplicate_clusters(pages)
    for members in clusters.values():
        # Keep the page with the most linked evidence, then more conditions, then the shorter slug.
        keep = max(members, key=lambda s: (by_slug[s]["trials"] + by_slug[s]["studies"],
                                           len(by_slug[s]["conditions"].split("; ")), -len(s), s))
        for s in sorted(members):
            detail = "similar to " + "; ".join(notes[s])
            row(by_slug[s], "near_duplicate", "keep" if s == keep else f"merge into {keep}", detail)
    rows.sort(key=lambda r: (r["slug"], r["issue"]))
    return rows


# ----------------------------------------------------------------- csv merge
def merge_previous(rows: list[dict]) -> list[dict]:
    """Keep approvals, and any action edited on an approved row, from the last run."""
    if not OUT.exists():
        return rows
    with OUT.open(encoding="utf-8", newline="") as f:
        prev = {(r["slug"], r["issue"]): r for r in csv.DictReader(f)}
    keys = set()
    for r in rows:
        old = prev.get((r["slug"], r["issue"]))
        keys.add((r["slug"], r["issue"]))
        if old and old.get("approved", "").strip():
            r["approved"] = old["approved"].strip()
            r["suggested_action"] = old.get("suggested_action", r["suggested_action"])
    # An approved row the audit no longer raises is kept, so no decision is lost.
    for k, old in prev.items():
        if k not in keys and old.get("approved", "").strip():
            rows.append({f: old.get(f, "") for f in FIELDS})
    rows.sort(key=lambda r: (r["slug"], r["issue"]))
    return rows


# ---------------------------------------------------------------------- apply
ROBOTS_RX = re.compile(r"<meta\b(?=[^>]*\bname\s*=\s*['\"]?robots\b)[^>]*>", re.I)
CANON_RX = re.compile(r"<link\b(?=[^>]*\brel\s*=\s*['\"]?canonical\b)[^>]*>", re.I)


def set_tag(html: str, rx: re.Pattern, tag: str) -> str:
    if rx.search(html):
        return rx.sub(tag, html, count=1)
    return re.sub(r"<head>", "<head>\n" + tag, html, count=1, flags=re.I)


def apply_approved() -> int:
    if not OUT.exists():
        print("No data/agent-audit.csv yet; run the audit first.")
        return 1
    with OUT.open(encoding="utf-8", newline="") as f:
        approved = [r for r in csv.DictReader(f) if r.get("approved", "").strip().lower() in YES]
    changed = 0
    for r in approved:
        path = AGENTS_DIR / r["slug"] / "index.html"
        action = r["suggested_action"].strip()
        if not path.exists():
            print(f"  skip {r['slug']}: page not found")
            continue
        html = path.read_text(encoding="utf-8")
        if action == "noindex":
            new = set_tag(html, ROBOTS_RX, '<meta name="robots" content="noindex, follow">')
        elif action.startswith("merge into "):
            target = action[len("merge into "):].strip()
            if not (AGENTS_DIR / target / "index.html").exists():
                print(f"  skip {r['slug']}: merge target {target} has no page")
                continue
            new = set_tag(html, CANON_RX, f'<link rel="canonical" href="{SITE}/agents/{target}/">')
        else:
            continue  # keep, or an action this script does not apply
        if new != html:
            path.write_text(new, encoding="utf-8")
            changed += 1
            print(f"  {r['slug']}: {action}")
    print(f"Applied {changed} approved change(s) from {len(approved)} approved row(s).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="apply the approved rows in data/agent-audit.csv")
    ap.add_argument("--approve-issue", metavar="ISSUE", action="append", default=[],
                    help="mark every row of ISSUE approved (record an owner's decision on a whole category)")
    args = ap.parse_args()
    if args.apply:
        return apply_approved()
    rows = merge_previous(audit())
    for r in rows:
        if r["issue"] in args.approve_issue and not r["approved"]:
            r["approved"] = "yes"
    with OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["issue"]] = counts.get(r["issue"], 0) + 1
    slugs = len({r["slug"] for r in rows})
    print(f"Audited {len(list(AGENTS_DIR.glob('*/index.html')))} agent pages; {len(rows)} row(s) for {slugs} page(s) in {OUT.relative_to(ROOT)}")
    for k in sorted(counts):
        print(f"  {k}: {counts[k]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
