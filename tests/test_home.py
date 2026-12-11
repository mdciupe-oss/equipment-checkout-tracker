"""The Home page: what the app is (logged out), or a dashboard (logged in),
plus the parts of the page layout every page shares."""
import re
from datetime import date

import pytest

from tracker import dates
from tracker.db import get_db

from conftest import log_in


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2026, 12, 10))


def test_home_page_loads(client):
    response = client.get("/")

    assert response.status_code == 200
    assert b"Equipment Checkout Tracker" in response.data


def test_logged_out_home_says_what_the_app_is_and_offers_log_in(client):
    page = client.get("/").text

    assert "<p>Keeps track of each department's shared equipment.</p>" in page
    assert '<a class="button" href="/auth/login">Log in</a>' in page
    assert "Checked out to you" not in page
    # No menu: its Home and Log in links would only repeat this page.
    assert "<nav>" not in page and page.count('href="/auth/login"') == 1


def test_other_pages_keep_the_menu_when_logged_out(client):
    page = client.get("/auth/login").text

    assert "<nav>" in page and '<a href="/">Home</a>' in page


# --- Dashboard ---------------------------------------------------------------

@pytest.fixture
def equipment(app, make_user):
    """Library: 2 available, 1 checked out to alice, 1 overdue with bob,
    1 retired. Facilities: 1 available, 1 checked out to fay."""
    ids = {name: make_user(name, department=dept)
           for name, dept in (("alice", "Library"), ("bob", "Library"), ("fay", "Facilities"))}
    with app.app_context():
        db = get_db()
        for tag, dept, status, brand in (
                ("LIB-1", "Library", "Available", None), ("LIB-2", "Library", "Available", None),
                ("LIB-3", "Library", "Checked out", "Dell"), ("LIB-4", "Library", "Checked out", None),
                ("LIB-5", "Library", "Retired", None),
                ("FAC-1", "Facilities", "Available", None), ("FAC-2", "Facilities", "Checked out", None)):
            db.execute("INSERT INTO equipment_item (name, category, brand, asset_tag, status, department_id)"
                       " VALUES (?, 'Misc', ?, ?, ?, (SELECT id FROM department WHERE name = ?))",
                       (f"Item {tag}", brand, tag, status, dept))
        for tag, borrower, due in (("LIB-3", "alice", "2026-12-15"), ("LIB-4", "bob", "2026-12-01"),
                                   ("FAC-2", "fay", "2026-12-20")):
            db.execute("INSERT INTO checkout (item_id, borrower, checked_out_by, due_date)"
                       " VALUES ((SELECT id FROM equipment_item WHERE asset_tag = ?), ?, ?, ?)",
                       (tag, borrower, ids[borrower], due))
        db.commit()
    return ids


def counts(page):
    """{label: number} of the admin's summary line, or {} if there is none."""
    summary = page.split('<p class="summary">')[1].split("</p>")[0] if 'class="summary"' in page else ""
    return {label: int(number) for number, label in re.findall(r">(\d+) ([a-z ]+)</a>", summary)}


def make_admin(app, username):
    with app.app_context():
        get_db().execute("UPDATE user_account SET role = 'admin' WHERE username = ?", (username,))
        get_db().commit()


def test_dashboard_shows_what_is_checked_out_to_you(client, equipment):
    log_in(client, "alice")

    page = client.get("/").text

    assert "<h1>Home</h1>" in page
    assert "<p>Checked out to you:</p>" in page
    mine = page.split('<table class="mine">')[1].split("</table>")[0]
    assert re.findall(r"<td class=\"nowrap\">(.*?)</td>", mine) == ["LIB-3"]  # not bob's
    assert "<td>Dell Item LIB-3</td>" in mine and "2026-12-15" in mine
    assert "Overdue" not in mine


def test_regular_user_gets_no_counts(client, equipment):
    log_in(client, "alice")

    assert counts(client.get("/").text) == {}


def test_admin_gets_counts_for_every_department(app, client, equipment):
    make_admin(app, "fay")
    log_in(client, "fay")

    page = client.get("/").text

    assert "All departments:" in page
    # Not retired items; overdue ones are also checked out.
    assert counts(page) == {"available": 3, "checked out": 3, "overdue": 1}
    assert '<a href="/checkouts/" class="summary-overdue">1 overdue</a>' in page


def test_your_overdue_item_is_flagged(client, equipment):
    log_in(client, "bob")

    mine = client.get("/").text.split('<table class="mine">')[1].split("</table>")[0]

    assert '<tr class="overdue">' in mine
    assert '2026-12-01 <span class="badge-overdue">Overdue</span>' in mine


def test_nothing_checked_out_to_you(app, client, make_user):
    make_user("dana")
    make_admin(app, "dana")
    log_in(client, "dana")

    page = client.get("/").text

    assert "<p>Nothing is checked out to you.</p>" in page
    assert counts(page) == {"available": 0, "checked out": 0, "overdue": 0}
    assert 'class="summary-overdue"' not in page  # red only when something is overdue


def test_logging_in_leads_to_the_dashboard(client, make_user):
    make_user("alice")

    response = log_in(client, "alice", follow_redirects=True)

    assert response.request.path == "/"
    assert "<h1>Home</h1>" in response.text and "Nothing is checked out to you." in response.text


# --- Shared page layout ------------------------------------------------------

def test_every_page_has_the_app_icon(client):
    page = client.get("/auth/login").text  # base.html: the same on every page

    assert '<link rel="icon" href="/static/icon.svg" type="image/svg+xml">' in page
    icon = client.get("/static/icon.svg")
    assert icon.status_code == 200
    assert icon.mimetype == "image/svg+xml"


def test_log_in_and_log_out_buttons_use_the_app_style(client, make_user):
    """Rounded, like every other button (checked in headless Edge)."""
    assert '<div class="actions"><button type="submit">Log in</button></div>' in client.get("/auth/login").text
    make_user("alice")
    log_in(client, "alice")
    assert '<button type="submit" class="button">Log out</button>' in client.get("/").text


REMEMBER_AS = '<script>history.replaceState(null, "", {} || location.href);</script>'


def test_rejected_form_is_remembered_as_a_plain_visit(client, make_user):
    """So Back or refresh never asks to send the form again (checked in
    headless Edge: no "Confirm Form Resubmission" page)."""
    make_user("alice")
    log_in(client, "alice")

    rejected = client.post("/items/new", data={"name": ""})
    page = client.get("/items/new")

    assert rejected.status_code == 400
    assert REMEMBER_AS.format('""') in rejected.text  # this same address
    assert "history.replaceState" not in page.text  # an ordinary visit needs nothing


def test_pages_from_form_only_addresses_are_remembered_as_their_page(app, client, make_user):
    make_user("dana")
    with app.app_context():
        get_db().execute("UPDATE user_account SET role = 'admin' WHERE username = 'dana'")
        get_db().commit()
    bob_id = make_user("bob")
    log_in(client, "dana")

    rejected_entry = client.post("/admin/lists/categories/add", data={"name": ""})
    temporary_password = client.post(f"/admin/users/{bob_id}/reset-password")

    assert REMEMBER_AS.format('"/admin/lists/"') in rejected_entry.text
    assert REMEMBER_AS.format('"/admin/users/"') in temporary_password.text  # shown once


def test_page_layout_rules(client):
    """Checked in headless Edge: short and long pages line up (the scrollbar's
    room is kept), and greyed-out buttons don't flash enabled while loading."""
    page = client.get("/auth/login").text
    script = client.get("/static/unsaved_changes.js").text

    assert "html { scrollbar-gutter: stable; }" in page
    # Greyed out from the start, until unsaved_changes.js has set the buttons.
    assert '<script>document.documentElement.classList.add("js");</script>' in page
    assert ".js form[data-unsaved-guard]:not([data-buttons-ready])" in page
    assert 'form.setAttribute("data-buttons-ready", "")' in script
