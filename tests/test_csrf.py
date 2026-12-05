"""CSRF protection, tested with the token check switched ON.

This module overrides the shared `app` fixture, so the shared `client` and
`make_user` fixtures from conftest.py use the protected app automatically.
"""
import re

import pytest

from tracker import create_app
from tracker.db import get_db

from conftest import TEST_PASSWORD, TEST_USERNAME

CSRF_REJECTED = b"This form has expired or was sent from another site."
TOKEN_RE = re.compile(rb'name="csrf_token" value="([^"]+)"')
POST_FORM_RE = re.compile(rb'<form[^>]*method="post"[^>]*>(.*?)</form>', re.S | re.I)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACKER_SECRET_KEY", raising=False)
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-only-not-a-real-secret",
            "DATABASE": str(tmp_path / "test.sqlite"),
            "WTF_CSRF_ENABLED": True,
        },
        instance_path=str(tmp_path / "instance"),
    )


def token_from(client, path):
    """Load a page the way a browser would and read its CSRF token."""
    response = client.get(path)
    match = TOKEN_RE.search(response.data)
    assert match, f"no CSRF token on {path}"
    return match.group(1).decode()


def log_in_with_token(client):
    return client.post("/auth/login", data={
        "username": TEST_USERNAME,
        "password": TEST_PASSWORD,
        "csrf_token": token_from(client, "/auth/login"),
    })


def add_item_row(app, asset_tag="LAP-001", status="Available"):
    with app.app_context():
        db = get_db()
        # Same department as the default test user (Library).
        db.execute(
            "INSERT INTO equipment_item (name, category, asset_tag, status, department_id)"
            " VALUES ('Dell Laptop', 'Laptop', ?, ?,"
            " (SELECT id FROM department WHERE name = 'Library'))",
            (asset_tag, status),
        )
        db.commit()


def add_checked_out_item_row(app, asset_tag):
    add_item_row(app, asset_tag, status="Checked out")
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO checkout (item_id, borrower, due_date, checked_out_by)"
            " SELECT id, 'Pat', '2099-01-01', 1 FROM equipment_item WHERE asset_tag = ?",
            (asset_tag,),
        )
        db.commit()


def item_rows(app):
    with app.app_context():
        return [dict(r) for r in get_db().execute("SELECT * FROM equipment_item ORDER BY id")]


def checkout_rows(app):
    with app.app_context():
        return [dict(r) for r in get_db().execute("SELECT * FROM checkout ORDER BY id")]


def user_count(app):
    with app.app_context():
        return get_db().execute("SELECT COUNT(*) FROM user_account").fetchone()[0]


@pytest.fixture
def logged_in(client, make_user):
    make_user()
    assert log_in_with_token(client).status_code == 302
    return client


def is_logged_in(client):
    return client.get("/items/").status_code == 200


# --- Every action is rejected without a token ---------------------------------

@pytest.mark.parametrize("path, data", [
    pytest.param("/items/new",
                 {"name": "X", "category": "Y", "asset_tag": "NEW-1", "condition": "Good"},
                 id="add-item"),
    pytest.param("/items/1/edit",
                 {"name": "Changed", "category": "Y", "asset_tag": "LAP-001", "condition": "Fair"},
                 id="edit-item"),
    pytest.param("/items/1/retire", {}, id="retire"),
    pytest.param("/items/2/reactivate", {}, id="reactivate"),
    pytest.param("/items/1/checkout", {"borrower_id": "1", "due_date": "2099-01-01"},
                 id="checkout"),
    pytest.param("/items/3/return", {}, id="return"),
])
def test_item_actions_without_token_are_rejected(logged_in, app, path, data):
    add_item_row(app, "LAP-001")
    add_item_row(app, "LAP-002", status="Retired")
    add_checked_out_item_row(app, "LAP-003")
    before = item_rows(app), checkout_rows(app)

    response = logged_in.post(path, data=data)

    assert response.status_code == 400
    assert CSRF_REJECTED in response.data
    assert (item_rows(app), checkout_rows(app)) == before


# --- Logging out is the exception: an expired page must not block it ----------

@pytest.mark.parametrize("data", [
    pytest.param({}, id="no-token"),
    pytest.param({"csrf_token": "expired-or-wrong"}, id="invalid-token"),
])
def test_logout_works_without_valid_token(logged_in, data):
    response = logged_in.post("/auth/logout", data=data, follow_redirects=True)

    assert response.status_code == 200
    assert CSRF_REJECTED not in response.data
    assert b"You have been logged out." in response.data
    assert not is_logged_in(logged_in)


def test_logout_from_old_page_when_already_logged_out_shows_home(logged_in):
    old_token = token_from(logged_in, "/items/")
    logged_in.post("/auth/logout")  # e.g. in another tab

    response = logged_in.post("/auth/logout", data={"csrf_token": old_token},
                              follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/"
    assert CSRF_REJECTED not in response.data


def test_login_cookie_is_not_sent_by_other_sites(client, make_user):
    make_user()

    cookie = log_in_with_token(client).headers["Set-Cookie"]

    assert "SameSite=Lax" in cookie
    assert "HttpOnly" in cookie


def test_logout_without_login_cookie_does_not_touch_the_session(client):
    """A forged form from another site arrives without the cookie."""
    response = client.post("/auth/logout")

    assert response.status_code == 302
    assert "Set-Cookie" not in response.headers


# --- What people see when a form is refused -------------------------------------

def test_refused_form_page_shows_you_are_logged_in(logged_in):
    page = logged_in.post("/items/new").text

    assert CSRF_REJECTED.decode() in page
    assert "Log out" in page
    assert "Register" not in page


def test_refused_form_when_logged_out_leads_to_login(client):
    response = client.post("/items/new")

    assert response.status_code == 302
    assert response.headers["Location"] == "/auth/login?next=/items/new"


def test_old_login_page_when_already_logged_in_leads_to_equipment(logged_in, app):
    response = logged_in.post("/auth/login", data={"csrf_token": "from-before-logging-in"})

    assert response.status_code == 302
    assert response.headers["Location"] == "/items/"
    assert user_count(app) == 1


# --- Other forms without login ------------------------------------------------


def test_login_without_token_is_rejected(client, make_user):
    make_user()

    response = client.post("/auth/login", data={
        "username": TEST_USERNAME, "password": TEST_PASSWORD,
    })

    assert response.status_code == 400
    assert not is_logged_in(client)


def test_token_from_another_session_is_rejected(app, make_user):
    make_user()
    attacker = app.test_client()
    victim = app.test_client()
    attacker_token = token_from(attacker, "/auth/login")
    victim.get("/auth/login")  # the victim has their own session and token

    response = victim.post("/auth/login", data={
        "username": TEST_USERNAME, "password": TEST_PASSWORD,
        "csrf_token": attacker_token,
    })

    assert response.status_code == 400
    assert not is_logged_in(victim)


# --- With a valid token, things work ---------------------------------------

def test_login_with_token_works(client, make_user):
    make_user()

    response = log_in_with_token(client)

    assert response.status_code == 302
    assert is_logged_in(client)


def test_add_item_with_token_works(logged_in, app):
    response = logged_in.post("/items/new", data={
        "name": "Dell Laptop", "category": "Other",  # this app has only the built-in category
        "asset_tag": "LAP-001", "condition": "Good",
        "csrf_token": token_from(logged_in, "/items/new"),
    })

    assert response.status_code == 302
    assert len(item_rows(app)) == 1


# --- No form is missing its token -------------------------------------------------

def assert_every_post_form_has_token(response, path):
    forms = POST_FORM_RE.findall(response.data)
    assert forms, f"expected at least one POST form on {path}"
    for form in forms:
        assert b'name="csrf_token"' in form, f"a POST form on {path} has no CSRF token"


def test_login_page_has_token_in_every_form(client):
    assert_every_post_form_has_token(client.get("/auth/login"), "/auth/login")


@pytest.mark.parametrize("path", [
    "/", "/items/", "/items/new", "/items/1/edit", "/items/1/checkout", "/checkouts/",
    "/auth/password",
])
def test_logged_in_pages_have_token_in_every_form(logged_in, app, path):
    # One item in each status, so the Retire, Reactivate and Return forms all render.
    add_item_row(app, "LAP-001")
    add_item_row(app, "LAP-002", status="Retired")
    add_checked_out_item_row(app, "LAP-003")

    assert_every_post_form_has_token(logged_in.get(path), path)


@pytest.mark.parametrize("path", [
    "/admin/users/", "/admin/users/new", "/admin/users/1/department", "/audit/",
    "/admin/lists/", "/admin/lists/departments/1/rename",  # (category 1 is "Other": no rename)
])
def test_admin_pages_have_token_in_every_form(logged_in, app, make_user, path):
    # alice (account 1) is made an admin; bob and gone show every row button.
    make_user("bob")
    make_user("gone", is_active=False)
    with app.app_context():
        db = get_db()
        db.execute("UPDATE user_account SET role = 'admin' WHERE id = 1")
        db.commit()

    assert_every_post_form_has_token(logged_in.get(path), path)
