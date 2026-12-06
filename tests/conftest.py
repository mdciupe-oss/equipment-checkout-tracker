import re

import pytest
from werkzeug.security import generate_password_hash

from tracker import create_app
from tracker.db import get_db

TEST_USERNAME = "alice"
TEST_PASSWORD = "correct-horse-battery"
TEST_CATEGORIES = ["Misc", "Computer", "Laptop", "Laptops", "Camera", "Changed", "Hacked", "New",
                   "Y", "B", "C", "<i>C</i>", "Other category"]


@pytest.fixture(autouse=True)
def no_demo_mode(monkeypatch):
    """Demo mode is off in every test unless a test switches it on."""
    monkeypatch.delenv("TRACKER_DEMO", raising=False)


@pytest.fixture
def app(tmp_path, monkeypatch):
    # Never read the developer's real secret or database during tests.
    monkeypatch.delenv("TRACKER_SECRET_KEY", raising=False)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-only-not-a-real-secret",
            "DATABASE": str(tmp_path / "test.sqlite"),
            # Most tests check business rules, not CSRF, so the token check
            # is off here. tests/test_csrf.py turns it back on.
            "WTF_CSRF_ENABLED": False,
        },
        instance_path=str(tmp_path / "instance"),
    )
    # Categories are chosen from a list; these are the ones tests use.
    with app.app_context():
        db = get_db()
        db.executemany("INSERT OR IGNORE INTO category (name) VALUES (?)",
                       [(name,) for name in TEST_CATEGORIES])
        db.commit()
    yield app


@pytest.fixture
def client(app):
    """A browser that is NOT logged in."""
    return app.test_client()


@pytest.fixture
def make_user(app):
    """Create a user directly in the database; returns the new user's id."""
    def _make_user(username=TEST_USERNAME, password=TEST_PASSWORD,
                   department="Library", is_active=True):
        with app.app_context():
            db = get_db()
            dept_id = db.execute(
                "SELECT id FROM department WHERE name = ?", (department,)
            ).fetchone()["id"]
            cur = db.execute(
                "INSERT INTO user_account (username, password_hash, department_id, is_active)"
                " VALUES (?, ?, ?, ?)",
                (username, generate_password_hash(password), dept_id, int(is_active)),
            )
            db.commit()
            return cur.lastrowid
    return _make_user


def flashes(response):
    """The one-time messages on a page (not its other text, e.g. tooltips)."""
    return " ".join(re.findall(r'<p class="flash">(.*?)</p>', response.text, re.S))


def log_in(client, username=TEST_USERNAME, password=TEST_PASSWORD, **kwargs):
    return client.post(
        "/auth/login", data={"username": username, "password": password}, **kwargs
    )


@pytest.fixture
def logged_in(client, make_user):
    """Log the test client in as a regular user.

    Use in a test module with: pytestmark = pytest.mark.usefixtures("logged_in")
    """
    make_user()
    response = log_in(client)
    assert response.status_code == 302, "test login failed"
    return client
