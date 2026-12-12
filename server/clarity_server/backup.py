"""clarity backup: hourly VACUUM INTO snapshots and the backup store, rsynced off-box, then verified.

Remote access is rsync only (listing and fetching included); verify never writes to the remote.
Stored backup blobs are never deleted or rewritten, locally or remotely.

    CLARITY_BACKUP_DIR     local root (default ~/backups/clarity): hourly/, daily/
    CLARITY_BACKUP_REMOTE  any rsync destination (default tunnel-bear:backups/clarity/):
                           hourly/ and daily/ mirror the local retention; backups/ only grows
    CLARITY_BACKUP_RETRIES each rsync retries a dropped link (rc 255/12/30/35) this many times (default 3)
    CLARITY_BACKUP_BACKOFF seconds before the first retry, growing linearly (default 5)

verify keeps a local ledger ($CLARITY_BACKUP_DIR/verify-ledger.json, per remote) of the stored backups it
has fetched and hashed; later runs check those by presence and size from one listing and fetch only new
ones. Every stored backup is fetched and re-hashed weekly, or on `clarity backup verify --full`.
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

KEEP_HOURLY = 48
KEEP_DAILY = 60
MAX_AGE = 2 * 3600
DEFAULT_REMOTE = "tunnel-bear:backups/clarity/"
HOURLY_RE = re.compile(r"clarity-(\d{8}T\d{6}Z)\.db")
DAILY_RE = re.compile(r"clarity-(\d{8})\.db")
# The clarity-store (store.db) rides the same hourly/daily dirs, retention, rsync and verify.
STORE_HOURLY_RE = re.compile(r"store-(\d{8}T\d{6}Z)\.db")
STORE_DAILY_RE = re.compile(r"store-(\d{8})\.db")


class BackupError(Exception):
    pass


def local_root() -> Path:
    return Path(os.path.expanduser(os.environ.get("CLARITY_BACKUP_DIR") or "~/backups/clarity"))


def remote() -> str:
    r = os.environ.get("CLARITY_BACKUP_REMOTE") or DEFAULT_REMOTE
    return r if r.endswith("/") else r + "/"


def _open_ro(path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)


def _prune(d: Path, pattern, keep: int) -> None:
    # Filenames carry a fixed-width UTC timestamp, so name order is time order.
    files = sorted(p for p in d.iterdir() if pattern.fullmatch(p.name))
    for p in files[:-keep]:
        p.unlink()


def store_path(db_path: str) -> Path:
    """The clarity-store's file (store.py): CLARITY_STORE_DB, else store.db beside the server DB."""
    return Path(os.environ.get("CLARITY_STORE_DB") or Path(db_path).parent / "store.db")


def _res(prefix: str):
    if prefix == "clarity":
        return HOURLY_RE, DAILY_RE
    return STORE_HOURLY_RE, STORE_DAILY_RE


def snapshot(db_path: str, now: datetime, prefix: str = "clarity") -> Path:
    root = local_root()
    hourly, daily = root / "hourly", root / "daily"
    hourly.mkdir(parents=True, exist_ok=True)
    daily.mkdir(parents=True, exist_ok=True)
    if not Path(db_path).is_file():
        raise BackupError(f"no database at {db_path}")
    target = hourly / f"{prefix}-{now:%Y%m%dT%H%M%SZ}.db"
    tmp = hourly / f".tmp-{target.name}"
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(db_path, timeout=30)
    try:
        con.execute("VACUUM INTO ?", (str(tmp),))
    finally:
        con.close()
    os.replace(tmp, target)
    dday = daily / f"{prefix}-{now:%Y%m%d}.db"
    if not dday.exists():
        tmpd = daily / f".tmp-{dday.name}"
        shutil.copyfile(target, tmpd)
        os.replace(tmpd, dday)
    hre, dre = _res(prefix)
    _prune(hourly, hre, KEEP_HOURLY)
    _prune(daily, dre, KEEP_DAILY)
    return target


# rsync exit codes that mean the link dropped (ssh died, socket I/O, timeouts), not a wrong copy.
LINK_RCS = {255, 12, 30, 35}
LINK = "link to tunnel-bear dropped"
WRONG = "off-box copy wrong or missing"
# A full re-hash of every stored backup on the remote, at most this far apart (or on `verify --full`).
FULL_EVERY = 7 * 86400
LEDGER = "verify-ledger.json"


class LinkError(BackupError):
    """The link to the remote dropped and stayed down through every retry. Not data loss."""


def _tries() -> int:
    return 1 + int(os.environ.get("CLARITY_BACKUP_RETRIES") or 3)


def _backoff(i: int) -> None:
    time.sleep(float(os.environ.get("CLARITY_BACKUP_BACKOFF") or 5) * (i + 1))


def _rsync(*args, ok=(0,)) -> subprocess.CompletedProcess:
    """rsync with retries on a dropped link. A non-link failure is raised at once, never retried."""
    n = _tries()
    for i in range(n):
        p = subprocess.run(["rsync", *args], capture_output=True, text=True)
        if p.returncode in ok:
            return p
        if p.returncode not in LINK_RCS:
            raise BackupError(f"rsync {' '.join(args)} failed rc {p.returncode}: {p.stderr.strip()}")
        if i + 1 < n:
            _backoff(i)
    raise LinkError(f"{LINK}: rsync {' '.join(args)} rc {p.returncode} after {n} tries: {p.stderr.strip()}")


def push(data_dir: str) -> None:
    root = local_root()
    for sub in ("hourly", "daily"):
        (root / sub).mkdir(parents=True, exist_ok=True)
        _rsync("-a", "--checksum", "--delete", "--mkpath", "--exclude=.tmp-*",
               f"{root}/{sub}/", remote() + sub + "/")
    # Backup blobs: never --delete, never overwrite what is already there.
    src = Path(data_dir) / "backups"
    src.mkdir(parents=True, exist_ok=True)
    _rsync("-a", "--ignore-existing", "--mkpath", "--exclude=.*", "--include=*.sqlite", "--exclude=*",
           f"{src}/", remote() + "backups/")


def _listing(sub: str) -> dict[str, int]:
    """name -> size of the regular files in remote sub/ (one rsync --list-only). A link drop raises
    LinkError; a listing that fails otherwise (no such directory) is a wrong copy."""
    try:
        out = _rsync("--list-only", remote() + sub + "/").stdout
    except LinkError:
        raise
    except BackupError as e:
        raise BackupError(f"{WRONG}: cannot list remote {sub}/: {e}")
    files = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and line.startswith("-"):
            files[parts[-1]] = int(re.sub(r"\D", "", parts[1]) or 0)
    return files


def _list_remote(sub: str, pattern) -> list[str]:
    return sorted(n for n in _listing(sub) if pattern.fullmatch(n))


def _ledger_path() -> Path:
    return local_root() / LEDGER


def _load_ledger() -> dict:
    """Per remote: {"full_at": ts, "verified": {sha: {"size": n, "at": ts}}}. Kept locally, never pushed."""
    p = _ledger_path()
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        d = {}
    e = d.setdefault(remote(), {})
    e.setdefault("full_at", 0)
    e.setdefault("verified", {})
    return d


def _save_ledger(d: dict) -> None:
    p = _ledger_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".tmp-{p.name}")
    tmp.write_text(json.dumps(d, indent=1, sort_keys=True))
    os.replace(tmp, p)


def _fetch_snapshot(name: str, td: str, what: str) -> Path:
    _rsync("-t", remote() + "hourly/" + name, td + "/")
    snap = Path(td) / name
    if not snap.is_file() or snap.stat().st_size == 0:
        raise BackupError(f"{WRONG}: remote {what} {name} is empty")
    return snap


def _newest(names: list[str], pattern, what: str, now: float) -> str:
    if not names:
        raise BackupError(f"{WRONG}: remote {remote()}hourly/ has no {what}s")
    name = names[-1]
    taken = datetime.strptime(pattern.fullmatch(name).group(1), "%Y%m%dT%H%M%SZ") \
        .replace(tzinfo=timezone.utc).timestamp()
    if now - taken > MAX_AGE:
        raise BackupError(f"{WRONG}: stale remote: newest {what} {name} is {(now - taken) / 3600:.1f} h old")
    return name


def verify(db_path: str, now: float, full: bool = False) -> str:
    """Prove the remote holds a fresh, sound snapshot and every stored backup. Read-only on the
    remote. -> the summary line; BackupError (LinkError for a dropped link) on any failure.

    Each run fetches the newest hourly snapshots and only the stored backups not yet in the local
    ledger (or whose remote size changed); the rest are checked for presence and size from one
    listing. A full re-hash of every stored backup runs on --full or when the last one is FULL_EVERY old."""
    if not Path(db_path).is_file():
        raise BackupError(f"no database at {db_path}")
    hourly = _listing("hourly")
    name = _newest(sorted(n for n in hourly if HOURLY_RE.fullmatch(n)), HOURLY_RE, "snapshot", now)

    live = _open_ro(db_path)
    try:
        shas = [r[0] for r in live.execute("SELECT sha256 FROM backups ORDER BY sha256")]
    finally:
        live.close()

    ledger = _load_ledger()
    entry = ledger[remote()]
    known = entry["verified"]
    if not full and now - entry["full_at"] >= FULL_EVERY:
        full = "weekly"
    fetched = 0
    with tempfile.TemporaryDirectory(prefix="clarity-verify-") as td:
        snap = _fetch_snapshot(name, td, "snapshot")
        try:
            con = _open_ro(snap)
            try:
                res = con.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                con.close()
        except sqlite3.DatabaseError as e:
            raise BackupError(f"{WRONG}: remote snapshot {name} unreadable: {e}")
        if res != "ok":
            raise BackupError(f"{WRONG}: remote snapshot {name} integrity_check: {res}")

        bad, want = [], []
        if shas:
            listed = _listing("backups")
            for s in shas:
                f = f"{s}.sqlite"
                if f not in listed:
                    bad.append(f"{f} missing")
                elif full or s not in known or known[s].get("size") != listed[f]:
                    want.append(s)
        if want:
            bdir = Path(td) / "backups"
            bdir.mkdir()
            list_file = Path(td) / "backups.lst"
            list_file.write_text("".join(f"{s}.sqlite\n" for s in want))
            # A retry after a drop reuses bdir, so rsync skips what the dropped attempt already got.
            try:
                _rsync("-t", f"--files-from={list_file}", remote() + "backups/", f"{bdir}/")
            except LinkError as e:
                got = sum(1 for s in want if (bdir / f"{s}.sqlite").is_file())
                raise LinkError(f"{e} (fetched {got} of {len(want)} backups before the drop; "
                                "none of this says the off-box copy is wrong)")
            for s in want:
                f = bdir / f"{s}.sqlite"
                if not f.is_file():
                    bad.append(f"{s}.sqlite missing")
                    continue
                fetched += 1
                if hashlib.sha256(f.read_bytes()).hexdigest() != s:
                    bad.append(f"{s}.sqlite does not hash to its name")
                    known.pop(s, None)
                else:
                    known[s] = {"size": f.stat().st_size, "at": now}
        if want or (full and not bad):
            if full and not bad:
                entry["full_at"] = now
            _save_ledger(ledger)
        line = f"remote_backups={len(shas) - len(bad)} snapshot={name}"
        if bad:
            raise BackupError(f"{WRONG}: remote backups/: {'; '.join(bad)}; {line} of {len(shas)}")
    if store_path(db_path).is_file():
        line += f" store_snapshot={_verify_store(now, hourly)}"
    rehash = {False: "no", True: "forced", "weekly": "weekly"}[full]
    return f"{line} fetched_backups={fetched} full_rehash={rehash}"


def _verify_store(now: float, hourly: dict) -> str:
    """The store's newest remote hourly snapshot: present, fresh, integrity_check ok, schema 48."""
    name = _newest(sorted(n for n in hourly if STORE_HOURLY_RE.fullmatch(n)), STORE_HOURLY_RE,
                   "store snapshot", now)
    with tempfile.TemporaryDirectory(prefix="clarity-verify-store-") as td:
        snap = _fetch_snapshot(name, td, "store snapshot")
        try:
            con = _open_ro(snap)
            try:
                res = con.execute("PRAGMA integrity_check").fetchone()[0]
                ver = con.execute("PRAGMA user_version").fetchone()[0]
            finally:
                con.close()
        except sqlite3.DatabaseError as e:
            raise BackupError(f"{WRONG}: remote store snapshot {name} unreadable: {e}")
        if res != "ok" or ver != 48:
            raise BackupError(f"{WRONG}: remote store snapshot {name}: integrity_check {res}, schema {ver}")
    return name


def run(cmd: str, db_path: str, data_dir: str, full: bool = False) -> str:
    if cmd == "run":
        now = datetime.now(timezone.utc)
        s = snapshot(db_path, now)
        extra = ""
        if store_path(db_path).is_file():
            extra = f" store_snapshot={snapshot(str(store_path(db_path)), now, prefix='store').name}"
        push(data_dir)
        return f"snapshot={s.name}{extra} pushed to {remote()}"
    if cmd == "verify":
        return f"verified: {verify(db_path, time.time(), full=full)}"
    raise BackupError(f"unknown backup command {cmd}")
