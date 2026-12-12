"""Acceptance: clarity/backup-verify (check_backup_verify.sh runs this). See NOTES.md "backup-verify".

The remote is a local directory reached only through rsync, and rsync is fake_rsync/rsync: it logs
every call and can drop the "connection" (rc 255, a --files-from fetch cut off half way). Never touches
tunnel-bear or real backups.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
from clarity_server import backups, db  # noqa: E402

CLARITY = str(ROOT / "bin" / "clarity")
FAKE = ROOT / ".den" / "checks" / "fake_rsync"
REAL = shutil.which("rsync")


def need(ok, msg):
    if not ok:
        print(f"FAIL: {msg}")
        sys.exit(1)


need(REAL and "fake_rsync" not in REAL, "a real rsync is needed on PATH")
home = Path(tempfile.mkdtemp(prefix="clarity-bv-"))
remote = home / "remote"
dbp, data, local = home / "clarity.db", home / "data", home / "local"
log, state = home / "rsync.log", home / "drops"
env = dict(os.environ, CLARITY_DB=str(dbp), CLARITY_DATA=str(data), CLARITY_BACKUP_DIR=str(local),
           CLARITY_BACKUP_REMOTE=f"{remote}/", CLARITY_BACKUP_BACKOFF="0", CLARITY_BACKUP_RETRIES="3",
           PATH=f"{FAKE}:{os.environ['PATH']}", FAKE_RSYNC_REAL=REAL, FAKE_RSYNC_LOG=str(log),
           FAKE_RSYNC_STATE=str(state))
env.pop("CLARITY_STORE_DB", None)
db.init(str(dbp))
shas = []


def add_blob(rows):
    p = home / "blob.sqlite"
    p.unlink(missing_ok=True)
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE t (v)")
    c.executemany("INSERT INTO t VALUES (?)", [(f"row {len(shas)} {i} " + "x" * 200,) for i in range(rows)])
    c.commit()
    c.close()
    raw = p.read_bytes()
    con = db.connect(str(dbp))
    backups.store(con, str(data), raw, hashlib.sha256(raw).hexdigest(), "phone", time.time())
    con.close()
    shas.append(hashlib.sha256(raw).hexdigest())


def clarity(*args, drops=0, match=""):
    state.write_text(str(drops))
    log.write_text("")
    r = subprocess.run([CLARITY, "backup", *args], env=dict(env, FAKE_RSYNC_MATCH=match),
                       capture_output=True, text=True, timeout=300)
    return r, log.read_text().splitlines()


def fetched_files(calls):
    """The bulk fetches of stored backups among this run's rsync calls."""
    return [c for c in calls if "--files-from=" in c]


def tree():
    return sorted((str(p.relative_to(remote)), p.stat().st_size, p.stat().st_mtime_ns)
                  for p in remote.rglob("*") if p.is_file())


def field(out, key):
    for w in out.split():
        if w.startswith(key + "="):
            return w.split("=", 1)[1]
    return None


def ok(r, what):
    need(r.returncode == 0, f"{what}: rc {r.returncode}\n{r.stdout}\n{r.stderr}")
    return r.stdout


def refused(r, what, want, never=()):
    need(r.returncode != 0, f"{what}: passed but should fail\n{r.stdout}")
    for w in want:
        need(w in r.stderr, f"{what}: stderr lacks {w!r}: {r.stderr.strip()}")
    for w in never:
        need(w not in r.stderr, f"{what}: stderr must not say {w!r}: {r.stderr.strip()}")
    print(f"{what}: refused ok")


for n in (5, 9, 14, 20, 30, 41):
    add_blob(n)
ok(clarity("run")[0], "backup run")
before = tree()

# 1. first verify fetches and hashes every stored backup; the second fetches none of them
r, calls = clarity("verify")
out = ok(r, "first verify")
need(field(out, "remote_backups") == "6" and field(out, "fetched_backups") == "6", f"first verify: {out}")
need(len(fetched_files(calls)) == 1, f"first verify: one bulk fetch expected, calls {calls}")
ledger = json.loads((local / "verify-ledger.json").read_text())
need(len(ledger[f"{remote}/"]["verified"]) == 6, f"ledger after first verify: {ledger}")
r, calls = clarity("verify")
out = ok(r, "second verify")
need(field(out, "remote_backups") == "6" and field(out, "fetched_backups") == "0", f"second verify: {out}")
need(not fetched_files(calls), f"second verify fetched stored backups again: {calls}")
need(sum("--list-only" in c and c.rstrip("/").endswith("backups") for c in calls) == 1,
     f"second verify: one listing of backups/ expected: {calls}")
need(field(out, "full_rehash") == "no", f"second verify must not be a full re-hash: {out}")
print("second verify fetches no verified backup: ok")

# a new backup: only it is fetched
add_blob(7)
ok(clarity("run")[0], "backup run 2")
out = ok(clarity("verify")[0], "verify after a new backup")
need(field(out, "remote_backups") == "7" and field(out, "fetched_backups") == "1", f"new backup only: {out}")
before = tree()
print("only the new backup is fetched: ok")

# 2. dropped connections are retried and then succeed (push, listing, mid-way fetch)
r, calls = clarity("run", drops=2)
ok(r, "backup run with 2 drops")
need(len(calls) >= 5, f"push retried: {calls}")
before = tree()
r, calls = clarity("verify", drops=2, match="--list-only")
out = ok(r, "verify with 2 dropped listings")
need(sum("--list-only" in c for c in calls) >= 4, f"listing retried: {calls}")
r, calls = clarity("verify", "--full", drops=1, match="--files-from")
out = ok(r, "full verify with a fetch cut off half way")
need(len(fetched_files(calls)) == 2 and field(out, "fetched_backups") == "7", f"fetch retried once: {out} {calls}")
print("dropped link retried, then ok: ok")

# 3. a persistent drop says the link dropped, never "missing"
LINKMSG, WRONGMSG = "link to tunnel-bear dropped", "off-box copy wrong or missing"
refused(clarity("verify", "--full", drops=99, match="--files-from")[0], "verify, fetch link down",
        [LINKMSG], ["missing", WRONGMSG])
refused(clarity("verify", drops=99, match="--list-only")[0], "verify, listing link down", [LINKMSG], ["missing", WRONGMSG])
refused(clarity("run", drops=99)[0], "run, push link down", [LINKMSG])
# the 2026-12-12 10:50 case: no ledger yet (first verify of this remote), bulk fetch cut off for good
saved = local / "verify-ledger.json.saved"
shutil.copy(local / "verify-ledger.json", saved)
(local / "verify-ledger.json").unlink()
refused(clarity("verify", drops=99, match="--files-from")[0], "fresh ledger, bulk fetch link down",
        [LINKMSG], ["missing", WRONGMSG])
shutil.copy(saved, local / "verify-ledger.json")
need(tree() == before, "verify wrote to the remote")

# 4. an absent or corrupted remote file is still caught, even through a flaky link
victim, other = remote / "backups" / f"{shas[0]}.sqlite", remote / "backups" / f"{shas[1]}.sqlite"
keep = home / "keep"
keep.mkdir()
shutil.copy2(victim, keep / victim.name)
shutil.copy2(other, keep / other.name)
victim.unlink()
refused(clarity("verify", drops=1, match="--list-only")[0], "absent verified file", [WRONGMSG, f"{shas[0]}.sqlite missing"])
other.write_bytes(b"tampered")
refused(clarity("verify")[0], "corrupted verified file (size differs)", [WRONGMSG, "does not hash"])
shutil.copy2(keep / victim.name, victim)
shutil.copy2(keep / other.name, other)
out = ok(clarity("verify")[0], "verify after restoring both")
need(field(out, "fetched_backups") == "1", f"the file that failed its hash is fetched again: {out}")
raw = bytearray((keep / other.name).read_bytes())
raw[-1] ^= 0xFF
other.write_bytes(bytes(raw))
# 5. a same-size corruption of an already verified file is only visible to the full re-hash
out = ok(clarity("verify")[0], "hourly verify (same size, already verified)")
need(field(out, "fetched_backups") == "0", f"hourly verify fetched: {out}")
refused(clarity("verify", "--full")[0], "--full on a same-size corruption", [WRONGMSG, f"{shas[1]}.sqlite does not hash"])
shutil.copy2(keep / other.name, other)
need(tree() == before, "remote not restored")
out = ok(clarity("verify", "--full")[0], "--full on a good remote")
need(field(out, "full_rehash") == "forced" and field(out, "fetched_backups") == "7", f"--full: {out}")
# weekly: a last full re-hash 8 days ago makes the next hourly verify a full one
led = json.loads((local / "verify-ledger.json").read_text())
need(led[f"{remote}/"]["full_at"] > time.time() - 60, f"--full did not record full_at: {led}")
led[f"{remote}/"]["full_at"] = time.time() - 8 * 86400
(local / "verify-ledger.json").write_text(json.dumps(led))
out = ok(clarity("verify")[0], "verify a week after the last full re-hash")
need(field(out, "full_rehash") == "weekly" and field(out, "fetched_backups") == "7", f"weekly: {out}")
out = ok(clarity("verify")[0], "verify after the weekly re-hash")
need(field(out, "full_rehash") == "no" and field(out, "fetched_backups") == "0", f"after weekly: {out}")
need(tree() == before, "verify wrote to the remote")
print("full re-hash (--full and weekly): ok")
shutil.rmtree(home)
print("backup-verify python: ok")
