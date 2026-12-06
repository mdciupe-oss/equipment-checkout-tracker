"""Demo mode, for the public demo link: sample data and two shared logins.

Switched on only by the TRACKER_DEMO=1 environment variable (the Replit
start command sets it), so a real database is never seeded by accident.

On every start, a database that demo mode made itself (it carries a marker
table) is replaced with fresh demo data, so the dates never go stale. An
empty database is filled. Any other database is left exactly as it is.

The demo data: two departments, sample equipment, a few checkouts (one
overdue) and a history in the audit log. The two demo logins are shown on
the login page. In demo mode their passwords can't be changed or reset and
they can't be deactivated, so no visitor can lock out the next one.
"""
import os
import secrets
import sqlite3
from datetime import timedelta

from flask import current_app
from werkzeug.security import generate_password_hash

from . import audit, dates
from .db import get_db

ENV_VAR = "TRACKER_DEMO"

# Demo-only passwords, shown on the login page. Never use them anywhere else.
DEMO_USER = "demo-user"
DEMO_ADMIN = "demo-admin"
DEMO_PASSWORDS = {DEMO_USER: "demo-user-pass", DEMO_ADMIN: "demo-admin-pass"}

# Created with the demo data: only a database that has it is ever replaced.
MARKER_TABLE = "demo_data"

PROTECTED_MESSAGE ="This is a shared demo login: its password and status can't be changed."

DEPARTMENTS = ["Library", "Physics"]

# (username, department, role). The others are borrowers nobody logs in as.
ACCOUNTS = [
    (DEMO_ADMIN, "Library", "admin"),
    (DEMO_USER, "Library", "user"),
    ("sam", "Library", "user"),
    ("priya", "Physics", "user"),
    ("jordan", "Physics", "user"),
]

CATEGORIES = ["Laptop", "Camera", "Printer", "Projector", "Tablet", "Webcam", "Lab instrument"]
BRANDS = ["Apple", "Canon", "Dell", "Epson", "Fluke", "HP", "Lenovo", "Logitech", "Tektronix"]

# (name, category, brand, asset tag, condition, department, retired)
ITEMS = [
    ("Latitude 5440 laptop", "Laptop", "Dell", "LIB-LAP-001", "Good", "Library", False),
    ("Latitude 5440 laptop", "Laptop", "Dell", "LIB-LAP-002", "Fair", "Library", False),
    ("EOS R50 camera", "Camera", "Canon", "LIB-CAM-001", "Good", "Library", False),
    ("iPad (10th generation)", "Tablet", "Apple", "LIB-TAB-001", "Good", "Library", False),
    ("EcoTank ET-4850 printer", "Printer", "Epson", "LIB-PRN-001", "Needs repair", "Library", False),
    ("C920 webcam", "Webcam", "Logitech", "LIB-WEB-001", "Good", "Library", False),
    ("Book cart", "Other", None, "LIB-OTH-001", "Fair", "Library", False),
    ("PowerLite X41 projector", "Projector", "Epson", "LIB-PRJ-001", "Fair", "Library", True),
    ("ThinkPad T14 laptop", "Laptop", "Lenovo", "PHY-LAP-001", "Good", "Physics", False),
    ("TBS1052C oscilloscope", "Lab instrument", "Tektronix", "PHY-OSC-001", "Good", "Physics", False),
    ("117 multimeter", "Lab instrument", "Fluke", "PHY-MTR-001", "Good", "Physics", False),
    ("LaserJet Pro printer", "Printer", "HP", "PHY-PRN-001", "Good", "Physics", False),
    ("Optics demonstration kit", "Other", None, "PHY-OTH-001", "Good", "Physics", False),
]

# (asset tag, borrower, done by, checked out N days ago, due in N days).
# A negative due date is in the past: the camera is overdue.
CHECKOUTS = [
    ("LIB-LAP-001", DEMO_USER, DEMO_USER, 2, 5),
    ("LIB-CAM-001", "sam", "sam", 12, -3),
    ("LIB-TAB-001", "sam", DEMO_ADMIN, 1, 13),
    ("PHY-OSC-001", "priya", "priya", 4, 1),
    ("PHY-LAP-001", "jordan", DEMO_ADMIN, 6, 10),
]


def is_on(app=None):
    return bool((app or current_app).config.get("DEMO"))


def is_protected(user):
    """True for the two shared demo logins, in demo mode."""
    return is_on() and user["username"] in DEMO_PASSWORDS


def made_by_demo(path):
    """True if the database file exists and demo mode filled it."""
    if not os.path.exists(path):
        return False
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                            (MARKER_TABLE,)).fetchone() is not None
    finally:
        conn.close()


def remove_old_demo_data(app):
    """Before the app opens the database: delete it if demo mode made it,
    so it is filled again with fresh dates. Any other database is kept."""
    path = app.config["DATABASE"]
    if not made_by_demo(path):
        return False
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            os.remove(path + suffix)
        except FileNotFoundError:
            pass
    return True


def seed_if_empty(app):
    """Fill a database that has no accounts yet. Does nothing otherwise."""
    with app.app_context():
        db = get_db()
        with db:
            # Locked, so two starting processes can't both seed.
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM user_account").fetchone():
                app.logger.warning(
                    "Demo mode is on, but this database was not made by demo mode."
                    " It was left unchanged.")
                return False
            _seed(db)
        app.logger.warning("Demo mode: the database was filled with fresh demo data.")
        return True


def _at(days_ago, hour):
    """A UTC timestamp, as SQLite writes them, so many days before today."""
    day = dates.today() - timedelta(days=days_ago)
    return f"{day.isoformat()} {hour:02d}:00:00"


def _log(when, actor, action, item_id=None, account_id=None, list_entry=None,
         summary=None, **details):
    """An audit entry dated in the past, worded like the ones the app writes.
    actor is (user id, username), or None for the command line."""
    db = get_db()
    user_id, username = actor if actor else (None, audit.COMMAND_LINE)
    text = audit._details(details, summary)
    if item_id is not None:
        db.execute(
            "INSERT INTO audit_log (happened_at, user_id, username, action, item_id,"
            " item_name, asset_tag, department, details)"
            " SELECT ?, ?, ?, ?, i.id, i.name, i.asset_tag, d.name, ?"
            " FROM equipment_item i JOIN department d ON d.id = i.department_id WHERE i.id = ?",
            (when, user_id, username, action, text, item_id))
    elif account_id is not None:
        db.execute(
            "INSERT INTO audit_log (happened_at, user_id, username, action,"
            " target_user_id, target_username, department, details)"
            " SELECT ?, ?, ?, ?, u.id, u.username, d.name, ?"
            " FROM user_account u JOIN department d ON d.id = u.department_id WHERE u.id = ?",
            (when, user_id, username, action, text, account_id))
    else:
        db.execute(
            "INSERT INTO audit_log (happened_at, user_id, username, action, list_entry,"
            " department, details) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (when, user_id, username, action, list_entry, audit.ALL_DEPARTMENTS, text))


def _seed(db):
    db.execute(f"CREATE TABLE {MARKER_TABLE} (filled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    db.execute(f"INSERT INTO {MARKER_TABLE} DEFAULT VALUES")

    # Only the demo's two departments (a new database starts with three).
    db.execute("DELETE FROM department WHERE name NOT IN (?, ?)", DEPARTMENTS)
    for name in DEPARTMENTS:
        db.execute("INSERT INTO department (name) SELECT ?"
                   " WHERE NOT EXISTS (SELECT 1 FROM department WHERE name = ?)", (name, name))
    department = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM department")}

    accounts = {}
    for username, dept, role in ACCOUNTS:
        # Borrowers get a random password: nobody logs in as them.
        password = DEMO_PASSWORDS.get(username) or secrets.token_urlsafe(24)
        accounts[username] = db.execute(
            "INSERT INTO user_account (username, password_hash, department_id, role, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (username, generate_password_hash(password), department[dept], role, _at(30, 9)),
        ).lastrowid
    admin = (accounts[DEMO_ADMIN], DEMO_ADMIN)

    _log(_at(30, 9), None, audit.CREATE_ACCOUNT, account_id=accounts[DEMO_ADMIN], role="admin")
    for username, _, role in ACCOUNTS[1:]:
        _log(_at(30, 9), admin, audit.CREATE_ACCOUNT, account_id=accounts[username], role=role)

    for table, label, names in (("category", "Category", CATEGORIES), ("brand", "Brand", BRANDS)):
        for name in names:
            db.execute(f"INSERT INTO {table} (name) VALUES (?)", (name,))
            _log(_at(30, 10), admin, audit.ADD_LIST_ENTRY, list_entry=f"{label}: {name}")

    item_ids = {}
    for name, category, brand, tag, condition, dept, retired in ITEMS:
        item_ids[tag] = db.execute(
            "INSERT INTO equipment_item (name, category, brand, asset_tag, condition, status,"
            " department_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (name, category, brand, tag, condition, "Retired" if retired else "Available",
             department[dept], _at(29, 11)),
        ).lastrowid
        _log(_at(29, 11), admin, audit.ADD, item_id=item_ids[tag], category=category,
             **({"brand": brand} if brand else {}), condition=condition)
        if retired:
            _log(_at(8, 15), admin, audit.RETIRE, item_id=item_ids[tag])

    for tag, borrower, done_by, days_ago, due_in in CHECKOUTS:
        when = _at(days_ago, 14)
        due = (dates.today() + timedelta(days=due_in)).isoformat()
        db.execute(
            "INSERT INTO checkout (item_id, borrower, due_date, checked_out_by, checked_out_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (item_ids[tag], borrower, due, accounts[done_by], when))
        db.execute("UPDATE equipment_item SET status = 'Checked out' WHERE id = ?",
                   (item_ids[tag],))
        # Worded like audit.for_whom: "for sam", or "done by admin (demo-admin), for sam".
        whom = (f"for {borrower}" if done_by == borrower
                else f"done by admin ({done_by}), for {borrower}")
        _log(when, (accounts[done_by], done_by), audit.CHECK_OUT, item_id=item_ids[tag],
             summary=whom, due_date=due)
