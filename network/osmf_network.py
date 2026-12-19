#!/usr/bin/env python3
"""OSMF network: one shared footer and "Related across OSMF" links for every site.

Everything is driven by two files next to this script:

  network.json        the sites, the footer columns, the small print
  related-links.csv   from_url -> to_url pairs (the cross-site topic map)

Plus one automatic join: a Research Tracker therapeutic-agent page links to the
OpenPV drug page with the same slug, using OpenPV's live sitemap (cached in
cache/openpv-drug-slugs.txt so builds work offline).

Usage (standard library only, Python 3.9+):

  python network/osmf_network.py build
      writes dist/footer-<site>.html (a self-contained footer snippet per site),
      dist/related-<site>.json (page -> related links, for each site's build) and
      dist/openpv-to-tracker.csv (the reverse drug join, for OpenPV's build)

  python network/osmf_network.py inject --site osmf --base-url https://opensourcemed.info/ path/to/site
      for a plain-HTML site: puts the shared footer before </body> and a
      "Related across OSMF" box before it on mapped pages. Idempotent (sentinel
      comments), so it is safe to run on every build. --no-footer / --no-related
      turn either part off.

  python network/osmf_network.py check path/to/site [...]
      lists links to retired domains (spikeprotein.site) and network links that
      point at pages missing from the related map's own site, exits 1 if any.

The Research Tracker uses this module from scripts/apply_osmf_ui.py, with its
own footer styling; other sites use the snippet or `inject`.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
NETWORK_JSON = HERE / "network.json"
RELATED_CSV = HERE / "related-links.csv"
CACHE_DIR = HERE / "cache"
DIST_DIR = HERE / "dist"
OPENPV_CACHE = CACHE_DIR / "openpv-drug-slugs.txt"
OPENPV_SITEMAP = "https://open-pv.org/sitemap.xml"
TRACKER = "https://research.opensourcemed.info/"

FOOTER_START, FOOTER_END = "<!-- OSMF_NETWORK_FOOTER_START -->", "<!-- OSMF_NETWORK_FOOTER_END -->"
RELATED_START, RELATED_END = "<!-- OSMF_RELATED_START -->", "<!-- OSMF_RELATED_END -->"
MAX_RELATED = 4

esc = lambda s: html.escape(s, quote=True)


# ── data ──────────────────────────────────────────────────────────────────
def load_network() -> dict:
    return json.loads(NETWORK_JSON.read_text(encoding="utf-8"))


def site_by_id(net: dict) -> dict[str, dict]:
    return {s["id"]: s for s in net["sites"]}


def normalise(url: str) -> str:
    """Compare URLs without scheme noise: lower-case host, no query/fragment, '/index.html' == '/'."""
    url = url.split("#", 1)[0].split("?", 1)[0].strip()
    url = re.sub(r"^http://", "https://", url)
    m = re.match(r"(https://[^/]+)(/.*)?$", url)
    if not m:
        return url
    host, path = m.group(1).lower(), m.group(2) or "/"
    if path.endswith("/index.html"):
        path = path[: -len("index.html")]
    return host + path


def load_related(path: Path = RELATED_CSV) -> dict[str, list[tuple[str, str, str]]]:
    """normalised from_url -> [(to_url, title, topic)], in file order, de-duplicated."""
    out: dict[str, list[tuple[str, str, str]]] = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            key = normalise(row["from_url"])
            links = out.setdefault(key, [])
            if all(normalise(row["to_url"]) != normalise(t) for t, _, _ in links):
                links.append((row["to_url"], row["to_title"], row["topic"]))
    return out


def site_for_url(net: dict, url: str) -> str | None:
    n = normalise(url)
    best = None
    for s in net["sites"]:
        base = normalise(s["url"])
        if n.startswith(base) and (best is None or len(base) > len(normalise(best["url"]))):
            best = s
    return best["id"] if best else None


# ── OpenPV drug join ──────────────────────────────────────────────────────
def openpv_slugs(max_age_days: float = 7, fetch: bool = True) -> set[str]:
    """Slugs of https://open-pv.org/drug/<slug>/ pages. Refreshes the cache weekly; falls back to it offline."""
    fresh = OPENPV_CACHE.exists() and (time.time() - OPENPV_CACHE.stat().st_mtime) < max_age_days * 86400
    if fetch and not fresh:
        try:
            req = urllib.request.Request(OPENPV_SITEMAP, headers={"User-Agent": "osmf-network-build/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                xml = resp.read().decode("utf-8", "replace")
            slugs = sorted(set(re.findall(r"https://open-pv\.org/drugs?/([a-z0-9-]+)/?<", xml)))
            if len(slugs) > 100:  # guard against an error page replacing a good cache
                CACHE_DIR.mkdir(exist_ok=True)
                OPENPV_CACHE.write_text("\n".join(slugs) + "\n", encoding="utf-8")
        except Exception as exc:  # network down or sitemap moved: keep the cache
            print(f"osmf-network: OpenPV sitemap not refreshed ({exc.__class__.__name__}); using cache", file=sys.stderr)
    if OPENPV_CACHE.exists():
        return {l.strip() for l in OPENPV_CACHE.read_text(encoding="utf-8").splitlines() if l.strip()}
    return set()


def agent_drug_link(page_url: str, slugs: set[str], name: str | None = None) -> tuple[str, str, str] | None:
    m = re.match(re.escape(normalise(TRACKER)) + r"agents/([a-z0-9-]+)/$", normalise(page_url))
    if not m or m.group(1) not in slugs:
        return None
    label = f"{name}: FDA adverse event signals (OpenPV)" if name else "FDA adverse event signals (OpenPV)"
    return (f"https://open-pv.org/drug/{m.group(1)}/", label, "drugs")


def related_for(page_url: str, related: dict, slugs: set[str] | None = None, name: str | None = None):
    links = list(related.get(normalise(page_url), []))
    if slugs:
        extra = agent_drug_link(page_url, slugs, name)
        if extra and all(normalise(extra[0]) != normalise(t) for t, _, _ in links):
            links.insert(0, extra)
    return links[:MAX_RELATED]


# ── HTML ──────────────────────────────────────────────────────────────────
STANDALONE_CSS = """
.osmfn{background:#0e1444;color:#c9cdea;font:14px/1.6 Inter,ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif;margin-top:48px}
.osmfn a{color:#e6e8f7;text-decoration:none}.osmfn a:hover{color:#ffb547;text-decoration:underline}
.osmfn__in{max-width:1200px;margin:0 auto;padding:36px 24px 20px;display:grid;grid-template-columns:1.3fr repeat(3,1fr);gap:28px}
.osmfn__brand{font-weight:700;color:#fff;font-size:16px}.osmfn__brand span{display:block;color:#ffb547;font-weight:600;font-size:12px;letter-spacing:.08em;text-transform:uppercase}
.osmfn__about p{margin:10px 0 0;max-width:34ch;color:#aab0d2}
.osmfn h2{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:#8d93bd;margin:2px 0 12px;font-weight:700}
.osmfn ul{list-style:none;margin:0;padding:0;display:grid;gap:7px}
.osmfn [aria-current]{color:#ffb547}
.osmfn__base{max-width:1200px;margin:0 auto;padding:14px 24px 24px;border-top:1px solid rgba(255,255,255,.1);display:flex;flex-wrap:wrap;gap:8px 20px;justify-content:space-between;font-size:12.5px;color:#8d93bd}
.osmfn__base a{color:#aab0d2}
@media (max-width:820px){.osmfn__in{grid-template-columns:1fr 1fr}}
.osmf-related{max-width:1200px;margin:32px auto 0;padding:18px 22px;border:1px solid #e6e8f2;border-radius:14px;background:#f7f8fc;font:15px/1.55 Inter,ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif}
.osmf-related h2{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:#6b7194;margin:0 0 10px;font-weight:700}
.osmf-related ul{list-style:none;margin:0;padding:0;display:grid;gap:8px;grid-template-columns:repeat(auto-fit,minmax(240px,1fr))}
.osmf-related a{color:#2f45c4;font-weight:600;text-decoration:none}.osmf-related a:hover{text-decoration:underline}
.osmf-related small{display:block;color:#6b7194;font-weight:400}
""".strip()


def _link(link: dict, site_id: str | None, net: dict) -> str:
    href = link["href"]
    if link.get("utm") and site_id:
        href += ("&" if "?" in href else "?") + f"utm_source={site_id}&utm_medium=network_footer"
    current = site_id is not None and link.get("site") == site_id and normalise(href) == normalise(site_by_id(net)[site_id]["url"])
    cur = ' aria-current="page"' if current else ""
    return f'<li><a href="{esc(href)}"{cur}>{esc(link["label"])}</a></li>'


def visible_links(net: dict, links: list[dict]) -> list[dict]:
    sites = site_by_id(net)
    return [l for l in links if not l.get("site") or sites.get(l["site"], {}).get("in_footer", True)]


def footer_html(net: dict, site_id: str | None, with_css: bool = True) -> str:
    """Self-contained network footer for a site that has no footer system of its own."""
    org = net["organization"]
    f = net["footer"]
    cols = "".join(
        f'<div><h2>{esc(c["heading"])}</h2><ul>{"".join(_link(l, site_id, net) for l in visible_links(net, c["links"]))}</ul></div>'
        for c in f["columns"])
    small = " · ".join(f'<a href="{esc(s["href"])}">{esc(s["label"])}</a>' for s in f["small_print"])
    css = f"<style>{STANDALONE_CSS}</style>\n" if with_css else ""
    return (f'{FOOTER_START}\n{css}<footer class="osmfn" aria-label="Open Source Medicine Foundation network">'
            f'<div class="osmfn__in"><div class="osmfn__about"><a class="osmfn__brand" href="{esc(org["url"])}">'
            f'Open Source Medicine<span>Foundation network</span></a>'
            f'<p>Open evidence infrastructure: public data, every claim linked to its source.</p></div>{cols}</div>'
            f'<div class="osmfn__base"><span>© {esc(org["name"])} · {esc(org["address"])}</span>'
            f'<span>{small} · {esc(f["disclaimer"])}</span></div></footer>\n{FOOTER_END}')


def network_column_html(net: dict, site_id: str, heading: str = "OSMF network") -> str:
    """One footer column listing the other network sites, for sites that already have a footer grid."""
    items = [s for s in net["sites"] if s["in_footer"] and s["id"] != site_id]
    lis = "".join(f'<li><a href="{esc(s["url"])}">{esc(s["name"])}</a></li>' for s in items)
    lis += f'<li><a href="{esc(net["organization"]["newsletter"])}?utm_source={esc(site_id)}&amp;utm_medium=network_footer" rel="noopener">Newsletter</a></li>'
    return f"<div><h3>{esc(heading)}</h3><ul>\n      {lis}\n    </ul></div>"


def related_html(links, net: dict | None = None) -> str:
    if not links:
        return ""
    lis = []
    for url, title, _topic in links:
        site = ""
        if net:
            sid = site_for_url(net, url)
            site = site_by_id(net)[sid]["name"] if sid else ""
        small = f"<small>{esc(site)}</small>" if site else ""
        lis.append(f'<li><a href="{esc(url)}">{esc(title)}</a>{small}</li>')
    return (f'{RELATED_START}\n<aside class="osmf-related" aria-label="Related across OSMF">'
            f'<h2>Related across OSMF</h2><ul>{"".join(lis)}</ul></aside>\n{RELATED_END}')


def replace_or_insert(markup: str, start: str, end: str, block: str, before: str) -> str:
    """Swap the sentinel block if present (removing it when block is empty), else insert before `before`."""
    if start in markup and end in markup:
        pre, rest = markup.split(start, 1)
        post = rest.split(end, 1)[1]
        if not block:
            return pre.rstrip() + "\n" + post.lstrip("\n")
        return pre + block + post
    if not block or before not in markup:
        return markup
    i = markup.rfind(before)
    return markup[:i] + block + "\n" + markup[i:]


def page_url_for(root: Path, page: Path, base_url: str) -> str:
    rel = page.relative_to(root).as_posix()
    if rel == "index.html":
        rel = ""
    elif rel.endswith("/index.html"):
        rel = rel[: -len("index.html")]
    return base_url.rstrip("/") + "/" + rel


def h1_text(markup: str) -> str | None:
    m = re.search(r"<h1[^>]*>(.*?)</h1>", markup, re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip() if m else None


# ── commands ──────────────────────────────────────────────────────────────
def cmd_build(args) -> int:
    net, related = load_network(), load_related()
    DIST_DIR.mkdir(exist_ok=True)
    for s in net["sites"]:
        (DIST_DIR / f"footer-{s['id']}.html").write_text(footer_html(net, s["id"]) + "\n", encoding="utf-8")
        per_site = {}
        for frm, links in related.items():
            if site_for_url(net, frm) == s["id"]:
                per_site[frm] = [{"url": u, "title": t, "topic": tp} for u, t, tp in links[:MAX_RELATED]]
        (DIST_DIR / f"related-{s['id']}.json").write_text(json.dumps(per_site, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (DIST_DIR / "osmf-network.css").write_text(STANDALONE_CSS + "\n", encoding="utf-8")
    slugs = openpv_slugs(fetch=not args.offline)
    tracker_root = HERE.parent
    rows = []
    for page in sorted((tracker_root / "agents").glob("*/index.html")):
        slug = page.parent.name
        if slug in slugs:
            name = h1_text(page.read_text(encoding="utf-8", errors="replace")) or slug
            rows.append((f"https://open-pv.org/drug/{slug}/", f"{TRACKER}agents/{slug}/", f"{name}: studies and trials (Research Tracker)", "drugs"))
    with (DIST_DIR / "openpv-to-tracker.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["from_url", "to_url", "to_title", "topic"])
        w.writerows(rows)
    print(f"osmf-network: footers for {len(net['sites'])} sites, {len(related)} mapped pages, "
          f"{len(rows)} tracker agents matched to OpenPV ({len(slugs)} OpenPV slugs known)")
    return 0


def iter_pages(root: Path):
    for p in sorted(root.rglob("*.html")):
        parts = set(p.relative_to(root).parts)
        if parts & {"node_modules", ".git", "__pycache__"}:
            continue
        yield p


def cmd_inject(args) -> int:
    net, related = load_network(), load_related()
    if args.site not in site_by_id(net):
        print(f"unknown site id {args.site!r}; choose from {', '.join(site_by_id(net))}", file=sys.stderr)
        return 2
    base = args.base_url or site_by_id(net)[args.site]["url"]
    footer = "" if args.no_footer else footer_html(net, args.site)
    changed = scanned = 0
    for root in map(Path, args.paths):
        for page in iter_pages(root):
            markup = page.read_text(encoding="utf-8", errors="replace")
            if "</body>" not in markup or re.search(r"http-equiv\s*=\s*['\"]?refresh", markup, re.I):
                continue
            scanned += 1
            new = markup
            if footer:
                new = replace_or_insert(new, FOOTER_START, FOOTER_END, footer, "</body>")
            if not args.no_related:
                box = related_html(related_for(page_url_for(root, page, base), related), net)
                anchor = FOOTER_START if FOOTER_START in new else ("</main>" if "</main>" in new else "</body>")
                new = replace_or_insert(new, RELATED_START, RELATED_END, box, anchor)
            if new != markup:
                changed += 1
                if not args.check:
                    page.write_text(new, encoding="utf-8")
    print(f"osmf-network inject ({args.site}): {scanned} pages scanned, {changed} {'would change' if args.check else 'updated'}")
    return 0


def cmd_check(args) -> int:
    net = load_network()
    retired = [r["domain"] for r in net.get("retired_domains", [])]
    problems = 0
    for root in map(Path, args.paths):
        for page in iter_pages(root):
            text = page.read_text(encoding="utf-8", errors="replace")
            for dom in retired:
                for m in re.finditer(r'href="(https?://(?:www\.)?' + re.escape(dom) + r'[^"]*)"', text):
                    problems += 1
                    print(f"{page}: links to retired {dom}: {m.group(1)}")
    print(f"osmf-network check: {problems} problem(s)")
    return 1 if problems else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("--offline", action="store_true"); b.set_defaults(fn=cmd_build)
    i = sub.add_parser("inject")
    i.add_argument("--site", required=True); i.add_argument("--base-url")
    i.add_argument("--no-footer", action="store_true"); i.add_argument("--no-related", action="store_true")
    i.add_argument("--check", action="store_true"); i.add_argument("paths", nargs="+"); i.set_defaults(fn=cmd_inject)
    c = sub.add_parser("check"); c.add_argument("paths", nargs="+"); c.set_defaults(fn=cmd_check)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
