#!/usr/bin/env python3
"""Weekly Substack post: the week's new studies, screened for relevance and grouped by condition.

    python scripts/build_weekly_post.py                      # build files only (no Substack call)
    python scripts/build_weekly_post.py --publish draft      # also create a Substack draft
    python scripts/build_weekly_post.py --publish send       # create, publish and email subscribers
    python scripts/build_weekly_post.py --today 2026-12-14   # pretend today is another date
    python scripts/build_weekly_post.py --no-llm             # skip screening (test the rendering only;
                                                             # never combined with --publish)

What it does
------------
1. Collect: studies in data/<condition>.json published in the 14 days ending last Sunday that no earlier
   issue has already screened (the first issue takes 7 days). A PMID found in several feeds is
   screened once. Trial updates come from build_digest.collect_trials for the last 7 days.
2. Screen: one Claude call per study, title + abstract only, and one per trial update (title,
   registered conditions, interventions and the registry's brief summary). A trial that fails
   screening or cannot be screened is left out of the post. The PubMed feeds match on keywords, so
   they pick up papers that only mention a condition. The model decides whether the paper is actually
   about one of the tracked conditions, which ones, what kind of study it is, and writes one sentence
   on what it reports. Nothing outside the abstract is allowed into that sentence.
3. Write: weekly-post/<id>.md (the post), <id>.json (every decision, including what was screened out
   and why) and state.json (which issues were published, which PMIDs were screened).
   Also weekly-post/<id>-x-thread.md: a thread for X, ready to paste. Claude picks the highlights
   and may only reword the one-sentence descriptions from step 2; the script adds the links, the
   opening and closing posts, and drops any post that is too long or cites a paper not in the issue.
   The script does not post to X.
4. Publish (optional): Substack has no official API. This uses the same web endpoints the Substack
   editor uses, authenticated with a login cookie. It is unofficial and can break; when it does the
   script exits non-zero and the .md file is still there to paste.

Environment
-----------
ANTHROPIC_API_KEY     required unless --no-llm
SUBSTACK_SID          value of the substack.sid cookie (required for --publish)
SUBSTACK_PUBLICATION  publication host, default opensourcemed.substack.com
WEEKLY_POST_MODEL     default claude-opus-5-5

Guards: an issue id is published at most once (state.json); nothing is published when no study
passes screening, or when screening failed for more than a fifth of the studies.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import sys
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import build_digest as bd  # noqa: E402  (feeds, trials, date helpers)

ROOT = SCRIPTS.parent
OUT = ROOT / "weekly-post"
STATE = OUT / "state.json"
SITE = "https://research.opensourcemed.info"
MODEL = os.environ.get("WEEKLY_POST_MODEL", "claude-opus-5-5")
PUBLICATION = os.environ.get("SUBSTACK_PUBLICATION", "opensourcemed.substack.com")
MAX_FAILED_SHARE = 0.2

# key -> (heading, what counts as relevant). Order is the order of sections in the post.
CONDITIONS: "OrderedDict[str, tuple]" = OrderedDict([
    ("long-covid", ("Long COVID", "post-acute sequelae of SARS-CoV-2 infection (PASC, post-COVID condition) in people; "
                                  "not acute COVID-19 and not COVID-19 vaccination")),
    ("pacvs", ("PACVS", "post-acute COVID-19 vaccination syndrome: persistent multi-system illness after COVID-19 "
                        "vaccination; not acute, expected vaccine reactions")),
    ("me-cfs", ("ME/CFS", "myalgic encephalomyelitis / chronic fatigue syndrome; not fatigue as a symptom of another disease")),
    ("pots", ("POTS and dysautonomia", "postural orthostatic tachycardia syndrome and closely related autonomic dysfunction")),
    ("mcas", ("MCAS", "mast cell activation syndrome and closely related mast cell activation disorders; not urticaria, "
                      "allergy or mastocytosis papers that do not address MCAS")),
    ("lyme", ("Lyme / PTLDS", "post-treatment Lyme disease syndrome and persistent symptoms after Lyme disease; "
                              "not tick ecology or acute Lyme diagnostics alone")),
    ("gulf-war-illness", ("Gulf War Illness", "Gulf War Illness / chronic multisymptom illness in Gulf War veterans")),
    ("other-post-viral", ("Other post-infectious syndromes", "persistent illness after another acute infection "
                                                             "(for example post-dengue, post-Ebola, Q fever fatigue syndrome)")),
])
STUDY_TYPES = ["randomised trial", "non-randomised trial", "cohort study", "case-control study", "cross-sectional study",
               "case report or series", "systematic review or meta-analysis", "narrative review", "laboratory study",
               "animal study", "protocol", "commentary", "other"]

SYSTEM = """You screen newly published papers for a weekly research digest on post-viral and complex chronic \
illness, read by patients, clinicians and researchers. A keyword search has already matched each paper to a \
condition feed; keyword matches are often wrong. Your job is to decide, from the title and abstract alone, \
whether the paper is really about one of the tracked conditions.

Tracked conditions:
{conditions}

A paper is relevant when one of these conditions is its subject: it studies patients who have it, its \
mechanisms, diagnosis, treatment, epidemiology or lived experience, or it reviews that literature. A paper is \
not relevant when the condition is only mentioned in passing, appears as one item in a list, or is a different \
condition that shares a keyword. When the abstract is missing or too thin to tell, mark it not relevant and say so.

For the summary, write one plain sentence of at most 35 words saying what the paper did and what it reports. \
Use only what the abstract states. Give numbers only if the abstract gives them. Do not judge whether a \
treatment works, do not give advice, and do not add context from your own knowledge. When no abstract is available, or the \
paper is not relevant, return an empty string as the summary."""

SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "conditions": {"type": "array", "items": {"type": "string", "enum": list(CONDITIONS)},
                       "description": "Tracked conditions the paper is about; empty when not relevant."},
        "reason": {"type": "string", "description": "One short sentence: why it is or is not relevant."},
        "study_type": {"type": "string", "enum": STUDY_TYPES},
        "summary": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["relevant", "conditions", "reason", "study_type", "summary", "confidence"],
    "additionalProperties": False,
}

TRIAL_SYSTEM = """You screen clinical trial registry updates for a weekly research digest on post-viral and \
complex chronic illness, read by patients, clinicians and researchers. A keyword search has already matched \
each trial to the tracker; keyword matches are often wrong. Your job is to decide, from the registry record \
shown alone, whether the trial is really about one of the tracked conditions.

Tracked conditions:
{conditions}

A trial is relevant when it enrols people who have one of these conditions, or the condition is what the \
trial sets out to study, treat, diagnose or prevent. A trial is not relevant when the condition is only \
mentioned in passing, is an exclusion criterion or background, or the trial is about a different condition \
that shares a keyword or a symptom (for example orthostatic hypotension in Parkinson's disease is not POTS). \
When the record is too thin to tell, mark it not relevant and say so."""

TRIAL_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "conditions": {"type": "array", "items": {"type": "string", "enum": list(CONDITIONS)},
                       "description": "Tracked conditions the trial is about; empty when not relevant."},
        "reason": {"type": "string", "description": "One short sentence: why it is or is not relevant."},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["relevant", "conditions", "reason", "confidence"],
    "additionalProperties": False,
}

THREAD_SYSTEM = """You write the highlight posts of a weekly thread on X (Twitter) for a research digest on \
post-viral and complex chronic illness, read by patients, clinicians and researchers. You are given this \
week's studies, each with a one-sentence description that was written from its abstract, and this week's \
clinical trial registry updates.

Pick the five to eight studies most worth a reader's attention and write one post for each. Prefer studies in \
people with larger samples or stronger designs, and cover more than one condition when the list allows it. \
Skip studies whose description is empty.

Rules for each post:
- At most 240 characters, plain text, no hashtags, no emoji, no links (the link is added for you).
- Every fact and number must come from that study's description. Add nothing from your own knowledge.
- Keep the strength of the claim: observational findings are "associated with", not "causes". Say so when a \
study is small, exploratory, a review, a case report or in animals.
- Do not judge whether a treatment works and do not give advice.
- Do not start posts with the same words; vary the openings.

Then write one post of at most 260 characters on the trial updates: how many records were updated and two to \
four of them by plain name with their status, using only the list given. Return an empty string when there \
are no trial updates."""

THREAD_SCHEMA = {
    "type": "object",
    "properties": {
        "posts": {"type": "array", "items": {
            "type": "object",
            "properties": {"pmid": {"type": "string"}, "text": {"type": "string"}},
            "required": ["pmid", "text"], "additionalProperties": False}},
        "trials_post": {"type": "string"},
    },
    "required": ["posts", "trials_post"],
    "additionalProperties": False,
}
X_LIMIT, X_LINK = 280, 23   # X counts every link as 23 characters


def x_len(text: str) -> int:
    """Length the way X counts it: links are 23, most emoji and CJK characters are 2."""
    n = 0
    for word in text.replace("\n", " \n ").split(" "):
        if word.startswith(("http://", "https://")):
            n += X_LINK
        else:
            n += sum(2 if ord(c) > 0x10FF else 1 for c in word)
        n += 1
    return n - 1


def fix_text(s: Optional[str]) -> str:
    """Undo UTF-8 that was decoded as Latin-1/cp1252 somewhere upstream (e.g. 'JosÃ©')."""
    s = bd.clean(s) if s else ""
    if not s or not any(c in s for c in "ÃÂÏâ"):
        return s
    for enc in ("cp1252", "latin-1"):
        try:
            fixed = s.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        return fixed
    return s


# ── collect ──────────────────────────────────────────────────────────────────

def load_state() -> Dict[str, Any]:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"published": {}, "screened_pmids": {}}


def collect(feeds, start: dt.date, end: dt.date, already: set) -> List[Dict[str, Any]]:
    by_pmid: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    for key, feed in feeds.items():
        if key not in CONDITIONS:
            continue
        for s in feed.get("studies", []):
            d = bd.parse_date(s.get("pub_date"))
            pmid = bd.clean(s.get("pmid"))
            if not d or d < start or d > end or not pmid or pmid in already:
                continue
            row = by_pmid.get(pmid)
            if row:
                if key not in row["feeds"]:
                    row["feeds"].append(key)
                continue
            by_pmid[pmid] = {
                "pmid": pmid, "title": fix_text(s.get("title")), "journal": fix_text(s.get("journal")),
                "pub_date": d.isoformat(), "authors": fix_text(bd.trim_authors(s.get("authors"))),
                "abstract": fix_text(s.get("abstract")),
                "url": bd.clean(s.get("url")) or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "feeds": [key],
            }
    return list(by_pmid.values())


# ── screen ───────────────────────────────────────────────────────────────────

class Screener:
    def __init__(self) -> None:
        import anthropic
        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.use_fallbacks = True
        conditions = "\n".join(f"- {k}: {name}. {scope}." for k, (name, scope) in CONDITIONS.items())
        self.system = SYSTEM.format(conditions=conditions)
        self.trial_system = TRIAL_SYSTEM.format(conditions=conditions)
        self.thread_system = THREAD_SYSTEM

    def _call(self, system: str, schema: Dict[str, Any], content: str, effort: str = "low"):
        kwargs = dict(model=MODEL, max_tokens=4000 if effort == "low" else 8000, system=system,
                      output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
                      messages=[{"role": "user", "content": content}])
        if self.use_fallbacks:
            # If a safety classifier declines a biomedical abstract, the API re-runs it on its
            # recommended fallback model instead of returning a refusal.
            try:
                return self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            except (self.anthropic.BadRequestError, TypeError) as exc:
                print(f"  fallbacks not accepted ({exc}); continuing without them", file=sys.stderr)
                self.use_fallbacks = False
        return self.client.messages.create(**kwargs)

    def _ask(self, system: str, schema: Dict[str, Any], content: str, effort: str = "low") -> Dict[str, Any]:
        a = self.anthropic
        try:
            resp = self._call(system, schema, content, effort)
        except a.RateLimitError as exc:
            return {"error": f"rate limited after retries: {exc}"}
        except a.APIStatusError as exc:
            return {"error": f"API error {exc.status_code}: {exc.message}"}
        except a.APIConnectionError as exc:
            return {"error": f"connection error: {exc}"}
        if resp.stop_reason == "refusal":
            return {"error": "model declined to screen this record"}
        if resp.stop_reason == "max_tokens":
            return {"error": "response cut off at max_tokens"}
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            out = json.loads(text)
        except ValueError:
            return {"error": "response was not valid JSON"}
        if "relevant" not in out:   # not a screening verdict (the thread call)
            return out
        out["conditions"] = [c for c in out.get("conditions", []) if c in CONDITIONS]
        if out.get("relevant") and not out["conditions"]:
            out["relevant"] = False
            out["reason"] = (out.get("reason", "") + " (no tracked condition named)").strip()
        out["model"] = resp.model
        return out

    def screen(self, study: Dict[str, Any]) -> Dict[str, Any]:
        content = (f"Matched feed(s): {', '.join(study['feeds'])}\nTitle: {study['title']}\nJournal: {study['journal']}\n"
                   f"Abstract: {study['abstract'] or '(no abstract available)'}")
        out = self._ask(self.system, SCHEMA, content)
        if "error" not in out and not study["abstract"]:
            out["summary"] = ""   # nothing to summarise from: never describe a paper from its title alone
        return out

    def screen_trial(self, trial: Dict[str, Any], record: Dict[str, Any]) -> Dict[str, Any]:
        """record is the full registry row; trial is the trimmed row that goes into the post."""
        listed = "; ".join(fix_text(c) for c in bd.as_list(record.get("conditions_raw"))) or "(none listed)"
        agents = "; ".join(fix_text(a) for a in trial.get("agents", [])) or "(none listed)"
        content = (f"Title: {fix_text(trial.get('title'))}\nConditions registered by the sponsor: {listed}\n"
                   f"Interventions: {agents}\nSponsor: {fix_text(trial.get('sponsor'))}\n"
                   f"Brief summary: {fix_text(record.get('brief_summary')) or '(no summary available)'}")
        return self._ask(self.trial_system, TRIAL_SCHEMA, content)

    def thread(self, kept: List[Dict[str, Any]], trials: List[Dict[str, Any]]) -> Dict[str, Any]:
        rows = [{"pmid": s["pmid"], "condition": CONDITIONS[s["screen"]["conditions"][0]][0], "title": s["title"],
                 "study_type": s["screen"]["study_type"], "description": s["screen"]["summary"]}
                for s in kept if s["screen"].get("summary")]
        tr = [{"title": fix_text(t.get("title")), "status": str(t.get("status") or "").replace("_", " ").lower(),
               "sponsor": fix_text(t.get("sponsor"))} for t in trials]
        content = ("Studies this week:\n" + json.dumps(rows, ensure_ascii=False, indent=1) +
                   f"\n\nTrial registry updates this week ({len(tr)}):\n" + json.dumps(tr, ensure_ascii=False, indent=1))
        return self._ask(self.thread_system, THREAD_SCHEMA, content, effort="medium")


def build_thread(issue: Dict[str, Any], draft: Dict[str, Any], post_url: str) -> List[str]:
    """Final posts: fixed opening and closing, model-written highlights that pass the checks."""
    by_pmid = {s["pmid"]: s for s in issue["kept"]}
    n, total = issue["kept_count"], issue["screened_count"]
    names = []
    for key, (name, _) in CONDITIONS.items():
        if any(s["screen"]["conditions"][0] == key for s in issue["kept"]):
            names.append(name.replace("POTS and dysautonomia", "POTS").replace("Lyme / PTLDS", "Lyme")
                         .replace("Other post-infectious syndromes", "other post-infectious illness"))
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    when = span(bd.parse_date(issue["window_end"]) - dt.timedelta(days=6), bd.parse_date(issue["window_end"]))
    posts = [f"{n} new {'study' if n == 1 else 'studies'} on {listed} this week ({when}).\n\n"
             f"Our tracker's PubMed feeds found {total} papers. {total - n - issue['failed_count']} were set aside because "
             "the condition was only mentioned in passing.\n\nWhat stood out:"]
    seen = set()
    for row in draft.get("posts", []):
        pmid, text = bd.clean(row.get("pmid")), " ".join(str(row.get("text") or "").split())
        if pmid not in by_pmid or pmid in seen or not text or "http" in text or "#" in text:
            continue
        post = f"{text}\n{by_pmid[pmid]['url']}"
        if x_len(post) <= X_LIMIT:
            seen.add(pmid)
            posts.append(post)
    trials_post = " ".join(str(draft.get("trials_post") or "").split())
    if issue["trials"] and trials_post and "http" not in trials_post and x_len(trials_post) <= X_LIMIT:
        posts.append(trials_post)
    posts.append(f"All {n} {'study' if n == 1 else 'studies'}, by condition, with one-line summaries:\n{post_url}\n\n"
                 "Summaries are written by AI from abstracts alone, so check the paper before relying on one. "
                 "Research information, not medical advice.")
    return posts if len(seen) >= 3 else []   # too few highlights survived: no thread this week


def thread_markdown(issue_id: str, posts: List[str]) -> str:
    out = [f"# X thread for {issue_id}", "", "Paste one block per post. The script does not post to X.", ""]
    for i, post in enumerate(posts, 1):
        out += [f"**{i}/{len(posts)}** ({x_len(post)} of {X_LIMIT} characters)", "", "```", post, "```", ""]
    return "\n".join(out)


# ── render ───────────────────────────────────────────────────────────────────

def span(start: dt.date, end: dt.date) -> str:
    if start.month == end.month and start.year == end.year:
        return f"{start.day} to {end.day} {end.strftime('%B %Y')}"
    return f"{start.day} {start.strftime('%B')} to {end.day} {end.strftime('%B %Y')}"


def build_blocks(issue: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The post as a flat list of blocks; rendered to Markdown and to Substack's document format."""
    kept, n_screened = issue["kept"], issue["screened_count"]
    B: List[Dict[str, Any]] = []
    T = lambda text, href=None, bold=False, em=False: {"text": text, "href": href, "bold": bold, "em": em}  # noqa: E731
    n_out = n_screened - len(kept) - issue["failed_count"]
    B.append({"p": [T(f"{len(kept)} new {'study' if len(kept) == 1 else 'studies'} on post-viral and complex chronic "
                      f"illness this week, published {span(bd.parse_date(issue['window_start']), bd.parse_date(issue['window_end']))}. "
                      f"Our tracker's PubMed feeds picked up {n_screened} papers; {n_out} were set aside because the condition "
                      "was only mentioned in passing or the paper was about something else.")]})
    for key, (name, _) in CONDITIONS.items():
        rows = [s for s in kept if s["screen"]["conditions"][0] == key]
        if not rows:
            continue
        B.append({"h2": f"{name} ({len(rows)})"})
        for s in rows:
            also = [CONDITIONS[c][0] for c in s["screen"]["conditions"][1:]]
            meta = " · ".join(x for x in (s["journal"], bd.fmt_date(bd.parse_date(s["pub_date"])), s["screen"]["study_type"]) if x)
            B.append({"p": [T(s["title"], s["url"], bold=True)]})
            line = [T(s["screen"]["summary"] + " ")] if s["screen"]["summary"] else []
            line.append(T(meta + (f" · also relevant to {', '.join(also)}" if also else ""), em=True))
            B.append({"p": line})
    quiet = [name for key, (name, _) in CONDITIONS.items() if not any(s["screen"]["conditions"][0] == key for s in kept)]
    if quiet:
        B.append({"p": [T("Nothing new this week for: " + ", ".join(quiet) + ".", em=True)]})
    if issue["trials"]:
        B.append({"h2": f"Clinical trial updates ({len(issue['trials'])})"})
        items = []
        for t in issue["trials"][:15]:
            bits = [T(fix_text(t.get("title")) or t.get("nct_id", ""), t.get("link"))]
            tail = ", ".join(x for x in (str(t.get("status") or "").replace("_", " ").lower(), fix_text(t.get("sponsor"))) if x)
            if tail:
                bits.append(T(f" ({tail})"))
            items.append(bits)
        B.append({"ul": items})
        if len(issue["trials"]) > 15:
            B.append({"p": [T(f"Plus {len(issue['trials']) - 15} more in the "), T("trial tracker", f"{SITE}/trials/index.html"), T(".")]})
    B.append({"hr": True})
    B.append({"h2": "How this list is made"})
    B.append({"p": [T("Papers come from the daily PubMed feeds of the "), T("OSMF Research Tracker", f"{SITE}/"),
                    T(". Each title and abstract is then read by an AI model (Claude), which decides whether the paper is really "
                      "about the condition and writes the one-line description from the abstract alone. Trial updates come from "
                      "ClinicalTrials.gov and are checked the same way, from the registry record. Nobody at OSMF edits "
                      "these lines before they are sent, so check the paper itself before relying on one. The full list for "
                      "this issue, including every paper and trial set aside and the reason, is "),
                    T("published here", f"{SITE}/weekly-post/{issue['id']}.json"), T(".")]})
    B.append({"p": [T("Research information, not medical advice. Discuss treatment decisions with a qualified clinician.", em=True)]})
    return B


def to_markdown(title: str, subtitle: str, blocks: List[Dict[str, Any]]) -> str:
    def run(t):
        s = t["text"].replace("[", "\\[").replace("]", "\\]")
        if t["href"]:
            s = f"[{s}]({t['href']})"
        if t["bold"]:
            s = f"**{s}**"
        if t["em"]:
            s = f"*{s.strip()}*" + (" " if s.endswith(" ") else "")
        return s
    out = [f"# {title}", "", subtitle, ""]
    for b in blocks:
        if "h2" in b:
            out += [f"## {b['h2']}", ""]
        elif "p" in b:
            out += ["".join(run(t) for t in b["p"]), ""]
        elif "ul" in b:
            out += [f"- {''.join(run(t) for t in item)}" for item in b["ul"]] + [""]
        elif "hr" in b:
            out += ["---", ""]
    return "\n".join(out)


def to_prosemirror(blocks: List[Dict[str, Any]]) -> Dict[str, Any]:
    def run(t):
        marks = []
        if t["href"]:
            marks.append({"type": "link", "attrs": {"href": t["href"]}})
        if t["bold"]:
            marks.append({"type": "strong"})
        if t["em"]:
            marks.append({"type": "em"})
        node = {"type": "text", "text": t["text"]}
        if marks:
            node["marks"] = marks
        return node

    def para(runs):
        return {"type": "paragraph", "content": [run(t) for t in runs if t["text"]]}
    doc = []
    for b in blocks:
        if "h2" in b:
            doc.append({"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": b["h2"]}]})
        elif "p" in b:
            doc.append(para(b["p"]))
        elif "ul" in b:
            doc.append({"type": "bullet_list", "content": [{"type": "list_item", "content": [para(i)]} for i in b["ul"]]})
        elif "hr" in b:
            doc.append({"type": "horizontal_rule"})
    return {"type": "doc", "content": doc}


# ── Substack (unofficial web endpoints) ──────────────────────────────────────

def substack_publish(title: str, subtitle: str, doc: Dict[str, Any], send: bool,
                     draft_id: Optional[int] = None) -> Dict[str, Any]:
    import requests
    sid = os.environ.get("SUBSTACK_SID", "").strip()
    if not sid:
        raise RuntimeError("SUBSTACK_SID is not set")
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                                    "Chrome/131.0 Safari/537.36", "Accept": "application/json",
                      "Content-Type": "application/json"})
    s.cookies.set("substack.sid", sid, domain=".substack.com")
    base = f"https://{PUBLICATION}/api/v1"

    def check(r, what):
        if r.status_code >= 400:
            raise RuntimeError(f"Substack {what} failed: HTTP {r.status_code} {r.text[:300]}")
        return r.json() if r.text else {}
    me = None
    for attempt in range(4):   # Substack's bot protection sometimes challenges datacentre addresses
        r = s.get("https://substack.com/api/v1/user/profile/self", timeout=30)
        if r.status_code == 403 and "Just a moment" in r.text and attempt < 3:
            time.sleep(20 * (attempt + 1))
            continue
        if r.status_code == 403 and "Just a moment" in r.text:
            raise RuntimeError("Substack's bot protection blocked this machine (Cloudflare challenge); "
                               "run the script from another network or paste the post by hand")
        me = check(r, "login check")
        break
    user_id = me.get("id")
    if not user_id:
        raise RuntimeError("Substack login check returned no user id; the cookie has probably expired")
    fields = {"draft_title": title, "draft_subtitle": subtitle, "draft_body": json.dumps(doc),
              "draft_bylines": [{"id": user_id, "is_guest": False}], "audience": "everyone", "type": "newsletter",
              "section_chosen": True, "draft_section_id": None, "write_comment_permissions": "everyone"}
    if draft_id:   # an earlier draft of this issue: bring it up to date so it matches the saved log
        draft = check(s.put(f"{base}/drafts/{draft_id}", timeout=60, data=json.dumps(fields)), "draft update")
        draft.setdefault("id", draft_id)
    else:
        draft = check(s.post(f"{base}/drafts", timeout=60, data=json.dumps(fields)), "draft creation")
    draft_id = draft.get("id")
    if not draft_id:
        raise RuntimeError(f"Substack returned no draft id: {str(draft)[:300]}")
    result = {"draft_id": draft_id, "draft_url": f"https://{PUBLICATION}/publish/post/{draft_id}", "sent": False}
    if send:
        check(s.get(f"{base}/drafts/{draft_id}/prepublish", timeout=60), "pre-publish check")
        post = check(s.post(f"{base}/drafts/{draft_id}/publish", timeout=60,
                            data=json.dumps({"send": True, "share_automatically": False})), "publish")
        result.update({"sent": True, "post_url": post.get("canonical_url") or f"https://{PUBLICATION}/p/{post.get('slug', '')}"})
    return result


# ── main ─────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--publish", choices=["none", "draft", "send"], default="none")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today, UTC)")
    ap.add_argument("--no-llm", action="store_true", help="skip screening; every study is kept (testing only)")
    ap.add_argument("--limit", type=int, default=0, help="screen at most N studies (testing only)")
    args = ap.parse_args(argv)
    if args.no_llm and args.publish != "none":
        print("--no-llm cannot be combined with --publish", file=sys.stderr)
        return 2

    today = bd.parse_date(args.today) if args.today else dt.datetime.now(dt.timezone.utc).date()
    # The issue is the last complete Monday-to-Sunday week. GitHub can start a scheduled run many
    # hours late; counting back to Sunday keeps a Monday run that fires on Tuesday on the same issue.
    end = today - dt.timedelta(days=today.isoweekday())
    iso = end.isocalendar()
    issue_id = f"{iso[0]}-W{iso[1]:02d}"
    state = load_state()
    prior = state["published"].get(issue_id, {})
    if args.publish != "none" and prior.get("sent"):
        print(f"{issue_id} was already published ({prior.get('post_url')}); nothing to do")
        return 0
    newer = sorted(iid for iid, v in state["published"].items() if v.get("sent") and iid > issue_id)
    if args.publish != "none" and newer:
        print(f"{issue_id} is older than {newer[-1]}, which was already published; nothing to do")
        return 0
    if args.publish == "draft" and prior.get("draft_id"):
        print(f"{issue_id} already has a draft ({prior.get('draft_url')}); nothing to do")
        return 0
    # Re-running an issue must give the same window, so only earlier issues count.
    first = not any(iid != issue_id for iid in state["screened_pmids"].values())
    start = end - dt.timedelta(days=6 if first else 13)
    already = {p for p, iid in state["screened_pmids"].items() if iid != issue_id}
    studies = collect(bd.load_feeds(), start, end, already)
    if args.limit:
        studies = studies[:args.limit]
    trials = bd.collect_trials(bd.load_trials().get("trials", []), end - dt.timedelta(days=6), end)
    print(f"{issue_id}: {len(studies)} studies to screen ({start} to {end}), {len(trials)} trial updates")

    screener = None if args.no_llm else Screener()
    for i, s in enumerate(studies, 1):
        if screener is None:
            s["screen"] = {"relevant": True, "conditions": s["feeds"], "reason": "not screened (--no-llm)",
                           "study_type": "other", "summary": "", "confidence": "low"}
        else:
            s["screen"] = screener.screen(s)
        v = s["screen"]
        print(f"  [{i}/{len(studies)}] {s['pmid']} " + (f"ERROR {v['error']}" if "error" in v else
              f"{'keep' if v['relevant'] else 'drop'} {','.join(v['conditions'])} :: {v['reason'][:90]}"))

    records = {bd.clean(t.get("nct_id")): t for t in bd.load_trials().get("trials", [])}
    for i, t in enumerate(trials, 1):
        if screener is None:
            t["screen"] = {"relevant": True, "conditions": t["conditions"], "reason": "not screened (--no-llm)", "confidence": "low"}
        else:
            t["screen"] = screener.screen_trial(t, records.get(t["nct_id"], {}))
        v = t["screen"]
        print(f"  [trial {i}/{len(trials)}] {t['nct_id']} " + (f"ERROR {v['error']}" if "error" in v else
              f"{'keep' if v['relevant'] else 'drop'} {','.join(v['conditions'])} :: {v['reason'][:90]}"))
    # A trial that could not be screened is left out rather than published unchecked.
    trials_failed = [t for t in trials if "error" in t["screen"]]
    trials_out = [t for t in trials if "error" not in t["screen"] and not t["screen"].get("relevant")]
    trials = [t for t in trials if t["screen"].get("relevant")]

    failed = [s for s in studies if "error" in s["screen"]]
    kept = [s for s in studies if s["screen"].get("relevant")]
    order = list(CONDITIONS)
    kept.sort(key=lambda s: s["pub_date"], reverse=True)
    kept.sort(key=lambda s: order.index(s["screen"]["conditions"][0]))
    issue = {"id": issue_id, "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "model": MODEL,
             "window_start": start.isoformat(), "window_end": end.isoformat(), "screened_count": len(studies),
             "kept_count": len(kept), "failed_count": len(failed), "kept": kept,
             "set_aside": [s for s in studies if "error" not in s["screen"] and not s["screen"].get("relevant")],
             "not_screened": failed, "trials": trials, "trials_set_aside": trials_out,
             "trials_not_screened": trials_failed}
    title = f"Post-viral research this week: {len(kept)} new {'study' if len(kept) == 1 else 'studies'}"
    subtitle = (f"Long COVID, ME/CFS, PACVS, POTS, MCAS, Lyme and Gulf War Illness: "
                f"{span(start if first else end - dt.timedelta(days=6), end)}")
    blocks = build_blocks(issue)
    thread_draft: Dict[str, Any] = {}
    if screener is not None and kept and not args.limit:
        thread_draft = screener.thread(kept, trials)
        if "error" in thread_draft:   # the thread is an extra: never hold up the post for it
            print(f"X thread not written: {thread_draft['error']}", file=sys.stderr)
            thread_draft = {}
    OUT.mkdir(exist_ok=True)
    slim = dict(issue)
    for group in ("kept", "set_aside", "not_screened"):
        slim[group] = [{k: v for k, v in s.items() if k != "abstract"} for s in issue[group]]
    (OUT / f"{issue_id}.json").write_text(json.dumps(slim, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    (OUT / f"{issue_id}.md").write_text(to_markdown(title, subtitle, blocks), encoding="utf-8", newline="\n")
    print(f"wrote weekly-post/{issue_id}.md and .json: {len(kept)} kept, {len(issue['set_aside'])} set aside, {len(failed)} not screened; "
          f"trials: {len(trials)} kept, {len(trials_out)} set aside, {len(trials_failed)} not screened")

    if args.no_llm or args.limit:
        return 0
    for s in studies:
        if "error" not in s["screen"]:
            state["screened_pmids"][s["pmid"]] = issue_id
    cutoff = (end - dt.timedelta(days=120)).isoformat()   # keep the ledger small
    weeks = {i: bd.parse_date(i[:4] + "-01-04") + dt.timedelta(weeks=int(i[6:]) - 1) for i in set(state["screened_pmids"].values())}
    state["screened_pmids"] = {p: i for p, i in state["screened_pmids"].items() if weeks[i].isoformat() >= cutoff}

    rc = 0
    if args.publish != "none":
        if not kept:
            print("no study passed screening; not publishing")
        elif studies and len(failed) / len(studies) > MAX_FAILED_SHARE:
            print(f"screening failed for {len(failed)} of {len(studies)} studies; not publishing", file=sys.stderr)
            rc = 1
        else:
            try:
                res = substack_publish(title, subtitle, to_prosemirror(blocks), send=args.publish == "send",
                                       draft_id=prior.get("draft_id"))
                state["published"][issue_id] = {**res, "at": issue["generated"], "kept": len(kept)}
                print(f"Substack: {'published ' + res.get('post_url', '') if res['sent'] else 'draft created ' + res['draft_url']}")
            except Exception as exc:  # unofficial API: report, keep the files, fail the job
                print(f"Substack publishing failed: {exc}\nThe post is in weekly-post/{issue_id}.md", file=sys.stderr)
                rc = 1
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8", newline="\n")
    thread_file = OUT / f"{issue_id}-x-thread.md"
    post_url = state["published"].get(issue_id, {}).get("post_url") or f"https://{PUBLICATION}"
    posts = build_thread(issue, thread_draft, post_url) if thread_draft else []
    if posts:
        thread_file.write_text(thread_markdown(issue_id, posts), encoding="utf-8", newline="\n")
        print(f"wrote weekly-post/{thread_file.name}: {len(posts)} posts")
    elif thread_draft:
        print("X thread not written: fewer than 3 highlight posts passed the checks", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
