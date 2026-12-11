"""Demo mode: sample data for the public demo link, and two shared logins
that no visitor can lock the others out of."""
import html
from datetime import timedelta

import pytest
from werkzeug.security import check_password_hash

from tracker import create_app, dates, demo
from tracker.db import get_db

from conftest import flashes, log_in


def make_app(tmp_path):
    """An app on tmp_path's database, with TRACKER_DEMO set like a server would."""
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-only-not-a-real-secret",
            "DATABASE": str(tmp_path / "demo.sqlite"),
            "WTF_CSRF_ENABLED": False,
        },
        instance_path=str(tmp_path / "instance"),
    )


@pytest.fixture
def demo_app(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACKER_DEMO", "1")
    return make_app(tmp_path)


def rows(app, sql, params=()):
    with app.app_context():
        return [dict(r) for r in get_db().execute(sql, params)]


def value(app, sql, params=()):
    with app.app_context():
        return get_db().execute(sql, params).fetchone()[0]


def text(response):
    return html.unescape(response.text)


def logged_in_as(app, username):
    client = app.test_client()
    response = log_in(client, username, demo.DEMO_PASSWORDS[username])
    assert response.status_code == 302 and response.headers["Location"] == "/"  # Home
    return client


def user_id(app, username):
    return value(app, "SELECT id FROM user_account WHERE username = ?", (username,))


def item_id(app, asset_tag):
    return value(app, "SELECT id FROM equipment_item WHERE asset_tag = ?", (asset_tag,))


# --- Switching it on ---------------------------------------------------------

@pytest.mark.parametrize("setting", [None, "0", "true", "yes", ""])
def test_without_demo_setting_an_empty_database_stays_empty(tmp_path, monkeypatch, setting):
    if setting is not None:
        monkeypatch.setenv("TRACKER_DEMO", setting)

    app = make_app(tmp_path)

    assert app.config["DEMO"] is False
    assert value(app, "SELECT COUNT(*) FROM user_account") == 0
    assert value(app, "SELECT COUNT(*) FROM equipment_item") == 0
    assert "demo-user" not in app.test_client().get("/auth/login").text


def test_demo_setting_fills_an_empty_database(demo_app):
    assert demo_app.config["DEMO"] is True
    assert [r["name"] for r in rows(demo_app, "SELECT name FROM department ORDER BY name")] \
        == ["Library", "Physics"]
    assert value(demo_app, "SELECT COUNT(*) FROM user_account") == len(demo.ACCOUNTS)
    assert value(demo_app, "SELECT COUNT(*) FROM equipment_item") == len(demo.ITEMS)
    assert value(demo_app, "SELECT COUNT(*) FROM checkout WHERE returned_at IS NULL") \
        == len(demo.CHECKOUTS)


def test_a_database_with_accounts_is_never_filled(tmp_path, monkeypatch):
    app = make_app(tmp_path)  # not in demo mode
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO user_account (username, password_hash, department_id)"
                   " VALUES ('real-person', 'x', 1)")
        db.commit()
    monkeypatch.setenv("TRACKER_DEMO", "1")

    app = make_app(tmp_path)

    assert [r["username"] for r in rows(app, "SELECT username FROM user_account")] == ["real-person"]
    assert value(app, "SELECT COUNT(*) FROM equipment_item") == 0
    assert value(app, "SELECT COUNT(*) FROM department") == 3


TABLES = ("user_account", "equipment_item", "checkout", "audit_log",
          "category", "brand", "department")


def counts(app):
    return {table: value(app, f"SELECT COUNT(*) FROM {table}") for table in TABLES}


def change_things(app):
    """What visitors might do: deactivate someone, add an item, return one."""
    with app.app_context():
        db = get_db()
        db.execute("UPDATE user_account SET is_active = 0 WHERE username = 'sam'")
        db.execute("INSERT INTO equipment_item (name, category, asset_tag, department_id)"
                   " VALUES ('Added by a visitor', 'Other', 'VISIT-1',"
                   " (SELECT id FROM department WHERE name = 'Library'))")
        db.execute("UPDATE checkout SET returned_at = CURRENT_TIMESTAMP")
        db.commit()


def test_restarting_replaces_demo_data_with_fresh_data(demo_app, tmp_path):
    before = counts(demo_app)
    change_things(demo_app)

    again = make_app(tmp_path)

    assert counts(again) == before  # nothing added twice
    assert value(again, "SELECT is_active FROM user_account WHERE username = 'sam'") == 1
    assert value(again, "SELECT COUNT(*) FROM equipment_item WHERE asset_tag = 'VISIT-1'") == 0
    assert value(again, "SELECT COUNT(*) FROM checkout WHERE returned_at IS NULL") \
        == len(demo.CHECKOUTS)


def test_restarting_moves_the_dates_to_the_new_day(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACKER_DEMO", "1")
    two_weeks_ago = dates.today() - timedelta(days=14)
    monkeypatch.setattr(dates, "today", lambda: two_weeks_ago)
    make_app(tmp_path)
    monkeypatch.undo()  # back to the real date, and demo mode off...
    monkeypatch.setenv("TRACKER_DEMO", "1")  # ...so switch it on again

    app = make_app(tmp_path)

    today = dates.today().isoformat()
    assert value(app, "SELECT COUNT(*) FROM checkout WHERE due_date < ?", (today,)) == 1
    assert value(app, "SELECT MIN(happened_at) FROM audit_log") \
        >= (dates.today() - timedelta(days=30)).isoformat()


def test_without_demo_mode_demo_data_is_kept(demo_app, tmp_path, monkeypatch):
    change_things(demo_app)
    monkeypatch.delenv("TRACKER_DEMO")

    app = make_app(tmp_path)

    assert value(app, "SELECT is_active FROM user_account WHERE username = 'sam'") == 0
    assert value(app, "SELECT COUNT(*) FROM equipment_item WHERE asset_tag = 'VISIT-1'") == 1


def test_a_real_database_is_never_replaced(tmp_path, monkeypatch):
    app = make_app(tmp_path)  # not in demo mode: a real database
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO user_account (username, password_hash, department_id)"
                   " VALUES ('real-person', 'x', 1)")
        db.execute("INSERT INTO equipment_item (name, category, asset_tag, department_id)"
                   " VALUES ('Real laptop', 'Other', 'REAL-1', 1)")
        db.commit()
    before = (tmp_path / "demo.sqlite").read_bytes()
    monkeypatch.setenv("TRACKER_DEMO", "1")

    for _ in range(2):
        make_app(tmp_path)

    assert (tmp_path / "demo.sqlite").read_bytes() == before
    assert not demo.made_by_demo(str(tmp_path / "demo.sqlite"))


def test_demo_data_carries_the_marker(demo_app, tmp_path):
    assert demo.made_by_demo(str(tmp_path / "demo.sqlite"))


def test_an_empty_database_without_accounts_has_no_marker_until_filled(tmp_path):
    make_app(tmp_path)  # not in demo mode

    assert not demo.made_by_demo(str(tmp_path / "demo.sqlite"))


# --- The sample data makes sense ---------------------------------------------

def test_sample_data_breaks_no_database_rule(demo_app):
    assert rows(demo_app, "PRAGMA foreign_key_check") == []


def test_exactly_one_checkout_is_overdue(demo_app):
    today = dates.today().isoformat()
    overdue = rows(demo_app, "SELECT i.asset_tag FROM checkout c"
                             " JOIN equipment_item i ON i.id = c.item_id"
                             " WHERE c.returned_at IS NULL AND c.due_date < ?", (today,))

    assert overdue == [{"asset_tag": "LIB-CAM-001"}]


def test_every_checkout_is_valid(demo_app):
    today = dates.today()
    for c in rows(demo_app,
                  "SELECT c.borrower, c.due_date, c.checked_out_at, i.status, i.condition,"
                  " i.department_id AS item_dept, u.department_id AS borrower_dept, u.is_active"
                  " FROM checkout c JOIN equipment_item i ON i.id = c.item_id"
                  " JOIN user_account u ON u.username = c.borrower"):
        assert c["status"] == "Checked out"
        assert c["condition"] != "Needs repair"
        assert c["item_dept"] == c["borrower_dept"], c  # borrowers come from the item's department
        assert c["is_active"] == 1
        assert c["checked_out_at"][:10] <= today.isoformat()
        assert c["due_date"] <= (today + timedelta(days=30)).isoformat()


def test_statuses_match_the_checkouts(demo_app):
    checked_out = {r["asset_tag"] for r in rows(
        demo_app, "SELECT asset_tag FROM equipment_item WHERE status = 'Checked out'")}

    assert checked_out == {tag for tag, *_ in demo.CHECKOUTS}
    assert [r["asset_tag"] for r in rows(
        demo_app, "SELECT asset_tag FROM equipment_item WHERE status = 'Retired'")] == ["LIB-PRJ-001"]


def test_categories_and_brands_of_items_are_in_the_lists(demo_app):
    assert rows(demo_app, "SELECT name FROM equipment_item WHERE category NOT IN"
                          " (SELECT name FROM category)") == []
    assert rows(demo_app, "SELECT name FROM equipment_item WHERE brand IS NOT NULL"
                          " AND brand NOT IN (SELECT name FROM brand)") == []


def test_demo_accounts_log_in_with_their_published_passwords_and_need_no_new_one(demo_app):
    for username in demo.DEMO_PASSWORDS:
        client = logged_in_as(demo_app, username)
        assert client.get("/items/").status_code == 200


def test_the_other_accounts_cannot_be_logged_into_with_a_demo_password(demo_app):
    for username in ("sam", "priya", "jordan"):
        for password in demo.DEMO_PASSWORDS.values():
            assert log_in(demo_app.test_client(), username, password).status_code == 401


def test_demo_user_sees_only_the_library(demo_app):
    page = logged_in_as(demo_app, demo.DEMO_USER).get("/items/").text

    assert "LIB-LAP-001" in page
    assert "PHY-" not in page


def test_demo_admin_sees_both_departments(demo_app):
    page = logged_in_as(demo_app, demo.DEMO_ADMIN).get("/items/").text

    assert "LIB-LAP-001" in page and "PHY-OSC-001" in page


def test_overdue_item_is_flagged_and_can_be_taken_over(demo_app):
    client = logged_in_as(demo_app, demo.DEMO_USER)
    assert ('<span class="badge-overdue">Overdue</span> sam</span><br>'
            in " ".join(text(client.get("/items/")).split()))

    response = client.post(f"/items/{item_id(demo_app, 'LIB-CAM-001')}/checkout", data={
        "borrower_id": str(user_id(demo_app, demo.DEMO_USER)),
        "due_date": (dates.today() + timedelta(days=3)).isoformat(),
    })

    assert response.status_code == 302
    assert value(demo_app, "SELECT ended_automatically FROM checkout WHERE borrower = 'sam'"
                           " AND item_id = ?", (item_id(demo_app, "LIB-CAM-001"),)) == 1


# --- The history in the audit log --------------------------------------------

def test_audit_log_has_a_history_of_the_sample_data(demo_app):
    actions = [r["action"] for r in rows(demo_app, "SELECT action FROM audit_log")]

    assert actions.count("Create account") == len(demo.ACCOUNTS)
    assert actions.count("Add") == len(demo.ITEMS)
    assert actions.count("Check out") == len(demo.CHECKOUTS)
    assert actions.count("Retire") == 1
    assert actions.count("Add list entry") == len(demo.CATEGORIES) + len(demo.BRANDS)


def test_audit_entries_are_in_the_past_and_worded_like_the_apps_own(demo_app):
    entries = rows(demo_app, "SELECT * FROM audit_log WHERE action = 'Check out'"
                             " ORDER BY asset_tag")
    tomorrow = (dates.today() + timedelta(days=1)).isoformat()

    assert all(e["happened_at"] < tomorrow for e in entries)
    by_tag = {e["asset_tag"]: e for e in entries}
    assert by_tag["LIB-LAP-001"]["details"].startswith("for demo-user; due date: ")
    assert by_tag["LIB-TAB-001"]["details"].startswith("done by admin (demo-admin), for sam; due date: ")
    assert by_tag["LIB-TAB-001"]["username"] == "demo-admin"


def test_admin_can_read_the_history(demo_app):
    page = text(logged_in_as(demo_app, demo.DEMO_ADMIN).get("/audit/"))

    assert "Check out" in page and "for demo-user" in page


# --- The login page ------------------------------------------------------------

def test_login_page_shows_both_demo_logins(demo_app):
    page = demo_app.test_client().get("/auth/login").text

    for username, password in demo.DEMO_PASSWORDS.items():
        assert username in page and password in page


# --- No visitor can lock out the next one -----------------------------------

@pytest.mark.parametrize("username", list(demo.DEMO_PASSWORDS))
def test_demo_accounts_cannot_change_their_password(demo_app, username):
    client = logged_in_as(demo_app, username)
    hash_before = value(demo_app, "SELECT password_hash FROM user_account WHERE username = ?",
                        (username,))

    page = client.get("/auth/password")
    response = client.post("/auth/password", data={
        "current_password": demo.DEMO_PASSWORDS[username],
        "new_password": "taken-over-123", "confirm_password": "taken-over-123",
    })

    assert page.status_code == 200
    assert demo.PROTECTED_MESSAGE in text(page)
    assert 'name="new_password"' not in page.text
    assert response.status_code == 403
    assert value(demo_app, "SELECT password_hash FROM user_account WHERE username = ?",
                 (username,)) == hash_before
    assert logged_in_as(demo_app, username)  # the published password still works


def test_admin_cannot_reset_or_deactivate_demo_user(demo_app):
    client = logged_in_as(demo_app, demo.DEMO_ADMIN)
    target = user_id(demo_app, demo.DEMO_USER)
    before = rows(demo_app, "SELECT * FROM user_account WHERE id = ?", (target,))

    reset = client.post(f"/admin/users/{target}/reset-password", follow_redirects=True)
    deactivate = client.post(f"/admin/users/{target}/deactivate", follow_redirects=True)

    assert demo.PROTECTED_MESSAGE in html.unescape(flashes(reset))
    assert demo.PROTECTED_MESSAGE in html.unescape(flashes(deactivate))
    assert rows(demo_app, "SELECT * FROM user_account WHERE id = ?", (target,)) == before
    assert logged_in_as(demo_app, demo.DEMO_USER)


def test_users_page_greys_out_those_buttons_for_demo_accounts(demo_app):
    page = text(logged_in_as(demo_app, demo.DEMO_ADMIN).get("/admin/users/"))
    target = user_id(demo_app, demo.DEMO_USER)

    assert f"/admin/users/{target}/reset-password" not in page
    assert f"/admin/users/{target}/deactivate" not in page
    assert f"/admin/users/{target}/rename" not in page
    assert demo.PROTECTED_MESSAGE in page


def test_demo_accounts_cannot_be_renamed(demo_app):
    client = logged_in_as(demo_app, demo.DEMO_ADMIN)
    target = user_id(demo_app, demo.DEMO_USER)

    response = client.post(f"/admin/users/{target}/rename", data={"username": "someone"},
                           follow_redirects=True)

    assert demo.PROTECTED_MESSAGE in text(response)
    assert user_id(demo_app, demo.DEMO_USER) == target  # still called demo-user


def test_other_accounts_are_managed_as_usual_in_demo_mode(demo_app):
    client = logged_in_as(demo_app, demo.DEMO_ADMIN)
    sam = user_id(demo_app, "sam")

    reset = client.post(f"/admin/users/{sam}/reset-password")
    deactivate = client.post(f"/admin/users/{sam}/deactivate")

    assert reset.status_code == 200 and "The temporary password for" in reset.text
    assert deactivate.status_code == 302
    assert value(demo_app, "SELECT is_active FROM user_account WHERE id = ?", (sam,)) == 0


def test_accounts_with_demo_names_are_not_protected_outside_demo_mode(client, make_user, app):
    make_user("demo-user", password="demo-user-pass")
    log_in(client, "demo-user", "demo-user-pass")

    response = client.post("/auth/password", data={
        "current_password": "demo-user-pass",
        "new_password": "a-new-password", "confirm_password": "a-new-password",
    })

    assert response.status_code == 302
    with app.app_context():
        stored = get_db().execute(
            "SELECT password_hash FROM user_account WHERE username = 'demo-user'").fetchone()[0]
    assert check_password_hash(stored, "a-new-password")
    assert "demo-user-pass" not in app.test_client().get("/auth/login").text
