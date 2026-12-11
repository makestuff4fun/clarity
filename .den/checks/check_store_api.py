"""Acceptance: clarity/store-api, the clarity-store over HTTP at /api/v2/store/ (docs/store-api.md).

Hermetic: a temp home, a made-up schema-48 database seeded with `clarity store seed`, the real app under
uvicorn on a free loopback port. Every route in the pin is called with a store+store-edit token, a
store-only token and no token; every answer must validate against server/clarity_server/store_schema.json
and carry Cache-Control: no-store; every error code in the pin's table is hit at least once.

    server/.venv/bin/python .den/checks/check_store_api.py
"""
import json
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
from server_common import ROOT, SERVER, Server, fail, need, need_server_package, tmpdir  # noqa: E402

sys.path.insert(0, str(SERVER))
import jsonschema  # noqa: E402

need_server_package()
API = SERVER / "clarity_server" / "store_api.py"
SCHEMA_FILE = SERVER / "clarity_server" / "store_schema.json"
need(API.is_file(), f"{API.relative_to(ROOT)} missing (the store's HTTP routes)")
need(SCHEMA_FILE.is_file(), f"{SCHEMA_FILE.relative_to(ROOT)} missing (the answers' JSON Schema)")
SCHEMA = json.loads(SCHEMA_FILE.read_text())
jsonschema.Draft202012Validator.check_schema(SCHEMA)
src = API.read_text()
need("time.sleep" not in src and "asyncio.sleep" not in src, "store_api.py must not poll (time.sleep / asyncio.sleep)")

from clarity_server import store  # noqa: E402  (only for V48_DDL and a phone snapshot's merge)

SH = ZoneInfo("Asia/Shanghai")
T0 = int(datetime(2026, 1, 1, tzinfo=SH).timestamp())


def at(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=SH).timestamp())


def make_db(path: Path, mutate=None) -> Path:
    """Made-up money records in a schema-48 file: 3 wallets, 6 categories, 6 transactions."""
    c = sqlite3.connect(path)
    c.executescript(store.V48_DDL)
    c.executemany('INSERT INTO wallets (wallet_pk, name, date_created, date_time_modified, "order", currency) '
                  'VALUES (?,?,?,?,?,?)', [("0", "Cash", T0, T0, 0, "cny"), ("w-card", "Card", T0, T0, 1, "cny"),
                                           ("w-usd", "USD Card", T0, T0, 2, "usd")])
    cats = [("1", "Food", None, 0), ("1a", "Coffee", "1", 0), ("2", "Transport", None, 0),
            ("3", "Shopping", None, 0), ("7", "Salary", None, 1), ("9", "Unused", None, 0)]
    c.executemany('INSERT INTO categories (category_pk, name, date_created, date_time_modified, "order", income, '
                  'main_category_pk) VALUES (?,?,?,?,?,?,?)',
                  [(pk, n, T0, T0, i, inc, m) for i, (pk, n, m, inc) in enumerate(cats)])
    c.execute('INSERT INTO objectives (objective_pk, name, amount, "order", date_created) VALUES (?,?,?,?,?)',
              ("o1", "Trip", 1000.0, 0, T0))
    c.execute('INSERT INTO budgets (budget_pk, name, amount, start_date, end_date, period_length, date_created, '
              '"order") VALUES (?,?,?,?,?,?,?,?)', ("b1", "Monthly", 3000.0, T0, T0, 1, T0, 0))
    rows = [("t1", "Lunch", -30.0, "1", None, "0", "2026-11-03 12:10", 1, ""),
            ("t2", "Coffee", -18.5, "1", "1a", "w-card", "2026-11-04 09:00", 1, ""),
            ("t3", "Salary", 10000.0, "7", None, "w-card", "2026-11-05 10:00", 1, ""),
            ("t4", "Book", -12.25, "3", None, "w-usd", "2026-11-06 20:00", 1, "paperback"),
            ("t5", "Rent due", -3000.0, "3", None, "w-card", "2026-11-20 08:00", 0, ""),
            ("t6", "Taxi", -45.0, "2", None, "0", "2026-10-30 23:30", 1, "")]
    c.executemany("INSERT INTO transactions (transaction_pk, name, amount, category_fk, sub_category_fk, wallet_fk, "
                  "date_created, paid, note, date_time_modified, income, period_length, reoccurrence, skip_paid) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,1,3,0)",
                  [(pk, n, a, cf, sc, w, at(d), p, note, T0, int(a > 0)) for pk, n, a, cf, sc, w, d, p, note in rows])
    if mutate:
        mutate(c)
    c.execute("PRAGMA user_version=48")
    c.commit()
    c.close()
    return path


# ---- HTTP ---------------------------------------------------------------------------------------------
ROUTE_OF = {}          # (method, path template) -> $defs name, from x-routes
for k, v in SCHEMA["x-routes"].items():
    m, p = k.split(" ", 1)
    ROUTE_OF[(m, p.split("?")[0])] = v
codes_seen = set()
routes_seen = set()
BASE = None


def validate(defn, body, what):
    try:
        jsonschema.validate(body, {**SCHEMA, "$ref": f"#/$defs/{defn}"})
    except jsonschema.ValidationError as e:
        fail(f"{what}: answer does not validate against $defs/{defn}: {e.message}\n{json.dumps(body)[:1500]}")


def call(method, path, tmpl, *, token=None, body=None, raw=None, actor=None, expect=None, timeout=40):
    """One call to /api/v2/store/<path>. tmpl is the pin's route name (x-routes key without method)."""
    h = {"Accept": "application/json"}
    data = None
    if raw is not None:
        data, h["Content-Type"] = raw, "application/json"
    elif body is not None:
        data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
    if token:
        h["Authorization"] = f"Bearer {token}"
    if actor is not None:
        h["X-Clarity-Actor"] = actor
    req = urllib.request.Request(f"{BASE}/api/v2/store/{path}", data=data, method=method, headers=h)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            st, payload, hd = r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        st, payload, hd = e.code, e.read(), e.headers
    what = f"{method} {path}"
    need(hd.get("Cache-Control") == "no-store", f"{what}: Cache-Control is {hd.get('Cache-Control')!r}, not no-store")
    try:
        out = json.loads(payload)
    except ValueError:
        fail(f"{what}: answer is not JSON: {payload[:300]!r}")
    if st < 300:
        defn = ROUTE_OF.get((method, tmpl))
        need(defn, f"no x-routes entry for {method} {tmpl}")
        validate(defn, out, what)
        routes_seen.add((method, tmpl))
    else:
        code = out.get("error", {}).get("code") if isinstance(out, dict) else None
        codes_seen.add((st, code))
        validate("errorWithCurrent" if code in ("stale", "exists") else "errorInUse" if code == "in_use" else "error",
                 out, what)
    if expect is not None:
        exp_st, exp_code = expect if isinstance(expect, tuple) else (expect, None)
        got_code = out.get("error", {}).get("code") if st >= 300 else None
        need(st == exp_st and (exp_code is None or got_code == exp_code),
             f"{what}: expected {exp_st} {exp_code or ''}, got {st} {json.dumps(out)[:600]}")
    return st, out


def pair(srv, name, scopes):
    out = json.loads(srv.cli("device", "pair", name, "--scopes", scopes, "--json").stdout)
    req = urllib.request.Request(srv.base + "/api/v1/pair", method="POST", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"code": out["code"], "name": name, "platform": "den",
                                                  "app_version": "check"}).encode())
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
        got = json.loads(r.read())
    need(got["scopes"] == scopes.split(","), f"pair {name}: scopes {got['scopes']}, wanted {scopes}")
    return got["token"]


def meta(db, sql, args=()):
    c = sqlite3.connect(db, timeout=30)
    c.execute(sql, args)
    c.commit()
    c.close()


# ---- the run ------------------------------------------------------------------------------------------
home = tmpdir("clarity-store-api-")
store_db = home / "store.db"
seed_src = make_db(home / "seed.sqlite")
srv = Server(home, extra_env={"CLARITY_STORE_DB": str(store_db), "CLARITY_TZ": "Asia/Shanghai"})
with srv:
    BASE = srv.base
    FULL = pair(srv, "den", "store,store-edit")
    READ = pair(srv, "reader", "store")
    BACKUP = pair(srv, "phone", "backup")

    # -- not seeded yet: no store.db at all
    need(not store_db.exists(), "the server made store.db before anything was seeded")
    st, h = call("GET", "health", "health", token=READ, expect=200)
    need(h["ok"] is False and h["schema"] == 48 and h["seededAt"] is None, f"unseeded health: {h}")
    call("GET", "transactions", "transactions", token=READ, expect=(503, "store_not_seeded"))
    call("GET", "changes?since=0", "changes", token=READ, expect=(503, "store_not_seeded"))
    call("POST", "transactions/add", "transactions/add", token=FULL, body={"name": "x"}, expect=(503, "store_not_seeded"))
    need(not store_db.exists(), "a refused call made store.db")

    srv.cli("store", "seed", "--from", str(seed_src))
    need(store_db.is_file(), "clarity store seed did not make CLARITY_STORE_DB")

    # -- auth: no token, a bad token, a backup-only token, store-only on writes
    ROUTES = [("GET", "health", "health"), ("GET", "transactions", "transactions"),
              ("GET", "transaction/t1", "transaction/{pk}"), ("POST", "transactions/add", "transactions/add"),
              ("POST", "transaction/t1/edit", "transaction/{pk}/edit"),
              ("DELETE", "transaction/t1?seen=1", "transaction/{pk}"), ("GET", "month/2026-11", "month/{YYYY-MM}"),
              ("GET", "categories", "categories"), ("POST", "categories/add", "categories/add"),
              ("POST", "category/1/edit", "category/{pk}/edit"), ("DELETE", "category/1?seen=1", "category/{pk}"),
              ("GET", "wallets", "wallets"), ("GET", "budgets", "budgets"), ("GET", "objectives", "objectives"),
              ("GET", "conflicts", "conflicts"), ("POST", "conflict/1/restore", "conflict/{id}/restore"),
              ("GET", "changes?since=0", "changes")]
    for m, p, t in ROUTES:
        b = {} if m == "POST" else None
        call(m, p, t, body=b, expect=(401, "unauthorized"))
        call(m, p, t, token=BACKUP, body=b, expect=(403, "missing_scope"))
        if m == "GET":
            call(m, p, t, token=READ, expect=200)
        else:
            call(m, p, t, token=READ, body=b, expect=(403, "missing_scope"))
    call("GET", "health", "health", token="not-a-real-token", expect=(401, "unauthorized"))

    # -- reads with the full token
    st, h = call("GET", "health", "health", token=FULL, expect=200)
    need(h["ok"] is True and isinstance(h["seededAt"], int), f"seeded health: {h}")
    st, lst = call("GET", "transactions?limit=2", "transactions", token=FULL, expect=200)
    need([t["transactionPk"] for t in lst["transactions"]] == ["t5", "t4"] and lst["next"], f"page 1: {lst}")
    st, lst2 = call("GET", f"transactions?limit=2&before={lst['next']}", "transactions", token=FULL, expect=200)
    need([t["transactionPk"] for t in lst2["transactions"]] == ["t3", "t2"], f"page 2: {lst2}")
    st, f = call("GET", "transactions?month=2026-11&wallet=w-card&category=1&q=COF", "transactions", token=FULL, expect=200)
    need([t["transactionPk"] for t in f["transactions"]] == ["t2"] and f["next"] is None, f"filters: {f}")
    call("GET", "transactions?colour=red", "transactions", token=FULL, expect=(400, "bad_query"))
    call("GET", "transactions?limit=501", "transactions", token=FULL, expect=(400, "bad_query"))
    st, t1 = call("GET", "transaction/t1", "transaction/{pk}", token=FULL, expect=200)
    t1 = t1["transaction"]
    need(t1["currency"] == "CNY" and t1["amount"] == -30.0 and t1["dateTimeModified"] == T0 * 1000, f"t1: {t1}")
    call("GET", "transaction/no_such!", "transaction/{pk}", token=FULL, expect=(400, "bad_id"))
    call("GET", f"transaction/{uuid.uuid4()}", "transaction/{pk}", token=FULL, expect=(404, "not_found"))
    st, mo = call("GET", "month/2026-11", "month/{YYYY-MM}", token=FULL, expect=200)
    cny = [x for x in mo["totals"] if x["currency"] == "CNY"][0]
    need(cny == {"currency": "CNY", "income": 10000.0, "expense": -48.5, "net": 9951.5, "count": 3}, f"month CNY: {mo}")
    call("GET", "month/2026-11?wallet=w-usd", "month/{YYYY-MM}", token=FULL, expect=200)
    call("GET", "month/2026-11?when=now", "month/{YYYY-MM}", token=FULL, expect=(400, "bad_query"))
    for p in ("categories", "wallets", "budgets", "objectives", "conflicts"):
        call("GET", p, p, token=FULL, expect=200)

    # -- writes: add (201, idempotent 200, exists), bad input, edit, stale, delete
    pk = str(uuid.uuid4())
    add = {"transactionPk": pk, "name": "Noodles", "amount": -22.0, "categoryFk": "1", "walletFk": "0",
           "dateCreated": at("2026-11-10 12:00") * 1000, "note": "made up"}
    st, a = call("POST", "transactions/add", "transactions/add", token=FULL, body=add, actor="den-desk", expect=201)
    need(a["transaction"]["transactionPk"] == pk and a["transaction"]["paid"] is True, f"add: {a}")
    call("POST", "transactions/add", "transactions/add", token=FULL, body=add, expect=200)
    call("POST", "transactions/add", "transactions/add", token=FULL, body={**add, "amount": -23.0}, expect=(409, "exists"))
    call("POST", "transactions/add", "transactions/add", token=FULL, body={**add, "transactionPk": str(uuid.uuid4()),
                                                                          "type": "upcoming"}, expect=(400, "bad_field"))
    call("POST", "transactions/add", "transactions/add", token=FULL, body={**add, "transactionPk": str(uuid.uuid4()),
                                                                          "categoryFk": "nope"}, expect=(400, "bad_ref"))
    call("POST", "transactions/add", "transactions/add", token=FULL, raw=b"{not json", expect=(400, "bad_json"))
    call("POST", "transactions/add", "transactions/add", token=FULL, raw=b"[1, 2]", expect=(400, "bad_json"))
    call("POST", "transactions/add", "transactions/add", token=FULL, body=add, actor="bad actor!", expect=(400, "bad_field"))
    big = b'{"name": "' + b"x" * (65 * 1024) + b'"}'
    call("POST", "transactions/add", "transactions/add", token=FULL, raw=big, expect=(413, "too_large"))
    call("POST", "transaction/t1/edit", "transaction/{pk}/edit", token=FULL, raw=big, expect=(413, "too_large"))

    call("POST", "transaction/t1/edit", "transaction/{pk}/edit", token=FULL, body={"seen": t1["dateTimeModified"], "set": {}},
         expect=(400, "bad_field"))
    call("POST", "transaction/t1/edit", "transaction/{pk}/edit", token=FULL,
         body={"seen": t1["dateTimeModified"], "set": {"currency": "USD"}}, expect=(400, "bad_field"))
    st, e = call("POST", "transaction/t1/edit", "transaction/{pk}/edit", token=FULL, actor="den-desk",
                 body={"seen": t1["dateTimeModified"], "set": {"name": "Lunch (edited)"}}, expect=200)
    t1e = e["transaction"]
    need(t1e["name"] == "Lunch (edited)" and t1e["dateTimeModified"] > t1["dateTimeModified"], f"edit: {e}")
    st, s = call("POST", "transaction/t1/edit", "transaction/{pk}/edit", token=FULL,
                 body={"seen": t1["dateTimeModified"], "set": {"name": "again"}}, expect=(409, "stale"))
    need(s["current"]["name"] == "Lunch (edited)", f"stale current: {s}")
    call("DELETE", f"transaction/{pk}?seen=1", "transaction/{pk}", token=FULL, expect=(409, "stale"))
    call("DELETE", f"transaction/{pk}", "transaction/{pk}", token=FULL, expect=(400, "bad_query"))
    seen = a["transaction"]["dateTimeModified"]
    call("DELETE", f"transaction/{pk}?seen={seen}", "transaction/{pk}", token=FULL, expect=200)
    call("DELETE", f"transaction/{pk}?seen={seen}", "transaction/{pk}", token=FULL, expect=(404, "not_found"))

    # -- categories
    cpk = str(uuid.uuid4())
    st, c = call("POST", "categories/add", "categories/add", token=FULL, expect=201,
                 body={"categoryPk": cpk, "name": "Snacks", "income": False, "mainCategoryPk": "1"})
    call("POST", "categories/add", "categories/add", token=FULL, expect=200,
         body={"categoryPk": cpk, "name": "Snacks", "income": False, "mainCategoryPk": "1"})
    call("POST", "categories/add", "categories/add", token=FULL, body={"name": "X", "income": False, "mainCategoryPk": "zz"},
         expect=(400, "bad_ref"))
    st, ce = call("POST", f"category/{cpk}/edit", "category/{pk}/edit", token=FULL, expect=200,
                  body={"seen": c["category"]["dateTimeModified"], "set": {"name": "Snacks & sweets", "colour": "#aa00aa"}})
    call("POST", f"category/{cpk}/edit", "category/{pk}/edit", token=FULL, expect=(409, "stale"),
         body={"seen": c["category"]["dateTimeModified"], "set": {"name": "late"}})
    st, cats = call("GET", "categories", "categories", token=FULL, expect=200)
    food = [x for x in cats["categories"] if x["categoryPk"] == "1"][0]
    st, iu = call("DELETE", f"category/1?seen={food['dateTimeModified']}", "category/{pk}", token=FULL, expect=(409, "in_use"))
    need(iu["count"] >= 3, f"in_use count: {iu}")
    call("DELETE", f"category/{cpk}?seen={ce['category']['dateTimeModified']}", "category/{pk}", token=FULL, expect=200)

    # -- a phone sync that overwrites den-desk's edit of t1: a conflict, then restore it
    phone_ts = int(time.time()) + 100

    def phone_edit(c):
        c.execute("UPDATE transactions SET name='Lunch (phone)', date_time_modified=? WHERE transaction_pk='t1'", (phone_ts,))
    snap = make_db(home / "phone.sqlite", phone_edit)
    con = store.open_store(str(store_db))
    try:
        r = store.merge(con, snap, "find-n6", last_synced_ms=0)
    finally:
        con.close()
    need(r["conflicts"] >= 1, f"the phone merge made no conflict: {r}")
    st, cf = call("GET", "conflicts?limit=1", "conflicts", token=FULL, expect=200)
    c0 = cf["conflicts"][0]
    need(c0["pk"] == "t1" and c0["lostFrom"] == "den-desk" and c0["wonFrom"] == "find-n6", f"conflict: {c0}")
    call("GET", "conflicts?since=1", "conflicts", token=FULL, expect=(400, "bad_query"))
    st, rs = call("POST", f"conflict/{c0['id']}/restore", "conflict/{id}/restore", token=FULL, actor="den-desk", expect=200)
    need(rs["row"]["name"] == "Lunch (edited)", f"restore: {rs}")
    call("POST", "conflict/999999/restore", "conflict/{id}/restore", token=FULL, expect=(404, "not_found"))
    call("POST", "conflict/x_y/restore", "conflict/{id}/restore", token=FULL, expect=(400, "bad_id"))

    # -- changes: by is the actor, the device or the phone; gone; the wait
    st, ch = call("GET", "changes?since=0", "changes", token=FULL, expect=200)
    by = {(x["table"], x["pk"]): x["by"] for x in ch["changes"]}
    need(by.get(("transactions", "t1")) == "den-desk" and by.get(("transactions", pk)) == "den"
         and by.get(("categories", cpk)) == "den", f"changes by: {ch}")
    call("GET", "changes?since=0&wait=26", "changes", token=FULL, expect=(400, "bad_query"))
    call("GET", "changes?since=0&limit=5", "changes", token=FULL, expect=(400, "bad_query"))
    meta(store_db, "INSERT OR REPLACE INTO store_meta(key, value) VALUES ('changes_floor', '3')")
    call("GET", "changes?since=1", "changes", token=FULL, expect=(410, "gone"))
    meta(store_db, "DELETE FROM store_meta WHERE key='changes_floor'")
    top = ch["seq"]

    t0 = time.monotonic()
    st, idle = call("GET", f"changes?since={top}&wait=1", "changes", token=READ, expect=200)
    need(idle["changes"] == [] and 0.9 <= time.monotonic() - t0 < 3, f"an idle wait=1 took {time.monotonic() - t0:.2f}s: {idle}")

    got = {}

    def waiter():
        s0 = time.monotonic()
        got["ans"] = call("GET", f"changes?since={top}&wait=20", "changes", token=READ)
        got["t"] = time.monotonic()
        got["waited"] = got["t"] - s0
    th = threading.Thread(target=waiter)
    th.start()
    time.sleep(0.5)
    need(th.is_alive(), f"changes?wait=20 answered at once: {got}")
    st, cur = call("GET", "transaction/t2", "transaction/{pk}", token=FULL, expect=200)
    st, e2 = call("POST", "transaction/t2/edit", "transaction/{pk}/edit", token=FULL, actor="den-app",
                  body={"seen": cur["transaction"]["dateTimeModified"], "set": {"note": "woken"}}, expect=200)
    t_edit = time.monotonic()
    th.join(5)
    need(not th.is_alive(), "the waiting changes call did not wake on an edit")
    lag = got["t"] - t_edit
    st, ans = got["ans"]
    need(st == 200 and [(x["pk"], x["by"]) for x in ans["changes"]] == [("t2", "den-app")] and ans["seq"] == e2["seq"],
         f"woken answer: {got}")
    need(lag < 1.0, f"the waiter woke {lag:.2f}s after the edit (must be within 1 s)")
    print(f"changes long-poll woke {max(lag, 0) * 1000:.0f} ms after the edit")

    # -- at most 16 waiters: the 17th is answered as wait=0
    top = ans["seq"]
    results = []
    threads = [threading.Thread(target=lambda: results.append(call("GET", f"changes?since={top}&wait=15", "changes",
                                                                   token=READ))) for _ in range(16)]
    for t in threads:
        t.start()
    time.sleep(1.0)
    need(not results, f"{len(results)} of 16 waiters answered early")
    t0 = time.monotonic()
    st, x17 = call("GET", f"changes?since={top}&wait=15", "changes", token=READ, expect=200)
    need(time.monotonic() - t0 < 1.0 and x17["changes"] == [], f"the 17th waiter took {time.monotonic() - t0:.2f}s")
    st, cur = call("GET", "transaction/t3", "transaction/{pk}", token=FULL, expect=200)
    call("POST", "transaction/t3/edit", "transaction/{pk}/edit", token=FULL,
         body={"seen": cur["transaction"]["dateTimeModified"], "set": {"note": "wake all"}}, expect=200)
    for t in threads:
        t.join(5)
    need(len(results) == 16 and all(r[0] == 200 and [c["pk"] for c in r[1]["changes"]] == ["t3"] for r in results),
         f"16 waiters after an edit: {[r[1] for r in results][:3]}")

    # -- schema_mismatch: a sync brought another schema, so edits are refused
    meta(store_db, "INSERT OR REPLACE INTO store_meta(key, value) VALUES ('schema_mismatch', '47 from find-n6')")
    call("POST", "transactions/add", "transactions/add", token=FULL, expect=(503, "schema_mismatch"),
         body={**add, "transactionPk": str(uuid.uuid4())})
    meta(store_db, "DELETE FROM store_meta WHERE key='schema_mismatch'")

# ---- coverage of the pin -------------------------------------------------------------------------------
PIN_CODES = {(400, "bad_query"), (400, "bad_id"), (400, "bad_json"), (400, "bad_field"), (400, "bad_ref"),
             (401, "unauthorized"), (403, "missing_scope"), (404, "not_found"), (409, "stale"), (409, "exists"),
             (409, "in_use"), (410, "gone"), (413, "too_large"), (503, "store_not_seeded"), (503, "schema_mismatch")}
missing = PIN_CODES - codes_seen
need(not missing, f"error codes from the pin never hit: {sorted(missing)}")
extra = {c for c in codes_seen if c not in PIN_CODES}
need(not extra, f"error codes not in the pin: {sorted(extra)}")
need(set(ROUTE_OF) == routes_seen, f"routes never answered 2xx: {sorted(set(ROUTE_OF) - routes_seen)}")
need(len(ROUTE_OF) == 17, f"x-routes has {len(ROUTE_OF)} routes, the pin has 17")
print(f"store-api: {len(routes_seen)} routes, {len(codes_seen)} error codes, schema-valid answers, no-store everywhere")
