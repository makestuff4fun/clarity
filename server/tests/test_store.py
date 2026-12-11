"""clarity-store core (store.py): seed, merge, writes, reads, publish. Fake schema-48 databases only:
every row here is invented; nothing reads a phone database or a stored backup."""
import json
import os
import sqlite3
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from clarity_server import backup, store
from clarity_server.store import SchemaMismatch, StoreError

SH = ZoneInfo("Asia/Shanghai")
T0 = int(datetime(2026, 1, 1, tzinfo=SH).timestamp())
SERVER = Path(__file__).resolve().parents[1]


def at(s: str) -> int:
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=SH).timestamp())


def tx(pk, name, amount, cat, wallet, when, *, sub=None, paid=1, dtm=T0, note=""):
    return dict(transaction_pk=pk, name=name, amount=amount, note=note, category_fk=cat, sub_category_fk=sub,
                wallet_fk=wallet, date_created=at(when), date_time_modified=dtm, income=int(amount > 0),
                period_length=1, reoccurrence=3, paid=paid, skip_paid=0)


ROWS = [
    tx("t1", "Lunch", -30.0, "1", "0", "2026-11-03 12:10"),
    tx("t2", "Coffee", -18.5, "1", "w-card", "2026-11-04 09:00", sub="1a"),
    tx("t3", "Salary", 10000.0, "7", "w-card", "2026-11-05 10:00"),
    tx("t4", "Book", -12.25, "3", "w-usd", "2026-11-06 20:00", note="paperback"),
    tx("t5", "Rent due", -3000.0, "4", "w-card", "2026-11-20 08:00", paid=0),   # unpaid: not in month view
    tx("t6", "Taxi", -45.0, "2", "0", "2026-10-30 23:30"),
    tx("t7", "Refund", 5.75, "3", "w-usd", "2026-11-30 23:59"),
]


def make_db(path: Path, rows=ROWS, user_version=48, extra=None) -> Path:
    c = sqlite3.connect(path)
    c.executescript(store.V48_DDL)
    c.executemany('INSERT INTO wallets (wallet_pk, name, date_created, date_time_modified, "order", currency) '
                  'VALUES (?,?,?,?,?,?)', [("0", "Cash", T0, T0, 0, "cny"), ("w-card", "Card", T0, T0, 1, "cny"),
                                           ("w-usd", "USD Card", T0, T0, 2, "usd")])
    cats = [("1", "Food", None, 0), ("1a", "Coffee", "1", 0), ("2", "Transport", None, 0), ("3", "Shopping", None, 0),
            ("4", "Bills", None, 0), ("7", "Salary", None, 1), ("9", "Unused", None, 0)]
    c.executemany('INSERT INTO categories (category_pk, name, date_created, date_time_modified, "order", income, '
                  'main_category_pk) VALUES (?,?,?,?,?,?,?)', [(pk, n, T0, T0, i, inc, m) for i, (pk, n, m, inc) in enumerate(cats)])
    c.execute('INSERT INTO objectives (objective_pk, name, amount, "order", date_created) VALUES (?,?,?,?,?)',
              ("o1", "Trip", 1000.0, 0, T0))
    c.execute('INSERT INTO budgets (budget_pk, name, amount, start_date, end_date, period_length, date_created, '
              '"order") VALUES (?,?,?,?,?,?,?,?)', ("b1", "Monthly", 3000.0, T0, T0, 1, T0, 0))
    for r in rows:
        cols = ", ".join(f'"{k}"' for k in r)
        c.execute(f"INSERT INTO transactions ({cols}) VALUES ({', '.join('?' * len(r))})", list(r.values()))
    if extra:
        extra(c)
    c.execute(f"PRAGMA user_version={user_version}")
    c.commit()
    c.close()
    return path


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setenv("CLARITY_TZ", "Asia/Shanghai")
    p = tmp_path / "store.db"
    con = store.open_store(str(p))
    store.seed(con, make_db(tmp_path / "seed.sqlite"))
    yield con, p, tmp_path
    con.close()


def snap_from(tmp_path, name, mutate) -> Path:
    """A device's sync snapshot: the seed with `mutate(con)` applied."""
    p = make_db(tmp_path / name)
    c = sqlite3.connect(p)
    mutate(c)
    c.commit()
    c.close()
    return p


def dump(con):
    return {t: [tuple(r) for r in con.execute(f'SELECT * FROM "{t}" ORDER BY 1')]
            for t in store.V48_TABLES + ["store_changes", "store_conflicts"]}


# ---- seed ----------------------------------------------------------------------------------------

def test_seed_counts_and_refusal(tmp_path):
    p = tmp_path / "store.db"
    con = store.open_store(str(p))
    with pytest.raises(StoreError) as e:
        store.list_transactions(con)
    assert e.value.code == "store_not_seeded"
    rep = store.seed(con, make_db(tmp_path / "seed.sqlite"))
    assert rep["counts"]["transactions"] == 7 and rep["counts"]["categories"] == 7
    assert rep["counts"]["wallets"] == 3 and rep["counts"]["budgets"] == 1 and rep["counts"]["objectives"] == 1
    assert rep["months"] == {"first": "2026-10", "last": "2026-11"}
    assert rep["totals"]["2026-11"]["CNY"] == {"income": 10000.0, "expense": -48.5, "count": 3}
    assert rep["totals"]["2026-11"]["USD"] == {"income": 5.75, "expense": -12.25, "count": 2}
    with pytest.raises(StoreError) as e:
        store.seed(con, make_db(tmp_path / "seed2.sqlite"))
    assert e.value.code == "exists"
    assert store.seed(con, make_db(tmp_path / "seed3.sqlite", rows=ROWS[:2]), force=True)["counts"]["transactions"] == 2
    con.close()
    assert sqlite3.connect(p).execute("PRAGMA user_version").fetchone()[0] == 48


def test_seed_cli(tmp_path):
    env = {**os.environ, "CLARITY_DB": str(tmp_path / "clarity.db"), "CLARITY_DATA": str(tmp_path / "data"),
           "CLARITY_STORE_DB": str(tmp_path / "s" / "store.db"), "PYTHONPATH": str(SERVER)}
    src = make_db(tmp_path / "seed.sqlite")
    r = subprocess.run([sys.executable, "-m", "clarity_server.cli", "store", "seed", "--from", str(src)],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert set(out) == {"counts", "months", "totals"} and out["counts"]["transactions"] == 7
    assert "Lunch" not in r.stdout   # counts and totals only, never a row
    r = subprocess.run([sys.executable, "-m", "clarity_server.cli", "store", "seed", "--from", str(src)],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "--force" in r.stderr
    r = subprocess.run([sys.executable, "-m", "clarity_server.cli", "store", "seed", "--newest-backup"],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 1   # no server DB / no stored backups in this fake home


# ---- merge ---------------------------------------------------------------------------------------

def test_merge_newer_wins_and_loser_kept(st):
    con, _, tmp = st
    # den edits t1 in the store (now the store's version is newer than the seed)
    cur = store.get_transaction(con, "t1")["transaction"]
    store.edit_transaction(con, "t1", {"seen": cur["dateTimeModified"], "set": {"name": "Lunch (den)"}},
                           now_ms=(T0 + 100) * 1000)
    # the phone edits t1 later (wins) and t2 earlier than ... and adds t8
    later, phone_ms = T0 + 500, (T0 + 600) * 1000

    def m(c):
        c.execute("UPDATE transactions SET name='Lunch (phone)', amount=-31, date_time_modified=? WHERE transaction_pk='t1'", (later,))
        c.execute("UPDATE transactions SET note='oat milk', date_time_modified=? WHERE transaction_pk='t2'", (later,))
        c.execute("INSERT INTO transactions (transaction_pk, name, amount, note, category_fk, wallet_fk, date_created, "
                  "date_time_modified, paid) VALUES ('t8','Bus',-2,'','2','0',?,?,1)", (at("2026-11-07 08:00"), later))
    res = store.merge(con, snap_from(tmp, "sync-phone.sqlite", m), "phone", (T0 + 1) * 1000, now_ms=phone_ms)
    assert res["applied"] == {"transactions": 3} and res["conflicts"] == 1
    t1 = store.get_transaction(con, "t1")["transaction"]
    assert t1["name"] == "Lunch (phone)" and t1["amount"] == -31
    c = store.list_conflicts(con)["conflicts"]
    assert len(c) == 1 and c[0]["pk"] == "t1" and c[0]["lost"]["name"] == "Lunch (den)"
    assert c[0]["won"]["name"] == "Lunch (phone)" and c[0]["lostFrom"] == "den" and c[0]["wonFrom"] == "phone"
    assert store.get_transaction(con, "t2")["transaction"]["note"] == "oat milk"   # seed row: no conflict
    ch = store.changes_since(con, 1)["changes"]
    assert {(x["pk"], x["op"], x["by"]) for x in ch} == {("t1", "edit", "phone"), ("t2", "edit", "phone"), ("t8", "add", "phone")}
    assert store.health(con)["lastSync"] == {"phone": phone_ms}


def test_merge_older_device_row_loses_but_is_kept(st):
    con, _, tmp = st
    cur = store.get_transaction(con, "t3")["transaction"]
    store.edit_transaction(con, "t3", {"seen": cur["dateTimeModified"], "set": {"amount": 11000}},
                           now_ms=(T0 + 900) * 1000)
    p = snap_from(tmp, "s.sqlite", lambda c: c.execute(
        "UPDATE transactions SET amount=9000, date_time_modified=? WHERE transaction_pk='t3'", (T0 + 50,)))
    res = store.merge(con, p, "phone", (T0 + 1) * 1000)
    assert res["applied"] == {} and res["conflicts"] == 1
    assert store.get_transaction(con, "t3")["transaction"]["amount"] == 11000
    c = store.list_conflicts(con)["conflicts"][0]
    assert c["lost"]["amount"] == 9000 and c["lostFrom"] == "phone" and c["wonFrom"] == "den"


def test_merge_applies_deletelog(st):
    con, _, tmp = st

    def m(c):
        c.execute("DELETE FROM transactions WHERE transaction_pk='t6'")
        c.execute("INSERT INTO delete_logs VALUES ('dl1','t6',4,?)", (T0 + 10,))
        c.execute("INSERT INTO delete_logs VALUES ('dl2','t-gone',4,?)", (T0 + 10,))
    res = store.merge(con, snap_from(tmp, "s.sqlite", m), "phone", (T0 + 1) * 1000)
    assert res["deleted"] == 1
    with pytest.raises(StoreError) as e:
        store.get_transaction(con, "t6")
    assert e.value.code == "not_found"
    assert con.execute("SELECT COUNT(*) FROM delete_logs").fetchone()[0] == 2   # carried for other devices
    assert store.changes_since(con, 0)["changes"][-1] == {**store.changes_since(con, 0)["changes"][-1],
                                                           "pk": "t6", "op": "delete", "by": "phone"}


def test_merge_refuses_other_schema_and_changes_nothing(st):
    con, _, tmp = st
    before = dump(con)
    p = snap_from(tmp, "s47.sqlite", lambda c: (c.execute("UPDATE transactions SET name='x'"),
                                                c.execute("PRAGMA user_version=47")))
    with pytest.raises(SchemaMismatch) as e:
        store.merge(con, p, "phone", 0)
    assert e.value.code == "schema_mismatch" and e.value.status == 503
    assert dump(con) == before
    with pytest.raises(StoreError) as e:   # edits refused until the store is upgraded
        store.add_transaction(con, {"name": "x", "amount": -1, "categoryFk": "1", "walletFk": "0", "dateCreated": 0})
    assert e.value.code == "schema_mismatch"
    store.merge(con, make_db(tmp / "ok.sqlite"), "phone", 0)   # a schema-48 sync from it clears the lock
    assert store.health(con)["ok"] is True


# ---- writes --------------------------------------------------------------------------------------

def test_add_idempotent_and_exists(st):
    con, _, _ = st
    pk = str(uuid.uuid4())
    body = {"transactionPk": pk, "name": "Noodles", "amount": -22.5, "categoryFk": "1", "walletFk": "0",
            "dateCreated": at("2026-11-08 12:00") * 1000}
    status, r = store.add_transaction(con, body)
    assert status == 201 and r["transaction"]["paid"] is True and r["transaction"]["income"] is False
    assert r["transaction"]["currency"] == "CNY" and r["seq"] >= 1
    status2, r2 = store.add_transaction(con, body)
    assert status2 == 200 and r2["transaction"] == r["transaction"]
    with pytest.raises(StoreError) as e:
        store.add_transaction(con, {**body, "amount": -23})
    assert e.value.status == 409 and e.value.code == "exists" and e.value.body()["current"]["amount"] == -22.5
    for bad, code in (({**body, "transactionPk": None, "type": "upcoming"}, "bad_field"),
                      ({**body, "transactionPk": "not-a-uuid"}, "bad_id"),
                      ({**body, "transactionPk": str(uuid.uuid4()), "walletFk": "nope"}, "bad_ref"),
                      ({**body, "transactionPk": str(uuid.uuid4()), "income": True}, "bad_field"),
                      ({**body, "transactionPk": str(uuid.uuid4()), "amount": float("inf")}, "bad_field")):
        bad = {k: v for k, v in bad.items() if v is not None}
        with pytest.raises(StoreError) as e:
            store.add_transaction(con, bad)
        assert e.value.code == code, bad
    assert [x["op"] for x in store.changes_since(con, 0)["changes"]] == ["add"]


def test_stale_edit_and_delete(st):
    con, _, _ = st
    cur = store.get_transaction(con, "t4")["transaction"]
    r = store.edit_transaction(con, "t4", {"seen": cur["dateTimeModified"], "set": {"note": "hardback"}})
    assert r["transaction"]["dateTimeModified"] > cur["dateTimeModified"]
    with pytest.raises(StoreError) as e:   # the old `seen` is now stale
        store.edit_transaction(con, "t4", {"seen": cur["dateTimeModified"], "set": {"note": "again"}})
    assert e.value.status == 409 and e.value.code == "stale" and e.value.body()["current"]["note"] == "hardback"
    assert store.get_transaction(con, "t4")["transaction"]["note"] == "hardback"
    with pytest.raises(StoreError) as e:
        store.edit_transaction(con, "t4", {"seen": r["transaction"]["dateTimeModified"], "set": {"type": "debt"}})
    assert e.value.code == "bad_field"
    with pytest.raises(StoreError) as e:
        store.delete_transaction(con, "t4", cur["dateTimeModified"])
    assert e.value.code == "stale"
    d = store.delete_transaction(con, "t4", r["transaction"]["dateTimeModified"])
    assert d["deleted"] == "t4"
    assert con.execute("SELECT type FROM delete_logs WHERE entry_pk='t4'").fetchone()[0] == 4
    with pytest.raises(StoreError) as e:
        store.delete_transaction(con, "t4", 0)
    assert e.value.code == "not_found"


def test_category_add_edit_in_use(st):
    con, _, _ = st
    cats = {c["categoryPk"]: c for c in store.categories(con)["categories"]}
    with pytest.raises(StoreError) as e:
        store.delete_category(con, "1", cats["1"]["dateTimeModified"])
    assert e.value.code == "in_use" and e.value.body()["count"] == 3   # t1, t2 and subcategory 1a
    s, r = store.add_category(con, {"name": "Snacks", "income": False, "mainCategoryPk": "1"})
    assert s == 201 and r["category"]["order"] == 2 and r["category"]["mainCategoryPk"] == "1"
    e2 = store.edit_category(con, r["category"]["categoryPk"],
                             {"seen": r["category"]["dateTimeModified"], "set": {"name": "Snacks!"}})
    assert e2["category"]["name"] == "Snacks!"
    d = store.delete_category(con, "9", cats["9"]["dateTimeModified"])
    assert d["deleted"] == "9" and con.execute("SELECT type FROM delete_logs WHERE entry_pk='9'").fetchone()[0] == 1


# ---- reads ---------------------------------------------------------------------------------------

def test_month_view_totals_match_hand_computed(st):
    con, _, _ = st
    m = store.month_view(con, "2026-11")
    # Hand-computed from ROWS: paid rows dated in Nov 2026 (Shanghai). t5 is unpaid, t6 is in October.
    # CNY: t1 -30, t2 -18.5, t3 +10000  -> income 10000, expense -48.5, net 9951.5, count 3
    # USD: t4 -12.25, t7 +5.75 (23:59 on the 30th, still November in Shanghai) -> 5.75, -12.25, -6.5, 2
    assert m["totals"] == [{"currency": "CNY", "income": 10000.0, "expense": -48.5, "net": 9951.5, "count": 3},
                           {"currency": "USD", "income": 5.75, "expense": -12.25, "net": -6.5, "count": 2}]
    food = [c for c in m["byCategory"] if c["categoryPk"] == "1"][0]
    assert food == {"currency": "CNY", "categoryPk": "1", "name": "Food", "income": 0.0, "expense": -48.5, "count": 2}
    assert [w["walletPk"] for w in m["byWallet"]] == ["0", "w-card", "w-usd"]
    assert {"day": "2026-11-30", "currency": "USD", "income": 5.75, "expense": 0.0} in m["byDay"]
    assert store.month_view(con, "2026-11", wallet="w-usd")["totals"][0]["currency"] == "USD"
    with pytest.raises(StoreError):
        store.month_view(con, "2026-13")


def test_list_filters_and_cursor(st):
    con, _, _ = st
    assert [t["transactionPk"] for t in store.list_transactions(con, month="2026-11")["transactions"]] == \
        ["t7", "t5", "t4", "t3", "t2", "t1"]
    assert {t["transactionPk"] for t in store.list_transactions(con, category="1")["transactions"]} == {"t1", "t2"}
    assert [t["transactionPk"] for t in store.list_transactions(con, q="PAPER")["transactions"]] == ["t4"]
    page, seen = store.list_transactions(con, limit=3), []
    while True:
        seen += [t["transactionPk"] for t in page["transactions"]]
        if not page["next"]:
            break
        page = store.list_transactions(con, limit=3, before=page["next"])
    assert seen == ["t7", "t5", "t4", "t3", "t2", "t1", "t6"]
    assert store.wallets(con)["wallets"][2] == {"walletPk": "w-usd", "name": "USD Card", "currency": "USD",
                                                "decimals": 2, "colour": None, "iconName": None,
                                                "archived": False, "order": 2}
    assert store.budgets(con)["budgets"][0]["budgetPk"] == "b1"
    assert store.objectives(con)["objectives"][0]["objectivePk"] == "o1"


def test_changes_since_one_per_row_and_gone(st):
    con, _, _ = st
    cur = store.get_transaction(con, "t1")["transaction"]
    a = store.edit_transaction(con, "t1", {"seen": cur["dateTimeModified"], "set": {"note": "a"}}, by="den")
    b = store.edit_transaction(con, "t1", {"seen": a["transaction"]["dateTimeModified"], "set": {"note": "b"}},
                               by="brian-phone")
    _, c = store.add_category(con, {"name": "Pets", "income": False})
    out = store.changes_since(con, 0)
    assert [(x["table"], x["pk"], x["by"]) for x in out["changes"]] == \
        [("transactions", "t1", "brian-phone"), ("categories", c["category"]["categoryPk"], "den")]
    assert out["seq"] == c["seq"]
    assert store.changes_since(con, b["seq"])["changes"][0]["table"] == "categories"
    assert store.changes_since(con, out["seq"]) == {"seq": out["seq"], "changes": []}
    con.execute("UPDATE store_changes SET ts = 0 WHERE seq <= ?", (b["seq"],))
    store.prune_changes(con)
    with pytest.raises(StoreError) as e:
        store.changes_since(con, 0)
    assert e.value.status == 410 and e.value.code == "gone"


def test_restore_conflict_reversible_and_as_add(st):
    con, _, tmp = st
    cur = store.get_transaction(con, "t1")["transaction"]
    store.edit_transaction(con, "t1", {"seen": cur["dateTimeModified"], "set": {"name": "den name"}},
                           now_ms=(T0 + 100) * 1000)
    p = snap_from(tmp, "s.sqlite", lambda c: c.execute(
        "UPDATE transactions SET name='phone name', date_time_modified=? WHERE transaction_pk='t1'", (T0 + 500,)))
    store.merge(con, p, "phone", (T0 + 1) * 1000)
    cid = store.list_conflicts(con)["conflicts"][0]["id"]
    r = store.restore_conflict(con, cid)
    assert r["row"]["name"] == "den name" and store.get_transaction(con, "t1")["transaction"]["name"] == "den name"
    newest = store.list_conflicts(con)["conflicts"][0]
    assert newest["id"] != cid and newest["lost"]["name"] == "phone name"   # reversible
    # deleted since: restored as an add
    now = store.get_transaction(con, "t1")["transaction"]["dateTimeModified"]
    store.delete_transaction(con, "t1", now)
    r2 = store.restore_conflict(con, cid)
    assert r2["row"]["name"] == "den name" and store.changes_since(con, r["seq"])["changes"][-1]["op"] == "add"
    with pytest.raises(StoreError) as e:
        store.restore_conflict(con, "999")
    assert e.value.code == "not_found"


# ---- publish + backup ----------------------------------------------------------------------------

def test_publish_is_a_schema48_snapshot(st):
    con, p, tmp = st
    store.add_transaction(con, {"name": "Tea", "amount": -9, "categoryFk": "1", "walletFk": "0",
                                "dateCreated": at("2026-11-09 15:00") * 1000})
    out = store.publish(str(p), str(tmp / "pub" / "sync-clarity.sqlite"))
    c = sqlite3.connect(out)
    assert c.execute("PRAGMA user_version").fetchone()[0] == 48
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")} - {"sqlite_sequence"}
    assert tables == set(store.V48_TABLES)
    ref = sqlite3.connect(":memory:")
    ref.executescript(store.V48_DDL)
    sql = lambda k: {r[0]: r[1] for r in k.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")}  # noqa: E731
    assert {k: v for k, v in sql(c).items() if k in tables} == {k: v for k, v in sql(ref).items() if k in tables}
    assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 8
    c.close()
    # and a second store merges it as another device would
    con2 = store.open_store(str(tmp / "other.db"))
    store.seed(con2, make_db(tmp / "seed-b.sqlite"))
    assert store.merge(con2, out, "red", 0)["applied"]["transactions"] == 1
    con2.close()


def test_backup_snapshots_store(tmp_path, monkeypatch):
    monkeypatch.setenv("CLARITY_BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("CLARITY_BACKUP_REMOTE", str(tmp_path / "remote"))
    monkeypatch.delenv("CLARITY_STORE_DB", raising=False)
    dbp = tmp_path / "clarity.db"
    from clarity_server import db
    db.init(str(dbp))
    con = store.open_store(str(tmp_path / "store.db"))
    store.seed(con, make_db(tmp_path / "seed.sqlite"))
    con.close()
    out = backup.run("run", str(dbp), str(tmp_path / "data"))
    assert "store_snapshot=store-" in out
    names = sorted(x.name for x in (tmp_path / "remote" / "hourly").iterdir())
    assert len(names) == 2 and names[0].startswith("clarity-") and names[1].startswith("store-")
    assert "store_snapshot=store-" in backup.run("verify", str(dbp), str(tmp_path / "data"))
