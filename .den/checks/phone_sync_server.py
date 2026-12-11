"""For check_phone_sync.sh: a real clarity-server with a fake seeded store, for the app's own sync code.

    server/.venv/bin/python .den/checks/phone_sync_server.py OUT.json STOPFILE

Hermetic: a temp home, made-up schema-48 rows (check_sync_server.make_db's shape: 2 wallets, 3 categories,
6 transactions), the real app under uvicorn on a free loopback port. Pairs `phone-a` and `phone-b`
(backup + sync) and `den` (store, store-edit), copies the seed database to the phones' starting file, then
writes OUT.json {base, tokenA, tokenB, tokenDen, seed} and serves until STOPFILE exists. No real data,
no real token.
"""
import json
import shutil
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from server_common import SERVER, Server, need, need_server_package, tmpdir  # noqa: E402

sys.path.insert(0, str(SERVER))
need_server_package()
from clarity_server import store  # noqa: E402

T0 = 1767196800  # 2026-01-01 00:00 Asia/Shanghai, seconds


def make_db(path: Path) -> Path:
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
                  [(pk, n, a, cf, w, T0 + 86400 * i, T0, int(a > 0)) for i, (pk, n, a, cf, w) in enumerate(rows)])
    c.execute("PRAGMA user_version=48")
    c.commit()
    c.close()
    return path


def main():
    out, stop = Path(sys.argv[1]), Path(sys.argv[2])
    home = tmpdir("clarity-phone-sync-")
    try:
        seed = make_db(home / "seed.sqlite")
        with Server(home=home / "srv") as srv:
            srv.cli("store", "seed", "--from", str(seed))
            tok_a, tok_b = srv.pair("phone-a"), srv.pair("phone-b")
            srv.cli("device", "grant", "phone-a", "sync")
            srv.cli("device", "grant", "phone-b", "sync")
            tok_den = srv.pair("den")
            srv.cli("device", "grant", "den", "store", "store-edit")
            phone_seed = home / "phone-seed.sqlite"
            shutil.copy(seed, phone_seed)
            tmp = out.with_suffix(".tmp")
            tmp.write_text(json.dumps({"base": srv.base, "tokenA": tok_a, "tokenB": tok_b, "tokenDen": tok_den,
                                       "seed": str(phone_seed)}))
            tmp.replace(out)
            print(f"phone-sync server on {srv.base}", flush=True)
            while not stop.exists():
                time.sleep(0.2)
    finally:
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    main()
