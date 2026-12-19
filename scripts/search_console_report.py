#!/usr/bin/env python3
"""Weekly Search Console report for the OSMF network.

For every site in network/network.json it asks the Search Console API for the
last N days (default 28, ending 3 days ago because the newest data is partial)
and lists the pages that are seen a lot but clicked little: impressions at or
above `min_impressions` and click-through below `max_ctr`. Those are the pages
where a sharper <title> and meta description pay off fastest. For each page it
also shows the top queries, so you can see what people searched for.

Output: a Markdown report (stdout, or --out FILE). In GitHub Actions the
workflow .github/workflows/search-console-weekly.yml posts it as a GitHub issue
labelled `search-console`, updating last week's issue instead of opening a new
one.

Credentials (read-only, nothing is ever written to Search Console):
  GSC_SERVICE_ACCOUNT_JSON   the full JSON key of a Google Cloud service
                             account with the Search Console API enabled. Add
                             the service account's e-mail address as a
                             "Restricted" user on each Search Console property.
  or GOOGLE_APPLICATION_CREDENTIALS  path to that JSON key file.

Needs: pip install google-auth requests   (the workflow installs them)

  python scripts/search_console_report.py                 # all sites
  python scripts/search_console_report.py --site vdn      # one site
  python scripts/search_console_report.py --list-properties
  python scripts/search_console_report.py --demo          # fake data, no credentials, shows the layout
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
NETWORK_JSON = ROOT / "network" / "network.json"
API = "https://searchconsole.googleapis.com/webmasters/v3"
SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"


# ── API ───────────────────────────────────────────────────────────────────
def session():
    try:
        import requests
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
    except ImportError:
        sys.exit("Missing libraries: pip install google-auth requests")
    raw = os.environ.get("GSC_SERVICE_ACCOUNT_JSON")
    path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if raw:
        creds = service_account.Credentials.from_service_account_info(json.loads(raw), scopes=[SCOPE])
    elif path:
        creds = service_account.Credentials.from_service_account_file(path, scopes=[SCOPE])
    else:
        sys.exit("No credentials: set GSC_SERVICE_ACCOUNT_JSON (key JSON) or GOOGLE_APPLICATION_CREDENTIALS (key path).")
    creds.refresh(Request())
    s = requests.Session()
    s.headers["Authorization"] = f"Bearer {creds.token}"
    return s


def list_properties(s) -> list[str]:
    r = s.get(f"{API}/sites", timeout=30)
    r.raise_for_status()
    return [e["siteUrl"] for e in r.json().get("siteEntry", [])]


def query(s, prop: str, start: str, end: str, dimensions: list[str], filters=None, limit=1000) -> list[dict]:
    body = {"startDate": start, "endDate": end, "dimensions": dimensions, "rowLimit": limit, "dataState": "final"}
    if filters:
        body["dimensionFilterGroups"] = [{"filters": filters}]
    r = s.post(f"{API}/sites/{quote(prop, safe='')}/searchAnalytics/query", json=body, timeout=60)
    r.raise_for_status()
    return r.json().get("rows", [])


# ── report ────────────────────────────────────────────────────────────────
def pick_property(site: dict, available: list[str] | None) -> str | None:
    """Use the configured property if the account can see it, else a URL-prefix property for the site."""
    want = site.get("gsc_property")
    if available is None or want in available:
        return want
    for cand in (site["url"], site["url"].replace("https://", "https://www.")):
        if cand in available:
            return cand
    return None


def low_ctr_pages(rows: list[dict], cfg: dict, prefix: str | None) -> list[dict]:
    out = []
    for r in rows:
        page = r["keys"][0]
        if prefix and not page.startswith(prefix):
            continue
        if r["impressions"] >= cfg["min_impressions"] and r["ctr"] < cfg["max_ctr"]:
            out.append({"page": page, "clicks": r["clicks"], "impressions": r["impressions"],
                        "ctr": r["ctr"], "position": r["position"]})
    # biggest missed opportunity first: clicks you'd get at the target CTR minus clicks you got
    out.sort(key=lambda p: p["impressions"] * cfg["max_ctr"] - p["clicks"], reverse=True)
    return out[: cfg["max_rows_per_site"]]


def fmt_pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def render(results: list[dict], cfg: dict, start: str, end: str, problems: list[str]) -> str:
    lines = [f"# OSMF search report: {start} to {end}", ""]
    total_imp = sum(r["totals"]["impressions"] for r in results if r.get("totals"))
    total_clk = sum(r["totals"]["clicks"] for r in results if r.get("totals"))
    if total_imp:
        lines += [f"Across the network: **{total_clk:,} clicks** from **{total_imp:,} impressions** "
                  f"({fmt_pct(total_clk / total_imp)} click-through) in the last {cfg['window_days']} days.", ""]
    lines += [f"Pages below list those with at least {cfg['min_impressions']:,} impressions and under "
              f"{fmt_pct(cfg['max_ctr'])} click-through, biggest missed opportunity first. "
              "Rewriting the title and meta description to match the top query is usually the fix.", ""]
    lines += ["| Site | Clicks | Impressions | CTR | Avg. position |", "| --- | ---: | ---: | ---: | ---: |"]
    for r in results:
        t = r.get("totals")
        if t:
            lines.append(f"| {r['name']} | {t['clicks']:,} | {t['impressions']:,} | {fmt_pct(t['ctr'])} | {t['position']:.1f} |")
    lines.append("")
    for r in results:
        lines += [f"## {r['name']}", ""]
        if not r.get("pages"):
            lines += ["No pages crossed the threshold this week." if r.get("totals") else "No data (see notes at the end).", ""]
            continue
        lines += ["| Page | Impr. | Clicks | CTR | Pos. | Top queries |", "| --- | ---: | ---: | ---: | ---: | --- |"]
        for p in r["pages"]:
            qs = ", ".join(f"{q['query'].replace('|', '/')} ({q['impressions']:,})" for q in p.get("queries", [])) or "–"
            short = p["page"].split("://", 1)[-1]
            lines.append(f"| [{short}]({p['page']}) | {p['impressions']:,} | {p['clicks']:,} | {fmt_pct(p['ctr'])} | "
                         f"{p['position']:.1f} | {qs} |")
        lines.append("")
    if problems:
        lines += ["## Notes", ""] + [f"- {m}" for m in problems] + [""]
    lines.append("_Generated by scripts/search_console_report.py from network/network.json._")
    return "\n".join(lines)


def demo_results(sites: list[dict]) -> list[dict]:
    out = []
    for i, s in enumerate(sites):
        imp = 4000 * (len(sites) - i)
        out.append({"name": s["name"], "totals": {"clicks": imp // 50, "impressions": imp, "ctr": 0.02, "position": 14.2},
                    "pages": [{"page": s["url"] + "example-page.html", "clicks": 3, "impressions": 900, "ctr": 0.0033,
                               "position": 9.8, "queries": [{"query": "example query", "impressions": 410}]}]})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Weekly low click-through report for the OSMF network")
    ap.add_argument("--site", action="append", help="site id from network.json (repeatable); default all")
    ap.add_argument("--out", help="write the Markdown here instead of stdout")
    ap.add_argument("--list-properties", action="store_true", help="print the Search Console properties the credentials can read")
    ap.add_argument("--demo", action="store_true", help="render with fake numbers (no credentials needed)")
    args = ap.parse_args(argv)

    net = json.loads(NETWORK_JSON.read_text(encoding="utf-8"))
    cfg = net["search_console"]
    sites = [s for s in net["sites"] if not args.site or s["id"] in args.site]
    today = dt.date.today()
    end = today - dt.timedelta(days=cfg["lag_days"])
    start = end - dt.timedelta(days=cfg["window_days"] - 1)
    start_s, end_s = start.isoformat(), end.isoformat()
    problems: list[str] = []

    if args.demo:
        report = render(demo_results(sites), cfg, start_s, end_s, ["Demo data only."])
    else:
        s = session()
        available = list_properties(s)
        if args.list_properties:
            print("\n".join(available) or "(none: add the service account e-mail as a user on each property)")
            return 0
        results = []
        for site in sites:
            prop = pick_property(site, available)
            entry = {"name": site["name"]}
            results.append(entry)
            if not prop:
                problems.append(f"{site['name']}: the credentials can't see {site.get('gsc_property')} "
                                f"or {site['url']}. Add the service account as a user on that property.")
                continue
            prefix, exclude = site.get("gsc_page_prefix"), site.get("gsc_page_exclude")
            filt = []
            if prefix:
                filt.append({"dimension": "page", "operator": "contains", "expression": prefix})
            if exclude:
                filt.append({"dimension": "page", "operator": "notContains", "expression": exclude})
            try:
                tot = query(s, prop, start_s, end_s, [], filt or None, 1)
                entry["totals"] = tot[0] if tot else {"clicks": 0, "impressions": 0, "ctr": 0.0, "position": 0.0}
                rows = query(s, prop, start_s, end_s, ["page"], filt or None, 5000)
                entry["pages"] = low_ctr_pages(rows, cfg, prefix)
                for p in entry["pages"]:
                    qrows = query(s, prop, start_s, end_s, ["query"],
                                  [{"dimension": "page", "operator": "equals", "expression": p["page"]}], 3)
                    p["queries"] = [{"query": q["keys"][0], "impressions": q["impressions"]} for q in qrows]
            except Exception as exc:  # one bad property shouldn't sink the whole report
                problems.append(f"{site['name']}: API error {exc}")
        report = render(results, cfg, start_s, end_s, problems)

    if args.out:
        Path(args.out).write_text(report + "\n", encoding="utf-8")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
