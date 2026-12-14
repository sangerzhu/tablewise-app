"""Database helper functions for the TableWise web app.

Every request gets its own MySQL connection (stored in flask.g) and it is
closed when the request ends. Autocommit is OFF, so a group of statements
can run as one transaction and be rolled back together if any one fails.
"""
import os

import pymysql
import pymysql.cursors
from flask import g


def get_conn():
    """Return the connection of the current request (open one if needed)."""
    if "db" not in g:
        g.db = pymysql.connect(
            host=os.environ.get("DB_HOST", "127.0.0.1"),
            port=int(os.environ.get("DB_PORT", "3306")),
            user=os.environ.get("DB_USER", "tablewise_app"),
            password=os.environ.get("DB_PASSWORD", ""),
            database=os.environ.get("DB_NAME", "tablewise"),
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
            connect_timeout=5,
            charset="utf8mb4",
        )
    return g.db


def close_conn(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def query(sql, args=None, one=False):
    """Run a SELECT (or CALL) and return a list of dict rows (or one row)."""
    with get_conn().cursor() as cur:
        cur.execute(sql, args)
        rows = cur.fetchall()
    return (rows[0] if rows else None) if one else list(rows)


def execute(sql, args=None):
    """Run INSERT / UPDATE / DELETE inside the current transaction.
    Returns (lastrowid, rowcount). The caller must call commit()."""
    with get_conn().cursor() as cur:
        cur.execute(sql, args)
        return cur.lastrowid, cur.rowcount


def commit():
    get_conn().commit()


def rollback():
    try:
        get_conn().rollback()
    except Exception:
        pass


def run_readonly(sql, max_rows=500):
    """Run one statement from the SQL console inside a READ ONLY
    transaction, so it can never change data. Returns (columns, rows)."""
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute("START TRANSACTION READ ONLY")
        try:
            cur.execute(sql)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(max_rows)
        finally:
            conn.rollback()
    return cols, rows


# MySQL / MariaDB error codes -> messages a user can understand
def friendly_error(e):
    """Turn a database exception into a short, readable message."""
    code = e.args[0] if e.args else None
    msg = e.args[1] if len(e.args) > 1 else str(e)

    if code == 1644:                       # SIGNAL SQLSTATE '45000' from a trigger
        return f"Rejected by business rule: {msg}"
    if code == 1062:
        return f"Duplicate value - this record already exists. ({msg})"
    if code == 1451:
        return ("This record cannot be deleted or changed because other "
                "records still refer to it.")
    if code == 1452:
        return "A referenced record does not exist (foreign key check failed)."
    if code in (3819, 4025):               # CHECK constraint (MySQL, MariaDB)
        return f"A value breaks a table rule (CHECK constraint). ({msg})"
    if code == 1048:
        return f"A required field is empty. ({msg})"
    if code in (1292, 1366, 1265, 1264, 1406):
        return f"Invalid or out-of-range value. ({msg})"
    if code in (1064, 1054, 1146, 1149):
        return f"SQL error: {msg}"
    if code in (1792, 1290, 1227, 1142):
        return f"Not allowed: {msg}"
    if code in (2003, 2005, 2006, 2013, 1045):
        return "Cannot connect to the database server. Please try again later."
    return f"Database error {code}: {msg}"