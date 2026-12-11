"""clarity-store, data half: Brian's money records in Cashew's own schema 48, on red.

The contract is docs/store-api.md. This module has no HTTP routes; store-api puts them on top.

    CLARITY_STORE_DB   the store's SQLite file (default: store.db beside CLARITY_DB)
    CLARITY_TZ         the zone months are cut in (default Asia/Shanghai, the phone's)

The file holds Cashew's schema 48 exactly (user_version 48, the DDL below is the sqlite_master.sql of a
schema-48 database the app made) plus three tables of the store's own, all prefixed store_:
    store_changes   (seq, table, pk, op, ts, by)          every change, for GET changes
    store_conflicts (id, table, pk, at, lost, won, lost_from, won_from)   every overwritten version
    store_meta      (key, value)   seeded_at, sync:<device> (last-synced ms), schema_mismatch

Units: drift stores DateTime as INTEGER epoch SECONDS; the API speaks epoch MILLISECONDS. Rows are kept in
seconds (so a published snapshot is byte-compatible with the phone) and converted at the edge (api_*).

merge() is a port of budget/lib/struct/syncClient.dart _syncData + tables.dart processSyncLogs; where it
departs from Cashew is written in .den/checks/NOTES.md (store-core).
"""
import base64
import json
import math
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import db
from .errors import ApiError

SCHEMA_VERSION = 48
CHANGES_KEEP_MS = 30 * 86400 * 1000
CHANGES_CAP = 500

# sqlite_master.sql of a Cashew schema-48 database (budget/lib/database/tables.dart compiled by drift),
# the same text .den/checks/money_fixtures.py and budget/test/restore_v48_test.dart's fixtures use.
V48_DDL = """
CREATE TABLE "wallets" ("wallet_pk" TEXT NOT NULL, "name" TEXT NOT NULL, "colour" TEXT NULL, "icon_name" TEXT NULL, "date_created" INTEGER NOT NULL, "date_time_modified" INTEGER NULL DEFAULT 1762956245, "order" INTEGER NOT NULL, "currency" TEXT NULL, "currency_format" TEXT NULL, "decimals" INTEGER NOT NULL DEFAULT 2, "home_page_widget_display" TEXT NULL DEFAULT NULL, "archived" INTEGER NOT NULL DEFAULT (0) CHECK ("archived" IN (0, 1)), "emoji_icon_name" TEXT NULL, PRIMARY KEY ("wallet_pk"));
CREATE TABLE "categories" ("category_pk" TEXT NOT NULL, "name" TEXT NOT NULL, "colour" TEXT NULL, "icon_name" TEXT NULL, "emoji_icon_name" TEXT NULL, "date_created" INTEGER NOT NULL, "date_time_modified" INTEGER NULL DEFAULT 1762956245, "order" INTEGER NOT NULL, "income" INTEGER NOT NULL DEFAULT 0 CHECK ("income" IN (0, 1)), "method_added" INTEGER NULL, "main_category_pk" TEXT NULL DEFAULT NULL REFERENCES categories (category_pk), "archived" INTEGER NOT NULL DEFAULT (0) CHECK ("archived" IN (0, 1)), PRIMARY KEY ("category_pk"));
CREATE TABLE "objectives" ("objective_pk" TEXT NOT NULL, "type" INTEGER NOT NULL DEFAULT 0, "name" TEXT NOT NULL, "amount" REAL NOT NULL, "order" INTEGER NOT NULL, "colour" TEXT NULL, "date_created" INTEGER NOT NULL, "end_date" INTEGER NULL, "date_time_modified" INTEGER NULL DEFAULT 1762956245, "icon_name" TEXT NULL, "emoji_icon_name" TEXT NULL, "income" INTEGER NOT NULL DEFAULT 0 CHECK ("income" IN (0, 1)), "pinned" INTEGER NOT NULL DEFAULT 1 CHECK ("pinned" IN (0, 1)), "archived" INTEGER NOT NULL DEFAULT 0 CHECK ("archived" IN (0, 1)), "wallet_fk" TEXT NOT NULL DEFAULT '0' REFERENCES wallets (wallet_pk), PRIMARY KEY ("objective_pk"));
CREATE TABLE "transactions" ("transaction_pk" TEXT NOT NULL, "paired_transaction_fk" TEXT NULL DEFAULT NULL REFERENCES transactions (transaction_pk), "name" TEXT NOT NULL, "amount" REAL NOT NULL, "note" TEXT NOT NULL, "category_fk" TEXT NOT NULL REFERENCES categories (category_pk), "sub_category_fk" TEXT NULL DEFAULT NULL REFERENCES categories (category_pk), "wallet_fk" TEXT NOT NULL DEFAULT '0' REFERENCES wallets (wallet_pk), "date_created" INTEGER NOT NULL, "date_time_modified" INTEGER NULL DEFAULT 1762956245, "original_date_due" INTEGER NULL DEFAULT 1762956245, "income" INTEGER NOT NULL DEFAULT 0 CHECK ("income" IN (0, 1)), "period_length" INTEGER NULL, "reoccurrence" INTEGER NULL, "end_date" INTEGER NULL, "upcoming_transaction_notification" INTEGER NULL DEFAULT 1 CHECK ("upcoming_transaction_notification" IN (0, 1)), "type" INTEGER NULL, "paid" INTEGER NOT NULL DEFAULT 0 CHECK ("paid" IN (0, 1)), "created_another_future_transaction" INTEGER NULL DEFAULT 0 CHECK ("created_another_future_transaction" IN (0, 1)), "skip_paid" INTEGER NOT NULL DEFAULT 0 CHECK ("skip_paid" IN (0, 1)), "method_added" INTEGER NULL, "transaction_owner_email" TEXT NULL, "transaction_original_owner_email" TEXT NULL, "shared_key" TEXT NULL, "shared_old_key" TEXT NULL, "shared_status" INTEGER NULL, "shared_date_updated" INTEGER NULL, "shared_reference_budget_pk" TEXT NULL, "objective_fk" TEXT NULL REFERENCES objectives (objective_pk), "objective_loan_fk" TEXT NULL REFERENCES objectives (objective_pk), "budget_fks_exclude" TEXT NULL, PRIMARY KEY ("transaction_pk"));
CREATE TABLE "budgets" ("budget_pk" TEXT NOT NULL, "name" TEXT NOT NULL, "amount" REAL NOT NULL, "colour" TEXT NULL, "start_date" INTEGER NOT NULL, "end_date" INTEGER NOT NULL, "wallet_fks" TEXT NULL, "category_fks" TEXT NULL, "category_fks_exclude" TEXT NULL, "income" INTEGER NOT NULL DEFAULT 0 CHECK ("income" IN (0, 1)), "archived" INTEGER NOT NULL DEFAULT 0 CHECK ("archived" IN (0, 1)), "added_transactions_only" INTEGER NOT NULL DEFAULT 0 CHECK ("added_transactions_only" IN (0, 1)), "period_length" INTEGER NOT NULL, "reoccurrence" INTEGER NULL, "date_created" INTEGER NOT NULL, "date_time_modified" INTEGER NULL DEFAULT 1762956245, "pinned" INTEGER NOT NULL DEFAULT 0 CHECK ("pinned" IN (0, 1)), "order" INTEGER NOT NULL, "wallet_fk" TEXT NOT NULL DEFAULT '0' REFERENCES wallets (wallet_pk), "budget_transaction_filters" TEXT NULL DEFAULT NULL, "member_transaction_filters" TEXT NULL DEFAULT NULL, "shared_key" TEXT NULL, "shared_owner_member" INTEGER NULL, "shared_date_updated" INTEGER NULL, "shared_members" TEXT NULL, "shared_all_members_ever" TEXT NULL, "is_absolute_spending_limit" INTEGER NOT NULL DEFAULT 0 CHECK ("is_absolute_spending_limit" IN (0, 1)), PRIMARY KEY ("budget_pk"));
CREATE TABLE "category_budget_limits" ("category_limit_pk" TEXT NOT NULL, "category_fk" TEXT NOT NULL REFERENCES categories (category_pk), "budget_fk" TEXT NOT NULL REFERENCES budgets (budget_pk), "amount" REAL NOT NULL, "date_time_modified" INTEGER NULL DEFAULT 1762956245, "wallet_fk" TEXT NOT NULL DEFAULT '0' REFERENCES wallets (wallet_pk), PRIMARY KEY ("category_limit_pk"));
CREATE TABLE "associated_titles" ("associated_title_pk" TEXT NOT NULL, "category_fk" TEXT NOT NULL REFERENCES categories (category_pk), "title" TEXT NOT NULL, "date_created" INTEGER NOT NULL, "date_time_modified" INTEGER NULL DEFAULT 1762956245, "order" INTEGER NOT NULL, "is_exact_match" INTEGER NOT NULL DEFAULT 0 CHECK ("is_exact_match" IN (0, 1)), "archived" INTEGER NOT NULL DEFAULT (0) CHECK ("archived" IN (0, 1)), PRIMARY KEY ("associated_title_pk"));
CREATE TABLE "app_settings" ("settings_pk" INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, "settings_j_s_o_n" TEXT NOT NULL, "date_updated" INTEGER NOT NULL);
CREATE TABLE "scanner_templates" ("scanner_template_pk" TEXT NOT NULL, "date_created" INTEGER NOT NULL, "date_time_modified" INTEGER NULL DEFAULT 1762956245, "template_name" TEXT NOT NULL, "contains" TEXT NOT NULL, "title_transaction_before" TEXT NOT NULL, "title_transaction_after" TEXT NOT NULL, "amount_transaction_before" TEXT NOT NULL, "amount_transaction_after" TEXT NOT NULL, "default_category_fk" TEXT NOT NULL REFERENCES categories (category_pk), "wallet_fk" TEXT NOT NULL DEFAULT '0' REFERENCES wallets (wallet_pk), "ignore" INTEGER NOT NULL DEFAULT 0 CHECK ("ignore" IN (0, 1)), "default_title" TEXT NULL DEFAULT (NULL), PRIMARY KEY ("scanner_template_pk"));
CREATE TABLE "delete_logs" ("delete_log_pk" TEXT NOT NULL, "entry_pk" TEXT NOT NULL, "type" INTEGER NOT NULL, "date_time_modified" INTEGER NOT NULL DEFAULT 1762956245, PRIMARY KEY ("delete_log_pk"));
CREATE TABLE "tags" ("date_created" INTEGER NOT NULL, "date_time_modified" INTEGER NULL, "order" INTEGER NOT NULL, "archived" INTEGER NOT NULL DEFAULT 0 CHECK ("archived" IN (0, 1)), "name" TEXT NOT NULL, "colour" TEXT NULL, "icon_name" TEXT NULL, "emoji_icon_name" TEXT NULL, "tag_pk" TEXT NOT NULL, PRIMARY KEY ("tag_pk"));
CREATE TABLE "transaction_to_tag_links" ("transaction_pk" TEXT NULL REFERENCES transactions (transaction_pk), "tag_pk" TEXT NULL REFERENCES tags (tag_pk), PRIMARY KEY ("transaction_pk", "tag_pk"));
"""
V48_TABLES = re.findall(r'CREATE TABLE "(\w+)"', V48_DDL)

STORE_DDL = """
CREATE TABLE IF NOT EXISTS store_changes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, "table" TEXT NOT NULL, pk TEXT NOT NULL,
    op TEXT NOT NULL CHECK (op IN ('add', 'edit', 'delete')), ts INTEGER NOT NULL, by TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS store_changes_row ON store_changes ("table", pk, seq);
CREATE TABLE IF NOT EXISTS store_conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, "table" TEXT NOT NULL, pk TEXT NOT NULL, at INTEGER NOT NULL,
    lost TEXT, won TEXT, lost_from TEXT NOT NULL, won_from TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS store_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# Cashew's DeleteLogType enum index -> (table, pk column). 8 = Unused.
DELETE_TYPES = {
    0: ("wallets", "wallet_pk"),
    1: ("categories", "category_pk"),
    2: ("budgets", "budget_pk"),
    3: ("category_budget_limits", "category_limit_pk"),
    4: ("transactions", "transaction_pk"),
    5: ("associated_titles", "associated_title_pk"),
    6: ("scanner_templates", "scanner_template_pk"),
    7: ("objectives", "objective_pk"),
}
DELETE_TYPE_OF = {t: i for i, (t, _) in DELETE_TYPES.items()}
PK_OF = {t: pk for t, pk in DELETE_TYPES.values()}
# _syncData's order: wallets, categories, budgets, category limits, transactions, titles, scanner templates,
# objectives, then DeleteLogs. processSyncLogs then sorts all of them by dateTimeModified.
MERGE_ORDER = ["wallets", "categories", "budgets", "category_budget_limits", "transactions",
               "associated_titles", "scanner_templates", "objectives"]

TX_TYPES = ["upcoming", "subscription", "repetitive", "credit", "debt"]
BOOL_COLS = {"income", "paid", "skip_paid", "archived", "pinned", "is_exact_match", "ignore",
             "upcoming_transaction_notification", "created_another_future_transaction",
             "added_transactions_only", "is_absolute_spending_limit"}
DATE_COLS = {"date_created", "date_time_modified", "original_date_due", "end_date", "start_date",
             "shared_date_updated", "date_updated"}
UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I)
ACTOR = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
YM = re.compile(r"^(\d{4})-(\d{2})$")


class StoreError(ApiError):
    """An ApiError that may carry extra top-level fields (current, count), as the pin's 409s do."""

    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(status, code, message)
        self.extra = extra

    def body(self) -> dict:
        return {**super().body(), **self.extra}


class SchemaMismatch(StoreError):
    def __init__(self, found):
        super().__init__(503, "schema_mismatch", f"the database is schema {found}, the store holds schema {SCHEMA_VERSION}")
        self.found = found


# ---- the file -------------------------------------------------------------------------------------

def default_path() -> str:
    p = os.environ.get("CLARITY_STORE_DB")
    if p:
        return p
    from .app import default_db
    return str(Path(default_db()).parent / "store.db")


def init(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = db.connect(path)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "transactions" not in have:
            con.executescript("BEGIN;" + V48_DDL + f"PRAGMA user_version={SCHEMA_VERSION};COMMIT;")
        con.executescript(STORE_DDL)
    finally:
        con.close()


def open_store(path: str | None = None) -> sqlite3.Connection:
    path = path or default_path()
    init(path)
    return db.connect(path)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _meta(con, key, default=None):
    r = con.execute("SELECT value FROM store_meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def _set_meta(con, key, value) -> None:
    con.execute("INSERT OR REPLACE INTO store_meta(key, value) VALUES (?,?)", (key, str(value)))


def _cols(con, table, schema="main") -> list[str]:
    return [r[1] for r in con.execute(f'PRAGMA {schema}.table_info("{table}")')]


def _row(con, table, pk):
    r = con.execute(f'SELECT * FROM "{table}" WHERE "{PK_OF[table]}"=?', (pk,)).fetchone()
    return dict(r) if r else None


def _put(con, table, row: dict) -> None:
    cols = list(row)
    con.execute(f'INSERT OR REPLACE INTO "{table}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) '
                f'VALUES ({", ".join("?" * len(cols))})', [row[c] for c in cols])


def _seq(con) -> int:
    return con.execute("SELECT COALESCE(MAX(seq), 0) FROM store_changes").fetchone()[0] or \
        int(_meta(con, "changes_floor", 0))


def _change(con, table, pk, op, by, ts_ms) -> int:
    cur = con.execute('INSERT INTO store_changes("table", pk, op, ts, by) VALUES (?,?,?,?,?)',
                      (table, pk, op, ts_ms, by))
    return cur.lastrowid


def _last_writer(con, table, pk) -> str:
    r = con.execute('SELECT by FROM store_changes WHERE "table"=? AND pk=? ORDER BY seq DESC LIMIT 1',
                    (table, pk)).fetchone()
    return r[0] if r else "seed"


def _conflict(con, table, pk, at_ms, lost, won, lost_from, won_from) -> int:
    cur = con.execute('INSERT INTO store_conflicts("table", pk, at, lost, won, lost_from, won_from) '
                      'VALUES (?,?,?,?,?,?,?)',
                      (table, pk, at_ms, json.dumps(lost) if lost is not None else None,
                       json.dumps(won) if won is not None else None, lost_from, won_from))
    return cur.lastrowid


def _same(a: dict, b: dict) -> bool:
    return {k: v for k, v in a.items() if k != "date_time_modified"} == \
        {k: v for k, v in b.items() if k != "date_time_modified"}


def _begin(con) -> None:
    con.execute("BEGIN IMMEDIATE")


def _seeded(con) -> None:
    if _meta(con, "seeded_at") is None:
        raise StoreError(503, "store_not_seeded", "the store has no data yet")


def _writable(con) -> None:
    _seeded(con)
    if _meta(con, "schema_mismatch") is not None:
        raise StoreError(503, "schema_mismatch",
                         f"a sync brought another schema ({_meta(con, 'schema_mismatch')}): edits refused until the store is upgraded")


def _actor(by: str) -> str:
    if not ACTOR.match(by or ""):
        raise StoreError(400, "bad_field", "the actor must match [A-Za-z0-9._-]{1,64}")
    return by


# ---- the API's shapes -----------------------------------------------------------------------------

def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(p[:1].upper() + p[1:] for p in rest)


def api_row(row: dict | None) -> dict | None:
    """Any schema-48 row -> camelCase, dates in ms, booleans as booleans."""
    if row is None:
        return None
    out = {}
    for k, v in row.items():
        if k in DATE_COLS and v is not None:
            v = int(v) * 1000
        elif k in BOOL_COLS and v is not None:
            v = bool(v)
        out[_camel(k)] = v
    return out


def _wallet_currency(con, wallet_pk) -> str | None:
    r = con.execute("SELECT currency FROM wallets WHERE wallet_pk=?", (wallet_pk,)).fetchone()
    return (r[0] or "").upper() or None if r else None


def api_transaction(con, r: dict) -> dict:
    t = r.get("type")
    ms = lambda v: None if v is None else int(v) * 1000  # noqa: E731
    return {
        "transactionPk": r["transaction_pk"], "name": r["name"], "amount": r["amount"], "note": r["note"],
        "categoryFk": r["category_fk"], "subCategoryFk": r["sub_category_fk"], "walletFk": r["wallet_fk"],
        "currency": _wallet_currency(con, r["wallet_fk"]),
        "dateCreated": ms(r["date_created"]), "dateTimeModified": ms(r["date_time_modified"]),
        "income": bool(r["income"]), "paid": bool(r["paid"]), "skipPaid": bool(r["skip_paid"]),
        "type": TX_TYPES[t] if isinstance(t, int) and 0 <= t < len(TX_TYPES) else None,
        "periodLength": r["period_length"], "reoccurrence": r["reoccurrence"], "endDate": ms(r["end_date"]),
        "objectiveFk": r["objective_fk"], "pairedTransactionFk": r["paired_transaction_fk"],
        "methodAdded": r["method_added"],
    }


def api_category(r: dict) -> dict:
    return {"categoryPk": r["category_pk"], "name": r["name"], "colour": r["colour"], "iconName": r["icon_name"],
            "emojiIconName": r["emoji_icon_name"], "income": bool(r["income"]), "order": r["order"],
            "mainCategoryPk": r["main_category_pk"],
            "dateTimeModified": None if r["date_time_modified"] is None else int(r["date_time_modified"]) * 1000}


def api_wallet(r: dict) -> dict:
    return {"walletPk": r["wallet_pk"], "name": r["name"], "currency": (r["currency"] or "").upper() or None,
            "decimals": r["decimals"], "colour": r["colour"], "iconName": r["icon_name"],
            "archived": bool(r["archived"]), "order": r["order"]}


def _api_any(con, table, row):
    if row is None:
        return None
    if table == "transactions":
        return api_transaction(con, row)
    if table == "categories":
        return api_category(row)
    if table == "wallets":
        return api_wallet(row)
    return api_row(row)


# ---- MERGE: a device's sync snapshot into the store -----------------------------------------------

def _snapshot_version(path) -> int:
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return c.execute("PRAGMA user_version").fetchone()[0]
        finally:
            c.close()
    except sqlite3.DatabaseError as e:
        raise StoreError(400, "not_sqlite", f"cannot open the snapshot: {e}")


def merge(con, snapshot_path, device: str, last_synced_ms: int | None = None, *,
          synced_ms: int | None = None, now_ms: int | None = None) -> dict:
    """Port of _syncData + processSyncLogs. Rows with dateTimeModified >= last synced (or NULL), from each
    table in Cashew's order, then the DeleteLogs, all applied oldest first. Newer wins; every overwritten
    version that differs goes to store_conflicts; every change to store_changes with by=device.
    A snapshot that is not schema 48 raises SchemaMismatch and changes no row.
    -> {"applied": {table: n}, "deleted": n, "conflicts": n, "seq": n}"""
    _actor(device)
    now_ms = now_ms or _now_ms()
    if last_synced_ms is None:
        last_synced_ms = int(_meta(con, f"sync:{device}", 0))
    found = _snapshot_version(snapshot_path)
    if found != SCHEMA_VERSION:
        _set_meta(con, "schema_mismatch", f"{found} from {device}")
        raise SchemaMismatch(found)
    since_s = last_synced_ms // 1000  # drift compares DateTime at its stored resolution, seconds
    src = sqlite3.connect(f"file:{snapshot_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    logs = []  # (dtm, order, kind, table, pk, payload)
    try:
        for i, table in enumerate(MERGE_ORDER):
            cols = _cols(con, table)
            got = set(_cols(src, table))
            sel = ", ".join(f'"{c}"' if c in got else "NULL" for c in cols)
            for r in src.execute(f'SELECT {sel} FROM "{table}" WHERE date_time_modified >= ? '
                                 f'OR date_time_modified IS NULL', (since_s,)):
                row = dict(zip(cols, tuple(r)))
                logs.append((row["date_time_modified"] or 0, i, "put", table, row[PK_OF[table]], row))
        for r in src.execute("SELECT * FROM delete_logs WHERE date_time_modified >= ?", (since_s,)):
            logs.append((r["date_time_modified"] or 0, len(MERGE_ORDER), "delete", None, r["entry_pk"], dict(r)))
    finally:
        src.close()
    logs.sort(key=lambda x: (x[0], x[1]))

    applied, deleted, conflicts = {}, 0, 0
    _begin(con)
    try:
        for dtm, _, kind, table, pk, payload in logs:
            if kind == "put":
                cur = _row(con, table, pk)
                if cur is None:
                    # A row the store deleted later than the device's version was last changed stays
                    # deleted (Cashew gets this by applying the newer DeleteLog after the row).
                    if con.execute("SELECT 1 FROM delete_logs WHERE entry_pk=? AND type=? AND date_time_modified > ?",
                                   (pk, DELETE_TYPE_OF[table], payload["date_time_modified"] or 0)).fetchone():
                        continue
                    _put(con, table, payload)
                    _change(con, table, pk, "add", device, now_ms)
                elif _same(cur, payload) and cur["date_time_modified"] == payload["date_time_modified"]:
                    continue
                elif cur["date_time_modified"] is None or (payload["date_time_modified"] or 0) >= cur["date_time_modified"]:
                    prev_by = _last_writer(con, table, pk)
                    if not _same(cur, payload) and prev_by not in (device, "seed"):
                        _conflict(con, table, pk, now_ms, cur, payload, prev_by, device)
                        conflicts += 1
                    _put(con, table, payload)
                    _change(con, table, pk, "edit", device, now_ms)
                else:  # the store's version is newer: it stays, and the device's version is kept
                    if not _same(cur, payload):
                        _conflict(con, table, pk, now_ms, payload, cur, device, _last_writer(con, table, pk))
                        conflicts += 1
                    continue
                applied[table] = applied.get(table, 0) + 1
            else:
                con.execute("INSERT OR IGNORE INTO delete_logs(delete_log_pk, entry_pk, type, date_time_modified) "
                            "VALUES (?,?,?,?)", (payload["delete_log_pk"], payload["entry_pk"], payload["type"],
                                                 payload["date_time_modified"]))
                target = DELETE_TYPES.get(payload["type"])
                if target is None:
                    continue
                table, pkcol = target
                cur = _row(con, table, pk)
                if cur is None:
                    continue
                # Cashew: delete where dateTimeModified < the log's time; scanner templates unconditionally.
                if table != "scanner_templates" and not (cur["date_time_modified"] is not None
                                                          and cur["date_time_modified"] < dtm):
                    continue
                prev_by = _last_writer(con, table, pk)
                if prev_by not in (device, "seed"):
                    _conflict(con, table, pk, now_ms, cur, None, prev_by, device)
                    conflicts += 1
                con.execute(f'DELETE FROM "{table}" WHERE "{pkcol}"=?', (pk,))
                _change(con, table, pk, "delete", device, now_ms)
                deleted += 1
        _set_meta(con, f"sync:{device}", synced_ms if synced_ms is not None else now_ms)
        if (_meta(con, "schema_mismatch") or "").endswith(f" from {device}"):
            con.execute("DELETE FROM store_meta WHERE key='schema_mismatch'")
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return {"applied": applied, "deleted": deleted, "conflicts": conflicts, "seq": _seq(con)}


# ---- WRITES ---------------------------------------------------------------------------------------

TX_ADD_FIELDS = {"transactionPk", "name", "amount", "note", "categoryFk", "subCategoryFk", "walletFk",
                 "dateCreated", "income", "paid"}
TX_EDIT_FIELDS = TX_ADD_FIELDS - {"transactionPk"}
CAT_ADD_FIELDS = {"categoryPk", "name", "income", "mainCategoryPk", "colour", "iconName", "emojiIconName"}
CAT_EDIT_FIELDS = {"name", "colour", "iconName", "emojiIconName", "order", "mainCategoryPk"}


def _bad(code, msg):
    return StoreError(400, code, msg)


def _str(v, field, lo, hi, nullable=False):
    if v is None and nullable:
        return None
    if not isinstance(v, str) or not (lo <= len(v) <= hi):
        raise _bad("bad_field", f"{field} must be a string of {lo} to {hi} characters")
    return v


def _bool(v, field):
    if not isinstance(v, bool):
        raise _bad("bad_field", f"{field} must be true or false")
    return int(v)


def _int(v, field):
    if isinstance(v, bool) or not isinstance(v, int):
        raise _bad("bad_field", f"{field} must be an integer")
    return v


def _ms(v, field):
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise _bad("bad_field", f"{field} must be epoch milliseconds")
    return v // 1000


def _exists(con, table, pk) -> bool:
    return con.execute(f'SELECT 1 FROM "{table}" WHERE "{PK_OF[table]}"=?', (pk,)).fetchone() is not None


def _check_fields(body, allowed):
    if not isinstance(body, dict):
        raise _bad("bad_json", "the body must be a JSON object")
    extra = sorted(set(body) - allowed)
    if extra:
        raise _bad("bad_field", f"not allowed: {', '.join(extra)}")


def _new_pk(given, field):
    if given is None:
        return str(uuid.uuid4())
    if not isinstance(given, str) or not UUID4.match(given):
        raise _bad("bad_id", f"{field} must be a UUID v4")
    return given.lower()


def _tx_values(con, f: dict) -> dict:
    """Validate transaction fields (API names) -> column values. Checks refs and the income sign."""
    out = {}
    if "name" in f:
        out["name"] = _str(f["name"], "name", 0, 250)
    if "note" in f:
        out["note"] = _str(f["note"], "note", 0, 500)
    if "amount" in f:
        a = f["amount"]
        if isinstance(a, bool) or not isinstance(a, (int, float)) or not math.isfinite(a):
            raise _bad("bad_field", "amount must be a finite number")
        out["amount"] = float(a)
    if "dateCreated" in f:
        out["date_created"] = _ms(f["dateCreated"], "dateCreated")
    if "income" in f:
        out["income"] = _bool(f["income"], "income")
    if "paid" in f:
        out["paid"] = _bool(f["paid"], "paid")
    for api, col, table, nullable in (("categoryFk", "category_fk", "categories", False),
                                      ("subCategoryFk", "sub_category_fk", "categories", True),
                                      ("walletFk", "wallet_fk", "wallets", False)):
        if api in f:
            v = f[api]
            if v is None and nullable:
                out[col] = None
                continue
            if not isinstance(v, str) or not _exists(con, table, v):
                raise _bad("bad_ref", f"{api} {v!r} does not exist")
            out[col] = v
    return out


def _sign_ok(amount, income) -> None:
    if (amount > 0 and not income) or (amount < 0 and income):
        raise _bad("bad_field", "income must agree with the sign of amount")


def add_transaction(con, body: dict, by: str = "den", now_ms: int | None = None) -> tuple[int, dict]:
    """POST transactions/add -> (status 201|200, {transaction, seq}). 409 exists with current."""
    _actor(by)
    _writable(con)
    _check_fields(body, TX_ADD_FIELDS)
    for req in ("name", "amount", "categoryFk", "walletFk", "dateCreated"):
        if req not in body:
            raise _bad("bad_field", f"{req} is required")
    pk = _new_pk(body.get("transactionPk"), "transactionPk")
    now_ms = now_ms or _now_ms()
    _begin(con)
    try:
        v = _tx_values(con, body)
        v.setdefault("note", "")
        v.setdefault("sub_category_fk", None)
        v.setdefault("income", int(v["amount"] > 0))
        v.setdefault("paid", 1)
        _sign_ok(v["amount"], v["income"])
        cur = _row(con, "transactions", pk)
        if cur is not None:
            con.execute("COMMIT")
            if all(cur[k] == val for k, val in v.items()) and not cur["type"]:
                return 200, {"transaction": api_transaction(con, cur), "seq": _seq(con)}
            raise StoreError(409, "exists", f"transaction {pk} exists with other fields",
                             current=api_transaction(con, cur))
        row = {"transaction_pk": pk, "paired_transaction_fk": None, **v,
               "date_time_modified": now_ms // 1000, "original_date_due": v["date_created"],
               "period_length": 1, "reoccurrence": 3, "end_date": None, "upcoming_transaction_notification": 1,
               "type": None, "created_another_future_transaction": 0, "skip_paid": 0, "method_added": None,
               "objective_fk": None, "objective_loan_fk": None}
        _put(con, "transactions", row)
        seq = _change(con, "transactions", pk, "add", by, now_ms)
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return 201, {"transaction": api_transaction(con, _row(con, "transactions", pk)), "seq": seq}


def _stale_check(con, table, cur, seen):
    if isinstance(seen, bool) or not isinstance(seen, int):
        raise _bad("bad_field", "seen must be the row's dateTimeModified in ms")
    have = None if cur["date_time_modified"] is None else int(cur["date_time_modified"]) * 1000
    if seen != have:
        raise StoreError(409, "stale", "the row changed since it was read", current=_api_any(con, table, cur))


def _edit_body(body, allowed):
    if not isinstance(body, dict):
        raise _bad("bad_json", "the body must be a JSON object")
    if set(body) - {"seen", "set"}:
        raise _bad("bad_field", "the body is {seen, set}")
    s = body.get("set")
    if not isinstance(s, dict) or not s:
        raise _bad("bad_field", "set must be a non-empty object")
    extra = sorted(set(s) - allowed)
    if extra:
        raise _bad("bad_field", f"not editable: {', '.join(extra)}")
    return body.get("seen"), s


def _bump(seen_ms: int, now_ms: int) -> int:
    """dateTimeModified = max(now, seen + 1) in ms, stored at drift's resolution (seconds)."""
    return max(now_ms // 1000, -(-(seen_ms + 1) // 1000))


def edit_transaction(con, pk: str, body: dict, by: str = "den", now_ms: int | None = None) -> dict:
    _actor(by)
    _writable(con)
    seen, s = _edit_body(body, TX_EDIT_FIELDS)
    now_ms = now_ms or _now_ms()
    _begin(con)
    try:
        cur = _row(con, "transactions", pk)
        if cur is None:
            raise StoreError(404, "not_found", f"no transaction {pk}")
        _stale_check(con, "transactions", cur, seen)
        v = _tx_values(con, s)
        new = {**cur, **v}
        if "amount" in v and "income" not in v:
            new["income"] = int(new["amount"] > 0) if new["amount"] != 0 else new["income"]
        _sign_ok(new["amount"], new["income"])
        new["date_time_modified"] = _bump(seen, now_ms)
        _put(con, "transactions", new)
        seq = _change(con, "transactions", pk, "edit", by, now_ms)
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return {"transaction": api_transaction(con, new), "seq": seq}


def _delete(con, table, pk, seen, by, now_ms, in_use=None) -> dict:
    _actor(by)
    _writable(con)
    now_ms = now_ms or _now_ms()
    _begin(con)
    try:
        cur = _row(con, table, pk)
        if cur is None:
            raise StoreError(404, "not_found", f"no {table[:-1]} {pk}")
        _stale_check(con, table, cur, seen)
        if in_use:
            n = in_use(con, pk)
            if n:
                raise StoreError(409, "in_use", f"{n} rows use {pk}", count=n)
        con.execute(f'DELETE FROM "{table}" WHERE "{PK_OF[table]}"=?', (pk,))
        con.execute("INSERT INTO delete_logs(delete_log_pk, entry_pk, type, date_time_modified) VALUES (?,?,?,?)",
                    (str(uuid.uuid4()), pk, DELETE_TYPE_OF[table], now_ms // 1000))
        seq = _change(con, table, pk, "delete", by, now_ms)
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return {"deleted": pk, "seq": seq}


def delete_transaction(con, pk: str, seen: int, by: str = "den", now_ms: int | None = None) -> dict:
    return _delete(con, "transactions", pk, seen, by, now_ms)


def _cat_in_use(con, pk) -> int:
    return con.execute("SELECT (SELECT COUNT(*) FROM transactions WHERE category_fk=?1 OR sub_category_fk=?1)"
                       " + (SELECT COUNT(*) FROM categories WHERE main_category_pk=?1)", (pk,)).fetchone()[0]


def delete_category(con, pk: str, seen: int, by: str = "den", now_ms: int | None = None) -> dict:
    return _delete(con, "categories", pk, seen, by, now_ms, in_use=_cat_in_use)


def _cat_values(con, f: dict, self_pk=None) -> dict:
    out = {}
    if "name" in f:
        out["name"] = _str(f["name"], "name", 1, 250)
    for api, col in (("colour", "colour"), ("iconName", "icon_name"), ("emojiIconName", "emoji_icon_name")):
        if api in f:
            out[col] = _str(f[api], api, 0, 250, nullable=True)
    if "income" in f:
        out["income"] = _bool(f["income"], "income")
    if "order" in f:
        out["order"] = _int(f["order"], "order")
    if "mainCategoryPk" in f:
        m = f["mainCategoryPk"]
        if m is not None:
            r = con.execute("SELECT main_category_pk FROM categories WHERE category_pk=?", (m,)).fetchone() \
                if isinstance(m, str) else None
            if r is None or r[0] is not None or m == self_pk:
                raise _bad("bad_ref", f"mainCategoryPk {m!r} is not a main category")
        out["main_category_pk"] = m
    return out


def add_category(con, body: dict, by: str = "den", now_ms: int | None = None) -> tuple[int, dict]:
    _actor(by)
    _writable(con)
    _check_fields(body, CAT_ADD_FIELDS)
    for req in ("name", "income"):
        if req not in body:
            raise _bad("bad_field", f"{req} is required")
    pk = _new_pk(body.get("categoryPk"), "categoryPk")
    now_ms = now_ms or _now_ms()
    _begin(con)
    try:
        v = _cat_values(con, body)
        for c in ("colour", "icon_name", "emoji_icon_name", "main_category_pk"):
            v.setdefault(c, None)
        cur = _row(con, "categories", pk)
        if cur is not None:
            con.execute("COMMIT")
            if all(cur[k] == val for k, val in v.items()):
                return 200, {"category": api_category(cur), "seq": _seq(con)}
            raise StoreError(409, "exists", f"category {pk} exists with other fields", current=api_category(cur))
        order = con.execute('SELECT COALESCE(MAX("order"), -1) + 1 FROM categories WHERE main_category_pk IS ?',
                            (v["main_category_pk"],)).fetchone()[0]
        row = {"category_pk": pk, **v, "date_created": now_ms // 1000, "date_time_modified": now_ms // 1000,
               "order": order, "method_added": None, "archived": 0}
        _put(con, "categories", row)
        seq = _change(con, "categories", pk, "add", by, now_ms)
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return 201, {"category": api_category(row), "seq": seq}


def edit_category(con, pk: str, body: dict, by: str = "den", now_ms: int | None = None) -> dict:
    _actor(by)
    _writable(con)
    seen, s = _edit_body(body, CAT_EDIT_FIELDS)
    now_ms = now_ms or _now_ms()
    _begin(con)
    try:
        cur = _row(con, "categories", pk)
        if cur is None:
            raise StoreError(404, "not_found", f"no category {pk}")
        _stale_check(con, "categories", cur, seen)
        v = _cat_values(con, s, self_pk=pk)
        if v.get("main_category_pk") and con.execute("SELECT 1 FROM categories WHERE main_category_pk=?",
                                                     (pk,)).fetchone():
            raise _bad("bad_ref", f"{pk} has subcategories, so it cannot become one")
        new = {**cur, **v, "date_time_modified": _bump(seen, now_ms)}
        _put(con, "categories", new)
        seq = _change(con, "categories", pk, "edit", by, now_ms)
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return {"category": api_category(new), "seq": seq}


def restore_conflict(con, conflict_id, by: str = "den", now_ms: int | None = None) -> dict:
    """POST conflict/{id}/restore: write `lost` back as a new edit stamped now. The current row becomes a
    conflict of its own (so a restore is reversible); a row deleted since then is restored as an add."""
    _actor(by)
    _writable(con)
    now_ms = now_ms or _now_ms()
    try:
        cid = int(conflict_id)
    except (TypeError, ValueError):
        raise StoreError(404, "not_found", f"no conflict {conflict_id}")
    _begin(con)
    try:
        c = con.execute("SELECT * FROM store_conflicts WHERE id=?", (cid,)).fetchone()
        if c is None or c["lost"] is None:
            raise StoreError(404, "not_found", f"no conflict {conflict_id}")
        table, pk, lost = c["table"], c["pk"], json.loads(c["lost"])
        cur = _row(con, table, pk)
        cols = _cols(con, table)
        row = {k: lost.get(k) for k in cols}
        if cur is None:
            row["date_time_modified"] = now_ms // 1000
            op = "add"
        else:
            row["date_time_modified"] = max(now_ms // 1000, (cur["date_time_modified"] or 0) + 1)
            _conflict(con, table, pk, now_ms, cur, row, _last_writer(con, table, pk), by)
            op = "edit"
        _put(con, table, row)
        seq = _change(con, table, pk, op, by, now_ms)
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    return {"row": _api_any(con, table, row), "seq": seq}


# ---- READS ----------------------------------------------------------------------------------------

def tz() -> ZoneInfo:
    return ZoneInfo(os.environ.get("CLARITY_TZ") or "Asia/Shanghai")


def month_bounds(ym: str) -> tuple[int, int]:
    """'YYYY-MM' -> [start, end) epoch seconds in CLARITY_TZ. 400 bad_query when malformed."""
    m = YM.match(ym or "")
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise _bad("bad_query", "month must be YYYY-MM")
    y, mo = int(m.group(1)), int(m.group(2))
    z = tz()
    start = datetime(y, mo, 1, tzinfo=z)
    end = datetime(y + (mo == 12), mo % 12 + 1, 1, tzinfo=z)
    return int(start.timestamp()), int(end.timestamp())


def _cursor_enc(date_s, pk) -> str:
    return base64.urlsafe_b64encode(json.dumps([date_s, pk]).encode()).decode().rstrip("=")


def _cursor_dec(c):
    try:
        d, pk = json.loads(base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)))
        if not isinstance(d, int) or not isinstance(pk, str):
            raise ValueError
        return d, pk
    except Exception:
        raise _bad("bad_query", "before is not a cursor this store made")


def _limit(raw, lo, hi, default):
    if raw is None:
        return default
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise _bad("bad_query", f"limit must be {lo} to {hi}")
    if not lo <= n <= hi:
        raise _bad("bad_query", f"limit must be {lo} to {hi}")
    return n


def list_transactions(con, month=None, wallet=None, category=None, q=None, before=None, limit=None) -> dict:
    """GET transactions. Order: dateCreated newest first, then transactionPk (ascending)."""
    _seeded(con)
    n = _limit(limit, 1, 500, 100)
    where, args = [], []
    if month is not None:
        s, e = month_bounds(month)
        where.append("date_created >= ? AND date_created < ?")
        args += [s, e]
    if wallet is not None:
        where.append("wallet_fk = ?")
        args.append(wallet)
    if category is not None:
        where.append("(category_fk = ? OR sub_category_fk = ?)")
        args += [category, category]
    if q is not None:
        if not isinstance(q, str) or not 1 <= len(q) <= 100:
            raise _bad("bad_query", "q must be 1 to 100 characters")
        where.append("(instr(lower(name), lower(?)) > 0 OR instr(lower(note), lower(?)) > 0)")
        args += [q, q]
    if before is not None:
        d, pk = _cursor_dec(before)
        where.append("(date_created < ? OR (date_created = ? AND transaction_pk > ?))")
        args += [d, d, pk]
    sql = "SELECT * FROM transactions" + (" WHERE " + " AND ".join(where) if where else "") + \
        " ORDER BY date_created DESC, transaction_pk ASC LIMIT ?"
    rows = [dict(r) for r in con.execute(sql, args + [n + 1])]
    nxt = _cursor_enc(rows[n - 1]["date_created"], rows[n - 1]["transaction_pk"]) if len(rows) > n else None
    return {"transactions": [api_transaction(con, r) for r in rows[:n]], "next": nxt}


def get_transaction(con, pk) -> dict:
    _seeded(con)
    r = _row(con, "transactions", pk)
    if r is None:
        raise StoreError(404, "not_found", f"no transaction {pk}")
    return {"transaction": api_transaction(con, r)}


def month_view(con, ym: str, wallet=None) -> dict:
    """GET month/{YYYY-MM}: paid transactions dated in the month (unpaid upcoming rows left out), per
    currency; an expense is a negative number in `expense`. No conversion between currencies."""
    _seeded(con)
    s, e = month_bounds(ym)
    sql = ("SELECT t.*, w.currency AS wcur, w.name AS wname, c.name AS cname FROM transactions t "
           "LEFT JOIN wallets w ON w.wallet_pk = t.wallet_fk LEFT JOIN categories c ON c.category_pk = t.category_fk "
           "WHERE t.paid = 1 AND t.date_created >= ? AND t.date_created < ?")
    args = [s, e]
    if wallet is not None:
        sql += " AND t.wallet_fk = ?"
        args.append(wallet)
    totals, by_cat, by_wallet, by_day = {}, {}, {}, {}
    z = tz()
    for r in con.execute(sql, args):
        cur = (r["wcur"] or "").upper()
        amt = r["amount"] or 0.0
        inc, exp = (amt, 0.0) if amt > 0 else (0.0, amt)
        t = totals.setdefault(cur, {"currency": cur, "income": 0.0, "expense": 0.0, "net": 0.0, "count": 0})
        c = by_cat.setdefault((cur, r["category_fk"]), {"currency": cur, "categoryPk": r["category_fk"],
                                                        "name": r["cname"], "income": 0.0, "expense": 0.0, "count": 0})
        w = by_wallet.setdefault(r["wallet_fk"], {"walletPk": r["wallet_fk"], "name": r["wname"], "currency": cur,
                                                  "income": 0.0, "expense": 0.0, "net": 0.0, "count": 0})
        day = datetime.fromtimestamp(r["date_created"], z).strftime("%Y-%m-%d")
        d = by_day.setdefault((day, cur), {"day": day, "currency": cur, "income": 0.0, "expense": 0.0})
        for acc in (t, c, w, d):
            acc["income"] += inc
            acc["expense"] += exp
            if "net" in acc:
                acc["net"] += amt
            if "count" in acc:
                acc["count"] += 1
    rnd = lambda xs: [{k: (round(v, 6) if isinstance(v, float) else v) for k, v in x.items()} for x in xs]  # noqa: E731
    return {"month": ym,
            "totals": rnd(sorted(totals.values(), key=lambda x: x["currency"])),
            "byCategory": rnd(sorted(by_cat.values(), key=lambda x: (x["currency"], x["expense"], -x["income"], x["categoryPk"]))),
            "byWallet": rnd(sorted(by_wallet.values(), key=lambda x: (x["currency"], x["walletPk"]))),
            "byDay": rnd(sorted(by_day.values(), key=lambda x: (x["day"], x["currency"])))}


def categories(con) -> dict:
    _seeded(con)
    return {"categories": [api_category(dict(r)) for r in
                           con.execute('SELECT * FROM categories ORDER BY main_category_pk IS NOT NULL, "order", category_pk')]}


def wallets(con) -> dict:
    _seeded(con)
    return {"wallets": [api_wallet(dict(r)) for r in con.execute('SELECT * FROM wallets ORDER BY "order", wallet_pk')]}


def budgets(con) -> dict:
    _seeded(con)
    return {"budgets": [api_row(dict(r)) for r in con.execute('SELECT * FROM budgets ORDER BY "order", budget_pk')]}


def objectives(con) -> dict:
    _seeded(con)
    return {"objectives": [api_row(dict(r)) for r in
                           con.execute('SELECT * FROM objectives ORDER BY "order", objective_pk')]}


def list_conflicts(con, before=None, limit=None) -> dict:
    """GET conflicts: newest first; `before` is the last page's `next` (a conflict id)."""
    n = _limit(limit, 1, 200, 50)
    args, sql = [], "SELECT * FROM store_conflicts"
    if before is not None:
        try:
            b = int(before)
        except (TypeError, ValueError):
            raise _bad("bad_query", "before is not a cursor this store made")
        sql += " WHERE id < ?"
        args.append(b)
    rows = list(con.execute(sql + " ORDER BY id DESC LIMIT ?", args + [n + 1]))
    out = []
    for r in rows[:n]:
        lost = json.loads(r["lost"]) if r["lost"] else None
        won = json.loads(r["won"]) if r["won"] else None
        out.append({"id": str(r["id"]), "table": r["table"], "pk": r["pk"], "at": r["at"],
                    "lost": _api_any(con, r["table"], lost), "won": _api_any(con, r["table"], won),
                    "lostFrom": r["lost_from"], "wonFrom": r["won_from"]})
    return {"conflicts": out, "next": str(rows[n - 1]["id"]) if len(rows) > n else None}


def prune_changes(con, now_ms: int | None = None) -> None:
    """Drop feed entries older than 30 days; remember the highest dropped seq (a `since` below it is gone)."""
    now_ms = now_ms or _now_ms()
    cut = now_ms - CHANGES_KEEP_MS
    r = con.execute("SELECT MAX(seq) FROM store_changes WHERE ts < ?", (cut,)).fetchone()[0]
    if r:
        top = con.execute("SELECT MAX(seq) FROM store_changes").fetchone()[0]
        _set_meta(con, "changes_floor", max(r, int(_meta(con, "changes_floor", 0))))
        # keep the newest row so AUTOINCREMENT and _seq() never go backwards
        con.execute("DELETE FROM store_changes WHERE seq <= ? AND seq < ?", (r, top))


def changes_since(con, since: int) -> dict:
    """GET changes (the wait is store-api's): one entry per (table, pk), the newest, seq > since, oldest
    first, at most 500. 410 gone if `since` is older than the kept feed."""
    if isinstance(since, bool) or not isinstance(since, int) or since < 0:
        raise _bad("bad_query", "since must be a seq")
    if since < int(_meta(con, "changes_floor", 0)):
        raise StoreError(410, "gone", "since is older than the kept feed: reload, then use health's seq")
    rows = list(con.execute(
        'SELECT c.seq, c."table", c.pk, c.op, c.ts, c.by FROM store_changes c JOIN '
        '(SELECT MAX(seq) AS seq FROM store_changes WHERE seq > ? GROUP BY "table", pk) m ON m.seq = c.seq '
        'ORDER BY c.seq LIMIT ?', (since, CHANGES_CAP + 1)))
    capped = len(rows) > CHANGES_CAP
    rows = rows[:CHANGES_CAP]
    seq = rows[-1]["seq"] if capped else max(_seq(con), since if not rows else rows[-1]["seq"])
    return {"seq": seq, "changes": [dict(r) for r in rows]}


def health(con) -> dict:
    seeded = _meta(con, "seeded_at")
    return {"ok": seeded is not None and _meta(con, "schema_mismatch") is None, "schema": SCHEMA_VERSION,
            "seq": _seq(con), "seededAt": int(seeded) if seeded else None,
            "lastSync": {r["key"][5:]: int(r["value"]) for r in
                         con.execute("SELECT key, value FROM store_meta WHERE key LIKE 'sync:%' ORDER BY key")}}


# ---- PUBLISH: the store as a Cashew sync snapshot -------------------------------------------------

def publish(store_path: str, out_path: str) -> Path:
    """Write the store as the file createSyncBackup uploads: a whole schema-48 database (user_version 48),
    without the store's own tables, so a phone can merge it as another device's sync-<id>.sqlite."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{uuid.uuid4().hex[:8]}.part")
    con = sqlite3.connect(store_path, timeout=30)
    try:
        con.execute("VACUUM INTO ?", (str(tmp),))
    finally:
        con.close()
    try:
        c = sqlite3.connect(tmp, isolation_level=None)
        try:
            for t in [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'store\\_%' ESCAPE '\\'")]:
                c.execute(f'DROP TABLE "{t}"')
            c.execute("DELETE FROM sqlite_sequence WHERE name LIKE 'store\\_%' ESCAPE '\\'")
            c.execute("PRAGMA journal_mode=DELETE")
            c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            c.execute("VACUUM")
        finally:
            c.close()
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


# ---- SEED -----------------------------------------------------------------------------------------

def has_data(con) -> bool:
    if _meta(con, "seeded_at") is not None:
        return True
    return any(con.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone() for t in V48_TABLES)


def seed(con, src_path, force: bool = False, now_ms: int | None = None) -> dict:
    """Load a schema-48 database into an empty store. -> counts per table, month range, per-month totals
    (paid rows, per currency). Refuses a store that has data unless force (which empties it first)."""
    found = _snapshot_version(src_path)
    if found != SCHEMA_VERSION:
        raise SchemaMismatch(found)
    if has_data(con) and not force:
        raise StoreError(409, "exists", "the store already has data (use --force to replace it)")
    # Attach a private copy, so nothing (not even a -wal/-shm) is ever written beside the source.
    td = tempfile.mkdtemp(prefix="clarity-seed-")
    copy = Path(td) / "src.sqlite"
    shutil.copyfile(src_path, copy)
    for side in ("-wal",):
        if Path(str(src_path) + side).is_file():
            shutil.copyfile(str(src_path) + side, str(copy) + side)
    con.execute("ATTACH DATABASE ? AS src", (str(copy),))
    try:
        _begin(con)
        try:
            for t in V48_TABLES:
                con.execute(f'DELETE FROM main."{t}"')
            for t in ("store_changes", "store_conflicts", "store_meta"):
                con.execute(f"DELETE FROM {t}")
            for t in V48_TABLES:
                got = set(_cols(con, t, "src"))
                cols = [c for c in _cols(con, t) if c in got]
                if not cols:
                    continue
                q = ", ".join(f'"{c}"' for c in cols)
                con.execute(f'INSERT INTO main."{t}" ({q}) SELECT {q} FROM src."{t}"')
            _set_meta(con, "seeded_at", now_ms or _now_ms())
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.execute("DETACH DATABASE src")
        shutil.rmtree(td, ignore_errors=True)
    return seed_report(con)


def seed_report(con) -> dict:
    counts = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in V48_TABLES}
    z = tz()
    months: dict[str, dict[str, dict]] = {}
    for r in con.execute("SELECT t.date_created, t.amount, w.currency FROM transactions t "
                         "LEFT JOIN wallets w ON w.wallet_pk = t.wallet_fk WHERE t.paid = 1"):
        ym = datetime.fromtimestamp(r[0], z).strftime("%Y-%m")
        cur = (r[2] or "").upper()
        m = months.setdefault(ym, {}).setdefault(cur, {"income": 0.0, "expense": 0.0, "count": 0})
        m["income" if r[1] > 0 else "expense"] += r[1]
        m["count"] += 1
    keys = sorted(months)
    return {"counts": counts, "months": {"first": keys[0] if keys else None, "last": keys[-1] if keys else None},
            "totals": {k: {c: {kk: round(vv, 6) if isinstance(vv, float) else vv for kk, vv in v.items()}
                           for c, v in sorted(months[k].items())} for k in keys}}
