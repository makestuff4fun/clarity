"""Acceptance: clarity/sync-server, Cashew's own sync against the clarity-store at /api/v2/sync/.

Hermetic: a temp home, made-up schema-48 databases (no real backup or phone database is read), the real
app under uvicorn on a free loopback port. Two fake phones A and B sync through the store as Cashew's
_syncData would: upload "sync-<clientID>.sqlite", list, download the store's "sync-store.sqlite".

    server/.venv/bin/python .den/checks/check_sync_server.py
"""
import json
import shutil
import socket
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
from server_common import SERVER, Server, error_shape, fail, http, need, need_server_package, tmpdir  # noqa: E402

sys.path.insert(0, str(SERVER))
need_server_package()
need((SERVER / "clarity_server" / "sync_api.py").is_file(), "server/clarity_server/sync_api.py missing (the sync routes)")
from clarity_server import devices, store  # noqa: E402

need("sync" in devices.SCOPES, f"devices.SCOPES must include sync, got {devices.SCOPES}")

SH = ZoneInfo("Asia/Shanghai")
T0 = int(datetime(2026, 1, 1, tzinfo=SH).timestamp())
NOW = int(time.time())


def make_db(path: Path, version=48) -> Path:
    """Invented records: 2 wallets, 3 categories, 6 transactions, all stamped T0."""
    c = sqlite3.connect(path)
    c.executescript(store.V48_DDL)
    c.executemany('INSERT INTO wallets (wallet_pk, name, date_created, date_time_modified, "order", currency) '
                  'VALUES (?,?,?,?,?,?)', [("0", "Cash", T0, T0, 0, "cny"), ("w-card", "Card", T0, T0, 1, "cny")])
    c.executemany('INSERT INTO categories (category_pk, name, date_created, date_time_modified, "order", income) '
                  'VALUES (?,?,?,?,?,?)', [("1", "Food", T0, T0, 0, 0), ("2", "Transport", T0, T0, 1, 0),
                                           ("7", "Salary", T0, T0, 2, 1)])
    rows = [("t1", "Lunch", -30.0, "1", "0"), ("t2", "Coffee", -18.5, "1", "w-card"),
            ("t3", "Salary", 10000.0, "7", "w-card"), ("t4", "Bus", -2.0, "2", "0"),
            ("t5", "Dinner", -80.0, "1", "w-card"), ("t6", "Taxi", -45.0, "2", "0")]
    c.executemany("INSERT INTO transactions (transaction_pk, name, amount, category_fk, wallet_fk, date_created, "
                  "paid, note, date_time_modified, income, period_length, reoccurrence, skip_paid) "
                  "VALUES (?,?,?,?,?,?,1,'',?,?,1,3,0)",
                  [(pk, n, a, cf, w, T0 + 86400 * (i + 300), T0, int(a > 0)) for i, (pk, n, a, cf, w) in enumerate(rows)])
    c.execute(f"PRAGMA user_version={version}")
    c.commit()
    c.close()
    return path


def phone_db(home: Path, name: str, sql: list[tuple]) -> bytes:
    p = make_db(home / f"{name}.sqlite")
    c = sqlite3.connect(p)
    for q, args in sql:
        c.execute(q, args)
    c.commit()
    c.close()
    return p.read_bytes()


def snapshot(raw: bytes, home: Path, tag: str) -> sqlite3.Connection:
    p = home / f"snap-{tag}.sqlite"
    p.write_bytes(raw)
    c = sqlite3.connect(p)
    c.row_factory = sqlite3.Row
    return c


def tx_row(c, pk):
    return c.execute("SELECT * FROM transactions WHERE transaction_pk=?", (pk,)).fetchone()


def raw_post(port: int, path: str, token: str, headers: dict, body: bytes = b"", chunks=None) -> int:
    """A POST over a bare socket (so a huge Content-Length need not be sent); -> the status line's code."""
    s = socket.create_connection(("127.0.0.1", port), timeout=30)
    try:
        h = {"Host": f"127.0.0.1:{port}", "Authorization": f"Bearer {token}",
             "Content-Type": "application/octet-stream", **headers}
        s.sendall((f"POST {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode())
        try:
            if chunks is not None:
                for ch in chunks:
                    s.sendall(f"{len(ch):x}\r\n".encode() + ch + b"\r\n")
                s.sendall(b"0\r\n\r\n")
            elif body:
                s.sendall(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the server answered early and closed; read what it said
        buf = b""
        while b"\r\n" not in buf:
            got = s.recv(4096)
            if not got:
                break
            buf += got
        return int(buf.split(b" ", 2)[1]) if buf.startswith(b"HTTP/") else -1
    finally:
        s.close()


def main():
    home = tmpdir("clarity-sync-check-")
    seed_src = make_db(home / "seed-source.sqlite")
    with Server(home=home / "srv") as srv:
        b = srv.base

        # ---- scope and grant -------------------------------------------------------------------
        srv.cli("store", "seed", "--from", str(seed_src))
        tok_a, tok_b = srv.pair("phone-a"), srv.pair("phone-b")
        st, body = http("GET", b + "/api/v2/sync/files", token=tok_a)
        need(st == 403 and error_shape(body) and body["error"]["code"] == "missing_scope",
             f"a backup-only phone must get 403 missing_scope on sync, got {st} {body}")
        st, _ = http("GET", b + "/api/v2/sync/files")
        need(st == 401, f"no token must be 401, got {st}")
        r = srv.cli("device", "grant", "phone-a", "sync")
        need("sync" in r.stdout and "backup" in r.stdout, f"grant must print the scopes now: {r.stdout!r}")
        srv.cli("device", "grant", "phone-b", "sync", "store")
        listed = {d["name"]: d["scopes"] for d in json.loads(srv.cli("device", "list", "--json").stdout)}
        need(listed["phone-a"] == ["backup", "sync"], f"phone-a scopes: {listed['phone-a']}")
        need(listed["phone-b"] == ["backup", "store", "sync"], f"phone-b scopes: {listed['phone-b']}")
        srv.cli("device", "ungrant", "phone-b", "store")
        listed = {d["name"]: d["scopes"] for d in json.loads(srv.cli("device", "list", "--json").stdout)}
        need(listed["phone-b"] == ["backup", "sync"], f"ungrant: phone-b scopes {listed['phone-b']}")
        need(srv.cli("device", "grant", "phone-a", "nope", check=False).returncode != 0, "an unknown scope must fail")
        need(srv.cli("device", "grant", "nobody", "sync", check=False).returncode == 1, "an unknown device must fail")
        st, body = http("GET", b + "/api/v2/sync/files", token=tok_a)
        need(st == 200, f"after grant (no re-pair) files must be 200, got {st} {body}")
        print("scope + grant: ok")

        den_code = json.loads(srv.cli("device", "pair", "den", "--scopes", "store,store-edit", "--json").stdout)["code"]
        st, body = http("POST", b + "/api/v1/pair", {"code": den_code, "name": "den", "platform": "x", "app_version": "1"})
        need(st == 200, f"pair den: {st} {body}")
        tok_den = body["token"]

        # ---- A uploads; the store merges ------------------------------------------------------
        name_a = "sync-SM_A1-1733900000000.sqlite"
        raw_a = phone_db(home, "phone-a", [
            ("INSERT INTO transactions (transaction_pk, name, amount, category_fk, wallet_fk, date_created, paid, "
             "note, date_time_modified, income, period_length, reoccurrence, skip_paid) "
             "VALUES ('tA','Made on A',-12.0,'1','0',?,1,'',?,0,1,3,0)", (NOW - 3600, NOW - 60)),
            ("UPDATE transactions SET date_time_modified=?, name='Gone' WHERE transaction_pk='t3'", (NOW - 120,)),
            ("DELETE FROM transactions WHERE transaction_pk='t3'", ()),
            ("INSERT INTO delete_logs (delete_log_pk, entry_pk, type, date_time_modified) VALUES ('dl-a','t3',4,?)",
             (NOW - 50,)),
        ])
        before = int(time.time() * 1000)
        st, up = http("POST", b + "/api/v2/sync/upload?name=" + name_a, token=tok_a, raw=raw_a)
        need(st == 200, f"A's upload: {st} {up}")
        need(set(up) >= {"id", "name", "modified", "bytes", "merged", "conflicts"}, f"upload answer keys: {up}")
        need(up["name"] == name_a and up["bytes"] == len(raw_a) and isinstance(up["modified"], int)
             and up["modified"] >= before - 5, f"upload answer: {up}")
        need(up["merged"].get("transactions") == 1 and up["conflicts"] == 0, f"A merged tA only: {up}")
        st, got = http("GET", b + "/api/v2/store/transaction/tA", token=tok_den)
        need(st == 200 and got["transaction"]["name"] == "Made on A", f"tA in the store: {st} {got}")
        st, got = http("GET", b + "/api/v2/store/transaction/t3", token=tok_den)
        need(st == 404, f"A's DeleteLog must delete t3 in the store: {st} {got}")
        print("A uploads, store merges (row + DeleteLog): ok")

        # ---- B lists and downloads the store's snapshot ---------------------------------------
        st, files = http("GET", b + "/api/v2/sync/files", token=tok_b)
        need(st == 200 and isinstance(files, list), f"files: {st} {files}")
        need([f["name"] for f in files] == ["sync-store.sqlite"] and files[0]["id"] == "store",
             f"B must see exactly the store's snapshot: {files}")
        f0 = files[0]
        need(set(f0) == {"id", "name", "modified", "bytes"} and isinstance(f0["modified"], int)
             and f0["modified"] >= before - 5, f"store file entry: {f0}")
        st, raw = http("GET", b + "/api/v2/sync/file/store", token=tok_b, binary=True)
        need(st == 200 and raw[:16] == b"SQLite format 3\x00", f"download store: {st}")
        c = snapshot(raw, home, "1")
        need(c.execute("PRAGMA user_version").fetchone()[0] == 48, "the snapshot must be schema 48")
        need(not c.execute("SELECT name FROM sqlite_master WHERE name LIKE 'store%'").fetchall(),
             "the snapshot must not hold the store's own tables")
        need(tx_row(c, "tA") is not None and tx_row(c, "tA")["name"] == "Made on A", "B must see A's row tA")
        need(tx_row(c, "t3") is None and c.execute("SELECT 1 FROM delete_logs WHERE entry_pk='t3' AND type=4")
             .fetchone(), "A's delete must reach B as a DeleteLog")
        c.close()
        st, files2 = http("GET", b + "/api/v2/sync/files", token=tok_b)
        need(files2[0]["modified"] == f0["modified"], "modified must not move without a change")
        print("B lists + downloads, sees A's row and delete: ok")

        # ---- an edit and a delete through /api/v2/store reach the snapshot ---------------------
        st, cur = http("GET", b + "/api/v2/store/transaction/tA", token=tok_den)
        time.sleep(0.01)
        st, ed = http("POST", b + "/api/v2/store/transaction/tA/edit",
                      {"seen": cur["transaction"]["dateTimeModified"], "set": {"name": "Fixed at desk"}}, token=tok_den)
        need(st == 200, f"edit via store API: {st} {ed}")
        st, cur2 = http("GET", b + "/api/v2/store/transaction/t2", token=tok_den)
        st, de = http("DELETE", b + f"/api/v2/store/transaction/t2?seen={cur2['transaction']['dateTimeModified']}",
                      token=tok_den)
        need(st == 200, f"delete via store API: {st} {de}")
        st, files3 = http("GET", b + "/api/v2/sync/files", token=tok_b)
        need(files3[0]["modified"] > f0["modified"], f"modified must move after an edit: {f0} -> {files3[0]}")
        st, raw = http("GET", b + "/api/v2/sync/file/store", token=tok_b, binary=True)
        c = snapshot(raw, home, "2")
        need(tx_row(c, "tA")["name"] == "Fixed at desk", "the store edit must reach the published snapshot")
        need(tx_row(c, "tA")["date_time_modified"] >= f0["modified"] // 1000,
             "the edited row must be new enough for Cashew's dtm >= lastSynced filter")
        dl = c.execute("SELECT * FROM delete_logs WHERE entry_pk='t2'").fetchone()
        need(tx_row(c, "t2") is None and dl is not None and dl["type"] == 4
             and dl["date_time_modified"] >= f0["modified"] // 1000,
             "a store delete must travel as a DeleteLog new enough for the phone to take")
        c.close()
        print("store edit + delete reach the snapshot: ok")

        # ---- newer-wins conflicts ------------------------------------------------------------
        st, cur = http("GET", b + "/api/v2/store/transaction/t4", token=tok_den)
        st, _ = http("POST", b + "/api/v2/store/transaction/t4/edit",
                     {"seen": cur["transaction"]["dateTimeModified"], "set": {"name": "Bus (den)"}}, token=tok_den)
        need(st == 200, "den edit of t4")
        st, cur = http("GET", b + "/api/v2/store/transaction/t5", token=tok_den)
        st, _ = http("POST", b + "/api/v2/store/transaction/t5/edit",
                     {"seen": cur["transaction"]["dateTimeModified"], "set": {"name": "Dinner (den)"}}, token=tok_den)
        den_t5 = int(time.time())
        name_b = "sync-PIXEL_B-1733900000001.sqlite"
        raw_b = phone_db(home, "phone-b", [
            ("UPDATE transactions SET name='Bus (B, newer)', date_time_modified=? WHERE transaction_pk='t4'", (NOW + 600,)),
            ("UPDATE transactions SET name='Dinner (B, older)', date_time_modified=? WHERE transaction_pk='t5'",
             (den_t5 - 1000,)),
        ])
        st, up_b = http("POST", b + "/api/v2/sync/upload?name=" + name_b, token=tok_b, raw=raw_b)
        need(st == 200 and up_b["conflicts"] == 2, f"B's upload must record 2 conflicts: {st} {up_b}")
        need(up_b["id"] != up["id"], "each device has its own file id")
        st, t4 = http("GET", b + "/api/v2/store/transaction/t4", token=tok_den)
        st, t5 = http("GET", b + "/api/v2/store/transaction/t5", token=tok_den)
        need(t4["transaction"]["name"] == "Bus (B, newer)", f"newer (B) must win t4: {t4}")
        need(t5["transaction"]["name"] == "Dinner (den)", f"newer (den) must win t5: {t5}")
        for gone in ("t2", "t3"):  # B still holds them (older than their DeleteLogs): they stay deleted
            st, _ = http("GET", b + f"/api/v2/store/transaction/{gone}", token=tok_den)
            need(st == 404, f"B's stale copy must not bring back deleted {gone}: {st}")
        st, cf = http("GET", b + "/api/v2/store/conflicts", token=tok_den)
        by_pk = {x["pk"]: x for x in cf["conflicts"]}
        need("t4" in by_pk and by_pk["t4"]["lost"]["name"] == "Bus (den)" and by_pk["t4"]["wonFrom"] == "phone-b",
             f"t4 conflict: {by_pk.get('t4')}")
        need("t5" in by_pk and by_pk["t5"]["lost"]["name"] == "Dinner (B, older)" and by_pk["t5"]["lostFrom"] == "phone-b",
             f"t5 conflict: {by_pk.get('t5')}")
        st, h = http("GET", b + "/api/v2/store/health", token=tok_den)
        need(set(h["lastSync"]) >= {"phone-a", "phone-b"}, f"last-synced kept per device: {h}")
        print("newer-wins conflicts recorded both ways: ok")

        # ---- refusals: schema, name, not SQLite, the 64 MiB cap ------------------------------
        seq0 = h["seq"]
        old = make_db(home / "old47.sqlite", version=47)
        c = sqlite3.connect(old)
        c.execute("UPDATE transactions SET name='from 47', date_time_modified=? WHERE transaction_pk='t1'", (NOW + 900,))
        c.commit()
        c.close()
        st, body = http("POST", b + "/api/v2/sync/upload?name=" + name_b, token=tok_b, raw=old.read_bytes())
        need(st == 409 and error_shape(body) and body["error"]["code"] == "schema_mismatch",
             f"a schema-47 upload must be 409 schema_mismatch: {st} {body}")
        st, t1 = http("GET", b + "/api/v2/store/transaction/t1", token=tok_den)
        st, h2 = http("GET", b + "/api/v2/store/health", token=tok_den)
        need(t1["transaction"]["name"] == "Lunch" and h2["seq"] == seq0, "nothing may merge from a schema-47 upload")
        st, raw = http("GET", b + f"/api/v2/sync/file/{up_b['id']}", token=tok_b, binary=True)
        need(st == 200 and raw == raw_b, "a refused upload must not replace the device's latest sync file")
        st, up_b2 = http("POST", b + "/api/v2/sync/upload?name=" + name_b, token=tok_b, raw=raw_b)
        need(st == 200, f"a schema-48 upload from the same device clears the mismatch: {st} {up_b2}")
        for bad in ("backup.sqlite", "sync-store.sqlite", "sync-a/b.sqlite", "sync-x.db"):
            st, body = http("POST", b + "/api/v2/sync/upload?name=" + bad, token=tok_b, raw=raw_b)
            need(st == 400, f"name {bad!r} must be 400, got {st} {body}")
        st, body = http("POST", b + "/api/v2/sync/upload?name=" + name_b, token=tok_b, raw=b"not a database" * 100)
        need(st == 400 and error_shape(body), f"a non-SQLite body must be 400: {st} {body}")
        st, body = http("GET", b + "/api/v2/sync/file/nope", token=tok_b)
        need(st == 404, f"unknown file id must be 404: {st}")
        cap = 64 * 1024 * 1024
        code = raw_post(srv.port, "/api/v2/sync/upload?name=" + name_b, tok_b, {"Content-Length": str(cap + 1)})
        need(code == 413, f"a declared 64 MiB + 1 body must be 413, got {code}")
        mib = b"\0" * (1024 * 1024)
        code = raw_post(srv.port, "/api/v2/sync/upload?name=" + name_b, tok_b, {"Transfer-Encoding": "chunked"},
                        chunks=[mib] * 64 + [b"\0"])
        need(code == 413, f"a streamed 64 MiB + 1 body must be 413, got {code}")
        st, h3 = http("GET", b + "/api/v2/store/health", token=tok_den)
        need(h3["ok"] is True, f"the store must be healthy after the refusals: {h3}")
        print("refusals (schema 47, names, not SQLite, 64 MiB cap): ok")
    shutil.rmtree(home, ignore_errors=True)
    print("sync-server: ok")


if __name__ == "__main__":
    main()
