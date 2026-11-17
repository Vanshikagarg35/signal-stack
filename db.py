import sqlite3
import os
from datetime import datetime

DB_PATH = os.environ.get("DB_PATH", "database.db")


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")) as f:
        conn.executescript(f.read())
    conn.commit()
    conn.close()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def query(sql, params=(), one=False):
    conn = get_db()
    cur = conn.execute(sql, params)
    rows = cur.fetchall()
    conn.close()
    if one:
        return rows[0] if rows else None
    return rows


def execute(sql, params=()):
    conn = get_db()
    cur = conn.execute(sql, params)
    conn.commit()
    last_id = cur.lastrowid
    conn.close()
    return last_id


def get_company(company_id):
    return query("SELECT * FROM companies WHERE id=?", (company_id,), one=True)


def get_settings(company_id):
    s = query("SELECT * FROM settings WHERE company_id=?", (company_id,), one=True)
    if s is None:
        execute("INSERT INTO settings (company_id) VALUES (?)", (company_id,))
        s = query("SELECT * FROM settings WHERE company_id=?", (company_id,), one=True)
    return s


def start_run(company_id, job_type, trigger="manual"):
    return execute("INSERT INTO runs (company_id, job_type, trigger, started_at, status) VALUES (?,?,?,?,?)",
                   (company_id, job_type, trigger, now(), "running"))


def finish_run(run_id, status, message=""):
    execute("UPDATE runs SET finished_at=?, status=?, message=? WHERE id=?",
            (now(), status, message[:2000], run_id))
