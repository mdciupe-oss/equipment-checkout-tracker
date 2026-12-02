import pytest

from tracker.db import get_db

from conftest import log_in


def users(app):
    with app.app_context():
        return [dict(r) for r in get_db().execute("SELECT * FROM user_account ORDER BY id")]


def make_admin(app, *args):
    return app.test_cli_runner().invoke(args=["make-admin", *args])


@pytest.mark.parametrize("typed", ["alice", "ALICE", " alice "])
def test_make_admin_changes_only_that_users_role(app, make_user, typed):
    make_user("alice")
    make_user("bob")
    alice, bob = users(app)

    result = make_admin(app, typed)

    assert result.exit_code == 0
    assert '"alice" is now an admin.' in result.output
    assert users(app) == [{**alice, "role": "admin"}, bob]


def test_unknown_username_is_refused(app, make_user):
    make_user("alice")
    before = users(app)

    result = make_admin(app, "nobody")

    assert result.exit_code != 0
    assert 'There is no account named "nobody".' in result.output
    assert users(app) == before


def test_inactive_account_is_refused(app, make_user):
    make_user("alice", is_active=False)
    before = users(app)

    result = make_admin(app, "alice")

    assert result.exit_code != 0
    assert "is inactive." in result.output
    assert users(app) == before


def test_running_it_twice_changes_nothing(app, make_user):
    make_user("alice")
    make_admin(app, "alice")
    before = users(app)

    result = make_admin(app, "alice")

    assert result.exit_code == 0
    assert "is already an admin." in result.output
    assert users(app) == before


def audit_log(app):
    with app.app_context():
        return [dict(r) for r in get_db().execute("SELECT * FROM audit_log ORDER BY id")]


def test_make_admin_is_recorded_in_the_audit_log(app, make_user, monkeypatch):
    monkeypatch.setattr("getpass.getuser", lambda: "server-person")
    make_user("alice", department="Facilities")

    make_admin(app, "alice")

    [entry] = audit_log(app)
    assert entry["happened_at"]
    del entry["happened_at"]
    assert entry == {
        "id": 1, "user_id": None, "username": "command line", "action": "Make admin",
        "item_id": None, "item_name": None, "asset_tag": None, "department": "Facilities",
        "details": "run as: server-person", "target_user_id": 1, "target_username": "alice",
    }


def test_refused_or_unneeded_make_admin_is_not_recorded(app, make_user):
    make_user("alice")
    make_user("gone", is_active=False)
    make_admin(app, "alice")

    make_admin(app, "alice")   # already an admin
    make_admin(app, "gone")    # inactive
    make_admin(app, "nobody")  # unknown

    assert len(audit_log(app)) == 1


def test_role_is_not_changed_if_it_cannot_be_recorded(app, make_user):
    make_user("alice")
    with app.app_context():
        db = get_db()
        db.execute("CREATE TRIGGER fail BEFORE INSERT ON audit_log"
                   " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
        db.commit()

    result = make_admin(app, "alice")

    assert result.exit_code != 0
    assert [u["role"] for u in users(app)] == ["user"]


def test_audit_page_shows_the_account(app, make_user):
    make_user("alice")
    make_user("dana")
    make_admin(app, "dana")
    dana = app.test_client()
    log_in(dana, "dana")

    page = dana.get("/audit/").text
    assert "<td>command line</td>" in page
    assert "<td>Make admin</td>" in page
    assert "<td>Account: dana</td>" in page
    assert "Account: dana" in dana.get("/audit/?item=DAN").text
    assert "Account: dana" not in dana.get("/audit/?item=alice").text


def test_username_is_required(app):
    assert make_admin(app).exit_code != 0


def test_takes_effect_without_logging_in_again(app, logged_in):
    assert "alice (Library)" in logged_in.get("/items/").text

    make_admin(app, "alice")

    assert "alice (Library, admin)" in logged_in.get("/items/").text


def test_registering_cannot_create_an_admin(app, client):
    client.post("/auth/register", data={
        "username": "mallory", "password": "long-enough", "confirm_password": "long-enough",
        "department_id": "1", "role": "admin",
    })

    assert [u["role"] for u in users(app)] == ["user"]


def test_admin_can_return_a_colleagues_checkout(app, make_user):
    """The one admin right that exists so far, with a real admin account."""
    make_user("alice")
    make_user("dana")
    make_admin(app, "dana")
    alice, dana = app.test_client(), app.test_client()
    log_in(alice, "alice")
    log_in(dana, "dana")
    alice.post("/items/new", data={
        "name": "Laptop", "category": "Laptop", "asset_tag": "L-1", "condition": "Good",
    })
    with app.app_context():
        db = get_db()
        db.execute("UPDATE equipment_item SET status = 'Checked out'")
        db.execute("INSERT INTO checkout (item_id, borrower, due_date, checked_out_by)"
                   " VALUES (1, 'alice', '2099-01-01', 1)")
        db.commit()

    dana.post("/items/1/return")

    with app.app_context():
        assert get_db().execute("SELECT status FROM equipment_item").fetchone()[0] == "Available"
