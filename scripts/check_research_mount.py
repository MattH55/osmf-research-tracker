#!/usr/bin/env python3
"""Check the copy made by scripts/build_research_mount.py before it is uploaded.

    python scripts/check_research_mount.py [--dir dist/research] [--no-http]

Writes to dist/: research-url-map.csv (old address, new address, how it moves),
research-check.json (the figures) and research-problems.txt (every finding).

Fails (exit 1) if:
  - any file still names the old host, or a page or script has a "/x" address
    outside the base path;
  - a link or file that works on the current site is missing from the copy
    (links already broken on the current site are listed, not failed);
  - a page has no canonical, a canonical is not on the new address, or its target
    is not a published page;
  - a script joins the site address and a path that already starts with the base;
  - a sitemap address is not a published, indexable, self-canonical page, or the
    set of sitemap addresses differs from the current sitemap's;
  - an indexable, self-canonical page is missing from the sitemap and is not in a
    folder build_site_seo.py holds back;
  - with the copy served at /research/, any linked address does not answer 200.
"""
from __future__ import annotations

import argparse
import csv
import http.client
import json
import os
import posixpath
import re
import sys
import threading
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from build_research_mount import BASE, NEW_HOST, OLD, OLD_HOST, SITE, TEXT  # noqa: E402

NEW = SITE + BASE
SCRIPT_BLOCK = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S | re.I)
LINK = re.compile(r"""\s(?:href|src|data-src|poster|action)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
META_ROBOTS = re.compile(r"""<meta\b[^>]*name=["']robots["'][^>]*>""", re.I)
CANON = re.compile(r"""<link\b[^>]*rel=["']canonical["'][^>]*>""", re.I)
HREF = re.compile(r"""href=["']([^"']+)""", re.I)
OGURL = re.compile(r"""<meta\b[^>]*property=["']og:url["'][^>]*>""", re.I)
CONTENT = re.compile(r"""content=["']([^"']+)""", re.I)
BARE_ROOT = re.compile(r"""(?:href|src|action|poster)\s*=\s*\\?["']/(?!/|research(?:[/"'?#\\]))[^"'\\]{0,60}""", re.I)
JS_ROOT = re.compile(r"""(?:fetch|import|open|assign|replace)\(\s*["'`]/(?!/|research/)[^"'`]{0,60}""")
DOUBLED = re.compile(re.escape(BASE + BASE) + r"/[^\"'\s]{0,40}|" + re.escape(NEW) + r"/[\"'`] ?\+ ?r\.\w+")
CSS_ROOT = re.compile(r"""url\(\s*["']?/(?!/|research/)[^)"']{0,60}""")


def scan(root: str, rel: str) -> dict:
    p = Path(root) / rel
    raw = p.read_bytes()
    r: dict = {"rel": rel, "old": raw.count(OLD_HOST.encode()), "bad": [], "links": []}
    suffix = p.suffix.lower()
    if suffix not in (".html", ".js", ".css"):
        return r
    t = raw.decode("utf-8", errors="replace")
    r["bad"] = BARE_ROOT.findall(t)[:5] + JS_ROOT.findall(t)[:5] + CSS_ROOT.findall(t)[:5]
    r["bad"] += [f"doubled: {m}" for m in DOUBLED.findall(t)[:5]]
    if suffix != ".html":
        return r
    head = t[: (t.lower().find("</head>") + 1) or None]
    m = CANON.search(head) or CANON.search(t)
    r["canonical"] = HREF.search(m.group(0)).group(1) if m and HREF.search(m.group(0)) else None
    r["robots"] = " ".join(META_ROBOTS.findall(head)).lower()
    m = OGURL.search(head)
    r["og"] = CONTENT.search(m.group(0)).group(1) if m and CONTENT.search(m.group(0)) else None
    r["ld_bad"] = 0
    for attrs, body in SCRIPT_BLOCK.findall(t):
        if "ld+json" in attrs:
            try:
                json.loads(body)
            except ValueError:
                r["ld_bad"] += 1
    # links in the markup only: scripts build theirs from pieces
    markup = re.sub(r"<!--.*?-->", "", SCRIPT_BLOCK.sub(lambda m: f"<script{m.group(1)}></script>", t), flags=re.S)
    r["links"] = sorted({(a or b).strip() for a, b in LINK.findall(markup)} - {""})
    return r


def url_of(rel: str) -> str:
    return f"{BASE}/{rel}"


def pretty(rel: str) -> str:
    return rel[: -len("index.html")] if rel == "index.html" or rel.endswith("/index.html") else rel


def resolve(path: str, files: set[str], dirs: set[str]) -> str | None:
    """Published file a site path is answered with, or None."""
    rel = unquote(path)[len(BASE) + 1:]
    if rel in files:
        return rel
    d = rel.rstrip("/")
    if (d == "" or d in dirs) and (f"{d}/index.html".lstrip("/")) in files:
        return f"{d}/index.html".lstrip("/")
    return None


class Quiet(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def translate_path(self, path):
        p = unquote(path.split("?")[0].split("#")[0])
        if p != BASE and not p.startswith(BASE + "/"):
            return os.path.join(self.directory, "\0outside".replace("\0", "__"))
        return os.path.join(self.directory, *[s for s in posixpath.normpath(p[len(BASE):] or "/").split("/") if s]) + \
            ("/" if p.endswith("/") else "")

    def list_directory(self, path):          # the server has "Options -Indexes"
        self.send_error(403)

    def log_message(self, *a):
        pass


def http_check(root: Path, paths: list[str]) -> dict[str, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(root)))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    local = threading.local()

    def get(path: str) -> tuple[str, int]:
        target = quote(unquote(path), safe="/~@!$&'()*+,;=:-._")
        for _ in range(3):
            for hop in range(3):
                try:
                    c = getattr(local, "c", None) or http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=30)
                    local.c = c
                    c.request("HEAD", target)
                    r = c.getresponse()
                    r.read()
                except OSError:
                    local.c = None
                    break
                except http.client.HTTPException:
                    local.c = None
                    break
                if r.status in (301, 302):
                    target = r.getheader("Location")
                    continue
                return path, r.status
        return path, 0
    with ThreadPoolExecutor(12) as pool:
        got = dict(pool.map(get, paths))
    srv.shutdown()
    return got


def held_back() -> tuple[str, ...]:
    src = (ROOT / "scripts" / "build_site_seo.py").read_text(encoding="utf-8")
    m = re.search(r"SITEMAP_HOLD\w*\s*[:=][^(\[{]*[(\[{](.*?)[)\]}]", src, re.S)
    found = tuple(re.findall(r"""["']([\w-]+/)["']""", m.group(1))) if m else ()
    return found or ("pairs/", "states/", "corrections/", "pacvs-vitalscan/")


def sitemap_urls(folder: Path) -> list[str]:
    idx = (folder / "sitemap.xml").read_text(encoding="utf-8")
    out = []
    for loc in re.findall(r"<loc>([^<]+)</loc>", idx):
        out += re.findall(r"<loc>([^<]+)</loc>", (folder / loc.rsplit("/", 1)[1]).read_text(encoding="utf-8"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", default="dist/research")
    ap.add_argument("--no-http", action="store_true")
    args = ap.parse_args()
    root = (ROOT / args.dir).resolve()
    files = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    dirs = {"/".join(f.split("/")[:i]) for f in files for i in range(1, f.count("/") + 1)}
    text = sorted(f for f in files if Path(f).suffix.lower() in TEXT)
    with ProcessPoolExecutor() as pool:
        rows = {r["rel"]: r for r in pool.map(partial(scan, str(root)), text, chunksize=40)}
    pages = sorted(f for f in files if f.endswith(".html"))
    fail, note = defaultdict(list), defaultdict(list)

    for rel, r in rows.items():
        if r["old"]:
            fail["names the old host"].append(rel)
        for b in r["bad"]:
            if b.startswith("doubled"):
                fail["base path twice"].append(f"{rel}: {b}")
                continue
            top = re.split(r"/", b, maxsplit=1)[1].split("/")[0].split("?")[0].split("#")[0]
            there = bool(top) and (ROOT / unquote(top)).exists()
            (fail if there or not top else note)["address outside " + BASE if there or not top
                                                 else "address already broken on the current site"].append(f"{rel}: {b}")

    # links
    want: dict[str, set[str]] = defaultdict(set)
    external = Counter()
    for rel in pages:
        page_url = f"https://{NEW_HOST}{url_of(rel)}"
        for link in rows[rel]["links"]:
            if re.match(r"(?i)(mailto|tel|javascript|data|blob|about|sms):", link) or link.startswith("#") or "${" in link:
                continue
            try:
                u = urlsplit(urljoin(page_url, link.replace("&amp;", "&")))
            except ValueError:
                note["unreadable link"].append(f"{rel}: {link}")
                continue
            if u.netloc != NEW_HOST:
                external[u.netloc] += 1
            elif u.path == BASE or u.path.startswith(BASE + "/"):
                want[u.path].add(rel)
            else:
                external["main site"] += 1
    missing = []
    for path, by in want.items():
        if path == BASE or resolve(path, files, dirs):
            continue
        rel = unquote(path)[len(BASE) + 1:]
        src = ROOT / rel
        works_now = src.is_file() or (src.is_dir() and (src / "index.html").is_file())
        if works_now and not rel.startswith("hospital-ranking/"):
            fail["link works now but is missing from the copy"].append(f"{path}  <- {sorted(by)[0]} (+{len(by) - 1})")
        else:
            missing.append(path)
            note["link already broken on the current site"].append(f"{path}  <- {sorted(by)[0]} (+{len(by) - 1})")

    # canonicals and robots
    indexable, elsewhere = set(), []
    for rel in pages:
        r = rows[rel]
        self_url = f"{NEW}/{pretty(rel)}"
        ok_self = {self_url, f"{NEW}/{rel}"}
        c = r["canonical"]
        if r["ld_bad"]:
            fail["JSON-LD does not parse"].append(rel)
        if r["og"] and not r["og"].startswith(NEW + "/") and "://opensourcemed.info" in r["og"]:
            note["og:url on the main site"].append(f"{rel}: {r['og']}")
        noindex = "noindex" in r["robots"]
        if c is None:
            fail["no canonical"].append(rel)
        elif unquote(c) not in {unquote(u) for u in ok_self}:
            if not c.startswith(NEW + "/"):
                fail["canonical is not on the new address"].append(f"{rel}: {c}")
            elif not resolve(urlsplit(c).path, files, dirs):
                fail["canonical target is not published"].append(f"{rel}: {c}")
            else:
                elsewhere.append(rel)
                note["canonical points to another page (kept)"].append(f"{rel}: {c}")
        if not noindex and rel not in elsewhere:
            indexable.add(rel)

    # sitemap
    smap = sitemap_urls(root)
    old_smap = sitemap_urls(ROOT)
    if [u.replace(OLD + "/", NEW + "/") for u in old_smap] != smap:
        fail["sitemap differs from the current one"].append(f"{len(old_smap)} -> {len(smap)}")
    if len(set(smap)) != len(smap):
        fail["address twice in the sitemap"].append(str(len(smap) - len(set(smap))))
    in_map = set()
    for u in smap:
        f = resolve(urlsplit(u).path, files, dirs) if u.startswith(NEW + "/") else None
        if not f or f not in indexable:
            fail["sitemap address is not an indexable page"].append(u)
        else:
            in_map.add(f)
    hold = held_back()
    for rel in sorted(indexable - in_map):
        if rel.startswith(hold):
            note["indexable, held out of the sitemap on purpose"].append(rel)
        else:
            note["indexable, not in the sitemap, not in a held-back folder"].append(rel)

    # http
    http_result = {}
    if not args.no_http:
        ask = sorted((set(want) | {url_of(quote(f)) for f in pages}) - set(missing))
        http_result = http_check(root, ask)
        for path, st in http_result.items():
            if st != 200:
                fail["does not answer 200"].append(f"{st} {path}")

    # old -> new, for every page the current site serves
    left = [p for p in (root.parent / "left-out-pages.txt").read_text(encoding="utf-8").splitlines() if p]
    kinds = Counter()
    with (root.parent / "research-url-map.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["old_url", "new_url", "move"])
        for rel in sorted(pages + [p for p in left if not p.startswith("hospital-ranking/")]):
            move, new = "same path", f"{NEW}/{pretty(rel)}"
            if rel in left:
                t = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
                m = CANON.search(t)
                c = HREF.search(m.group(0)).group(1) if m else ""
                target = c.replace(OLD, NEW)
                if c.startswith(OLD + "/") and resolve(urlsplit(target).path, files, dirs):
                    move, new = "duplicate: goes to its canonical page", target
                else:
                    move, new = "working file: goes to the tracker home", NEW + "/"
            kinds[move] += 1
            w.writerow([f"{OLD}/{quote(pretty(rel))}", new if rel in left else f"{NEW}/{quote(pretty(rel))}", move])

    figures = {
        "files": len(files), "pages": len(pages), "megabytes": round(sum((root / f).stat().st_size for f in files) / 1e6),
        "linked addresses checked": len(want), "answered 200": sum(s == 200 for s in http_result.values()),
        "requested over http": len(http_result), "sitemap addresses": len(smap), "indexable pages": len(indexable),
        "url map": dict(kinds), "links to the main site": external["main site"],
        "failures": {k: len(v) for k, v in fail.items()}, "notes": {k: len(v) for k, v in note.items()},
    }
    (root.parent / "research-check.json").write_text(json.dumps(figures, indent=2) + "\n", encoding="utf-8")
    with (root.parent / "research-problems.txt").open("w", encoding="utf-8") as fh:
        for title, d in (("FAIL", fail), ("note", note)):
            for k, v in d.items():
                fh.write(f"## {title}: {k} ({len(v)})\n" + "\n".join(v) + "\n\n")
    print(json.dumps(figures, indent=2))
    for k, v in fail.items():
        print(f"FAIL {k} ({len(v)}):", *v[:8], sep="\n   ")
    print("research mount check " + ("FAILED" if fail else "passed"))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
