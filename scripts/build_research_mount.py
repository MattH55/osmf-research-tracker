#!/usr/bin/env python3
"""Build the copy of the tracker that is served at opensourcemed.info/research/.

    python scripts/build_research_mount.py [--out dist/research]

The generators and the committed pages are written for a site at the root of
research.opensourcemed.info. This step copies what visitors load into --out and
moves every address in it under the base path set in config/research-mount.json:

  - https://research.opensourcemed.info/x  ->  https://opensourcemed.info/research/x
    (canonicals, og:url, JSON-LD, feeds, sitemaps, share links, visible text)
  - "/x" where x is a published top-level name  ->  "/research/x"
    (href, src, data attributes, inline and separate scripts, JSON data, CSS url())

It works on the output of every generator, so no template can be missed, and the
current site is unaffected. scripts/check_research_mount.py proves the result.

What is published: every page, plus every file a page, script or feed refers to,
plus the data files that scripts and outside users fetch. Working files are left
out (EXCLUDE). Nothing in the repository is changed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "config" / "research-mount.json").read_text(encoding="utf-8"))
SITE, BASE, OLD = CONFIG["site"].rstrip("/"), CONFIG["base_path"].rstrip("/"), CONFIG["old_site"].rstrip("/")
OLD_HOST = OLD.split("://")[1]
NEW_HOST = SITE.split("://")[1]

# Working folders and page copies that are not part of the site.
EXCLUDE = (
    ".claude/", ".github/", "hospital-ranking/", "biomarker_pipeline/", "disease_pipeline/",
    "genetics_pipeline/", "scripts/", "docs/", "mcps/", "deposit/", "weekly-post/",
    "med-freedom-map/",          # source of maps/, whose pages are the canonical ones
    "config/", "files/",         # footer partials; drafts
    "data/disease-intelligence/mcas.html", "data/disease-intelligence/pots.html",  # stray copies
    "disease-intelligence/mcps/", "tools/ntd-pipeline/",
)
# Fetched by scripts or by outside users of the data, so not always linked.
ALWAYS = re.compile(
    r"^(data/[^/]+\.(json|csv)|data/(biomarkers|cohorts|v1|genetics|ref)/.*|clinical_trials/data/.*"
    r"|js/.*|css/.*|embed/.*|feeds/.*|peptideos/.*\.(js|json|css)|llms\.txt|[^/]+\.(xml|css|schema\.json)"
    r"|favicon\.png|CITATION\.cff|LICENSE)$")
NEVER = re.compile(r"(^|/)(robots\.txt|CNAME|\.nojekyll|\.gitignore)$|\.(py|pyc|log|db|zip|sh|ps1)$")
TEXT = {".html", ".js", ".mjs", ".css", ".json", ".xml", ".txt", ".md", ".csv", ".svg", ".cff", ".yaml", ".yml", ".webmanifest"}
LINKING = {".html", ".js", ".mjs", ".json", ".css", ".svg", ".webmanifest"}   # may hold "/x" addresses

HTACCESS = """# Written by scripts/build_research_mount.py. Applies to /research/ only.
# No rewrite rules here on purpose: they would switch off the ones in the main site's file.
<IfModule mod_headers.c>
  # The data scripts are rebuilt daily under the same names, so don't keep them for 7 days.
  <FilesMatch "\\.(js|json|css|csv|xml)$">
    Header set Cache-Control "public, max-age=3600, must-revalidate"
  </FilesMatch>
  # The embed widget and the open data are read from other sites.
  <FilesMatch "\\.(js|json|csv|xml|txt)$">
    Header set Access-Control-Allow-Origin "*"
  </FilesMatch>
  <Files "llms.txt">
    Header set Content-Type "text/plain; charset=UTF-8"
  </Files>
</IfModule>
<Files ".mount-manifest.json">
  Require all denied
</Files>
"""


def tracked() -> list[str]:
    """Committed files, plus files a build just wrote and has not committed."""
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    return sorted({p for p in out.split("\0") if p and (ROOT / p).is_file()})


def excluded(p: str) -> bool:
    return p.startswith(EXCLUDE) or bool(NEVER.search(p))


ATTR = re.compile(r"""(?:href|src|data-src|data-url|data-href|poster|action|srcset)\s*=\s*\\?["']([^"'\\<>]+)""", re.I)
QUOTED_FILE = re.compile(r"""["'`(]([\w./%~+-]+\.(?:json|csv|md|js|css|png|jpe?g|svg|webp|gif|pdf|txt|xml|bib|xlsx|woff2?|ico|yaml|geojson))(?:\?[^"'`)]*)?["'`)]""")


def refs(path: str) -> set[str]:
    """Repository paths a file refers to, whether or not they exist."""
    text = (ROOT / path).read_text(encoding="utf-8", errors="replace")
    here = path.rpartition("/")[0]
    out = set()
    found = [m.split(",")[0].split()[0] for m in ATTR.findall(text) if m.strip()]
    found += QUOTED_FILE.findall(text) if path.endswith((".html", ".js", ".css")) else []
    found += re.findall(re.escape(OLD) + r"/([^\s\"'<>)\\]+)", text) and \
        ["/" + u for u in re.findall(re.escape(OLD) + r"/([^\s\"'<>)\\]+)", text)]
    for u in found:
        u = unquote(u.replace(OLD, "").split("#")[0].split("?")[0])
        if not u or ":" in u or u.startswith("//"):
            continue
        q = os.path.normpath(u.lstrip("/") if u.startswith("/") else f"{here}/{u}").replace("\\", "/")
        if not q.startswith(".."):
            out.add(q.lstrip("/"))
    return out


def choose() -> tuple[list[str], list[str]]:
    """(published files, pages left out)"""
    every = tracked()
    have = set(every)
    pages = [p for p in every if p.endswith(".html")]
    keep = {p for p in every if not excluded(p) and (p.endswith(".html") or ALWAYS.match(p))}
    todo = [p for p in keep if Path(p).suffix in (".html", ".js", ".css")]
    with ProcessPoolExecutor() as pool:
        while todo:
            new = set()
            for r in pool.map(refs, todo, chunksize=40):
                new |= {q for q in r if q in have and q not in keep and not NEVER.search(q)
                        and not (q.endswith(".html") and excluded(q))}
            keep |= new
            todo = [p for p in new if Path(p).suffix in (".html", ".js", ".css")]
    return sorted(keep), [p for p in pages if p not in keep]


def make_rewriter(names: list[str]):
    """names: published top-level files and folders."""
    alt = "|".join(sorted(map(re.escape, names), key=len, reverse=True))
    q = r"""["'`]|&quot;|&#39;|&#x27;|url\(|url="""
    root_rel = re.compile(rf"""({q})/(?=(?:{alt})(?:[/"'`?#\\&)]|$))""")
    home = re.compile(r"""((?:href|action)\s*=\s*\\?["'])/(?=[#?"'\\])""")
    new, host = SITE + BASE, re.escape(OLD_HOST)
    absolute = re.compile(rf"https?://{host}(/?)")
    escaped = re.compile(rf"https?:\\/\\/{host}(?:\\/)?")
    encoded = re.compile(rf"https?%3A%2F%2F{host}(?:%2F)?", re.I)
    bare = re.compile(rf"(?<![\w.@-]){host}(?![\w-])")
    new_esc = new.replace("/", "\\/") + "\\/"
    new_enc = new.replace(":", "%3A").replace("/", "%2F") + "%2F"

    def rewrite(text: str, suffix: str) -> str:
        text = absolute.sub(new + "/", text)
        text = escaped.sub(lambda m: new_esc, text)
        text = encoded.sub(new_enc, text)
        text = bare.sub(NEW_HOST + BASE, text)
        if suffix in LINKING:
            text = root_rel.sub(lambda m: f"{m.group(1)}{BASE}/", text)
            text = home.sub(lambda m: f"{m.group(1)}{BASE}/", text)
        return text
    return rewrite


CANONICAL = re.compile(r'''<link\b[^>]*rel=["']canonical["']''', re.I)


def add_canonical(text: str, rel: str) -> str:
    """A page that has no canonical (the older trial reports) gets one to itself."""
    end = text.lower().find("</head>")
    if end < 0 or CANONICAL.search(text[:end]):
        return text
    path = rel[: -len("index.html")] if rel == "index.html" or rel.endswith("/index.html") else rel
    return f'{text[:end]}<link rel="canonical" href="{SITE}{BASE}/{quote(path)}">\n{text[end:]}'


_rw = None


def _init(names):
    global _rw
    _rw = make_rewriter(names)


def _write(job: tuple[str, str]) -> int:
    rel, out = job
    src, dst = ROOT / rel, Path(out) / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix.lower()
    if suffix not in TEXT:
        shutil.copyfile(src, dst)
        return src.stat().st_size
    raw = src.read_bytes().replace(b"\r\n", b"\n")
    try:
        text = _rw(raw.decode("utf-8"), suffix)
        if suffix == ".html":
            text = add_canonical(text, rel)
        data = text.encode("utf-8")
    except UnicodeDecodeError:
        data = raw
    dst.write_bytes(data)
    return len(data)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="dist/research")
    out = (ROOT / ap.parse_args().out).resolve()
    if ROOT / "dist" not in out.parents:
        sys.exit("--out must be inside dist/")
    keep, left_out = choose()
    if len([p for p in keep if p.endswith(".html")]) < 1000 or "index.html" not in keep:
        sys.exit("far fewer pages than expected; not building")
    if out.exists():
        shutil.rmtree(out)
    names = sorted({p.split("/")[0] for p in keep})
    with ProcessPoolExecutor(initializer=_init, initargs=(names,)) as pool:
        total = sum(pool.map(_write, [(p, str(out)) for p in keep], chunksize=40))
    (out / ".htaccess").write_text(HTACCESS, encoding="utf-8", newline="\n")
    (out.parent / "left-out-pages.txt").write_text("\n".join(left_out) + "\n", encoding="utf-8")
    pages = sum(p.endswith(".html") for p in keep)
    print(f"{len(keep)} files ({pages} pages), {total / 1e6:.0f} MB -> {out.relative_to(ROOT)}; "
          f"{len(left_out)} pages left out")
    return 0


if __name__ == "__main__":
    sys.exit(main())
