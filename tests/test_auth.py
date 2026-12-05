import pytest

from tracker.db import get_db

from conftest import TEST_PASSWORD, TEST_USERNAME, log_in


# --- Logged-out visitors -----------------------------------------------------

@pytest.mark.parametrize("method, path", [
    ("GET", "/items/"),
    ("GET", "/items/new"),
    ("POST", "/items/new"),
    ("GET", "/items/1/edit"),
    ("POST", "/items/1/edit"),
    ("POST", "/items/1/retire"),
    ("POST", "/items/1/reactivate"),
    ("GET", "/checkouts/"),
    ("GET", "/items/1/checkout"),
    ("POST", "/items/1/checkout"),
    ("POST", "/items/1/return"),
])
def test_logged_out_visitor_is_redirected_to_login(client, method, path):
    response = client.open(path, method=method)

    assert response.status_code == 302
    assert response.headers["Location"].startswith("/auth/login")


def test_logged_out_visitor_cannot_add_item(client, app):
    client.post("/items/new", data={
        "name": "Laptop", "category": "Laptop", "asset_tag": "LAP-001", "condition": "Good",
    })

    with app.app_context():
        count = get_db().execute("SELECT COUNT(*) FROM equipment_item").fetchone()[0]
    assert count == 0


def test_login_form_starts_in_the_username_field(client):
    page = client.get("/auth/login").text

    assert page.count(" autofocus") == 1
    [username_field] = [line for line in page.splitlines() if 'id="username"' in line]
    assert " autofocus" in username_field


def test_login_page_is_not_stored_by_the_browser(client):
    path = "/auth/login"
    for response in (client.get(path), client.post(path, data={"username": "x", "password": "y"})):
        assert response.headers["Cache-Control"] == "no-store"
        assert "data-clear-on-back" in response.text
        assert "clear_on_back.js" in response.text


def test_change_password_page_is_not_stored_by_the_browser(logged_in):
    response = logged_in.get("/auth/password")
    assert response.headers["Cache-Control"] == "no-store"
    assert "data-clear-on-back" in response.text


@pytest.mark.parametrize("path", ["/", "/items/", "/checkouts/", "/items/new"])
def test_no_page_is_stored_by_the_browser(logged_in, path):
    """So Back after logging in or out shows the page as it is now."""
    assert logged_in.get(path).headers["Cache-Control"] == "no-store"


def test_logged_out_pages_are_not_stored_either(client):
    assert client.get("/").headers["Cache-Control"] == "no-store"


def test_scripts_and_styles_can_be_stored(client):
    assert "no-store" not in client.get("/static/confirm.js").headers.get("Cache-Control", "")


def test_back_to_equipment_after_logging_out_shows_login(logged_in):
    """What Back does once pages aren't stored: it asks for them again."""
    logged_in.post("/auth/logout")
    assert logged_in.get("/items/").headers["Location"].startswith("/auth/login")


def test_back_to_login_page_after_logging_in_leads_to_equipment(logged_in):
    """What Back does once the page isn't stored: it asks for it again."""
    assert logged_in.get("/auth/login").headers["Location"] == "/items/"


def test_home_page_is_public(client):
    response = client.get("/")

    assert response.status_code == 200
    assert b"Log in" in response.data


# --- No registering: only admins create accounts (see test_admin_users.py) ----

@pytest.mark.parametrize("method", ["GET", "POST"])
def test_there_is_no_register_page(client, app, method):
    response = client.open("/auth/register", method=method, data={
        "username": "mallory", "password": TEST_PASSWORD,
        "confirm_password": TEST_PASSWORD, "department_id": "1",
    })

    assert response.status_code == 404
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM user_account").fetchone()[0] == 0


@pytest.mark.parametrize("path", ["/", "/auth/login"])
def test_logged_out_pages_say_to_ask_an_admin(client, path):
    page = client.get(path).text

    assert "Register" not in page and "register" not in page
    assert "Ask an administrator to create one." in page


def test_log_in_shows_who_you_are(client, make_user):
    make_user()

    response = log_in(client, follow_redirects=True)

    assert response.request.path == "/items/"
    assert b"alice (Library)" in response.data
    assert b"Log out" in response.data


def test_three_sample_departments_exist(client, app):
    with app.app_context():
        names = [r["name"] for r in get_db().execute("SELECT name FROM department")]
    assert sorted(names) == ["Computer Science", "Facilities", "Library"]


def test_log_out(logged_in, app):
    client = logged_in

    response = client.post("/auth/logout", follow_redirects=True)

    assert b"You have been logged out." in response.data
    assert client.get("/items/").status_code == 302


def test_logout_requires_post(logged_in):
    assert logged_in.get("/auth/logout").status_code == 405


def test_login_returns_to_requested_page(client, make_user):
    make_user()

    redirect = client.get("/items/new")
    login_url = redirect.headers["Location"]
    assert "next=/items/new" in login_url

    response = client.post(login_url, data={
        "username": TEST_USERNAME, "password": TEST_PASSWORD,
    })
    assert response.headers["Location"] == "/items/new"


@pytest.mark.parametrize("evil_next", ["https://evil.example/", "//evil.example/", "/\\evil.example"])
def test_login_ignores_offsite_next(client, make_user, evil_next):
    make_user()

    response = client.post("/auth/login", data={
        "username": TEST_USERNAME, "password": TEST_PASSWORD, "next": evil_next,
    })

    assert response.headers["Location"] == "/items/"


# --- Wrong password and other login failures ----------------------------------

def test_wrong_password_is_rejected(client, make_user):
    make_user()

    response = log_in(client, password="wrong-password")

    assert response.status_code == 401
    assert b"Incorrect username or password." in response.data
    assert client.get("/items/").status_code == 302  # still logged out


@pytest.mark.parametrize("username, password, is_active", [
    pytest.param(TEST_USERNAME, "wrong-password", True, id="wrong-password"),
    pytest.param("nobody", TEST_PASSWORD, True, id="unknown-username"),
    pytest.param(TEST_USERNAME, TEST_PASSWORD, False, id="inactive"),
])
def test_failed_login_leaves_the_form_empty(client, make_user, username, password, is_active):
    make_user(is_active=is_active)

    response = log_in(client, username=username, password=password)

    assert response.status_code == 401
    assert username not in response.text
    assert password not in response.text
    [username_field] = [line for line in response.text.splitlines() if 'id="username"' in line]
    assert " autofocus" in username_field


def test_unknown_username_gets_same_message(client):
    response = log_in(client, username="nobody")

    assert response.status_code == 401
    assert b"Incorrect username or password." in response.data


def test_inactive_user_cannot_log_in(client, make_user):
    make_user(is_active=False)

    response = log_in(client)

    assert response.status_code == 401
    assert b"This account is inactive." in response.data
    assert client.get("/items/").status_code == 302


def test_user_deactivated_while_logged_in_is_logged_out(logged_in, app):
    with app.app_context():
        db = get_db()
        db.execute("UPDATE user_account SET is_active = 0 WHERE username = ?", (TEST_USERNAME,))
        db.commit()

    assert logged_in.get("/items/").status_code == 302


