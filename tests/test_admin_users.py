"""Admins manage accounts: create, deactivate, reactivate, change department;
and the create-admin command for the first admin (criteria 2, 15, 16).

Alice is a regular user in Library, Bob one in Facilities.
Dana is an admin in Library. The clock and today's date are fixed.
"""
import html
import re
import sqlite3
from datetime import date, datetime, timezone

import pytest
from werkzeug.security import check_password_hash

from tracker import auth, dates
from tracker.db import get_db

from conftest import TEST_PASSWORD, flashes, log_in

NEW_PASSWORD = "brand-new-password"
HOUR = 3600


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """clock(hours) moves time forward. Starts at 2026-12-01 12:00:00 UTC."""
    current = [datetime(2026, 12, 1, 12, tzinfo=timezone.utc).timestamp()]
    monkeypatch.setattr(auth, "now", lambda: current[0])
    monkeypatch.setattr(dates, "today", lambda: date(2026, 12, 1))

    def advance(hours):
        current[0] += hours * HOUR
    return advance


def run(app, sql, params=()):
    with app.app_context():
        db = get_db()
        rows = [dict(r) for r in db.execute(sql, params)]
        db.commit()
        return rows


def account(app, username):
    rows = run(app, "SELECT * FROM user_account WHERE username = ?", (username,))
    return rows[0] if rows else None


def accounts(app):
    return run(app, "SELECT * FROM user_account ORDER BY id")


def log(app):
    return run(app, "SELECT username, action, target_username, department, details"
                    " FROM audit_log WHERE target_username IS NOT NULL ORDER BY id")


def department_id(app, name):
    return run(app, "SELECT id FROM department WHERE name = ?", (name,))[0]["id"]


@pytest.fixture
def browser(app, make_user):
    def _browser(name, department="Library", admin=False):
        make_user(name, department=department)
        if admin:
            run(app, "UPDATE user_account SET role = 'admin' WHERE username = ?", (name,))
        client = app.test_client()
        log_in(client, name)
        return client
    return _browser


@pytest.fixture
def dana(browser):
    return browser("dana", admin=True)


@pytest.fixture
def alice(browser):
    return browser("alice")


def said(response):
    """The one-time messages, as a person reads them (no &#34; etc.)."""
    return html.unescape(flashes(response))


def text(response):
    return html.unescape(response.text)


def is_logged_in(client):
    return client.get("/items/").status_code == 200


def can_log_in(app, name, password=TEST_PASSWORD):
    return log_in(app.test_client(), name, password).status_code == 302


def temporary_password(response):
    return re.search(r"<code>([^<]+)</code>", response.text).group(1)


def create(admin, app, username="erin", department="Library", **extra):
    return admin.post("/admin/users/new", data={
        "username": username, "department_id": str(department_id(app, department)), **extra})


def row_buttons(page, username):
    """{label: None if it can be clicked, else why not} in that user's row."""
    row = re.search(rf"<tr[^>]*>\s*<td>{username}</td>(.*?)</tr>", page, re.S).group(1)
    found = {label: None for label in re.findall(r'<button type="submit">(.*?)</button>', row)}
    found.update({label: None for label in re.findall(r'<a class="button"[^>]*>(.*?)</a>', row)})
    found.update({label: reason for reason, label in re.findall(
        r'<span title="([^"]+)"><button type="button" disabled>(.*?)</button></span>', row)})
    return found


def confirm_question(page, action, user_id):
    return re.search(rf'action="/admin/users/{user_id}/{action}" data-confirm="([^"]*)"', page).group(1)


# --- Creating an account ------------------------------------------------------

def test_admin_creates_an_account_with_a_temporary_password(app, dana):
    response = create(dana, app, "erin", "Facilities")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert "<h1>Account created</h1>" in response.text
    password = temporary_password(response)
    assert re.fullmatch(r"[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}", password)
    assert "it won't be shown again" in response.text
    assert "2026-12-02 12:00:00 UTC" in response.text  # 24 hours

    erin = account(app, "erin")
    assert (erin["role"], erin["is_active"], erin["must_change_password"]) == ("user", 1, 1)
    assert erin["department_id"] == department_id(app, "Facilities")
    assert password not in str(erin) and check_password_hash(erin["password_hash"], password)
    assert password not in dana.get("/admin/users/").text
    with dana.session_transaction() as session:
        assert password not in str(dict(session))


def test_new_user_must_choose_a_password_first(app, dana):
    password = temporary_password(create(dana, app))
    erin = app.test_client()

    assert log_in(erin, "erin", password).headers["Location"] == "/auth/password"
    assert erin.get("/items/").headers["Location"] == "/auth/password"
    erin.post("/auth/password", data={"current_password": password, "new_password": NEW_PASSWORD,
                                      "confirm_password": NEW_PASSWORD})

    assert is_logged_in(erin)
    assert "erin (Library)" in erin.get("/items/").text
    assert can_log_in(app, "erin", NEW_PASSWORD) and not can_log_in(app, "erin", password)


@pytest.mark.parametrize("hours, works", [(23.9, True), (24.1, False)])
def test_new_accounts_temporary_password_expires(app, dana, clock, hours, works):
    password = temporary_password(create(dana, app))
    clock(hours)

    assert can_log_in(app, "erin", password) is works


def test_temporary_passwords_differ_between_accounts(app, dana):
    assert temporary_password(create(dana, app, "erin")) != temporary_password(create(dana, app, "finn"))


def test_new_account_form(app, dana):
    page = dana.get("/admin/users/new").text

    for name in ("Computer Science", "Library", "Facilities"):
        assert f">{name}</option>" in page
    [username_field] = [line for line in page.splitlines() if 'id="username"' in line]
    assert " autofocus" in username_field and " required" in username_field
    assert "data-disable-until-complete" in page and "novalidate data-unsaved-guard" in page
    assert 'type="password"' not in page  # the admin never chooses the password


def test_users_page_links_to_the_new_account_form(dana):
    assert 'href="/admin/users/new">Add an account</a>' in dana.get("/admin/users/").text


@pytest.mark.parametrize("fields, message", [
    pytest.param({"username": ""}, "Username is required.", id="missing-username"),
    pytest.param({"username": "   "}, "Username is required.", id="blank-username"),
    pytest.param({"username": "x" * 41}, "at most 40 characters.", id="too-long"),
    pytest.param({"username": "alice"}, 'Username "alice" is already taken.', id="duplicate"),
    pytest.param({"username": "ALICE"}, 'Username "ALICE" is already taken.', id="duplicate-other-case"),
    pytest.param({"department_id": ""}, "Choose a department from the list.", id="missing-department"),
    pytest.param({"department_id": "9999"}, "Choose a department from the list.", id="unknown-department"),
    pytest.param({"department_id": "²"}, "Choose a department from the list.", id="odd-digit"),
    pytest.param({"department_id": "9" * 30}, "Choose a department from the list.", id="huge-number"),
])
def test_invalid_new_account_is_rejected(app, dana, alice, fields, message):
    before = accounts(app)
    data = {"username": "erin", "department_id": str(department_id(app, "Library")), **fields}

    response = dana.post("/admin/users/new", data=data)

    assert response.status_code == 400
    assert message in text(response)
    assert accounts(app) == before
    assert "<code>" not in response.text
    if fields.get("username", "").strip():
        assert f'value="{fields["username"]}"' in response.text  # keeps what was typed


def test_exactly_40_characters_is_fine(app, dana):
    assert create(dana, app, "x" * 40).status_code == 200


def test_username_field_stops_at_40_characters(dana):
    """The browser stops typing at 40; the server still checks (see too-long),
    since a request can skip the form."""
    page = dana.get("/admin/users/new").text
    assert re.search(r'<input id="username" name="username" value="" maxlength="40"', page)


def test_new_account_cannot_be_made_an_admin_from_the_form(app, dana):
    create(dana, app, role="admin")

    assert account(app, "erin")["role"] == "user"


def test_regular_user_cannot_create_accounts(app, alice):
    assert alice.get("/admin/users/new").status_code == 403
    assert create(alice, app).status_code == 403
    assert account(app, "erin") is None


def test_creating_needs_login(app, client):
    assert client.get("/admin/users/new").headers["Location"].startswith("/auth/login")
    create(client, app)
    assert account(app, "erin") is None


def test_creation_is_recorded_without_the_password(app, dana):
    password = temporary_password(create(dana, app, "erin", "Facilities"))

    assert log(app) == [{
        "username": "dana", "action": "Create account", "target_username": "erin",
        "department": "Facilities",
        "details": "role: user; temporary password expires: 2026-12-02 12:00:00 UTC",
    }]
    assert password not in str(run(app, "SELECT * FROM audit_log"))


def test_account_is_not_created_if_it_cannot_be_recorded(app, dana):
    run(app, "CREATE TRIGGER fail BEFORE INSERT ON audit_log"
             " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")

    with pytest.raises(Exception, match="simulated failure"):
        create(dana, app)

    assert account(app, "erin") is None


# --- The create-admin command ---------------------------------------------------

def create_admin(app, *args):
    return app.test_cli_runner().invoke(args=["create-admin", *args])


def test_command_creates_the_first_admin(app, monkeypatch):
    monkeypatch.setattr("getpass.getuser", lambda: "server-person")

    result = create_admin(app, "dana", "--department", "Library")

    assert result.exit_code == 0, result.output
    assert 'Created admin "dana" (Library).' in result.output
    password = re.search(r"Temporary password: (\S+)", result.output).group(1)
    assert "It works until 2026-12-02 12:00:00 UTC." in result.output
    dana = account(app, "dana")
    assert (dana["role"], dana["is_active"], dana["must_change_password"]) == ("admin", 1, 1)
    assert password not in str(dana)
    assert log_in(app.test_client(), "dana", password).headers["Location"] == "/auth/password"
    [entry] = run(app, "SELECT * FROM audit_log")
    assert (entry["username"], entry["user_id"], entry["action"], entry["target_username"]) == (
        "command line", None, "Create account", "dana")
    assert entry["details"] == ("run as: server-person; role: admin;"
                                " temporary password expires: 2026-12-02 12:00:00 UTC")


def test_command_department_ignores_case_and_spaces(app):
    assert create_admin(app, " dana ", "--department", " computer science ").exit_code == 0
    assert account(app, "dana")["department_id"] == department_id(app, "Computer Science")


@pytest.mark.parametrize("args, message", [
    pytest.param(["dana", "--department", "Kitchen"],
                 'There is no department named "Kitchen". Choose one of: "Computer Science", '
                 '"Facilities", "Library".', id="unknown-department"),
    pytest.param(["alice", "--department", "Library"], 'Username "alice" is already taken.',
                 id="taken"),
    pytest.param(["   ", "--department", "Library"], "Username is required.", id="blank"),
    pytest.param(["dana"], "Missing option '--department'", id="no-department"),
    pytest.param([], "Missing argument 'USERNAME'", id="no-username"),
])
def test_command_refuses(app, make_user, args, message):
    make_user("alice")
    before = accounts(app)

    result = create_admin(app, *args)

    assert result.exit_code != 0
    assert message in result.output
    assert accounts(app) == before
    assert run(app, "SELECT * FROM audit_log") == []


# --- Deactivating and reactivating -----------------------------------------------

def test_deactivated_user_is_logged_out_and_cannot_log_in(app, dana, alice):
    alice_id = account(app, "alice")["id"]

    response = dana.post(f"/admin/users/{alice_id}/deactivate", follow_redirects=True)

    assert 'Deactivated "alice".' in said(response)
    assert "checked out to this account" not in said(response)
    assert account(app, "alice")["is_active"] == 0
    assert not is_logged_in(alice)
    assert not can_log_in(app, "alice")
    assert log(app) == [{"username": "dana", "action": "Deactivate account",
                         "target_username": "alice", "department": "Library", "details": ""}]


def test_reactivated_user_can_log_in_again(app, dana, make_user):
    gone_id = make_user("gone", is_active=False)

    response = dana.post(f"/admin/users/{gone_id}/reactivate", follow_redirects=True)

    assert 'Reactivated "gone".' in said(response)
    assert can_log_in(app, "gone")
    assert log(app)[-1]["action"] == "Reactivate account"


def test_buttons_depend_on_the_account(app, dana, alice, make_user):
    make_user("gone", is_active=False)
    page = dana.get("/admin/users/").text

    assert row_buttons(page, "alice") == {
        "Reset password": None, "Rename": None, "Change department": None, "Deactivate": None}
    assert row_buttons(page, "gone") == {
        "Reset password": '&#34;gone&#34; is inactive.', "Rename": None, "Change department": None,
        "Reactivate": None}
    assert row_buttons(page, "dana") == {
        "Reset password": "Use Change password for your own account.",
        "Rename": "You can&#39;t rename your own account.", "Change department": None,
        "Deactivate": "You can&#39;t deactivate your own account."}


def test_admin_cannot_deactivate_themselves(app, dana):
    response = dana.post(f"/admin/users/{account(app, 'dana')['id']}/deactivate", follow_redirects=True)

    assert "You can't deactivate your own account." in said(response)
    assert account(app, "dana")["is_active"] == 1 and is_logged_in(dana)
    assert log(app) == []


def test_another_admin_can_be_deactivated(app, dana, browser):
    other = browser("olga", admin=True)

    dana.post(f"/admin/users/{account(app, 'olga')['id']}/deactivate")

    assert not is_logged_in(other)


def test_deactivating_or_reactivating_twice_changes_nothing(app, dana, make_user):
    gone_id = make_user("gone", is_active=False)
    alice_id = make_user("alice")

    response = dana.post(f"/admin/users/{alice_id}/reactivate", follow_redirects=True)
    assert '"alice" is already active.' in said(response)
    response = dana.post(f"/admin/users/{gone_id}/deactivate", follow_redirects=True)
    assert '"gone" is already inactive.' in said(response)

    assert [a["is_active"] for a in accounts(app)] == [1, 0, 1]
    assert log(app) == []


def test_concurrent_change_is_reported_not_recorded(app, dana, alice, monkeypatch):
    from tracker import admin
    monkeypatch.setattr(admin, "set_active", lambda user_id, active: False)

    response = dana.post(f"/admin/users/{account(app, 'alice')['id']}/deactivate", follow_redirects=True)

    assert '"alice" was just changed by someone else.' in said(response)
    assert log(app) == []


@pytest.mark.parametrize("action", ["deactivate", "reactivate"])
def test_regular_user_cannot_change_accounts(app, alice, make_user, action):
    bob_id = make_user("bob", is_active=action == "deactivate")
    before = accounts(app)

    assert alice.post(f"/admin/users/{bob_id}/{action}").status_code == 403
    assert accounts(app) == before


@pytest.mark.parametrize("action", ["deactivate", "reactivate", "department"])
def test_missing_account_is_not_found(dana, action):
    assert dana.post(f"/admin/users/9999/{action}").status_code == 404


def test_account_is_not_deactivated_if_it_cannot_be_recorded(app, dana, alice):
    run(app, "CREATE TRIGGER fail BEFORE INSERT ON audit_log"
             " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")

    with pytest.raises(Exception, match="simulated failure"):
        dana.post(f"/admin/users/{account(app, 'alice')['id']}/deactivate")

    assert account(app, "alice")["is_active"] == 1


# --- Renaming ------------------------------------------------------------------------

def rename(admin, user_id, username, **kwargs):
    return admin.post(f"/admin/users/{user_id}/rename", data={"username": username}, **kwargs)


def test_rename_page(app, dana, alice):
    page = dana.get(f"/admin/users/{account(app, 'alice')['id']}/rename").text

    assert "<h1>Rename account: alice</h1>" in page
    assert 'value="alice" maxlength="40"' in page
    assert "novalidate data-unsaved-guard" in page and "data-disable-until-changed" in page


def test_renamed_user_logs_in_with_the_new_name_and_same_password(app, dana, alice):
    alice_id = account(app, "alice")["id"]

    response = rename(dana, alice_id, "alicia", follow_redirects=True)

    assert said(response) == 'Renamed "alice" to "alicia".'
    assert account(app, "alicia")["id"] == alice_id and account(app, "alice") is None
    assert can_log_in(app, "alicia") and not can_log_in(app, "alice")
    assert is_logged_in(alice)  # a browser already logged in stays logged in
    assert "alicia (Library)" in alice.get("/items/").text
    assert log(app)[-1] == {"username": "dana", "action": "Rename account", "target_username": "alicia",
                            "department": "Library", "details": "username: alice → alicia"}


def test_checkouts_follow_the_renamed_account(app, dana, alice):
    alice_id = account(app, "alice")["id"]
    add_and_check_out(alice, "LIB-001", alice_id)

    rename(dana, alice_id, "alicia")

    assert open_checkouts(app) == [{"asset_tag": "LIB-001", "borrower": "alicia"}]
    assert alice.post(f"/items/{run_item_id(alice, 'LIB-001')}/return").status_code == 302
    assert open_checkouts(app) == []  # the borrower could still return it


def test_only_the_capitals_can_be_changed(app, dana, alice):
    alice_id = account(app, "alice")["id"]

    response = rename(dana, alice_id, "Alice", follow_redirects=True)

    assert said(response) == 'Renamed "alice" to "Alice".'
    assert account(app, "Alice")["username"] == "Alice"


@pytest.mark.parametrize("username, message", [
    pytest.param("", "Username is required.", id="missing"),
    pytest.param("   ", "Username is required.", id="blank"),
    pytest.param("x" * 41, "Username can be at most 40 characters.", id="too-long"),
    pytest.param("BOB", 'Username "BOB" is already taken.', id="taken-other-case"),
])
def test_invalid_rename_is_rejected(app, dana, alice, make_user, username, message):
    make_user("bob")
    before = accounts(app)

    response = rename(dana, account(app, "alice")["id"], username)

    assert response.status_code == 400
    assert message in text(response)
    assert "data-start-dirty" in response.text
    assert accounts(app) == before
    assert all(e["action"] != "Rename account" for e in log(app))


def test_saving_the_same_name_changes_nothing(app, dana, alice):
    response = rename(dana, account(app, "alice")["id"], "alice")

    assert response.headers["Location"] == "/admin/users/"
    assert all(e["action"] != "Rename account" for e in log(app))


def test_admin_cannot_rename_themselves(app, dana):
    response = rename(dana, account(app, "dana")["id"], "danielle", follow_redirects=True)

    assert "You can't rename your own account." in said(response)
    assert account(app, "dana") is not None


def test_regular_user_cannot_rename(app, alice, make_user):
    bob_id = make_user("bob")

    assert rename(alice, bob_id, "robert").status_code == 403
    assert account(app, "bob") is not None


def test_nothing_is_renamed_if_it_cannot_be_recorded(app, dana, alice):
    alice_id = account(app, "alice")["id"]
    add_and_check_out(alice, "LIB-001", alice_id)
    run(app, "CREATE TRIGGER fail BEFORE INSERT ON audit_log WHEN NEW.action = 'Rename account'"
             " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")

    with pytest.raises(Exception, match="simulated failure"):
        rename(dana, alice_id, "alicia")

    assert account(app, "alice")["id"] == alice_id
    assert open_checkouts(app) == [{"asset_tag": "LIB-001", "borrower": "alice"}]


# --- Open checkouts when deactivating -----------------------------------------------

def add_and_check_out(client, tag, borrower_id):
    client.post("/items/new", data={"name": f"Item {tag}", "category": "Misc",
                                    "asset_tag": tag, "condition": "Good"})
    item_id = run_item_id(client, tag)
    client.post(f"/items/{item_id}/checkout", data={"borrower_id": str(borrower_id),
                                                   "due_date": "2026-12-15"})


def run_item_id(client, tag):
    page = client.get("/items/").text
    return re.search(rf'<td class="nowrap">{tag}</td>.*?/items/(\d+)/', page, re.S).group(1)


def test_deactivating_returns_the_items_checked_out_to_the_account(app, dana, alice, make_user):
    alice_id = account(app, "alice")["id"]
    make_user("bob")
    add_and_check_out(alice, "LIB-002", alice_id)
    add_and_check_out(alice, "LIB-001", alice_id)
    add_and_check_out(alice, "LIB-003", account(app, "bob")["id"])  # someone else's: stays

    page = dana.get("/admin/users/").text
    question = confirm_question(page, "deactivate", alice_id)
    assert question == "Deactivate alice (Library)? 2 items checked out to this account will be returned."
    assert re.search(r"<td>alice</td>.*?<td>2</td>", page, re.S)

    response = dana.post(f"/admin/users/{alice_id}/deactivate", follow_redirects=True)

    assert said(response) == 'Deactivated "alice". Returned: Item LIB-001 (LIB-001), Item LIB-002 (LIB-002).'
    assert run(app, "SELECT i.asset_tag, i.status FROM equipment_item i ORDER BY asset_tag") == [
        {"asset_tag": "LIB-001", "status": "Available"}, {"asset_tag": "LIB-002", "status": "Available"},
        {"asset_tag": "LIB-003", "status": "Checked out"}]
    assert open_checkouts(app) == [{"asset_tag": "LIB-003", "borrower": "bob"}]
    # Each return, then the deactivation, by the admin.
    entries = run(app, "SELECT username, action, COALESCE(asset_tag, target_username) AS what, details"
                       " FROM audit_log ORDER BY id DESC LIMIT 3")[::-1]
    returns, deactivation = entries[:2], entries[2]
    assert sorted(tuple(e.values()) for e in returns) == [
        ("dana", "Return", "LIB-001", "done by admin (dana), for alice; reason: account deactivated"),
        ("dana", "Return", "LIB-002", "done by admin (dana), for alice; reason: account deactivated")]
    assert tuple(deactivation.values()) == ("dana", "Deactivate account", "alice", "items returned: 2")


def test_deactivate_question_for_one_item(app, dana, alice):
    alice_id = account(app, "alice")["id"]
    add_and_check_out(alice, "LIB-001", alice_id)

    question = confirm_question(dana.get("/admin/users/").text, "deactivate", alice_id)

    assert question == "Deactivate alice (Library)? The item checked out to this account will be returned."


def test_items_stay_checked_out_if_the_deactivation_fails(app, dana, alice):
    alice_id = account(app, "alice")["id"]
    add_and_check_out(alice, "LIB-001", alice_id)
    run(app, "CREATE TRIGGER fail BEFORE INSERT ON audit_log WHEN NEW.action = 'Deactivate account'"
             " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")

    with pytest.raises(Exception, match="simulated failure"):
        dana.post(f"/admin/users/{alice_id}/deactivate")

    assert account(app, "alice")["is_active"] == 1
    assert open_checkouts(app) == [{"asset_tag": "LIB-001", "borrower": "alice"}]
    assert run(app, "SELECT status FROM equipment_item") == [{"status": "Checked out"}]


def test_no_checkout_warning_when_nothing_is_checked_out(app, dana, alice):
    question = confirm_question(dana.get("/admin/users/").text, "deactivate", account(app, "alice")["id"])

    assert "checked out" not in question


def test_deactivated_user_is_no_longer_a_borrower(app, dana, alice):
    dana.post(f"/admin/users/{account(app, 'alice')['id']}/deactivate")
    dana.post("/items/new", data={"name": "Laptop", "category": "Misc",
                                  "asset_tag": "LIB-001", "condition": "Good"})

    page = dana.get(f"/items/{run_item_id(dana, 'LIB-001')}/checkout").text

    assert ">alice</option>" not in page


# --- Changing a department ----------------------------------------------------------

def move(admin, app, username, department):
    return admin.post(f"/admin/users/{account(app, username)['id']}/department",
                      data={"department_id": str(department_id(app, department))})


def test_change_department(app, dana, alice, browser):
    bob = browser("bob", "Facilities")
    bob.post("/items/new", data={"name": "Drill", "category": "Misc",
                                 "asset_tag": "FAC-001", "condition": "Good"})

    response = move(dana, app, "alice", "Facilities")

    assert response.headers["Location"] == "/admin/users/"
    assert 'Moved "alice" from Library to Facilities.' in said(dana.get("/admin/users/"))
    assert account(app, "alice")["department_id"] == department_id(app, "Facilities")
    page = alice.get("/items/").text  # takes effect on the next click
    assert "alice (Facilities)" in page and "FAC-001" in page
    assert log(app) == [{"username": "dana", "action": "Change department", "target_username": "alice",
                         "department": "Facilities", "details": "department: Library → Facilities"}]


def test_department_page(app, dana, alice):
    page = dana.get(f"/admin/users/{account(app, 'alice')['id']}/department").text

    assert "<h1>Change department: alice</h1>" in page
    assert "Now in" not in page  # the dropdown starts on it
    assert '<label for="department_id">Department</label>' in page
    assert f'<option value="{department_id(app, "Library")}" selected>Library</option>' in page
    assert "data-disable-until-changed" in page and "novalidate data-unsaved-guard" in page
    assert 'class="warning"' not in page


def test_same_department_changes_nothing(app, dana, alice):
    move(dana, app, "alice", "Library")

    assert '"alice" is already in Library.' in said(dana.get("/admin/users/"))
    assert log(app) == []


@pytest.mark.parametrize("value", ["", "9999", "abc", "²"])
def test_unknown_department_is_rejected(app, dana, alice, value):
    response = dana.post(f"/admin/users/{account(app, 'alice')['id']}/department",
                         data={"department_id": value})

    assert response.status_code == 400
    assert "Choose a department from the list." in response.text
    assert account(app, "alice")["department_id"] == department_id(app, "Library")
    assert log(app) == []


def test_admin_can_change_their_own_department(app, dana):
    move(dana, app, "dana", "Facilities")

    assert "dana (Facilities, admin)" in dana.get("/items/").text


def department_page(dana, app, username):
    return text(dana.get(f"/admin/users/{account(app, username)['id']}/department"))


def test_department_page_says_checked_out_items_will_be_returned(app, dana, alice):
    add_and_check_out(alice, "LIB-001", account(app, "alice")["id"])

    page = department_page(dana, app, "alice")

    assert 'class="warning"' in page
    assert "alice has 1 item checked out:" in page
    assert "<li>Item LIB-001 (LIB-001), due 2026-12-15</li>" in page
    assert " ".join(page.split()).count("Moving alice returns it.") == 1
    assert "stay checked out" not in page


def test_department_page_wording_for_several_items(app, dana, alice):
    add_and_check_out(alice, "LIB-001", account(app, "alice")["id"])
    add_and_check_out(alice, "LIB-002", account(app, "alice")["id"])

    page = " ".join(department_page(dana, app, "alice").split())

    assert "alice has 2 items checked out:" in page
    assert "Moving alice returns them." in page


def open_checkouts(app):
    return run(app, "SELECT i.asset_tag, c.borrower FROM checkout c"
                    " JOIN equipment_item i ON i.id = c.item_id"
                    " WHERE c.returned_at IS NULL ORDER BY i.asset_tag")


def status_of(app, tag):
    return run(app, "SELECT status FROM equipment_item WHERE asset_tag = ?", (tag,))[0]["status"]


def test_moving_returns_the_items_left_behind(app, dana, alice):
    alice_id = account(app, "alice")["id"]
    add_and_check_out(alice, "LIB-001", alice_id)
    add_and_check_out(alice, "LIB-002", alice_id)

    move(dana, app, "alice", "Facilities")

    assert open_checkouts(app) == []
    assert status_of(app, "LIB-001") == status_of(app, "LIB-002") == "Available"
    checkouts = run(app, "SELECT returned_at, ended_automatically FROM checkout")
    assert all(c["returned_at"] and c["ended_automatically"] == 0 for c in checkouts)
    assert ('Moved "alice" from Library to Facilities. Returned:'
            ' Item LIB-001 (LIB-001), Item LIB-002 (LIB-002).') in said(dana.get("/admin/users/"))


def test_moving_records_each_return_and_the_count(app, dana, alice):
    add_and_check_out(alice, "LIB-001", account(app, "alice")["id"])

    move(dana, app, "alice", "Facilities")

    returns = run(app, "SELECT username, asset_tag, department, details FROM audit_log"
                       " WHERE action = 'Return'")
    assert returns == [{"username": "dana", "asset_tag": "LIB-001", "department": "Library",
                        "details": "done by admin (dana), for alice;"
                                   " reason: moved to Facilities"}]
    assert log(app)[-1] == {"username": "dana", "action": "Change department",
                            "target_username": "alice", "department": "Facilities",
                            "details": "department: Library → Facilities; items returned: 1"}


def test_old_department_can_check_the_item_out_right_after_the_move(app, dana, alice, browser):
    add_and_check_out(alice, "LIB-001", account(app, "alice")["id"])
    carol = browser("carol")  # also in Library
    move(dana, app, "alice", "Facilities")

    add_and_check_out_existing = carol.post(
        f"/items/{run_item_id(carol, 'LIB-001')}/checkout",
        data={"borrower_id": str(account(app, "carol")["id"]), "due_date": "2026-12-15"})

    assert add_and_check_out_existing.status_code == 302
    assert open_checkouts(app) == [{"asset_tag": "LIB-001", "borrower": "carol"}]


def test_moving_leaves_other_peoples_checkouts_alone(app, dana, alice, browser):
    carol = browser("carol")
    add_and_check_out(carol, "LIB-001", account(app, "carol")["id"])
    add_and_check_out(alice, "LIB-002", account(app, "alice")["id"])

    move(dana, app, "alice", "Facilities")

    assert open_checkouts(app) == [{"asset_tag": "LIB-001", "borrower": "carol"}]


def test_moving_keeps_checkouts_from_the_new_department(app, dana, alice, browser):
    # Possible in data from before borrowers came from the item's department.
    bob = browser("bob", "Facilities")
    add_and_check_out(bob, "FAC-001", account(app, "bob")["id"])
    run(app, "UPDATE checkout SET borrower = 'alice'")
    add_and_check_out(alice, "LIB-001", account(app, "alice")["id"])
    assert "Items from the new department stay checked out." in department_page(dana, app, "alice")

    move(dana, app, "alice", "Facilities")

    assert open_checkouts(app) == [{"asset_tag": "FAC-001", "borrower": "alice"}]
    assert "FAC-001" in alice.get("/checkouts/").text  # she can still see and return it


def test_moving_without_checkouts_returns_nothing(app, dana, alice):
    move(dana, app, "alice", "Facilities")

    assert run(app, "SELECT COUNT(*) AS n FROM audit_log WHERE action = 'Return'")[0]["n"] == 0
    assert log(app)[-1]["details"] == "department: Library → Facilities"
    assert "Returned" not in said(dana.get("/admin/users/"))


def test_a_failed_return_undoes_the_whole_move(app, dana, alice, monkeypatch):
    from tracker import audit
    add_and_check_out(alice, "LIB-001", account(app, "alice")["id"])
    real_record = audit.record

    def failing_record(action, *args, **kwargs):
        if action == audit.RETURN:
            raise sqlite3.OperationalError("disk I/O error")
        return real_record(action, *args, **kwargs)
    monkeypatch.setattr(audit, "record", failing_record)

    with pytest.raises(sqlite3.OperationalError):
        move(dana, app, "alice", "Facilities")

    assert account(app, "alice")["department_id"] == department_id(app, "Library")
    assert open_checkouts(app) == [{"asset_tag": "LIB-001", "borrower": "alice"}]
    assert status_of(app, "LIB-001") == "Checked out"
    assert log(app) == []


def test_concurrent_department_change_is_reported_not_recorded(app, dana, alice, monkeypatch):
    from tracker import admin
    with app.app_context():
        stale = dict(admin.get_user(account(app, "alice")["id"]))  # Library, as Dana's page saw it
    # Meanwhile another admin moves alice to Computer Science.
    run(app, "UPDATE user_account SET department_id = ? WHERE username = 'alice'",
        (department_id(app, "Computer Science"),))
    monkeypatch.setattr(admin, "get_user", lambda user_id: stale)

    move(dana, app, "alice", "Facilities")

    assert "was just changed by someone else. Nothing was changed." in said(dana.get("/admin/users/"))
    assert account(app, "alice")["department_id"] == department_id(app, "Computer Science")
    assert log(app) == []


def test_regular_user_cannot_change_departments(app, alice, make_user):
    make_user("bob")

    assert alice.get(f"/admin/users/{account(app, 'bob')['id']}/department").status_code == 403
    assert move(alice, app, "bob", "Facilities").status_code == 403
    assert account(app, "bob")["department_id"] == department_id(app, "Library")


# --- In the audit log --------------------------------------------------------------

def test_new_actions_can_be_filtered_in_the_audit_log(app, dana, alice):
    alice_id = account(app, "alice")["id"]
    dana.post(f"/admin/users/{alice_id}/deactivate")
    dana.post(f"/admin/users/{alice_id}/reactivate")
    move(dana, app, "alice", "Facilities")
    create(dana, app)

    page = dana.get("/audit/").text
    for action in ("Create account", "Deactivate account", "Reactivate account", "Change department"):
        assert f"<option>{action}</option>" in page
        assert f"<td>{action}</td>" in dana.get(f"/audit/?action={action}").text


def test_user_filter_shows_what_they_did_and_what_was_done_to_their_account(app, dana, alice):
    add_and_check_out(alice, "LIB-001", account(app, "alice")["id"])
    dana.post(f"/admin/users/{account(app, 'alice')['id']}/deactivate")
    create(dana, app)  # erin: nothing to do with alice

    page = dana.get("/audit/?user=alice").text

    for action in ("Add", "Check out", "Deactivate account"):
        assert f"<td>{action}</td>" in page
    assert "<td>Account: alice</td>" in page
    assert "Create account" not in page.split("</select>")[-1]  # not in the table


def test_user_list_includes_accounts_nobody_has_used_yet(app, dana, alice):
    dana.post(f"/admin/users/{account(app, 'alice')['id']}/deactivate")
    create(dana, app)

    page = dana.get("/audit/").text

    assert "<option>erin</option>" in page
    assert page.count("<option>alice</option>") == 1  # listed once, though in two columns
    assert "<td>Account: erin</td>" in dana.get("/audit/?user=erin").text


def test_search_box_is_for_items_and_list_entries_not_accounts(app, dana, alice):
    dana.post(f"/admin/users/{account(app, 'alice')['id']}/deactivate")

    assert "Item, asset tag or list entry" in dana.get("/audit/").text
    assert "No entries match." in dana.get("/audit/?item=alice").text
