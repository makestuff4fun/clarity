"""Cashew's own sync against the clarity-store: /api/v2/sync/, device scope `sync`.

Cashew (budget/lib/struct/syncClient.dart, _syncData) uploads its whole database as
"sync-<clientID>.sqlite", lists the other "sync-*" files, downloads each one whose modified time is
after the time it last synced with that client, and merges the newer rows and DeleteLogs. Here the store
is the one other client: shaped for the app's SyncBackend (listFiles / uploadFile / downloadFile).

    POST upload?name=sync-<clientID>.sqlite   raw SQLite body (<= 64 MiB): kept as the device's latest
                                              sync file, then store.merge'd as that paired device
    GET  files                                [{id, name, modified, bytes}]: the store's snapshot only
    GET  file/{id}                            the bytes; "store" is re-published when it changed

Only the store's own snapshot is listed (id "store", name "sync-store.sqlite", modified = the store's
last change). The store is the hub: it holds every device's rows and re-publishes their DeleteLogs, so
other phones' files are not needed, and listing them would let a phone apply them with Cashew's
incoming-always-wins rule over the store's newer-wins result. See .den/checks/NOTES.md (sync-server).

Device files live in <CLARITY_DATA>/sync/<id>.sqlite, with a row in the store's store_sync_files.
The published snapshot is <CLARITY_DATA>/sync/store.sqlite.
"""
import hashlib
import os
import re
import threading
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from . import db, store
from .errors import ApiError
from .store import SchemaMismatch, StoreError

PREFIX = "/api/v2/sync"
MAX_BYTES = 64 * 1024 * 1024
STORE_ID = "store"
STORE_NAME = "sync-store.sqlite"
NAME = re.compile(r"^sync-[^/\\\x00-\x1f]{1,200}\.sqlite$")
ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
DDL = """CREATE TABLE IF NOT EXISTS store_sync_files (
    device TEXT PRIMARY KEY, id TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    modified INTEGER NOT NULL, bytes INTEGER NOT NULL)"""


def actor_of(device: str) -> str:
    """A paired device's name as the store's `by` ([A-Za-z0-9._-]{1,64})."""
    a = re.sub(r"[^A-Za-z0-9._-]", "-", device)[:64]
    return a or "device"


def file_id(device: str) -> str:
    return "d-" + hashlib.sha256(device.encode()).hexdigest()[:16]


def store_modified(con) -> int:
    """The time (ms) of the store's last change: newest store_changes entry, or the seed."""
    t = con.execute("SELECT MAX(ts) FROM store_changes").fetchone()[0] or 0
    return max(int(t), int(store._meta(con, "seeded_at", 0)))


def mount(app: FastAPI, need, store_path: str, data_dir: str) -> None:
    sync_dir = Path(data_dir) / "sync"
    publish_lock = threading.Lock()

    @app.middleware("http")
    async def _no_store(request: Request, call_next):
        resp = await call_next(request)
        if request.url.path.startswith(PREFIX + "/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def open_seeded():
        if not Path(store_path).is_file():
            raise StoreError(503, "store_not_seeded", "the store has no data yet")
        store.init(store_path)
        con = db.connect(store_path)
        try:
            store._seeded(con)
            con.execute(DDL)
        except BaseException:
            con.close()
            raise
        return con

    def entry(row) -> dict:
        return {"id": row["id"], "name": row["name"], "modified": row["modified"], "bytes": row["bytes"]}

    def store_entry(con) -> dict:
        snap = sync_dir / "store.sqlite"
        size = snap.stat().st_size if snap.is_file() else None
        return {"id": STORE_ID, "name": STORE_NAME, "modified": store_modified(con),
                "bytes": size if size is not None else Path(store_path).stat().st_size}

    @app.post(PREFIX + "/upload")
    async def upload(request: Request, dev: dict = Depends(need("sync"))):
        name = request.query_params.get("name", "")
        if set(request.query_params.keys()) - {"name"} or not NAME.match(name) or name == STORE_NAME:
            raise ApiError(400, "bad_query", "name must be sync-<clientID>.sqlite")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_BYTES:
            raise ApiError(413, "too_large", f"a sync file may be at most {MAX_BYTES} bytes")
        sync_dir.mkdir(parents=True, exist_ok=True)
        tmp = sync_dir / f".upload-{uuid.uuid4().hex}.part"
        size = 0
        try:
            with open(tmp, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ApiError(413, "too_large", f"a sync file may be at most {MAX_BYTES} bytes")
                    f.write(chunk)
            if size == 0:
                raise ApiError(400, "bad_input", "the body is empty")

            def act():
                con = open_seeded()
                try:
                    try:
                        res = store.merge(con, str(tmp), actor_of(dev["name"]))
                    except SchemaMismatch as e:
                        raise StoreError(409, "schema_mismatch", e.message)
                    fid = file_id(dev["name"])
                    os.replace(tmp, sync_dir / f"{fid}.sqlite")
                    now = store._now_ms()
                    con.execute("INSERT OR REPLACE INTO store_sync_files(device, id, name, modified, bytes) "
                                "VALUES (?,?,?,?,?)", (dev["name"], fid, name, now, size))
                    applied = dict(res["applied"])
                    if res["deleted"]:
                        applied["deleted"] = res["deleted"]
                    return {"id": fid, "name": name, "modified": now, "bytes": size, "merged": applied,
                            "conflicts": res["conflicts"]}
                finally:
                    con.close()
            out = await run_in_threadpool(act)
        finally:
            tmp.unlink(missing_ok=True)
        if hasattr(app.state, "store_feed"):
            await app.state.store_feed.notify()  # wake GET changes?wait waiters on the store API
        return JSONResponse(out)

    @app.get(PREFIX + "/files")
    def files(request: Request, dev: dict = Depends(need("sync"))):
        if request.query_params:
            raise ApiError(400, "bad_query", "files takes no query")
        con = open_seeded()
        try:
            return JSONResponse([store_entry(con)])
        finally:
            con.close()

    @app.get(PREFIX + "/file/{fid}")
    def file(fid: str, dev: dict = Depends(need("sync"))):
        if not ID.match(fid):
            raise ApiError(400, "bad_id", "id must match [A-Za-z0-9-]{1,64}")
        con = open_seeded()
        try:
            if fid == STORE_ID:
                with publish_lock:
                    snap = sync_dir / "store.sqlite"
                    mod = store_modified(con)
                    if not snap.is_file() or int(store._meta(con, "sync_published_at", -1)) != mod:
                        store.publish(store_path, str(snap))
                        store._set_meta(con, "sync_published_at", mod)
                    return FileResponse(snap, media_type="application/octet-stream",
                                        headers={"X-Clarity-Modified": str(mod)})
            row = con.execute("SELECT * FROM store_sync_files WHERE id=?", (fid,)).fetchone()
        finally:
            con.close()
        p = sync_dir / f"{fid}.sqlite"
        if row is None or not p.is_file():
            raise ApiError(404, "not_found", "no such sync file")
        return FileResponse(p, media_type="application/octet-stream")
