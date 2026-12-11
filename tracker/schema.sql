-- The current database structure. Every statement here is safe to run on an
-- existing database: tables are only created if missing, nothing is altered
-- or deleted. Databases created by an older version are brought up to date
-- by tracker/migrations.py, which runs right after this file.
-- Allowed values for condition, status and role are enforced in Python,
-- so new values can be added without rebuilding a table.

CREATE TABLE IF NOT EXISTS department (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name  TEXT NOT NULL UNIQUE COLLATE NOCASE
);

-- Sample departments, added only when the table is empty so that later
-- renames or removals by an admin are not undone on the next start.
INSERT INTO department (name)
SELECT name FROM (
    SELECT 'Computer Science' AS name
    UNION ALL SELECT 'Library'
    UNION ALL SELECT 'Facilities'
)
WHERE NOT EXISTS (SELECT 1 FROM department);

-- Keep in step with migrations 1 and 5 in tracker/migrations.py.
-- category and brand hold a name from the category and brand lists below
-- (brand is optional). Renaming a list entry updates the items that use it.
CREATE TABLE IF NOT EXISTS equipment_item (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT NOT NULL,
    category       TEXT NOT NULL,
    -- Unique across ALL departments, not per department.
    asset_tag      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    condition      TEXT NOT NULL DEFAULT 'Good',
    status         TEXT NOT NULL DEFAULT 'Available',
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    department_id  INTEGER NOT NULL REFERENCES department (id),
    brand          TEXT
);

-- The choices for an item's category and brand, kept by admins. An entry
-- that items use is never deleted, only deactivated: it then stays on those
-- items but can't be chosen for others. Keep in step with migration 5.
CREATE TABLE IF NOT EXISTS category (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    is_active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS brand (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    is_active  INTEGER NOT NULL DEFAULT 1
);
-- "Other" always exists: it can't be renamed, deactivated or deleted.
INSERT INTO category (name) SELECT 'Other'
WHERE NOT EXISTS (SELECT 1 FROM category WHERE name = 'Other');

CREATE TABLE IF NOT EXISTS user_account (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash  TEXT NOT NULL,
    department_id  INTEGER NOT NULL REFERENCES department (id),
    role           TEXT NOT NULL DEFAULT 'user',
    is_active      INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Set when an admin resets the password: a new one must be chosen first.
    must_change_password      INTEGER NOT NULL DEFAULT 0,
    -- When that temporary password stops working (UTC); empty otherwise.
    temp_password_expires_at  TEXT,
    -- Goes up when the password changes; sessions that remember an older
    -- number are logged out. Keep in step with migration 4.
    session_version           INTEGER NOT NULL DEFAULT 0
);

-- One row per checkout, kept forever. returned_at is empty while it is open.
-- ended_automatically = 1 means nobody returned it: it was overdue and the
-- item was taken by someone else (or retired) at the time in returned_at.
-- Times are UTC; due_date is a plain date (YYYY-MM-DD).
-- Keep in step with migration 2 in tracker/migrations.py.
CREATE TABLE IF NOT EXISTS checkout (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id         INTEGER NOT NULL REFERENCES equipment_item (id),
    borrower        TEXT NOT NULL,
    due_date        TEXT NOT NULL,
    checked_out_by  INTEGER NOT NULL REFERENCES user_account (id),
    checked_out_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    returned_at     TEXT,
    ended_automatically INTEGER NOT NULL DEFAULT 0
);

-- An item can have many past checkouts but only one that is still open.
CREATE UNIQUE INDEX IF NOT EXISTS checkout_one_open_per_item
    ON checkout (item_id) WHERE returned_at IS NULL;

-- Who did what, to which item or account, and when (UTC). Names are stored as
-- text, as they were at that moment, so entries stay readable after renames.
-- user_id is empty for the command line; an entry is about an item, an
-- account (target_...) or a list entry (list_entry, e.g. "Category: Laptop").
-- department is that item's or account's. item_name and item_brand are as
-- they were then. Keep in step with migrations 3, 5 and 6.
CREATE TABLE IF NOT EXISTS audit_log (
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
    target_username  TEXT,
    list_entry       TEXT,
    item_brand       TEXT
);

-- Entries can only be added, never changed or deleted.
CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log entries cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log entries cannot be deleted'); END;
