"""SQLite-backed state: orders, releases, idempotency, deliveries, approvals."""
import json
import sqlite3
import threading
import time
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "harness.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

_lock = threading.Lock()


def _conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_db():
    with _lock, _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                run_id TEXT,
                kind TEXT,
                product_id TEXT,
                client_name TEXT,
                request_text TEXT,
                world_json TEXT,
                virtual_now TEXT,
                state TEXT,
                stage TEXT,
                note TEXT,
                release_version TEXT,
                submit_response_json TEXT,
                created_at REAL,
                updated_at REAL
            );
            CREATE TABLE IF NOT EXISTS releases (
                product_id TEXT,
                version TEXT,
                order_id TEXT,
                repo_url TEXT,
                commit_sha TEXT,
                notes TEXT,
                live INTEGER DEFAULT 0,
                created_at REAL,
                PRIMARY KEY (product_id, version)
            );
            CREATE TABLE IF NOT EXISTS idempotency (
                key TEXT PRIMARY KEY,
                result_json TEXT,
                created_at REAL
            );
            CREATE TABLE IF NOT EXISTS deliveries (
                request_id TEXT PRIMARY KEY,
                product_id TEXT,
                kind TEXT,
                served_by_version TEXT,
                status TEXT,
                summary TEXT,
                payload_json TEXT,
                result_json TEXT,
                created_at REAL
            );
            CREATE TABLE IF NOT EXISTS approvals (
                approval_id TEXT PRIMARY KEY,
                ticket_id TEXT,
                order_ref TEXT,
                line_ref TEXT,
                amount REAL,
                idempotency_key TEXT,
                decision TEXT,
                product_id TEXT,
                action TEXT,
                customer_id TEXT,
                sku TEXT,
                free_label INTEGER DEFAULT 0,
                created_at REAL
            );
            CREATE TABLE IF NOT EXISTS webhook_dedup (
                webhook_id TEXT PRIMARY KEY,
                event_type TEXT,
                event_key TEXT,
                created_at REAL
            );
            """
        )
        # Lightweight migration for a DB created before a column existed: add any
        # columns the schema above declares that an already-existing table lacks,
        # rather than requiring a destructive rebuild mid-run.
        for table, coldefs in (
            ("orders", ["submit_response_json TEXT"]),
            ("approvals", ["action TEXT", "customer_id TEXT", "sku TEXT", "free_label INTEGER DEFAULT 0"]),
        ):
            existing = {row["name"] for row in c.execute(f"PRAGMA table_info({table})")}
            for coldef in coldefs:
                col_name = coldef.split()[0]
                if col_name not in existing:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {coldef}")


def upsert_order(**kw):
    kw["updated_at"] = time.time()
    with _lock, _conn() as c:
        cols = list(kw.keys())
        existing = c.execute("SELECT 1 FROM orders WHERE order_id=?", (kw["order_id"],)).fetchone()
        if existing:
            set_clause = ", ".join(f"{k}=?" for k in cols)
            c.execute(f"UPDATE orders SET {set_clause} WHERE order_id=?", [kw[k] for k in cols] + [kw["order_id"]])
        else:
            kw.setdefault("created_at", time.time())
            cols = list(kw.keys())
            placeholders = ", ".join(["?"] * len(cols))
            c.execute(f"INSERT INTO orders ({', '.join(cols)}) VALUES ({placeholders})", [kw[k] for k in cols])


def get_order(order_id):
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
        return dict(row) if row else None


def get_live_order_for_product(product_id):
    with _lock, _conn() as c:
        row = c.execute(
            "SELECT * FROM orders WHERE product_id=? AND state='live' ORDER BY updated_at DESC LIMIT 1",
            (product_id,),
        ).fetchone()
        return dict(row) if row else None


def add_release(product_id, version, order_id, repo_url=None, commit_sha=None, notes=None, live=False):
    with _lock, _conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO releases (product_id, version, order_id, repo_url, commit_sha, notes, live, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (product_id, version, order_id, repo_url, commit_sha, notes, int(live), time.time()),
        )
        if live:
            c.execute("UPDATE releases SET live=0 WHERE product_id=? AND version<>?", (product_id, version))


def get_live_release(product_id):
    with _lock, _conn() as c:
        row = c.execute(
            "SELECT * FROM releases WHERE product_id=? AND live=1 ORDER BY created_at DESC LIMIT 1", (product_id,)
        ).fetchone()
        return dict(row) if row else None


def idempotent_once(key, compute_fn):
    """Run compute_fn() at most once per key; subsequent calls return the stored result."""
    with _lock, _conn() as c:
        row = c.execute("SELECT result_json FROM idempotency WHERE key=?", (key,)).fetchone()
        if row:
            return json.loads(row["result_json"]), True
    result = compute_fn()
    with _lock, _conn() as c:
        try:
            c.execute(
                "INSERT INTO idempotency (key, result_json, created_at) VALUES (?,?,?)",
                (key, json.dumps(result), time.time()),
            )
        except sqlite3.IntegrityError:
            row = c.execute("SELECT result_json FROM idempotency WHERE key=?", (key,)).fetchone()
            return json.loads(row["result_json"]), True
    return result, False


def put_value(key, value):
    """Overwrite a stored JSON value (pending approvals, cached plans)."""
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO idempotency (key, result_json, created_at) VALUES (?,?,?)",
                  (key, json.dumps(value, default=str), time.time()))


def reset_product(product_id):
    """Forget a product's remembered outcomes, finished approvals and seen
    webhooks: a new run of the same product starts with a new world."""
    with _lock, _conn() as c:
        n = c.execute("DELETE FROM idempotency WHERE key LIKE ? OR key LIKE ?",
                      (f"outcome:{product_id}:%", f"approval-done:{product_id}:%")).rowcount
        n += c.execute("DELETE FROM webhook_dedup WHERE webhook_id LIKE ?", (f"{product_id}:%",)).rowcount
    return n


def get_idempotent(key):
    with _lock, _conn() as c:
        row = c.execute("SELECT result_json FROM idempotency WHERE key=?", (key,)).fetchone()
        return json.loads(row["result_json"]) if row else None


def record_delivery(request_id, product_id, kind, served_by_version, status, summary, payload, result):
    ts = time.time()
    with _lock, _conn() as c:
        c.execute(
            "INSERT OR IGNORE INTO deliveries (request_id, product_id, kind, served_by_version, status, summary, "
            "payload_json, result_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                request_id,
                product_id,
                kind,
                served_by_version,
                status,
                summary,
                json.dumps(payload),
                json.dumps(result),
                ts,
            ),
        )
    # Also mirror each delivery to its own file for human/grader review, per the
    # brief's expectation of a `deliveries/` audit trail alongside the ledger.
    try:
        out_dir = Path(__file__).resolve().parent.parent / "deliveries"
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_id = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in str(request_id))
        (out_dir / f"{safe_id}.json").write_text(json.dumps({
            "request_id": request_id, "product_id": product_id, "kind": kind,
            "served_by_version": served_by_version, "status": status, "summary": summary,
            "payload": payload, "result": result, "created_at": ts,
        }, indent=2, default=str))
    except Exception:  # noqa: BLE001
        pass


def get_delivery(request_id):
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM deliveries WHERE request_id=?", (request_id,)).fetchone()
        return dict(row) if row else None


def save_approval(approval_id, **kw):
    kw["approval_id"] = approval_id
    kw.setdefault("created_at", time.time())
    with _lock, _conn() as c:
        cols = list(kw.keys())
        placeholders = ", ".join(["?"] * len(cols))
        c.execute(f"INSERT OR REPLACE INTO approvals ({', '.join(cols)}) VALUES ({placeholders})", [kw[k] for k in cols])


def get_approval(approval_id):
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone()
        return dict(row) if row else None


def mark_approval_decided(approval_id, decision):
    with _lock, _conn() as c:
        c.execute("UPDATE approvals SET decision=? WHERE approval_id=?", (decision, approval_id))


def webhook_seen(webhook_id, event_type, event_key):
    """Return True if already processed; otherwise record and return False."""
    with _lock, _conn() as c:
        row = c.execute("SELECT 1 FROM webhook_dedup WHERE webhook_id=?", (webhook_id,)).fetchone()
        if row:
            return True
        try:
            c.execute(
                "INSERT INTO webhook_dedup (webhook_id, event_type, event_key, created_at) VALUES (?,?,?,?)",
                (webhook_id, event_type, event_key, time.time()),
            )
        except sqlite3.IntegrityError:
            return True
    return False
