"""Bring databases created by older versions of the app up to date.

Each migration has a number. SQLite stores the number of the last migration
applied in the database file itself (PRAGMA user_version), so every
migration runs at most once per database, and running this module on a
database that is already up to date does nothing.

Rules for every migration:
- Never delete or change existing data, only add to it.
- Run inside one transaction: it either completes fully or changes nothing.
- Back up the database file before changing any existing table.
"""
import os
import sqlite3
from datetime import datetime


class MigrationError(Exception):
    pass


def _columns(conn, table):
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def _count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# --- Migration 1: every equipment item belongs to a department -------------

# Snapshot of equipment_item as of migration 1 (matches schema.sql).
EQUIPMENT_ITEM_V1 = """
CREATE TABLE equipment_item_new (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT NOT NULL,
    category       TEXT NOT NULL,
    -- Unique across ALL departments, not per department.
    asset_tag      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    condition      TEXT NOT NULL DEFAULT 'Good',
    status         TEXT NOT NULL DEFAULT 'Available',
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    department_id  INTEGER NOT NULL REFERENCES department (id)
)
"""

OLD_EQUIPMENT_COLUMNS = "id, name, category, asset_tag, condition, status, created_at"


def migration_1_changes_data(conn):
    """True if this database still has the old equipment table to rebuild."""
    return "department_id" not in _columns(conn, "equipment_item")


def migration_1_equipment_department(conn):
    """Add a required department to equipment_item.

    Existing items are assigned to the first department (lowest id).
    SQLite cannot add a required column that references another table, so
    the table is rebuilt: new table, copy every row, swap the tables.
    """
    if migration_1_changes_data(conn):
        first = conn.execute("SELECT id FROM department ORDER BY id LIMIT 1").fetchone()
        if first is None:
            raise MigrationError("No department exists to assign existing equipment to.")

        rows_before = _count(conn, "equipment_item")
        # Remember the id counter so ids of deleted items are never reused.
        seq = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'equipment_item'"
        ).fetchone()
        conn.execute(EQUIPMENT_ITEM_V1)
        conn.execute(
            f"INSERT INTO equipment_item_new ({OLD_EQUIPMENT_COLUMNS}, department_id)"
            f" SELECT {OLD_EQUIPMENT_COLUMNS}, ? FROM equipment_item",
            (first[0],),
        )
        rows_after = _count(conn, "equipment_item_new")
        if rows_after != rows_before:
            raise MigrationError(
                f"Copied {rows_after} of {rows_before} equipment items; nothing was changed."
            )
        conn.execute("DROP TABLE equipment_item")
        conn.execute("ALTER TABLE equipment_item_new RENAME TO equipment_item")
        if seq is not None:
            conn.execute(
                "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'equipment_item'",
                (seq[0],),
            )

    conn.execute(
        "CREATE INDEX IF NOT EXISTS equipment_item_department"
        " ON equipment_item (department_id)"
    )


# --- Migration 2: checkouts can end automatically --------------------------

def migration_2_changes_data(conn):
    """True if this database still has the old checkout table."""
    return "ended_automatically" not in _columns(conn, "checkout")


def migration_2_ended_automatically(conn):
    """Add a yes/no column to checkout. Existing checkouts get 0 (no)."""
    if migration_2_changes_data(conn):
        conn.execute(
            "ALTER TABLE checkout ADD COLUMN ended_automatically INTEGER NOT NULL DEFAULT 0"
        )


# --- Migration 3: audit entries about accounts, and from the command line ----

# Snapshot of audit_log and its protection as of migration 3 (matches schema.sql).
AUDIT_LOG_V3 = """
CREATE TABLE audit_log_new (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    happened_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    user_id          INTEGER REFERENCES user_account (id),
    username         TEXT NOT NULL,
    action           TEXT NOT NULL,
    item_id          INTEGER REFERENCES equipment_item (id),
    item_name        TEXT,
    asset_tag        TEXT,
    department       TEXT NOT NULL,
    details          TEXT NOT NULL DEFAULT '',
    target_user_id   INTEGER REFERENCES user_account (id),
    target_username  TEXT
)
"""
AUDIT_LOG_TRIGGERS = [
    "CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log"
    " BEGIN SELECT RAISE(ABORT, 'audit log entries cannot be changed'); END",
    "CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log"
    " BEGIN SELECT RAISE(ABORT, 'audit log entries cannot be deleted'); END",
]
OLD_AUDIT_COLUMNS = ("id, happened_at, user_id, username, action, item_id,"
                     " item_name, asset_tag, department, details")


def migration_3_changes_data(conn):
    """True if this database still has the first audit_log table."""
    return "target_user_id" not in _columns(conn, "audit_log")


def migration_3_audit_accounts(conn):
    """Let entries have no user (command line) and be about an account.

    SQLite can't drop a NOT NULL rule, so the table is rebuilt like in
    migration 1. Dropping it removes its triggers, which are put back.
    """
    if migration_3_changes_data(conn):
        rows_before = _count(conn, "audit_log")
        seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'audit_log'").fetchone()
        conn.execute(AUDIT_LOG_V3)
        conn.execute(f"INSERT INTO audit_log_new ({OLD_AUDIT_COLUMNS})"
                     f" SELECT {OLD_AUDIT_COLUMNS} FROM audit_log")
        rows_after = _count(conn, "audit_log_new")
        if rows_after != rows_before:
            raise MigrationError(
                f"Copied {rows_after} of {rows_before} audit entries; nothing was changed.")
        conn.execute("DROP TABLE audit_log")
        conn.execute("ALTER TABLE audit_log_new RENAME TO audit_log")
        if seq is not None:
            conn.execute(
                "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'audit_log'",
                (seq[0],),
            )
    for trigger in AUDIT_LOG_TRIGGERS:
        conn.execute(trigger)


# --- Migration 4: password reset and logging out everywhere ----------------

USER_ACCOUNT_V4_COLUMNS = [
    ("must_change_password", "INTEGER NOT NULL DEFAULT 0"),
    ("temp_password_expires_at", "TEXT"),
    ("session_version", "INTEGER NOT NULL DEFAULT 0"),
]


def migration_4_changes_data(conn):
    """True if this database's user_account lacks the password columns."""
    return "session_version" not in _columns(conn, "user_account")


def migration_4_password_reset(conn):
    """Add three columns to user_account. Existing accounts get 0, empty and 0:
    no change needed, no temporary password, nobody logged out."""
    existing = _columns(conn, "user_account")
    for name, definition in USER_ACCOUNT_V4_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE user_account ADD COLUMN {name} {definition}")


# --- Migration 5: category and brand lists ----------------------------------

# Snapshot of the two list tables as of migration 5 (matches schema.sql).
LIST_TABLES_V5 = [
    f"""CREATE TABLE IF NOT EXISTS {table} (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    is_active  INTEGER NOT NULL DEFAULT 1
)""" for table in ("category", "brand")
]


def migration_5_changes_data(conn):
    """True if this database's equipment_item has no brand column yet."""
    return "brand" not in _columns(conn, "equipment_item")


def migration_5_lists(conn):
    """Category and brand become choices from admin-kept lists.

    Every category already in use becomes a list entry, spelled as on its
    oldest item; spellings that differ only in capitals or surrounding spaces
    share one entry, and those items take its spelling. Nothing else on the
    items changes. Items get an empty brand, and the audit log a column for
    entries about the lists.
    """
    for table in LIST_TABLES_V5:
        conn.execute(table)
    # One row per spelling group, taken from its oldest item (SQLite gives the
    # other columns of the row where MIN(id) was found).
    # Only names that are missing (an ignored insert still uses up an id).
    conn.execute("INSERT INTO category (name)"
                 " SELECT s.name FROM (SELECT trim(category) AS name, MIN(id) AS first"
                 "  FROM equipment_item WHERE trim(category) <> ''"
                 "  GROUP BY lower(trim(category))) s"
                 " WHERE NOT EXISTS (SELECT 1 FROM category c WHERE c.name = s.name) ORDER BY s.first")
    conn.execute("INSERT INTO category (name) SELECT 'Other'"
                 " WHERE NOT EXISTS (SELECT 1 FROM category WHERE name = 'Other')")
    conn.execute("UPDATE equipment_item SET category ="
                 " (SELECT name FROM category WHERE name = trim(equipment_item.category))"
                 " WHERE trim(category) <> '' AND category IS NOT"
                 " (SELECT name FROM category WHERE name = trim(equipment_item.category))")
    if "brand" not in _columns(conn, "equipment_item"):
        conn.execute("ALTER TABLE equipment_item ADD COLUMN brand TEXT")
    if "list_entry" not in _columns(conn, "audit_log"):
        conn.execute("ALTER TABLE audit_log ADD COLUMN list_entry TEXT")


# --- Migration 6: the audit log keeps the item's brand ----------------------

def migration_6_changes_data(conn):
    """True if this database's audit_log has no item_brand column yet."""
    return "item_brand" not in _columns(conn, "audit_log")


def migration_6_audit_item_brand(conn):
    """Add an empty item_brand column to audit_log. Existing entries keep it
    empty: they can't be changed, and the brand then isn't known."""
    if migration_6_changes_data(conn):
        conn.execute("ALTER TABLE audit_log ADD COLUMN item_brand TEXT")


# (version, "will it change existing data?" check, the migration itself)
MIGRATIONS = [
    (1, migration_1_changes_data, migration_1_equipment_department),
    (2, migration_2_changes_data, migration_2_ended_automatically),
    (3, migration_3_changes_data, migration_3_audit_accounts),
    (4, migration_4_changes_data, migration_4_password_reset),
    (5, migration_5_changes_data, migration_5_lists),
    (6, migration_6_changes_data, migration_6_audit_item_brand),
]
LATEST_VERSION = MIGRATIONS[-1][0]


# --- Runner ----------------------------------------------------------------

def backup_path_for(db_path, version):
    root, ext = os.path.splitext(db_path)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return f"{root}.before-migration-{version}-{stamp}{ext or '.sqlite'}"


def _backup(conn, db_path, version):
    path = backup_path_for(db_path, version)
    target = sqlite3.connect(path)
    try:
        conn.backup(target)
    finally:
        target.close()
    return path


def run_migrations(db_path):
    """Apply every pending migration. Returns a list of (version, backup_path).

    backup_path is None when a migration had no existing data to change.
    An empty list means the database was already up to date.
    """
    # isolation_level=None: we open and close transactions ourselves.
    conn = sqlite3.connect(db_path, isolation_level=None)
    applied = []
    try:
        # Foreign-key enforcement must be off while tables are rebuilt, and it
        # can only be switched outside a transaction. References are checked
        # explicitly below before committing.
        conn.execute("PRAGMA foreign_keys = OFF")

        for version, changes_data, migrate in MIGRATIONS:
            if conn.execute("PRAGMA user_version").fetchone()[0] >= version:
                continue

            # Back up BEFORE the transaction: SQLite can't copy a file while
            # this same connection holds it locked for writing.
            backup = _backup(conn, db_path, version) if changes_data(conn) else None

            conn.execute("BEGIN IMMEDIATE")
            try:
                migrate(conn)
                problems = conn.execute("PRAGMA foreign_key_check").fetchall()
                if problems:
                    raise MigrationError(f"Broken references after migration {version}: {problems}")
                conn.execute(f"PRAGMA user_version = {version}")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            applied.append((version, backup))
    finally:
        conn.close()
    return applied
