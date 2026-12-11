"""clarity-store over HTTP: /api/v2/store/, exactly as docs/store-api.md pins it.

The data rules live in store.py; this module is the edge: auth (scopes `store`, `store-edit`), the
query names each route takes, the 64 KiB body cap, X-Clarity-Actor, Cache-Control: no-store, and the
long-poll of GET changes.

Long-poll: every write through this API bumps a generation counter under one asyncio.Condition and
wakes every waiter, which re-reads the feed. A waiter sleeps on the condition (no polling) for at most
`wait` seconds; at most MAX_WAITERS sleep at once, any more are answered as wait=0. A write made in
another process (the CLI) does not wake a waiter; it is seen by the next call.
"""
import asyncio
import json
import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import db, store
from .errors import ApiError
from .store import StoreError

PREFIX = "/api/v2/store"
MAX_BODY = 64 * 1024
WAIT_MAX = 25
MAX_WAITERS = 16
PATH_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
ACTOR = store.ACTOR


class Feed:
    """The wake-up for GET changes?wait: a generation counter under one condition."""

    def __init__(self):
        self.gen = 0
        self.waiters = 0
        self._cond: asyncio.Condition | None = None

    def cond(self) -> asyncio.Condition:
        if self._cond is None:
            self._cond = asyncio.Condition()
        return self._cond

    async def notify(self) -> None:
        c = self.cond()
        async with c:
            self.gen += 1
            c.notify_all()

    async def sleep(self, gen: int, timeout: float) -> None:
        """Until the generation moves past `gen`, or `timeout` seconds."""
        c = self.cond()
        async with c:
            try:
                await asyncio.wait_for(c.wait_for(lambda: self.gen != gen), timeout)
            except asyncio.TimeoutError:
                pass


def _bad(code: str, msg: str) -> StoreError:
    return StoreError(400, code, msg)


def _queries(request: Request, allowed: tuple = ()) -> dict:
    q = request.query_params
    extra = sorted(set(q.keys()) - set(allowed))
    if extra:
        raise _bad("bad_query", f"unknown query: {', '.join(extra)}")
    for k in q.keys():
        if len(q.getlist(k)) > 1:
            raise _bad("bad_query", f"{k} given more than once")
    return {k: q.get(k) for k in allowed if k in q}


def _int_query(raw, name: str, lo: int, hi: int | None = None) -> int:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise _bad("bad_query", f"{name} must be an integer")
    if n < lo or (hi is not None and n > hi):
        raise _bad("bad_query", f"{name} must be {lo} to {hi}" if hi is not None else f"{name} must be >= {lo}")
    return n


def _path_id(v: str, what: str = "id") -> str:
    if not PATH_ID.match(v or ""):
        raise _bad("bad_id", f"{what} must match [A-Za-z0-9-]{{1,64}}")
    return v


def mount(app: FastAPI, need, store_path: str) -> None:
    """Add the store routes to `app`. `need(scope)` is app.py's auth dependency factory."""
    feed = Feed()
    app.state.store_feed = feed
    inited = {"done": False}

    @app.middleware("http")
    async def _no_store(request: Request, call_next):
        resp = await call_next(request)
        if request.url.path == PREFIX or request.url.path.startswith(PREFIX + "/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    async def who(request: Request, edit: bool) -> str:
        """Authenticate (401 unauthorized, 403 missing_scope) -> the name writes are recorded under."""
        def check():
            try:
                return need("store")(request)
            except ApiError as e:
                if e.status == 401:
                    raise ApiError(401, "unauthorized", e.message)
                raise
        dev = await run_in_threadpool(check)
        if edit and "store-edit" not in dev["scopes"]:
            raise ApiError(403, "missing_scope", "this device lacks the store-edit scope")
        actor = request.headers.get("x-clarity-actor")
        if actor is not None:
            if not ACTOR.match(actor):
                raise _bad("bad_field", "X-Clarity-Actor must match [A-Za-z0-9._-]{1,64}")
            return actor
        return dev["name"]

    def _open():
        if not Path(store_path).is_file():
            return None
        if not inited["done"]:
            store.init(store_path)
            inited["done"] = True
        return db.connect(store_path)

    async def run(fn, *, seeded=True):
        def act():
            con = _open()
            if con is None:
                if seeded:
                    raise StoreError(503, "store_not_seeded", "the store has no data yet")
                return fn(None)
            try:
                if seeded:
                    store._seeded(con)
                return fn(con)
            finally:
                con.close()
        return await run_in_threadpool(act)

    async def body_of(request: Request) -> dict:
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_BODY:
            raise StoreError(413, "too_large", f"a body may be at most {MAX_BODY} bytes")
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > MAX_BODY:
                raise StoreError(413, "too_large", f"a body may be at most {MAX_BODY} bytes")
        try:
            out = json.loads(bytes(buf).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise _bad("bad_json", "the body is not JSON")
        if not isinstance(out, dict):
            raise _bad("bad_json", "the body must be a JSON object")
        return out

    def answer(body, status=200):
        return JSONResponse(body, status_code=status)

    async def wrote(result, status=200):
        await feed.notify()
        return answer(result, status)

    # ---- reads ------------------------------------------------------------------------------
    @app.get(PREFIX + "/health")
    async def health(request: Request):
        await who(request, False)
        _queries(request)

        def fn(con):
            if con is None:
                return {"ok": False, "schema": store.SCHEMA_VERSION, "seq": 0, "seededAt": None, "lastSync": {}}
            return store.health(con)
        return answer(await run(fn, seeded=False))

    @app.get(PREFIX + "/transactions")
    async def list_transactions(request: Request):
        await who(request, False)
        q = _queries(request, ("month", "wallet", "category", "q", "before", "limit"))
        return answer(await run(lambda con: store.list_transactions(con, **q)))

    @app.get(PREFIX + "/transaction/{pk}")
    async def get_transaction(pk: str, request: Request):
        await who(request, False)
        _queries(request)
        _path_id(pk, "pk")
        return answer(await run(lambda con: store.get_transaction(con, pk)))

    @app.get(PREFIX + "/month/{ym}")
    async def month(ym: str, request: Request):
        await who(request, False)
        q = _queries(request, ("wallet",))
        return answer(await run(lambda con: store.month_view(con, ym, q.get("wallet"))))

    @app.get(PREFIX + "/categories")
    async def categories(request: Request):
        await who(request, False)
        _queries(request)
        return answer(await run(store.categories))

    @app.get(PREFIX + "/wallets")
    async def wallets(request: Request):
        await who(request, False)
        _queries(request)
        return answer(await run(store.wallets))

    @app.get(PREFIX + "/budgets")
    async def budgets(request: Request):
        await who(request, False)
        _queries(request)
        return answer(await run(store.budgets))

    @app.get(PREFIX + "/objectives")
    async def objectives(request: Request):
        await who(request, False)
        _queries(request)
        return answer(await run(store.objectives))

    @app.get(PREFIX + "/conflicts")
    async def conflicts(request: Request):
        await who(request, False)
        q = _queries(request, ("before", "limit"))
        return answer(await run(lambda con: store.list_conflicts(con, **q)))

    @app.get(PREFIX + "/changes")
    async def changes(request: Request):
        await who(request, False)
        q = _queries(request, ("since", "wait"))
        since = _int_query(q["since"], "since", 0) if "since" in q else 0
        wait = _int_query(q["wait"], "wait", 0, WAIT_MAX) if "wait" in q else 0
        gen = feed.gen
        res = await run(lambda con: store.changes_since(con, since))
        if res["changes"] or wait == 0 or feed.waiters >= MAX_WAITERS:
            return answer(res)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        feed.waiters += 1
        try:
            while True:
                left = deadline - loop.time()
                if left <= 0:
                    return answer(res)
                await feed.sleep(gen, left)
                gen = feed.gen
                res = await run(lambda con: store.changes_since(con, since))
                if res["changes"]:
                    return answer(res)
        finally:
            feed.waiters -= 1

    # ---- writes -----------------------------------------------------------------------------
    @app.post(PREFIX + "/transactions/add")
    async def add_transaction(request: Request):
        by = await who(request, True)
        _queries(request)
        body = await body_of(request)
        status, res = await run(lambda con: store.add_transaction(con, body, by))
        return await wrote(res, status) if status == 201 else answer(res, status)

    @app.post(PREFIX + "/transaction/{pk}/edit")
    async def edit_transaction(pk: str, request: Request):
        by = await who(request, True)
        _queries(request)
        _path_id(pk, "pk")
        body = await body_of(request)
        return await wrote(await run(lambda con: store.edit_transaction(con, pk, body, by)))

    @app.delete(PREFIX + "/transaction/{pk}")
    async def delete_transaction(pk: str, request: Request):
        by = await who(request, True)
        q = _queries(request, ("seen",))
        _path_id(pk, "pk")
        if "seen" not in q:
            raise _bad("bad_query", "seen is required")
        seen = _int_query(q["seen"], "seen", 0)
        return await wrote(await run(lambda con: store.delete_transaction(con, pk, seen, by)))

    @app.post(PREFIX + "/categories/add")
    async def add_category(request: Request):
        by = await who(request, True)
        _queries(request)
        body = await body_of(request)
        status, res = await run(lambda con: store.add_category(con, body, by))
        return await wrote(res, status) if status == 201 else answer(res, status)

    @app.post(PREFIX + "/category/{pk}/edit")
    async def edit_category(pk: str, request: Request):
        by = await who(request, True)
        _queries(request)
        _path_id(pk, "pk")
        body = await body_of(request)
        return await wrote(await run(lambda con: store.edit_category(con, pk, body, by)))

    @app.delete(PREFIX + "/category/{pk}")
    async def delete_category(pk: str, request: Request):
        by = await who(request, True)
        q = _queries(request, ("seen",))
        _path_id(pk, "pk")
        if "seen" not in q:
            raise _bad("bad_query", "seen is required")
        seen = _int_query(q["seen"], "seen", 0)
        return await wrote(await run(lambda con: store.delete_category(con, pk, seen, by)))

    @app.post(PREFIX + "/conflict/{cid}/restore")
    async def restore(cid: str, request: Request):
        by = await who(request, True)
        _queries(request)
        _path_id(cid, "id")
        return await wrote(await run(lambda con: store.restore_conflict(con, cid, by)))
