"""Migration 1: existing equipment gets a department, nothing is lost.
Migration 2: checkouts can be marked as ended automatically, nothing is lost.
Migrations 3 to 6: see the sections below.

Each test builds a database with an OLD table structure (copied exactly from
earlier commits), fills it, then starts the real app on it, which is when
migrations run.
"""
import sqlite3

import pytest
from werkzeug.security import generate_password_hash

from tracker import create_app
from tracker.migrations import LATEST_VERSION, run_migrations

# --- Old structures, frozen exactly as they were committed -------------------

OLD_EQUIPMENT_ITEM = """
CREATE TABLE IF NOT EXISTS equipment_item (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    category    TEXT NOT NULL,
    asset_tag   TEXT NOT NULL UNIQUE COLLATE NOCASE,
    condition   TEXT NOT NULL DEFAULT 'Good',
    status      TEXT NOT NULL DEFAULT 'Available',
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

# As of commit 62b7187 (after login was added): the shape of the real database.
OLD_WITH_LOGIN = OLD_EQUIPMENT_ITEM + """
CREATE TABLE IF NOT EXISTS department (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name  TEXT NOT NULL UNIQUE COLLATE NOCASE
);
INSERT INTO department (name)
SELECT name FROM (
    SELECT 'Computer Science' AS name
    UNION ALL SELECT 'Library'
    UNION ALL SELECT 'Facilities'
)
WHERE NOT EXISTS (SELECT 1 FROM department);
CREATE TABLE IF NOT EXISTS user_account (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash  TEXT NOT NULL,
    department_id  INTEGER NOT NULL REFERENCES department (id),
    role           TEXT NOT NULL DEFAULT 'user',
    is_active      INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

OLD_SHAPES = {
    "before-login": OLD_EQUIPMENT_ITEM,  # equipment only, no departments yet
    "after-login": OLD_WITH_LOGIN,
}

# Varied values, including a retired item, a gap in the ids and fixed dates.
OLD_ITEMS = [
    (1, "Dell Laptop", "Laptop", "LAP-001", "Good", "Available", "2026-11-01 09:30:00"),
    (2, "Canon Camera", "Camera", "CAM-001", "Needs repair", "Available", "2026-11-02 10:00:00"),
    (5, "Old Projector", "Projector", "PRJ-001", "Fair", "Retired", "2026-11-03 11:15:00"),
]
OLD_COLUMNS = "id, name, category, asset_tag, condition, status, created_at"
OLD_USER_COLUMNS = "id, username, password_hash, department_id, role, is_active, created_at"


def build_old_database(path, shape):
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SHAPES[shape])
    conn.executemany(f"INSERT INTO equipment_item ({OLD_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     OLD_ITEMS)
    # Pretend item 7 was added and deleted at some point: the id counter is at 7.
    conn.execute("UPDATE sqlite_sequence SET seq = 7 WHERE name = 'equipment_item'")
    if shape == "after-login":
        conn.execute(
            "INSERT INTO user_account (username, password_hash, department_id)"
            " VALUES ('carol', ?, 1)",
            (generate_password_hash("carols-password"),),
        )
    conn.commit()
    conn.close()


def start_app(tmp_path, db_path):
    return create_app(
        {"TESTING": True, "SECRET_KEY": "test-only", "DATABASE": str(db_path),
         "WTF_CSRF_ENABLED": False},
        instance_path=str(tmp_path / "instance"),
    )


def query(db_path, sql, params=()):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def old_values(db_path):
    return query(db_path, f"SELECT {OLD_COLUMNS} FROM equipment_item ORDER BY id")


def everything(db_path):
    """Every row of every table, plus the version: to prove 'nothing changed'."""
    tables = [r[0] for r in query(db_path, "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    snapshot = {t: query(db_path, f"SELECT * FROM {t} ORDER BY 1") for t in tables}
    snapshot["user_version"] = query(db_path, "PRAGMA user_version")
    return snapshot


def backups(tmp_path):
    return sorted(tmp_path.glob("*.before-migration-1-*.sqlite"))


@pytest.fixture(params=list(OLD_SHAPES))
def old_db(request, tmp_path, monkeypatch):
    monkeypatch.delenv("TRACKER_SECRET_KEY", raising=False)
    path = tmp_path / "tracker.sqlite"
    build_old_database(path, request.param)
    return path


# --- The migration --------------------------------------------------------

def test_existing_items_are_kept_with_department_assigned(tmp_path, old_db):
    start_app(tmp_path, old_db)

    assert old_values(old_db) == OLD_ITEMS
    departments = query(
        old_db,
        "SELECT d.name FROM equipment_item e JOIN department d ON d.id = e.department_id",
    )
    assert departments == [("Computer Science",)] * len(OLD_ITEMS)
    assert query(old_db, "PRAGMA user_version") == [(LATEST_VERSION,)]


def test_department_is_required_after_migration(tmp_path, old_db):
    start_app(tmp_path, old_db)

    columns = {r[1]: r for r in query(old_db, "PRAGMA table_info(equipment_item)")}
    assert columns["department_id"][3] == 1  # NOT NULL
    with pytest.raises(sqlite3.IntegrityError):
        query(old_db, "INSERT INTO equipment_item (name, category, asset_tag) VALUES ('x', 'y', 'Z-1')")


def test_migration_makes_backup_of_old_file(tmp_path, old_db):
    start_app(tmp_path, old_db)

    [backup] = backups(tmp_path)
    assert old_values(backup) == OLD_ITEMS
    assert query(backup, "PRAGMA user_version") == [(0,)]
    assert "department_id" not in [r[1] for r in query(backup, "PRAGMA table_info(equipment_item)")]


def test_second_run_changes_nothing(tmp_path, old_db):
    start_app(tmp_path, old_db)
    after_first = everything(old_db)

    start_app(tmp_path, old_db)

    assert everything(old_db) == after_first
    assert len(backups(tmp_path)) == 1  # no second backup
    assert run_migrations(str(old_db)) == []  # nothing pending


def test_ids_of_deleted_items_are_not_reused(tmp_path, old_db):
    start_app(tmp_path, old_db)

    conn = sqlite3.connect(old_db)
    conn.execute(
        "INSERT INTO equipment_item (name, category, asset_tag, department_id)"
        " VALUES ('New', 'Misc', 'NEW-1', 1)"
    )
    conn.commit()
    conn.close()

    # The old id counter was at 7, so the next item is 8 (not 6).
    assert query(old_db, "SELECT id FROM equipment_item WHERE asset_tag = 'NEW-1'") == [(8,)]


def test_existing_user_sees_migrated_items(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACKER_SECRET_KEY", raising=False)
    path = tmp_path / "tracker.sqlite"
    build_old_database(path, "after-login")
    client = start_app(tmp_path, path).test_client()

    client.post("/auth/login", data={"username": "carol", "password": "carols-password"})
    page = client.get("/items/").data

    for item in OLD_ITEMS:
        assert item[1].encode() in page


def test_users_are_kept(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACKER_SECRET_KEY", raising=False)
    path = tmp_path / "tracker.sqlite"
    build_old_database(path, "after-login")
    before = query(path, f"SELECT {OLD_USER_COLUMNS} FROM user_account")

    start_app(tmp_path, path)

    assert query(path, f"SELECT {OLD_USER_COLUMNS} FROM user_account") == before


# --- Migration 2: checkouts can end automatically --------------------------

# Version 1 with the first checkout table, before ended_automatically.
VERSION_1 = OLD_WITH_LOGIN.replace(
    "    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP\n);",
    "    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,\n"
    "    department_id  INTEGER NOT NULL REFERENCES department (id)\n);", 1,
) + """
CREATE INDEX equipment_item_department ON equipment_item (department_id);
CREATE TABLE IF NOT EXISTS checkout (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id         INTEGER NOT NULL REFERENCES equipment_item (id),
    borrower        TEXT NOT NULL,
    due_date        TEXT NOT NULL,
    checked_out_by  INTEGER NOT NULL REFERENCES user_account (id),
    checked_out_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    returned_at     TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS checkout_one_open_per_item
    ON checkout (item_id) WHERE returned_at IS NULL;
INSERT INTO user_account (username, password_hash, department_id) VALUES ('carol', 'x', 1);
PRAGMA user_version = 1;
"""
CHECKOUT_COLUMNS = "id, item_id, borrower, due_date, checked_out_by, checked_out_at, returned_at"
OLD_CHECKOUTS = [
    (1, 1, "Pat Visitor", "2026-11-10", 1, "2026-11-05 08:00:00", "2026-11-09 17:00:00"),
    (2, 1, "carol", "2026-11-20", 1, "2026-11-12 08:00:00", None),  # still open
]


@pytest.fixture
def version_1_db(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACKER_SECRET_KEY", raising=False)
    path = tmp_path / "tracker.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(VERSION_1)
    conn.executemany(
        f"INSERT INTO equipment_item ({OLD_COLUMNS}, department_id) VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
        OLD_ITEMS)
    conn.execute("UPDATE equipment_item SET status = 'Checked out' WHERE id = 1")
    conn.executemany(f"INSERT INTO checkout ({CHECKOUT_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     OLD_CHECKOUTS)
    conn.commit()
    conn.close()
    return path


def assert_accounts_kept(before, db_path):
    """Every account and value from before, in the columns that existed then."""
    width = len(OLD_USER_COLUMNS.split(", "))
    assert [row[:width] for row in query(db_path, "SELECT * FROM user_account ORDER BY 1")] \
        == before["user_account"]


# Migration 5 adds a column at the end of these: every old value must stay.
GAINS_A_COLUMN = {"equipment_item", "audit_log"}


def assert_kept(before, after, table):
    """Every row and value of the table from before, in the columns it had then.
    (sqlite_sequence, SQLite's id counters, may also gain new tables' counters.)"""
    if table == "sqlite_sequence":
        assert set(before[table]) <= set(after[table]), table
        return
    width = len(before[table][0]) if before[table] else 0
    assert [row[:width] for row in after[table]] == before[table], table


def undo_migration_6(conn):
    conn.execute("ALTER TABLE audit_log DROP COLUMN item_brand")


def undo_migration_5(conn):
    undo_migration_6(conn)  # the later one first
    conn.execute("ALTER TABLE equipment_item DROP COLUMN brand")
    conn.execute("ALTER TABLE audit_log DROP COLUMN list_entry")
    conn.execute("DROP TABLE category")
    conn.execute("DROP TABLE brand")
    conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('category', 'brand')")


def test_version_1_checkouts_and_everything_else_are_kept(tmp_path, version_1_db):
    before = everything(version_1_db)

    start_app(tmp_path, version_1_db)

    after = everything(version_1_db)
    assert query(version_1_db, f"SELECT {CHECKOUT_COLUMNS} FROM checkout") == OLD_CHECKOUTS
    assert query(version_1_db, "SELECT ended_automatically FROM checkout") == [(0,), (0,)]
    assert_accounts_kept(before, version_1_db)
    for table in set(before) - {"checkout", "user_account", "user_version"}:
        assert_kept(before, after, table)
    assert after["user_version"] == [(LATEST_VERSION,)]


def test_version_1_backup_then_second_run_changes_nothing(tmp_path, version_1_db):
    start_app(tmp_path, version_1_db)
    after_first = everything(version_1_db)
    backups_after_first = len(list(tmp_path.glob("*.before-migration-*.sqlite")))
    [backup] = tmp_path.glob("*.before-migration-2-*.sqlite")
    assert query(backup, "SELECT * FROM checkout") == OLD_CHECKOUTS
    assert query(backup, "PRAGMA user_version") == [(1,)]

    start_app(tmp_path, version_1_db)

    assert everything(version_1_db) == after_first
    assert len(list(tmp_path.glob("*.before-migration-*.sqlite"))) == backups_after_first
    assert run_migrations(str(version_1_db)) == []


def test_version_1_ends_up_with_the_same_structure_as_new(tmp_path, version_1_db):
    new_path = tmp_path / "fresh.sqlite"
    start_app(tmp_path, new_path)
    start_app(tmp_path, version_1_db)

    assert structure(version_1_db) == structure(new_path)


# --- Migration 3: audit entries about accounts ----------------------------

# The first audit_log, exactly as committed with the audit log.
OLD_AUDIT_LOG = """
CREATE TABLE IF NOT EXISTS audit_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    happened_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    user_id      INTEGER NOT NULL REFERENCES user_account (id),
    username     TEXT NOT NULL,
    action       TEXT NOT NULL,
    item_id      INTEGER NOT NULL REFERENCES equipment_item (id),
    item_name    TEXT NOT NULL,
    asset_tag    TEXT NOT NULL,
    department   TEXT NOT NULL,
    details      TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log entries cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log entries cannot be deleted'); END;
"""
OLD_ENTRIES = [
    (1, "2026-12-01 10:00:00", 1, "carol", "Add", 1, "Dell Laptop", "LAP-001", "Computer Science",
     "category: Laptop; condition: Good"),
    (4, "2026-12-01 10:05:00", 1, "carol", "Edit", 2, "Canon Camera", "CAM-001", "Computer Science",
     "condition: Good → Needs repair"),
]


@pytest.fixture
def version_2_db(tmp_path, monkeypatch):
    """A database exactly at version 2, with two audit entries (ids 1 and 4)."""
    monkeypatch.delenv("TRACKER_SECRET_KEY", raising=False)
    path = tmp_path / "tracker.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(VERSION_1)
    conn.executemany(
        f"INSERT INTO equipment_item ({OLD_COLUMNS}, department_id) VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
        OLD_ITEMS)
    conn.execute("ALTER TABLE checkout ADD COLUMN ended_automatically INTEGER NOT NULL DEFAULT 0")
    conn.executescript(OLD_AUDIT_LOG)
    conn.executemany("INSERT INTO audit_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", OLD_ENTRIES)
    conn.execute("UPDATE sqlite_sequence SET seq = 9 WHERE name = 'audit_log'")
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()
    return path


def test_version_2_audit_entries_and_everything_else_are_kept(tmp_path, version_2_db):
    before = everything(version_2_db)

    start_app(tmp_path, version_2_db)

    after = everything(version_2_db)
    assert query(version_2_db, "SELECT * FROM audit_log ORDER BY id") == [
        # target account (migration 3), list entry (5), item brand (6): all empty
        entry + (None, None, None, None) for entry in OLD_ENTRIES]
    assert_accounts_kept(before, version_2_db)
    for table in set(before) - {"audit_log", "user_account", "user_version"}:
        assert_kept(before, after, table)
    assert after["user_version"] == [(LATEST_VERSION,)]


def test_version_2_audit_log_still_cannot_be_changed(tmp_path, version_2_db):
    start_app(tmp_path, version_2_db)

    for sql in ("UPDATE audit_log SET username = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(sqlite3.IntegrityError, match="audit log entries cannot be"):
            query(version_2_db, sql)


def test_version_2_new_entries_continue_after_the_old_counter(tmp_path, version_2_db):
    start_app(tmp_path, version_2_db)

    conn = sqlite3.connect(version_2_db)
    conn.execute("INSERT INTO audit_log (username, action, department) VALUES ('x', 'y', 'z')")
    conn.commit()
    conn.close()

    assert query(version_2_db, "SELECT max(id) FROM audit_log") == [(10,)]


def test_version_2_backup_then_second_run_changes_nothing(tmp_path, version_2_db):
    start_app(tmp_path, version_2_db)
    after_first = everything(version_2_db)
    backups_after_first = len(list(tmp_path.glob("*.before-migration-*.sqlite")))
    [backup] = tmp_path.glob("*.before-migration-3-*.sqlite")
    assert query(backup, "SELECT * FROM audit_log ORDER BY id") == OLD_ENTRIES

    start_app(tmp_path, version_2_db)

    assert everything(version_2_db) == after_first
    assert len(list(tmp_path.glob("*.before-migration-*.sqlite"))) == backups_after_first
    assert run_migrations(str(version_2_db)) == []


def test_version_2_ends_up_with_the_same_structure_as_new(tmp_path, version_2_db):
    new_path = tmp_path / "fresh.sqlite"
    start_app(tmp_path, new_path)
    start_app(tmp_path, version_2_db)

    assert structure(version_2_db) == structure(new_path)


# --- Migration 4: password reset columns -----------------------------------

@pytest.fixture
def version_3_db(version_2_db, tmp_path):
    """version_2_db brought to version 3 with a logged-in-able account."""
    run_migrations(str(version_2_db))  # to the latest...
    conn = sqlite3.connect(version_2_db)  # ...then back to the version 3 shape
    undo_migration_5(conn)
    for column in ("must_change_password", "temp_password_expires_at", "session_version"):
        conn.execute(f"ALTER TABLE user_account DROP COLUMN {column}")
    conn.execute("PRAGMA user_version = 3")
    conn.execute("UPDATE user_account SET password_hash = ? WHERE username = 'carol'",
                 (generate_password_hash("carols-password"),))
    conn.commit()
    conn.close()
    for backup in tmp_path.glob("*.before-migration-*.sqlite"):
        backup.unlink()
    return version_2_db


def test_version_3_accounts_get_the_new_columns_and_keep_everything(tmp_path, version_3_db):
    before = everything(version_3_db)

    start_app(tmp_path, version_3_db)

    after = everything(version_3_db)
    assert query(version_3_db, "SELECT must_change_password, temp_password_expires_at,"
                               " session_version FROM user_account") == [(0, None, 0)]
    assert_accounts_kept(before, version_3_db)
    for table in set(before) - {"user_account", "user_version"}:
        assert_kept(before, after, table)
    assert after["user_version"] == [(LATEST_VERSION,)]


def test_version_3_backup_then_second_run_changes_nothing(tmp_path, version_3_db):
    start_app(tmp_path, version_3_db)
    after_first = everything(version_3_db)
    [backup] = tmp_path.glob("*.before-migration-4-*.sqlite")
    assert "session_version" not in [r[1] for r in query(backup, "PRAGMA table_info(user_account)")]
    backups_after_first = len(list(tmp_path.glob("*.before-migration-*.sqlite")))

    start_app(tmp_path, version_3_db)

    assert everything(version_3_db) == after_first
    assert len(list(tmp_path.glob("*.before-migration-*.sqlite"))) == backups_after_first


def test_version_3_logged_in_user_stays_logged_in(tmp_path, version_3_db):
    """A browser logged in before the migration has no session number yet."""
    app = start_app(tmp_path, version_3_db)
    client = app.test_client()
    client.post("/auth/login", data={"username": "carol", "password": "carols-password"})
    with client.session_transaction() as session:
        del session["session_version"]

    assert client.get("/items/").status_code == 200


def test_version_3_ends_up_with_the_same_structure_as_new(tmp_path, version_3_db):
    new_path = tmp_path / "fresh.sqlite"
    start_app(tmp_path, new_path)
    start_app(tmp_path, version_3_db)

    assert structure(version_3_db) == structure(new_path)


# --- Migration 5: category and brand lists -----------------------------------

# Categories as people typed them: two spellings of laptop, one with spaces.
V4_ITEMS = [
    (1, "Dell Laptop", "laptop", "LAP-001", "Good", "Available", "2026-11-01 09:30:00", 1),
    (2, "HP Laptop", "Laptop ", "LAP-002", "Good", "Available", "2026-11-01 09:31:00", 1),
    (3, "Canon Camera", "camera", "CAM-001", "Fair", "Retired", "2026-11-02 10:00:00", 2),
    (6, "Big Printer", "large printer", "PRN-001", "Good", "Available", "2026-11-03 11:00:00", 1),
]
V4_ITEM_COLUMNS = OLD_COLUMNS + ", department_id"


@pytest.fixture
def version_4_db(version_3_db, tmp_path):
    """version_3_db brought to version 4, with items whose categories were typed freely."""
    run_migrations(str(version_3_db))  # to the latest...
    conn = sqlite3.connect(version_3_db)  # ...then back to the version 4 shape
    undo_migration_5(conn)
    conn.execute("DELETE FROM equipment_item")
    conn.executemany(f"INSERT INTO equipment_item ({V4_ITEM_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     V4_ITEMS)
    conn.execute("UPDATE sqlite_sequence SET seq = 9 WHERE name = 'equipment_item'")
    conn.execute("PRAGMA user_version = 4")
    conn.commit()
    conn.close()
    for backup in tmp_path.glob("*.before-migration-*.sqlite"):
        backup.unlink()
    return version_3_db


def test_version_4_categories_in_use_become_the_list(tmp_path, version_4_db):
    start_app(tmp_path, version_4_db)

    assert query(version_4_db, "SELECT name, is_active FROM category ORDER BY id") == [
        ("Other", 1), ("laptop", 1), ("camera", 1), ("large printer", 1)]
    assert query(version_4_db, "SELECT * FROM brand") == []
    assert query(version_4_db, "PRAGMA user_version") == [(LATEST_VERSION,)]


def test_version_4_items_keep_everything_and_share_one_spelling(tmp_path, version_4_db):
    before = everything(version_4_db)

    start_app(tmp_path, version_4_db)

    after = everything(version_4_db)
    rows = query(version_4_db, f"SELECT {V4_ITEM_COLUMNS}, brand FROM equipment_item ORDER BY id")
    # Only item 2's category changes: "Laptop " is the same entry as "laptop".
    expected = [row[:2] + ("laptop" if row[0] == 2 else row[2],) + row[3:] + (None,) for row in V4_ITEMS]
    assert rows == expected
    for table in set(before) - {"equipment_item", "user_version"}:
        assert_kept(before, after, table)


def test_version_4_backup_then_second_run_changes_nothing(tmp_path, version_4_db):
    start_app(tmp_path, version_4_db)
    after_first = everything(version_4_db)
    [backup] = tmp_path.glob("*.before-migration-5-*.sqlite")
    assert query(backup, f"SELECT {V4_ITEM_COLUMNS} FROM equipment_item ORDER BY id") == V4_ITEMS
    backups_after_first = sorted(tmp_path.glob("*.before-migration-*.sqlite"))  # 5 and 6

    start_app(tmp_path, version_4_db)

    assert everything(version_4_db) == after_first
    assert sorted(tmp_path.glob("*.before-migration-*.sqlite")) == backups_after_first
    assert run_migrations(str(version_4_db)) == []


def test_version_4_new_items_continue_after_the_old_counter(tmp_path, version_4_db):
    start_app(tmp_path, version_4_db)

    conn = sqlite3.connect(version_4_db)
    conn.execute("INSERT INTO equipment_item (name, category, asset_tag, department_id)"
                 " VALUES ('New', 'laptop', 'NEW-1', 1)")
    conn.commit()
    conn.close()

    assert query(version_4_db, "SELECT id FROM equipment_item WHERE asset_tag = 'NEW-1'") == [(10,)]


def test_version_4_migrated_items_can_be_edited_unchanged(tmp_path, version_4_db):
    """An item keeps its category, and saving it unchanged works."""
    app = start_app(tmp_path, version_4_db)
    client = app.test_client()
    client.post("/auth/login", data={"username": "carol", "password": "carols-password"})

    page = client.get("/items/1/edit").text
    assert '<option value="laptop" selected>laptop</option>' in page
    response = client.post("/items/1/edit", data={
        "name": "Dell Laptop", "category": "laptop", "brand": "",
        "asset_tag": "LAP-001", "condition": "Good"})
    assert response.status_code == 302


def test_version_4_ends_up_with_the_same_structure_as_new(tmp_path, version_4_db):
    new_path = tmp_path / "fresh.sqlite"
    start_app(tmp_path, new_path)
    start_app(tmp_path, version_4_db)

    assert structure(version_4_db) == structure(new_path)


# --- Migration 6: the audit log keeps the item's brand -----------------------

@pytest.fixture
def version_5_db(version_4_db, tmp_path):
    """version_4_db brought to version 5, with a brand on item 1 and audit
    entries written before the audit log kept brands."""
    run_migrations(str(version_4_db))  # to the latest...
    conn = sqlite3.connect(version_4_db)  # ...then back to the version 5 shape
    undo_migration_6(conn)
    conn.execute("INSERT INTO brand (name) VALUES ('Dell')")
    conn.execute("UPDATE equipment_item SET brand = 'Dell' WHERE id = 1")
    conn.execute("PRAGMA user_version = 5")
    conn.commit()
    conn.close()
    for backup in tmp_path.glob("*.before-migration-*.sqlite"):
        backup.unlink()
    return version_4_db


def test_version_5_audit_entries_are_kept_without_a_brand(tmp_path, version_5_db):
    before = everything(version_5_db)
    assert before["audit_log"]  # there are entries to keep

    start_app(tmp_path, version_5_db)

    after = everything(version_5_db)
    assert after["audit_log"] == [row + (None,) for row in before["audit_log"]]
    for table in set(before) - {"audit_log", "user_version"}:
        assert_kept(before, after, table)
    assert query(version_5_db, "PRAGMA user_version") == [(LATEST_VERSION,)]


def test_version_5_backup_then_second_run_changes_nothing(tmp_path, version_5_db):
    start_app(tmp_path, version_5_db)
    after_first = everything(version_5_db)
    [backup] = tmp_path.glob("*.before-migration-6-*.sqlite")
    assert query(backup, "PRAGMA user_version") == [(5,)]

    start_app(tmp_path, version_5_db)

    assert everything(version_5_db) == after_first
    assert len(list(tmp_path.glob("*.before-migration-*.sqlite"))) == 1
    assert run_migrations(str(version_5_db)) == []


def test_version_5_new_audit_entries_keep_the_brand(tmp_path, version_5_db):
    app = start_app(tmp_path, version_5_db)
    client = app.test_client()
    client.post("/auth/login", data={"username": "carol", "password": "carols-password"})

    client.post("/items/1/edit", data={
        "name": "Dell Laptop", "category": "laptop", "brand": "Dell",
        "asset_tag": "LAP-001", "condition": "Fair"})

    assert query(version_5_db, "SELECT item_name, item_brand FROM audit_log"
                               " ORDER BY id DESC LIMIT 1") == [("Dell Laptop", "Dell")]


def test_version_5_ends_up_with_the_same_structure_as_new(tmp_path, version_5_db):
    new_path = tmp_path / "fresh.sqlite"
    start_app(tmp_path, new_path)
    start_app(tmp_path, version_5_db)

    assert structure(version_5_db) == structure(new_path)


# --- New databases --------------------------------------------------------

def test_new_database_needs_no_backup_and_is_up_to_date(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACKER_SECRET_KEY", raising=False)
    path = tmp_path / "tracker.sqlite"

    start_app(tmp_path, path)

    assert query(path, "PRAGMA user_version") == [(LATEST_VERSION,)]
    assert backups(tmp_path) == []
    assert run_migrations(str(path)) == []


def structure(db_path):
    """Columns, indexes and references of every table (ignores formatting)."""
    result = {}
    tables = [r[0] for r in query(db_path, "SELECT name FROM sqlite_master WHERE type='table'"
                                           " AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    for t in tables:
        indexes = []
        for idx in query(db_path, f"PRAGMA index_list({t})"):
            cols = tuple(r[2] for r in query(db_path, f"PRAGMA index_info({idx[1]})"))
            indexes.append((idx[2], cols))  # (unique?, columns)
        result[t] = {
            "columns": query(db_path, f"PRAGMA table_info({t})"),
            "indexes": sorted(indexes),
            "references": query(db_path, f"PRAGMA foreign_key_list({t})"),
            "triggers": query(db_path, "SELECT name FROM sqlite_master"
                                       " WHERE type = 'trigger' AND tbl_name = ? ORDER BY name", (t,)),
        }
    return result


def test_migrated_database_matches_new_database(tmp_path, old_db):
    new_path = tmp_path / "fresh.sqlite"
    start_app(tmp_path, new_path)
    start_app(tmp_path, old_db)

    assert structure(old_db) == structure(new_path)
