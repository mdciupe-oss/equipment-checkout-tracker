"""Change password, admin reset, and the reset-password command.

Alice and Bob are regular users; Dana is an admin. The clock is set by the tests.
"""
import re
import sqlite3
from datetime import datetime, timezone

import pytest
from werkzeug.security import check_password_hash

from tracker import auth
from tracker.db import get_db

from conftest import TEST_PASSWORD, flashes, log_in

NEW_PASSWORD = "brand-new-password"
HOUR = 3600


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """clock(hours) moves time forward. Starts at 2026-12-01 12:00:00 UTC."""
    current = [datetime(2026, 12, 1, 12, tzinfo=timezone.utc).timestamp()]
    monkeypatch.setattr(auth, "now", lambda: current[0])

    def advance(hours):
        current[0] += hours * HOUR
    return advance


def run(app, sql, params=()):
    with app.app_context():
        db = get_db()
        rows = [dict(r) for r in db.execute(sql, params)]
        db.commit()
        return rows


def account(app, username="alice"):
    return run(app, "SELECT * FROM user_account WHERE username = ?", (username,))[0]


def log(app):
    return run(app, "SELECT username, action, target_username, details FROM audit_log ORDER BY id")


@pytest.fixture
def browser(app, make_user):
    """browser(name, password, admin=False): a logged-in browser (creating the account if needed)."""
    def _browser(name="alice", password=TEST_PASSWORD, admin=False):
        if not run(app, "SELECT 1 FROM user_account WHERE username = ?", (name,)):
            make_user(name, password)
            if admin:
                run(app, "UPDATE user_account SET role = 'admin' WHERE username = ?", (name,))
        client = app.test_client()
        log_in(client, name, password)
        return client
    return _browser


def change(client, current=TEST_PASSWORD, new=NEW_PASSWORD, confirm=None, **kwargs):
    return client.post("/auth/password", data={
        "current_password": current, "new_password": new,
        "confirm_password": new if confirm is None else confirm}, **kwargs)


def is_logged_in(client):
    return client.get("/items/").status_code == 200


def can_log_in(app, name, password):
    return log_in(app.test_client(), name, password).status_code == 302


def reset(admin, user_id):
    return admin.post(f"/admin/users/{user_id}/reset-password")


def temporary_password(response):
    return re.search(r"<code>([^<]+)</code>", response.text).group(1)


# --- Show password (eye button) ----------------------------------------------------

def test_password_fields_get_the_eye_button(app, browser):
    """show_password.js adds the button to every password field. What it does
    in a browser (show, hide, hidden again before sending and after Back) was
    checked in headless Edge; here: it's on both pages, and the fields are
    sent hidden as before."""
    login_page = app.test_client().get("/auth/login").text
    password_page = browser().get("/auth/password").text

    for page, fields in ((login_page, 1), (password_page, 3)):
        assert "show_password.js" in page
        assert page.count('type="password"') == fields
    script = app.test_client().get("/static/show_password.js")
    assert script.status_code == 200
    assert 'addEventListener("submit"' in script.text  # hidden again before sending
    assert 'addEventListener("pageshow"' in script.text  # and after Back


# --- Change password ------------------------------------------------------------

def test_change_password(app, browser):
    alice = browser()

    response = change(alice, follow_redirects=True)

    assert response.request.path == "/items/"
    assert "Your password was changed." in flashes(response)
    assert is_logged_in(alice)  # this browser stays logged in
    assert can_log_in(app, "alice", NEW_PASSWORD)
    assert not can_log_in(app, "alice", TEST_PASSWORD)


def test_change_password_logs_out_other_browsers(app, browser):
    here, elsewhere = browser(), browser()

    change(here)

    response = elsewhere.get("/items/", follow_redirects=True)
    assert response.request.path == "/auth/login"
    assert "You were logged out because your password was changed." in flashes(response)
    assert is_logged_in(here)


def test_change_password_does_not_affect_other_accounts(app, browser):
    alice, bob = browser("alice"), browser("bob")

    change(alice)

    assert is_logged_in(bob)


def test_new_password_is_stored_hashed(app, browser):
    change(browser())

    stored = account(app)["password_hash"]
    assert NEW_PASSWORD not in stored
    assert check_password_hash(stored, NEW_PASSWORD)


@pytest.mark.parametrize("kwargs, message", [
    pytest.param({"current": "wrong-password"}, "Current password is incorrect.", id="wrong-current"),
    pytest.param({"current": ""}, "Current password is incorrect.", id="missing-current"),
    pytest.param({"new": "short"}, "at least 8 characters.", id="too-short"),
    pytest.param({"confirm": "something-else"}, "Passwords do not match.", id="no-match"),
    pytest.param({"new": TEST_PASSWORD}, "must be different from the current one.", id="same-as-current"),
])
def test_invalid_password_change_is_rejected(app, browser, kwargs, message):
    alice = browser()
    before = account(app)

    response = change(alice, **kwargs)

    assert response.status_code == 400
    assert message in response.text
    assert account(app) == before
    assert log(app) == []


def test_rejected_change_does_not_echo_passwords(browser):
    response = change(browser(), confirm="something-else")

    for password in (TEST_PASSWORD, NEW_PASSWORD, "something-else"):
        assert password not in response.text


def test_change_password_needs_login(client):
    response = client.get("/auth/password")
    assert response.headers["Location"] == "/auth/login?next=/auth/password"


def test_every_page_links_to_change_password(browser):
    assert 'href="/auth/password">Change password</a>' in browser().get("/items/").text


def test_change_password_is_recorded_without_the_password(app, browser):
    change(browser())

    assert log(app) == [{"username": "alice", "action": "Change password",
                         "target_username": "alice", "details": ""}]
    assert NEW_PASSWORD not in str(run(app, "SELECT * FROM audit_log"))


def test_password_form_starts_in_the_first_field_and_waits_for_all_three(browser):
    page = browser().get("/auth/password").text

    assert 'id="current_password" name="current_password" type="password" autocomplete="current-password" required autofocus' in page
    assert "<button type=\"submit\" data-disable-until-complete>Change password</button>" in page


# --- Admin reset ----------------------------------------------------------------

@pytest.fixture
def dana(browser):
    return browser("dana", admin=True)


def test_users_page_lists_accounts_for_admins_only(app, browser, dana):
    alice = browser()
    alice.get("/items/")

    page = dana.get("/admin/users/").text
    assert "<td>alice</td>" in page and "<td>dana</td>" in page
    assert 'href="/admin/users/">Users</a>' in page
    assert alice.get("/admin/users/").status_code == 403
    assert 'href="/admin/users/"' not in alice.get("/items/").text
    assert app.test_client().get("/admin/users/").status_code == 302


def test_reset_shows_temporary_password_once(app, browser, dana):
    alice = browser()

    response = reset(dana, account(app)["id"])

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    password = temporary_password(response)
    assert re.fullmatch(r"[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}", password)
    assert "it won't be shown again" in response.text
    assert "2026-12-02 12:00:00 UTC" in response.text  # 24 hours
    # Not kept anywhere it could be found again.
    assert password not in dana.get("/admin/users/").text
    with dana.session_transaction() as session:
        assert password not in str(dict(session))
    stored = account(app)
    assert password not in str(stored) and check_password_hash(stored["password_hash"], password)


def test_temporary_passwords_differ(app, browser, dana):
    browser()
    first = temporary_password(reset(dana, account(app)["id"]))
    second = temporary_password(reset(dana, account(app)["id"]))
    assert first != second
    assert not can_log_in(app, "alice", first)


def test_reset_logs_the_user_out_everywhere_and_old_password_stops_working(app, browser, dana):
    alice = browser()

    reset(dana, account(app)["id"])

    # Really logged out, not just sent to choose a new password.
    response = alice.get("/auth/password", follow_redirects=True)
    assert response.request.path == "/auth/login"
    assert "You were logged out because your password was changed." in flashes(response)
    assert not can_log_in(app, "alice", TEST_PASSWORD)
    assert is_logged_in(dana)


def test_user_must_choose_new_password_before_anything_else(app, browser, dana):
    browser()
    password = temporary_password(reset(dana, account(app)["id"]))
    alice = app.test_client()

    response = log_in(alice, "alice", password)
    assert response.headers["Location"] == "/auth/password"
    page = alice.get("/auth/password").text
    assert "Choose a new password to continue." in page
    assert "Temporary password" in page and ">Cancel<" not in page

    for path in ("/", "/items/", "/checkouts/", "/items/new"):
        assert alice.get(path).headers["Location"] == "/auth/password"
    assert alice.post("/items/new", data={"name": "x"}).headers["Location"] == "/auth/password"
    assert alice.get("/auth/ping").status_code == 204  # activity still counts

    change(alice, current=password)

    assert is_logged_in(alice)
    stored = account(app)
    assert (stored["must_change_password"], stored["temp_password_expires_at"]) == (0, None)
    assert can_log_in(app, "alice", NEW_PASSWORD)


def test_user_can_log_out_instead_of_choosing(app, browser, dana):
    browser()
    password = temporary_password(reset(dana, account(app)["id"]))
    alice = app.test_client()
    log_in(alice, "alice", password)

    assert alice.post("/auth/logout").headers["Location"] == "/"
    assert not is_logged_in(alice)


@pytest.mark.parametrize("hours, works", [(23.9, True), (24.1, False)])
def test_temporary_password_expires_after_24_hours(app, browser, dana, clock, hours, works):
    browser()
    password = temporary_password(reset(dana, account(app)["id"]))
    clock(hours)

    response = log_in(app.test_client(), "alice", password)

    assert (response.status_code == 302) is works
    if not works:
        assert "This temporary password has expired. Ask an admin for a new one." in response.text
        dana = browser("dana")  # her own login ended after 15 idle minutes
        assert "Temporary password expired" in dana.get("/admin/users/").text


def test_expiry_can_be_configured(app, browser, dana, clock):
    app.config["TEMP_PASSWORD_HOURS"] = 2
    browser()
    password = temporary_password(reset(dana, account(app)["id"]))
    clock(2.1)
    assert not can_log_in(app, "alice", password)


def test_reset_is_recorded_without_the_password(app, browser, dana):
    browser()
    password = temporary_password(reset(dana, account(app)["id"]))
    alice = app.test_client()
    log_in(alice, "alice", password)
    change(alice, current=password)

    assert log(app) == [
        {"username": "dana", "action": "Reset password", "target_username": "alice",
         "details": "temporary password expires: 2026-12-02 12:00:00 UTC"},
        {"username": "alice", "action": "Change password", "target_username": "alice",
         "details": "after: reset"},
    ]
    assert password not in str(run(app, "SELECT * FROM audit_log"))


def test_admin_cannot_reset_own_password_here(app, dana):
    dana_id = account(app, "dana")["id"]
    page = dana.get("/admin/users/").text
    assert 'title="Use Change password for your own account."' in page

    response = reset(dana, dana_id)

    assert "Use Change password for your own account." in flashes(dana.get("/admin/users/"))
    assert response.status_code == 302
    assert account(app, "dana")["must_change_password"] == 0
    assert log(app) == []


def test_inactive_account_cannot_be_reset(app, make_user, dana):
    gone = make_user("gone", is_active=False)

    reset(dana, gone)

    assert account(app, "gone")["must_change_password"] == 0
    assert log(app) == []


def test_reset_of_missing_account_is_not_found(dana):
    assert reset(dana, 9999).status_code == 404


def test_regular_user_cannot_reset(app, browser):
    alice, bob = browser("alice"), browser("bob")
    before = account(app, "bob")

    assert reset(alice, before["id"]).status_code == 403
    assert account(app, "bob") == before
    assert is_logged_in(bob)


def test_reset_needs_confirmation_naming_the_account(app, browser, dana):
    browser()
    page = dana.get("/admin/users/").text
    assert ('data-confirm="Reset the password of alice (Library)? The account will be logged out."'
            ) in page


def test_reset_is_not_saved_if_it_cannot_be_recorded(app, browser, dana):
    browser()
    before = account(app)
    run(app, "CREATE TRIGGER fail BEFORE INSERT ON audit_log"
             " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")

    with pytest.raises(sqlite3.IntegrityError):
        reset(dana, before["id"])

    assert account(app) == before


# --- The reset-password command ---------------------------------------------------

def command(app, *args):
    return app.test_cli_runner().invoke(args=["reset-password", *args])


def test_command_prints_a_temporary_password(app, browser, monkeypatch):
    monkeypatch.setattr("getpass.getuser", lambda: "server-person")
    alice = browser()

    result = command(app, "alice")

    assert result.exit_code == 0
    password = re.search(r'Temporary password for "alice": (\S+)', result.output).group(1)
    assert "until 2026-12-02 12:00:00 UTC" in result.output
    assert not is_logged_in(alice)
    assert log_in(app.test_client(), "alice", password).headers["Location"] == "/auth/password"
    assert log(app) == [{
        "username": "command line", "action": "Reset password", "target_username": "alice",
        "details": "run as: server-person; temporary password expires: 2026-12-02 12:00:00 UTC"}]


@pytest.mark.parametrize("name, active, message", [
    ("nobody", True, 'There is no account named "nobody".'),
    ("gone", False, "is inactive."),
])
def test_command_refuses_unknown_or_inactive(app, make_user, name, active, message):
    make_user("gone", is_active=active)

    result = command(app, name)

    assert result.exit_code != 0
    assert message in result.output
    assert log(app) == []
