#!/usr/bin/env python3
"""Upload dist/research/ to /research/ on the main site over explicit FTPS.

    python scripts/deploy_research_mount.py [--dry-run]

Only files that changed since the last upload are sent. The list of what is on
the server, with a hash per file, is /research/.mount-manifest.json there (not
readable from the web). A file the build no longer makes is removed only if that
list says this script put it there. Nothing outside /research/ is touched.

Sign-in, from the environment only: OSMF_FTP_HOST (the origin server),
OSMF_FTP_USER, OSMF_FTP_PASS, and OSMF_FTP_ROOT if the web root is not the
sign-in folder.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from ftplib import FTP_TLS, all_errors, error_perm
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REMOTE = json.loads((ROOT / "config" / "research-mount.json").read_text(encoding="utf-8"))["base_path"].strip("/")
MANIFEST = ".mount-manifest.json"
TMP = ".uploading"
WORKERS = 4
MAX_REMOVED = 0.10      # a build that drops more than this share of the site is stopped


class DeployError(RuntimeError):
    pass


def connect() -> FTP_TLS:
    host, user, pw = (os.environ.get(k) for k in ("OSMF_FTP_HOST", "OSMF_FTP_USER", "OSMF_FTP_PASS"))
    if not (host and user and pw):
        raise DeployError("set OSMF_FTP_HOST, OSMF_FTP_USER and OSMF_FTP_PASS in the environment")
    ftp = FTP_TLS(timeout=60, encoding="utf-8")
    ftp.connect(host, int(os.environ.get("OSMF_FTP_PORT", "21")))
    ftp.auth()
    ftp.login(user, pw)
    ftp.prot_p()
    ftp.set_pasv(True)
    if os.environ.get("OSMF_FTP_ROOT"):
        ftp.cwd(os.environ["OSMF_FTP_ROOT"])
    ftp.voidcmd("TYPE I")
    return ftp


def local_hashes(folder: Path) -> dict[str, str]:
    files = {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file()}
    for need in ("index.html", "sitemap.xml", ".htaccess"):
        if need not in files:
            raise DeployError(f"{folder} is not a full build: no {need}")
    return {rel: hashlib.sha256(p.read_bytes()).hexdigest()[:24] for rel, p in sorted(files.items())}


def read_manifest(ftp) -> dict[str, str]:
    buf = io.BytesIO()
    try:
        ftp.retrbinary(f"RETR {REMOTE}/{MANIFEST}", buf.write)
    except error_perm as e:
        if not str(e).startswith("550"):
            raise
        # No list. That is right on the first upload only.
        try:
            names = {n.rsplit("/", 1)[-1] for n in ftp.nlst(REMOTE)} - {".", ".."}
        except error_perm:
            names = set()
        if names - {".htaccess"}:
            raise DeployError(f"/{REMOTE}/ already holds files but no {MANIFEST}; look at it before uploading")
        return {}
    return json.loads(buf.getvalue().decode("utf-8"))


def plan(local: dict[str, str], remote: dict[str, str]) -> tuple[list[str], list[str]]:
    """Changed files, pages last and sitemaps after them; and files to remove."""
    for rel in list(local) + list(remote):
        if rel.startswith("/") or "\\" in rel or ".." in rel.split("/"):
            raise DeployError(f"refusing a path that leaves /{REMOTE}/: {rel}")
    up = [r for r in local if remote.get(r) != local[r]]
    gone = sorted(r for r in remote if r not in local)
    if remote and len(gone) > max(50, MAX_REMOVED * len(remote)):
        raise DeployError(f"the build would remove {len(gone)} of {len(remote)} files; not uploading")
    up.sort(key=lambda r: (r.rpartition("/")[2].startswith("sitemap"), r.endswith(".html"), r))
    return up, gone


class Uploader:
    def __init__(self, folder: Path, local: dict[str, str], state: dict[str, str]):
        self.folder, self.local, self.state = folder, local, dict(state)
        self.tl, self.lock, self.made, self.all = threading.local(), threading.Lock(), set(), []
        self.saved = time.monotonic()

    def ftp(self, fresh=False):
        if fresh or not getattr(self.tl, "ftp", None):
            self.tl.ftp = connect()
            with self.lock:
                self.all.append(self.tl.ftp)
        return self.tl.ftp

    def mkdirs(self, ftp, d: str) -> None:
        parts = d.split("/")
        for i in range(1, len(parts) + 1):
            sub = "/".join(parts[:i])
            if sub in self.made:
                continue
            try:
                ftp.mkd(sub)
            except error_perm:
                pass                                 # already there
            self.made.add(sub)

    def retry(self, what: str, fn):
        for attempt in range(5):
            try:
                return fn(self.ftp(fresh=attempt > 0))
            except all_errors as e:                  # the host drops connections now and then
                last = e
                if attempt < 4:
                    time.sleep(2 * 2 ** attempt)
        raise DeployError(f"{what}: {type(last).__name__}: {last}")

    def put(self, rel: str) -> None:
        data = (self.folder / rel).read_bytes()
        target = f"{REMOTE}/{rel}"

        def go(ftp):
            self.mkdirs(ftp, target.rpartition("/")[0])
            ftp.storbinary(f"STOR {target}{TMP}", io.BytesIO(data))
            if ftp.size(target + TMP) != len(data):
                raise EOFError("size differs after upload")
            ftp.rename(target + TMP, target)          # a half-written page is never served
        self.retry(rel, go)
        with self.lock:
            self.state[rel] = self.local[rel]
            due = time.monotonic() - self.saved > 60
            if due:
                self.saved = time.monotonic()
        if due:
            self.save()                               # a stopped run goes on from here

    def remove(self, rel: str) -> None:
        def go(ftp):
            try:
                ftp.delete(f"{REMOTE}/{rel}")
            except error_perm as e:
                if not str(e).startswith("550"):
                    raise                             # 550: already gone
        self.retry(rel, go)
        with self.lock:
            self.state.pop(rel, None)

    def save(self) -> None:
        with self.lock:
            data = json.dumps(self.state, sort_keys=True).encode("utf-8")
        tmp = f"{REMOTE}/{MANIFEST}.{threading.get_ident()}"

        def go(ftp):
            ftp.storbinary(f"STOR {tmp}", io.BytesIO(data))
            ftp.rename(tmp, f"{REMOTE}/{MANIFEST}")
        self.retry(MANIFEST, go)

    def close(self) -> None:
        for f in self.all:
            try:
                f.quit()
            except all_errors:
                f.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", default="dist/research")
    ap.add_argument("--dry-run", action="store_true", help="read the server's list and say what would change")
    args = ap.parse_args()
    folder = (ROOT / args.dir).resolve()
    local = local_hashes(folder)
    ftp = connect()
    try:
        remote = read_manifest(ftp)
    finally:
        ftp.close()
    up, gone = plan(local, remote)
    size = sum((folder / r).stat().st_size for r in up) / 1e6
    print(f"{len(up)} of {len(local)} files to upload ({size:.0f} MB), {len(gone)} to remove from /{REMOTE}/"
          + (" (dry run, nothing changed)" if args.dry_run else ""), flush=True)
    if args.dry_run or not (up or gone):
        return 0
    u = Uploader(folder, local, remote)
    # .htaccess and assets, then pages, then sitemaps, then removals
    groups = [[r for r in up if r.startswith(".")],
              [r for r in up if not r.startswith(".") and not r.endswith(".html") and "sitemap" not in r],
              [r for r in up if r.endswith(".html")],
              [r for r in up if not r.startswith(".") and not r.endswith(".html") and "sitemap" in r]]
    try:
        with ThreadPoolExecutor(WORKERS) as pool:
            for group in groups:
                list(pool.map(u.put, group))
            list(pool.map(u.remove, gone))
    finally:
        try:
            u.save()
        finally:
            u.close()
    print(f"uploaded {len(up)}, removed {len(gone)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except DeployError as e:
        sys.exit(f"stopped: {e}")
