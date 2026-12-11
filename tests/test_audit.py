"""The audit log: every change is recorded, and only admins can read it.

Alice and Carol work in Library, Bob in Facilities. Dana is an admin in Library.
"""
import re
import sqlite3
from datetime import date, datetime

import pytest

from tracker import audit, checkouts, dates, items
from tracker.db import get_db

from conftest import TEST_PASSWORD, log_in


@pytest.fixture(autouse=True)
def set_today(monkeypatch):
    def _set(day):
        monkeypatch.setattr(dates, "today", lambda: day)
    _set(date(2026, 12, 10))
    return _set


@pytest.fixture
def person(app, make_user):
    """person(name, ...) creates an account and returns its logged-in browser."""
    def _person(name, department="Library", admin=False):
        user_id = make_user(name, department=department)
        if admin:
            with app.app_context():
                db = get_db()
                db.execute("UPDATE user_account SET role = 'admin' WHERE id = ?", (user_id,))
                db.commit()
        client = app.test_client()
        log_in(client, name)
        return client
    return _person


@pytest.fixture
def alice(person):
    return person("alice")


@pytest.fixture
def carol(alice, person):
    return person("carol")


@pytest.fixture
def dana(alice, person):
    return person("dana", admin=True)


def add(client, name="Laptop", asset_tag="LIB-001", **extra):
    return client.post("/items/new", data={
        "name": name, "category": "Computer", "asset_tag": asset_tag, "condition": "Good", **extra})


def edit(client, **changes):
    return client.post("/items/1/edit", data={
        "name": "Laptop", "category": "Computer", "asset_tag": "LIB-001", "condition": "Good", **changes})


def check_out(client, due_date="2026-12-15", item_id=1):
    return client.post(f"/items/{item_id}/checkout", data={"borrower_id": "1", "due_date": due_date})


def run(app, sql, params=()):
    with app.app_context():
        db = get_db()
        rows = [dict(r) for r in db.execute(sql, params)]
        db.commit()
        return rows


def log(app):
    return run(app, "SELECT * FROM audit_log ORDER BY id")


def brief(app):
    return [(e["username"], e["action"], e["asset_tag"], e["details"]) for e in log(app)]


def state(app):
    return (run(app, "SELECT * FROM equipment_item ORDER BY id"),
            run(app, "SELECT * FROM checkout ORDER BY id"))


# --- Every action is recorded -------------------------------------------------

def test_add_records_user_action_item_and_time(app, alice):
    add(alice)

    [entry] = log(app)
    datetime.fromisoformat(entry.pop("happened_at"))
    assert entry == {
        "id": 1, "user_id": 1, "username": "alice", "action": "Add",
        "item_id": 1, "item_name": "Laptop", "asset_tag": "LIB-001",
        "department": "Library", "details": "category: Computer; condition: Good",
        "target_user_id": None, "target_username": None, "list_entry": None,
        "item_brand": None,  # no brand chosen
    }


def test_edit_records_old_and_new_value_of_changed_fields_only(app, alice, carol):
    add(alice)

    edit(carol, name="Laptop 2", condition="Fair")

    assert brief(app)[1] == ("carol", "Edit", "LIB-001",
                             "name: Laptop → Laptop 2; condition: Good → Fair")


def test_edit_of_every_field_is_recorded(app, alice):
    add(alice)

    edit(alice, name="A", category="B", asset_tag="C", condition="Fair")

    assert brief(app)[1][3] == ("name: Laptop → A; category: Computer → B; "
                                "asset tag: LIB-001 → C; condition: Good → Fair")


def test_saving_without_changes_records_nothing(app, alice):
    add(alice)
    edit(alice)
    assert len(log(app)) == 1


def test_retire_and_reactivate_are_recorded(app, alice, carol):
    add(alice)
    carol.post("/items/1/retire")
    alice.post("/items/1/reactivate")

    assert brief(app)[1:] == [("carol", "Retire", "LIB-001", ""),
                              ("alice", "Reactivate", "LIB-001", "")]


def test_checkout_and_return_are_recorded(app, alice, carol, dana):
    add(alice)
    check_out(carol)  # for alice, who is account 1
    dana.post("/items/1/return")

    assert brief(app)[1:] == [
        ("carol", "Check out", "LIB-001", "done by carol, for alice; due date: 2026-12-15"),
        ("dana", "Return", "LIB-001", "done by admin (dana), for alice; checked out by: carol"),
    ]


def test_checkout_and_return_for_yourself_are_short(app, alice):
    add(alice)
    check_out(alice)  # borrower: alice herself
    alice.post("/items/1/return")

    assert [e[3] for e in brief(app)[1:]] == [
        "for alice; due date: 2026-12-15",
        "for alice; checked out by: alice",
    ]


def test_admin_checking_out_for_someone_says_so(app, alice, dana):
    add(alice)
    check_out(dana)  # borrower: alice

    assert brief(app)[1] == ("dana", "Check out", "LIB-001",
                             "done by admin (dana), for alice; due date: 2026-12-15")


def test_refused_return_records_nothing(app, alice, carol):
    add(alice)
    check_out(carol)  # carol checks out for alice, so only alice or an admin may return it
    carol.post("/items/1/return")

    assert [e[1] for e in brief(app)] == ["Add", "Check out"]


def test_borrower_returning_what_someone_else_checked_out_for_them(app, alice, carol):
    add(alice)
    check_out(carol)  # carol checks out for alice
    alice.post("/items/1/return")

    assert brief(app)[2] == ("alice", "Return", "LIB-001", "for alice; checked out by: carol")


ENDED = "borrower: alice; due date: 2026-12-15; checked out by: alice"


def test_taking_an_overdue_item_records_both_steps(app, alice, carol, set_today):
    add(alice)
    check_out(alice)
    set_today(date(2026, 12, 16))
    check_out(carol, "2026-12-20")

    assert brief(app)[2:] == [
        ("carol", "Checkout ended automatically", "LIB-001", ENDED),
        ("carol", "Check out", "LIB-001", "done by carol, for alice; due date: 2026-12-20"),
    ]


def test_retiring_an_overdue_item_records_both_steps(app, alice, carol, set_today):
    add(alice)
    check_out(alice)
    set_today(date(2026, 12, 16))
    carol.post("/items/1/retire")

    assert brief(app)[2:] == [
        ("carol", "Checkout ended automatically", "LIB-001", ENDED),
        ("carol", "Retire", "LIB-001", ""),
    ]


def test_entries_keep_the_names_of_that_moment(app, alice):
    add(alice)
    edit(alice, name="New name", asset_tag="NEW-1")

    assert [(e["item_name"], e["asset_tag"]) for e in log(app)] == [
        ("Laptop", "LIB-001"), ("New name", "NEW-1")]


# --- Nothing is recorded when nothing happens -----------------------------------

def test_refused_actions_are_not_recorded(app, alice, carol, person):
    bob = person("bob", "Facilities")
    add(alice)
    check_out(alice)
    before = log(app)

    add(alice, asset_tag="LIB-001")                       # duplicate tag
    add(alice, name="", asset_tag="X")                    # missing name
    edit(carol, name="Changed while checked out")         # locked field
    check_out(carol)                                      # already checked out
    carol.post("/items/1/return")                         # not hers
    carol.post("/items/1/retire")                         # checked out
    carol.post("/items/1/reactivate")                     # not retired
    for path in ("edit", "checkout", "retire", "return"):  # other department
        bob.post(f"/items/1/{path}", data={"name": "x"})
    app.test_client().post("/items/1/retire")             # logged out

    assert log(app) == before


def test_looking_at_pages_records_nothing(app, alice, dana):
    add(alice)
    for path in ("/items/", "/items/1/edit", "/items/1/checkout", "/checkouts/", "/audit/"):
        assert dana.get(path).status_code == 200
    assert len(log(app)) == 1


def test_losing_a_race_records_nothing(app, alice, monkeypatch):
    """Requests that read the item just before someone else changed it."""
    add(alice)
    available = {**run(app, "SELECT * FROM equipment_item")[0],
                 "stored_status": "Available", "checkout_id": None}
    check_out(alice)
    before, log_before = state(app), log(app)

    monkeypatch.setattr(items, "get_item_or_404", lambda _id: available)
    monkeypatch.setattr(checkouts, "get_item_or_404", lambda _id: available)
    edit(alice, name="Other")
    alice.post("/items/1/retire")
    check_out(alice)
    monkeypatch.setattr(items, "get_item_or_404", lambda _id: {**available, "status": "Retired"})
    page = alice.post("/items/1/reactivate", follow_redirects=True).text

    assert "was not reactivated." in page
    assert (state(app), log(app)) == (before, log_before)


# --- All or nothing -------------------------------------------------------------

@pytest.fixture
def three_items(app, alice):
    """1 available, 2 retired, 3 checked out by alice."""
    for n in (1, 2, 3):
        add(alice, asset_tag=f"LIB-00{n}")
    alice.post("/items/2/retire")
    check_out(alice, item_id=3)


ACTIONS = {
    "add": ("/items/new", {"name": "N", "category": "C", "asset_tag": "NEW", "condition": "Good"}),
    "edit": ("/items/1/edit", {"name": "Z", "category": "C", "asset_tag": "LIB-001", "condition": "Good"}),
    "retire": ("/items/1/retire", {}),
    "reactivate": ("/items/2/reactivate", {}),
    "checkout": ("/items/1/checkout", {"borrower_id": "1", "due_date": "2026-12-15"}),
    "return": ("/items/3/return", {}),
}


@pytest.mark.parametrize("action", ACTIONS)
def test_change_is_not_saved_if_it_cannot_be_recorded(app, alice, three_items, action):
    run(app, "CREATE TRIGGER fail BEFORE INSERT ON audit_log"
             " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
    before = state(app)
    path, data = ACTIONS[action]

    with pytest.raises(sqlite3.IntegrityError, match="simulated failure"):
        alice.post(path, data=data)

    assert state(app) == before


@pytest.mark.parametrize("action", ["add", "edit"])
def test_tag_taken_at_that_moment_is_still_a_form_error(app, alice, three_items, action, monkeypatch):
    real, calls = items.asset_tag_exists, []

    def tag_free_at_first(*args, **kwargs):
        calls.append(args)
        return False if len(calls) == 1 else real(*args, **kwargs)
    monkeypatch.setattr(items, "asset_tag_exists", tag_free_at_first)
    before, log_before = state(app), log(app)
    path, data = ACTIONS[action]

    response = alice.post(path, data={**data, "asset_tag": "LIB-003"})

    assert response.status_code == 400
    assert "is already in use." in response.text
    assert (state(app), log(app)) == (before, log_before)


@pytest.mark.parametrize("action", ACTIONS)
def test_nothing_is_recorded_if_the_change_fails(app, alice, three_items, action):
    for table in ("equipment_item", "checkout"):
        for event in ("INSERT", "UPDATE"):
            run(app, f"CREATE TRIGGER fail_{table}_{event} BEFORE {event} ON {table}"
                     " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
    before = log(app)
    path, data = ACTIONS[action]

    with pytest.raises(sqlite3.IntegrityError, match="simulated failure"):
        alice.post(path, data=data)

    assert log(app) == before


@pytest.mark.parametrize("sql", [
    "UPDATE audit_log SET username = 'someone else'",
    "DELETE FROM audit_log",
])
def test_entries_cannot_be_changed_or_deleted(app, alice, sql):
    add(alice)
    before = log(app)

    with pytest.raises(sqlite3.IntegrityError, match="audit log entries cannot be"):
        run(app, sql)

    assert log(app) == before


# --- Only admins can read it ------------------------------------------------------

def test_logged_out_visitor_is_sent_to_login(client):
    response = client.get("/audit/")

    assert response.status_code == 302
    assert response.headers["Location"] == "/auth/login?next=/audit/"


def test_regular_user_is_not_allowed(alice):
    add(alice, name="Secret item")
    alice.get("/items/")  # clear the one-time message

    response = alice.get("/audit/")

    assert response.status_code == 403
    assert "Only an admin can open this page." in response.text
    assert "Secret item" not in response.text


def test_only_admins_see_the_link(alice, dana):
    assert 'href="/audit/"' not in alice.get("/items/").text
    assert 'href="/audit/"' in dana.get("/items/").text


def test_removing_the_admin_role_takes_effect_immediately(app, dana):
    assert dana.get("/audit/").status_code == 200
    run(app, "UPDATE user_account SET role = 'user'")
    assert dana.get("/audit/").status_code == 403


def test_admin_sees_all_departments(alice, dana, person):
    bob = person("bob", "Facilities")
    add(alice, name="Library thing", asset_tag="LIB-001")
    add(bob, name="Facilities thing", asset_tag="FAC-001")

    page = dana.get("/audit/").text

    assert "Library thing" in page and "Facilities thing" in page
    assert "<td>Facilities</td>" in page


# --- The page ---------------------------------------------------------------------

def table(client, query=""):
    """The table as a list of {column heading: cell text}, top row first."""
    page = client.get("/audit/" + query).text
    if "<tbody>" not in page:
        return []
    headings = re.findall(r"<th>(.*?)</th>", page.split("<tbody>")[0].split("<thead>")[1])
    body = page.split("<tbody>")[1].split("</tbody>")[0]
    return [dict(zip(headings, [re.sub(r"<[^>]+>", "", cell).strip()
                                for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]))
            for row in body.split("<tr>")[1:]]


def rows(client, query=""):
    """The asset tags shown, in order."""
    return [row["Asset tag"] for row in table(client, query)]


def test_columns_are_when_action_item_tag_user_department_details(alice, dana):
    add(alice)

    [row] = table(dana)

    assert list(row) == ["When", "Action", "Item", "Asset tag", "User", "Department", "Details"]
    assert list(row.values())[1:] == ["Add", "Laptop", "LIB-001", "alice", "Library",
                                      "category: Computer; condition: Good"]


def test_empty_log(dana):
    assert "Nothing has been recorded yet." in dana.get("/audit/").text


def test_entry_shows_everything_with_utc_time(app, alice, dana):
    add(alice)
    when = log(app)[0]["happened_at"]

    page = dana.get("/audit/").text

    for text in ("alice", "Add", "Laptop", "Library"):
        assert f"<td>{text}</td>" in page
    assert '<td class="nowrap">LIB-001</td>' in page
    assert '<td class="details">category: Computer; condition: Good</td>' in page
    assert f'<time datetime="{when.replace(" ", "T")}Z">{when} UTC</time>' in page


def test_newest_entry_is_first(alice, dana):
    for tag in ("A", "B", "C"):
        add(alice, asset_tag=tag)
    assert rows(dana) == ["C", "B", "A"]


@pytest.fixture
def mixed_log(alice, carol):
    add(alice, name="Dell Laptop", asset_tag="LIB-001")
    add(carol, name="Canon 100% Camera", asset_tag="CAM_2")
    carol.post("/items/1/retire")


@pytest.mark.parametrize("query, expected", [
    pytest.param("?user=alice", ["LIB-001"], id="user"),
    pytest.param("?action=Add", ["CAM_2", "LIB-001"], id="action"),
    pytest.param("?user=carol&action=Retire", ["LIB-001"], id="user-and-action"),
    pytest.param("?item=dell", ["LIB-001", "LIB-001"], id="item-name-any-case"),
    pytest.param("?item=cam", ["CAM_2"], id="part-of-tag-or-name"),
    pytest.param("?item=100%25", ["CAM_2"], id="percent-sign-is-ordinary"),
    pytest.param("?item=_", ["CAM_2"], id="underscore-is-ordinary"),
    pytest.param("?item=nothing", [], id="no-match"),
    pytest.param("?user=nobody", [], id="unknown-user"),
    pytest.param("?item=' OR 1=1 --", [], id="sql-injection"),
    pytest.param("?user=&action=&item=", ["LIB-001", "CAM_2", "LIB-001"], id="empty-filters"),
])
def test_filters(dana, mixed_log, query, expected):
    assert rows(dana, query) == expected


def test_no_match_message_and_filters_are_kept(dana, mixed_log):
    page = dana.get("/audit/?user=carol&action=Retire&item=zzz").text

    assert "No entries match." in page
    assert "<option selected>carol</option>" in page
    assert "<option selected>Retire</option>" in page
    assert 'value="zzz"' in page


def test_pages_of_50_with_filters_kept_in_links(alice, dana):
    for n in range(51):
        add(alice, asset_tag=f"T-{n}")

    first, second = rows(dana, "?user=alice"), rows(dana, "?user=alice&page=2")
    assert len(first) == 50 and first[0] == "T-50"
    assert second == ["T-0"]

    page = dana.get("/audit/?user=alice").text
    assert 'href="/audit/?page=2&amp;user=alice">Older' in page and ">Newer<" not in page
    page = dana.get("/audit/?user=alice&page=2").text
    assert 'href="/audit/?page=1&amp;user=alice">Newer' in page and ">Older<" not in page


def test_exactly_50_entries_have_no_second_page(alice, dana):
    for n in range(50):
        add(alice, asset_tag=f"T-{n}")
    assert ">Older<" not in dana.get("/audit/").text


@pytest.mark.parametrize("page", ["0", "-5", "abc", "", "999", "9" * 40])
def test_odd_page_numbers_do_not_break_the_page(alice, dana, page):
    add(alice)
    assert dana.get(f"/audit/?page={page}").status_code == 200


def test_names_are_shown_as_text_never_as_code(alice, dana):
    add(alice, name="<script>alert(1)</script>", asset_tag="<b>T</b>", category="<i>C</i>")

    page = dana.get("/audit/").text

    for code in ("<script>alert(1)", "<b>T</b>", "<i>C</i>"):
        assert code not in page


def test_log_is_read_only_from_the_web(dana):
    for method in ("POST", "PUT", "DELETE"):
        assert dana.open("/audit/", method=method).status_code == 405
