"""Automatic logout after 15 minutes without activity, as enforced by the server.

The clock is set by the tests. The on-screen part (idle_logout.js) runs in the
browser, which Flask's test client can't do.
"""
import pytest

from tracker import auth
from tracker.db import get_db

from conftest import flashes, log_in

MINUTE = 60
MESSAGE = "You were logged out after 15 minutes of inactivity."


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """clock(minutes) moves time forward."""
    current = [1_000_000.0]
    monkeypatch.setattr(auth, "now", lambda: current[0])

    def advance(minutes):
        current[0] += minutes * MINUTE
    return advance


@pytest.fixture
def user(clock, logged_in):  # clock first, so login happens at the set time
    return logged_in


def is_logged_in(client):
    return client.get("/items/").status_code == 200


def test_still_logged_in_at_exactly_15_minutes(user, clock):
    clock(15)
    assert is_logged_in(user)


def test_logged_out_after_15_minutes(user, clock):
    clock(15 + 1 / MINUTE)

    response = user.get("/items/", follow_redirects=True)

    assert response.request.path == "/auth/login"
    assert MESSAGE in flashes(response)
    assert "Log out" not in response.text
    assert not is_logged_in(user)


def test_activity_restarts_the_15_minutes(user, clock):
    for _ in range(5):
        clock(14)
        assert is_logged_in(user)


def test_ping_counts_as_activity(user, clock):
    clock(14)
    assert user.get("/auth/ping").status_code == 204
    clock(14)
    assert is_logged_in(user)


def test_ping_cannot_revive_an_ended_session(user, clock):
    clock(16)
    assert user.get("/auth/ping").status_code == 401
    assert user.get("/auth/ping").status_code == 401
    # The message is still there when the page moves to the login form.
    assert MESSAGE in flashes(user.get("/items/", follow_redirects=True))


def test_static_files_do_not_count_as_activity(user, clock):
    clock(14)
    assert user.get("/static/idle_logout.js").status_code == 200
    clock(2)
    assert not is_logged_in(user)


def test_login_returns_to_the_page_after_automatic_logout(user, clock):
    clock(16)
    login_url = user.get("/items/new").headers["Location"]

    response = user.post(login_url, data={"username": "alice", "password": "correct-horse-battery"})

    assert response.headers["Location"] == "/items/new"


def test_form_sent_after_automatic_logout_changes_nothing(app, user, clock):
    clock(16)

    response = user.post("/items/new", data={
        "name": "X", "category": "Y", "asset_tag": "Z", "condition": "Good",
    }, follow_redirects=True)

    assert response.request.path == "/auth/login"
    assert MESSAGE in flashes(response)
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM equipment_item").fetchone()[0] == 0


def test_log_out_button_after_automatic_logout_shows_home(user, clock):
    clock(16)

    response = user.post("/auth/logout", follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/"
    assert "Log out" not in response.text


def test_session_without_activity_time_is_ended(user):
    """Sessions from before this feature existed."""
    with user.session_transaction() as session:
        del session["last_active"]
    assert not is_logged_in(user)


def test_message_uses_the_configured_time(app, user, clock):
    app.config["IDLE_LOGOUT_MINUTES"] = 5
    clock(6)
    assert "after 5 minutes" in flashes(user.get("/items/", follow_redirects=True))


def test_only_logged_in_pages_run_the_idle_script(client, make_user):
    page = client.get("/auth/login").text
    assert "idle_logout.js" not in page and "data-idle-seconds" not in page

    make_user()
    log_in(client)
    page = client.get("/items/").text
    assert "idle_logout.js" in page
    assert 'data-idle-seconds="900" data-ping-url="/auth/ping"' in page


# --- Login and Register are only for people who aren't logged in ---------------

@pytest.mark.parametrize("path", ["/auth/login", "/auth/register"])
def test_logged_in_user_is_sent_from_login_pages_to_equipment(user, path):
    response = user.get(path)

    assert response.status_code == 302
    assert response.headers["Location"] == "/items/"


# --- Actions that can't be opened as a page ------------------------------------

@pytest.mark.parametrize("action", ["retire", "reactivate", "return"])
def test_login_after_a_refused_action_leads_to_equipment(client, make_user, action):
    make_user()
    login_url = client.post(f"/items/1/{action}").headers["Location"]
    assert login_url == "/auth/login"

    response = client.post(login_url, data={"username": "alice", "password": "correct-horse-battery"},
                           follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/items/"
