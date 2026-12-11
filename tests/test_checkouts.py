"""Checkout and return. "Today" is fixed so results don't depend on the calendar.

Alice works in Library, Bob in Facilities. Each owns one item.
"""
import re
import sqlite3
from datetime import date, datetime

import pytest

from tracker import checkouts, dates, items
from tracker.db import get_db

from conftest import flashes, log_in

PASSWORD = "correct-horse-battery"
TODAY = date(2026, 12, 10)
OVERDUE_BADGE = b'<span class="badge-overdue">Overdue</span>'


@pytest.fixture(autouse=True)
def set_today(monkeypatch):
    """Fix today's date; call the fixture's value to move to another date."""
    def _set(day):
        monkeypatch.setattr(dates, "today", lambda: day)
    _set(TODAY)
    return _set


def add(client, name, asset_tag):
    client.post("/items/new", data={
        "name": name, "category": "Misc", "asset_tag": asset_tag, "condition": "Good",
    })


@pytest.fixture
def alice(app, make_user):
    make_user("alice", PASSWORD, department="Library")
    client = app.test_client()
    log_in(client, "alice", PASSWORD)
    add(client, "Library Laptop", "LIB-001")
    return client


@pytest.fixture
def bob(app, make_user):
    make_user("bob", PASSWORD, department="Facilities")
    client = app.test_client()
    log_in(client, "bob", PASSWORD)
    add(client, "Facilities Drill", "FAC-001")
    return client


def item(app, asset_tag="LIB-001"):
    with app.app_context():
        return dict(get_db().execute(
            "SELECT * FROM equipment_item WHERE asset_tag = ?", (asset_tag,)
        ).fetchone())


def history(app):
    with app.app_context():
        return [dict(r) for r in get_db().execute("SELECT * FROM checkout ORDER BY id")]


ALICE_ID = "1"  # alice is the first account created in every test


def user_id(app, username):
    with app.app_context():
        return str(get_db().execute(
            "SELECT id FROM user_account WHERE username = ?", (username,)).fetchone()["id"])


def check_out(client, item_id, borrower_id=ALICE_ID, due_date="2026-12-15", **kwargs):
    return client.post(
        f"/items/{item_id}/checkout",
        data={"borrower_id": borrower_id, "due_date": due_date}, **kwargs,
    )


def give_back(client, item_id, **kwargs):
    return client.post(f"/items/{item_id}/return", **kwargs)


# --- Checking out -----------------------------------------------------------

def test_checkout_records_everything_and_changes_status(app, alice, make_user):
    item_id = item(app)["id"]
    pat_id = make_user("pat", PASSWORD)

    response = check_out(alice, item_id, borrower_id=str(pat_id))

    assert response.status_code == 302
    assert item(app)["status"] == "Checked out"
    with app.app_context():
        alice_id = get_db().execute(
            "SELECT id FROM user_account WHERE username = 'alice'"
        ).fetchone()["id"]
    [record] = history(app)
    assert record["item_id"] == item_id
    assert record["borrower"] == "pat"
    assert record["due_date"] == "2026-12-15"
    assert record["checked_out_by"] == alice_id
    datetime.fromisoformat(record["checked_out_at"])  # a real timestamp
    assert record["returned_at"] is None


def test_checkout_form_opens_with_unsaved_changes_guard(app, alice):
    response = alice.get(f"/items/{item(app)['id']}/checkout")

    assert response.status_code == 200
    assert b"Library Laptop" in response.data
    assert b"novalidate data-unsaved-guard" in response.data


@pytest.mark.parametrize("borrower_id", [
    pytest.param("", id="empty"),
    pytest.param("   ", id="spaces"),
    pytest.param("9999", id="unknown-account"),
    pytest.param("Some Visitor", id="typed-name"),
    pytest.param("alice", id="username-instead-of-choice"),
    pytest.param("\u00b2", id="odd-digit"),
    pytest.param("9" * 30, id="huge-number"),
])
def test_borrower_who_is_not_an_account_is_rejected(app, alice, borrower_id):
    response = check_out(alice, item(app)["id"], borrower_id=borrower_id)

    assert response.status_code == 400
    assert b"Choose a borrower from the list." in response.data
    assert b'value="2026-12-15"' in response.data  # keeps what was typed
    assert item(app)["status"] == "Available"
    assert history(app) == []


def test_inactive_account_cannot_borrow(app, alice, make_user):
    gone_id = make_user("gone", PASSWORD, is_active=False)

    page = alice.get(f"/items/{item(app)['id']}/checkout").text
    response = check_out(alice, item(app)["id"], borrower_id=str(gone_id))

    assert ">gone</option>" not in page
    assert response.status_code == 400
    assert history(app) == []


def borrower_options(page):
    """[(label, selected?)] of the borrower dropdown."""
    select = page.split('<select id="borrower_id"')[1].split("</select>")[0]
    return [(label, bool(sel)) for sel, label in
            re.findall(r'<option value="[^"]*"( selected)?>(.*?)</option>', select)]


def test_form_lists_the_departments_accounts_with_yourself_preselected(app, alice, colleague, bob):
    page = colleague.get(f"/items/{item(app)['id']}/checkout").text

    # bob is in Facilities, so he can't borrow a Library item
    assert borrower_options(page) == [
        ("Choose a borrower", False), ("alice", False), ("carol", True)]


def test_form_names_the_items_department(app, alice):
    page = alice.get(f"/items/{item(app)['id']}/checkout").text

    assert "Department: Library" in page
    assert "no active accounts" not in page


def test_admin_from_another_department_sees_the_items_department(app, bob, admin):
    # dana is in Library; the drill belongs to Facilities, so only bob can borrow it
    page = admin.get(f"/items/{item(app, 'FAC-001')['id']}/checkout").text

    assert "Department: Facilities" in page
    assert borrower_options(page) == [("Choose a borrower", False), ("bob", False)]


def test_form_names_the_department_that_has_no_one_to_borrow(app, bob, admin):
    with app.app_context():
        db = get_db()
        db.execute("UPDATE user_account SET is_active = 0 WHERE username = 'bob'")
        db.commit()

    page = admin.get(f"/items/{item(app, 'FAC-001')['id']}/checkout").text

    assert "Facilities has no active accounts to borrow this item." in page


def test_borrower_from_another_department_is_rejected(app, alice, bob):
    response = check_out(alice, item(app)["id"], borrower_id=user_id(app, "bob"))

    assert response.status_code == 400
    assert b"Choose a borrower from the list." in response.data
    assert item(app)["status"] == "Available"
    assert history(app) == []


def test_rejected_form_keeps_the_chosen_borrower(app, alice, colleague):
    response = check_out(colleague, item(app)["id"], borrower_id=ALICE_ID, due_date="")

    assert ("alice", True) in borrower_options(response.text)


def test_past_due_date_is_rejected(app, alice):
    response = check_out(alice, item(app)["id"], due_date="2026-12-09")

    assert response.status_code == 400
    assert b"Due date can&#39;t be in the past." in response.data
    assert item(app)["status"] == "Available"
    assert history(app) == []


def test_due_today_is_allowed(app, alice):
    assert check_out(alice, item(app)["id"], due_date="2026-12-10").status_code == 302
    assert item(app)["status"] == "Checked out"


def test_due_date_on_the_limit_is_allowed(app, alice):
    # Today is 2026-12-10, so 30 days later is 2027-01-09.
    assert check_out(alice, item(app)["id"], due_date="2027-01-09").status_code == 302
    assert item(app)["status"] == "Checked out"


@pytest.mark.parametrize("due_date", [
    pytest.param("2027-01-10", id="one-day-too-late"),
    pytest.param("3026-12-10", id="1000-years"),
    pytest.param("9999-12-31", id="last-possible-date"),
])
def test_due_date_after_the_limit_is_rejected(app, alice, due_date):
    response = check_out(alice, item(app)["id"], due_date=due_date)

    assert response.status_code == 400
    assert "Due date can&#39;t be later than 2027-01-09 (30 days from today)." in response.text
    assert item(app)["status"] == "Available"
    assert history(app) == []


def test_due_date_limit_can_be_configured(app, alice):
    app.config["MAX_CHECKOUT_DAYS"] = 7

    assert check_out(alice, item(app)["id"], due_date="2026-12-18").status_code == 400
    assert check_out(alice, item(app)["id"], due_date="2026-12-17").status_code == 302


def test_checkout_form_shows_the_limit(app, alice):
    page = alice.get(f"/items/{item(app)['id']}/checkout").text

    assert 'min="2026-12-10" max="2027-01-09"' in page
    assert "up to 30 days from today" in page


@pytest.mark.parametrize("due_date", ["", "tomorrow", "2026-02-30"],
                         ids=["missing", "not-a-date", "impossible-date"])
def test_invalid_due_date_is_rejected(app, alice, due_date):
    response = check_out(alice, item(app)["id"], due_date=due_date)

    assert response.status_code == 400
    assert b"Enter a valid due date." in response.data
    assert item(app)["status"] == "Available"
    assert history(app) == []


# --- Items that can't be checked out ----------------------------------------

def assert_checkout_refused(app, client, message):
    """Both opening the form and submitting it are refused; nothing changes."""
    before = item(app), history(app)
    item_id = item(app)["id"]
    for response in (
        client.get(f"/items/{item_id}/checkout", follow_redirects=True),
        check_out(client, item_id, follow_redirects=True),
    ):
        assert response.request.path == "/items/"
        assert message in flashes(response)
    assert (item(app), history(app)) == before


def test_already_checked_out_item_is_refused(app, alice):
    check_out(alice, item(app)["id"])

    assert_checkout_refused(app, alice, "is already checked out.")


def test_retired_item_is_refused(app, alice):
    alice.post(f"/items/{item(app)['id']}/retire")

    assert_checkout_refused(app, alice, "is retired and can&#39;t be checked out.")


def test_item_needing_repair_is_refused(app, alice):
    alice.post(f"/items/{item(app)['id']}/edit", data={
        "name": "Library Laptop", "category": "Misc",
        "asset_tag": "LIB-001", "condition": "Needs repair",
    })

    assert_checkout_refused(app, alice, "needs repair and can&#39;t be checked out.")
    assert f"/items/{item(app)['id']}/checkout" not in alice.get("/items/").text


def test_item_taken_between_loading_and_saving_is_refused(app, alice, monkeypatch):
    """Two people submit at once: the second must not create a checkout."""
    check_out(alice, item(app)["id"])
    before = item(app), history(app)
    # Pretend the second request read the item before the first one saved.
    monkeypatch.setattr(checkouts, "checkout_refusal", lambda _item: None)

    response = check_out(alice, item(app)["id"], follow_redirects=True)

    assert b"is no longer available." in response.data
    assert (item(app), history(app)) == before


def test_database_allows_only_one_open_checkout_per_item(app, alice):
    check_out(alice, item(app)["id"])

    with app.app_context(), pytest.raises(sqlite3.IntegrityError):
        get_db().execute(
            "INSERT INTO checkout (item_id, borrower, due_date, checked_out_by)"
            " SELECT item_id, 'Second', due_date, checked_out_by FROM checkout"
        )


def test_failed_checkout_leaves_status_unchanged(app, alice):
    """Status and history are saved together or not at all."""
    before = item(app)
    with app.app_context():
        db = get_db()
        db.execute("CREATE TRIGGER fail BEFORE INSERT ON checkout"
                   " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
        db.commit()

    with pytest.raises(sqlite3.IntegrityError, match="simulated failure"):
        check_out(alice, before["id"])

    assert item(app) == before


# --- Returning --------------------------------------------------------------

def test_return_records_time_and_makes_item_available(app, alice):
    check_out(alice, item(app)["id"])
    [before] = history(app)

    response = give_back(alice, item(app)["id"], follow_redirects=True)

    assert b"Returned &#34;Library Laptop&#34; (asset tag LIB-001)." in response.data
    assert item(app)["status"] == "Available"
    [after] = history(app)
    datetime.fromisoformat(after["returned_at"])  # a real timestamp
    assert {**after, "returned_at": None} == before  # nothing else changed


def test_returning_item_that_is_not_checked_out_changes_nothing(app, alice):
    before = item(app)

    response = give_back(alice, before["id"], follow_redirects=True)

    assert b"is not checked out." in response.data
    assert item(app) == before


def test_returning_a_retired_item_does_not_reactivate_it(app, alice):
    alice.post(f"/items/{item(app)['id']}/retire")

    give_back(alice, item(app)["id"])

    assert item(app)["status"] == "Retired"


def test_return_requires_post(app, alice):
    check_out(alice, item(app)["id"])

    assert alice.get(f"/items/{item(app)['id']}/return").status_code == 405
    assert item(app)["status"] == "Checked out"


def test_past_checkouts_are_never_overwritten(app, alice, admin, make_user):
    item_id = item(app)["id"]
    pat_id = make_user("pat", PASSWORD)  # in Library, like the item
    check_out(alice, item_id)
    give_back(alice, item_id)
    # A recognisable old return time, so overwriting it would be noticed.
    with app.app_context():
        db = get_db()
        db.execute("UPDATE checkout SET returned_at = '2020-01-01 00:00:00'")
        db.commit()
    [first] = history(app)

    check_out(alice, item_id, borrower_id=str(pat_id))
    assert history(app)[0] == first  # untouched by a new checkout

    give_back(admin, item_id)  # pat's checkout: alice may no longer return it
    records = history(app)
    assert records[0] == first  # untouched by a new return
    assert [r["borrower"] for r in records] == ["alice", "pat"]
    assert records[1]["returned_at"] is not None


# --- Who may return: the borrower, whoever checked it out, or an admin ------

@pytest.fixture
def colleague(app, make_user):
    """Carol: a regular user in Alice's department."""
    make_user("carol", PASSWORD, department="Library")
    client = app.test_client()
    log_in(client, "carol", PASSWORD)
    return client


@pytest.fixture
def admin(app, make_user):
    """Dana: an admin in Alice's department."""
    user_id = make_user("dana", PASSWORD, department="Library")
    with app.app_context():
        db = get_db()
        db.execute("UPDATE user_account SET role = 'admin' WHERE id = ?", (user_id,))
        db.commit()
    client = app.test_client()
    log_in(client, "dana", PASSWORD)
    return client


def test_colleague_cannot_return_someone_elses_checkout(app, alice, colleague):
    check_out(alice, item(app)["id"])
    before = item(app), history(app)

    response = give_back(colleague, before[0]["id"], follow_redirects=True)

    assert b"is checked out to alice." in response.data
    assert (item(app), history(app)) == before


def test_admin_can_return_someone_elses_checkout(app, alice, admin):
    check_out(alice, item(app)["id"])

    give_back(admin, item(app)["id"])

    assert item(app)["status"] == "Available"
    assert history(app)[0]["returned_at"] is not None


def test_earlier_user_cannot_return_a_newer_checkout(app, alice, colleague):
    item_id = item(app)["id"]
    check_out(alice, item_id)
    give_back(alice, item_id)
    check_out(colleague, item_id, borrower_id=user_id(app, "carol"))
    before = item(app), history(app)

    give_back(alice, item_id)  # Alice had it before, but Carol has it now
    assert (item(app), history(app)) == before

    give_back(colleague, item_id)
    assert item(app)["status"] == "Available"


@pytest.mark.parametrize("who_checked_out", ["colleague", "admin"])
def test_borrower_can_return_what_someone_else_checked_out_for_them(
        app, alice, colleague, admin, who_checked_out):
    check_out({"colleague": colleague, "admin": admin}[who_checked_out], item(app)["id"])

    for path in ("/items/", "/checkouts/"):
        assert buttons(alice.get(path).text)["Return"] is None
    give_back(alice, item(app)["id"])

    assert item(app)["status"] == "Available"
    assert history(app)[0]["returned_at"] is not None


def test_who_checked_out_for_someone_else_cannot_return_it(app, alice, colleague):
    check_out(colleague, item(app)["id"])  # carol for alice
    before = item(app), history(app)
    reason = "&#34;Library Laptop&#34; is checked out to alice."

    for path in ("/items/", "/checkouts/"):
        assert buttons(colleague.get(path).text)["Return"] == reason
    response = give_back(colleague, item(app)["id"], follow_redirects=True)

    assert reason in response.text
    assert (item(app), history(app)) == before


def test_return_does_not_close_a_checkout_made_meanwhile(app, alice, colleague, monkeypatch):
    """The checkout that was permitted has ended and Carol has the item now."""
    item_id = item(app)["id"]
    check_out(alice, item_id)
    with app.app_context():
        alices_checkout = dict(checkouts.get_open_checkout(item_id))
    give_back(alice, item_id)
    check_out(colleague, item_id)
    before = item(app), history(app)
    # Pretend Alice's request read her own checkout before all that happened.
    monkeypatch.setattr(checkouts, "get_open_checkout", lambda _id: alices_checkout)

    response = give_back(alice, item_id, follow_redirects=True)

    assert b"was not returned." in response.data
    assert (item(app), history(app)) == before


@pytest.mark.parametrize("path", ["/items/", "/checkouts/"])
def test_return_button_only_for_people_who_can_use_it(app, alice, colleague, admin, path):
    check_out(alice, item(app)["id"])
    return_url = f"/items/{item(app)['id']}/return"

    assert return_url in alice.get(path).text
    assert return_url in admin.get(path).text
    colleague_page = colleague.get(path).text
    assert return_url not in colleague_page
    assert "alice" in colleague_page  # says who has it instead


def action_form(client, path, item_id, action):
    """The opening tag of the form around a Return, Retire or Reactivate button."""
    [tag] = re.findall(rf'<form[^>]*/items/{item_id}/{action}"[^>]*>', client.get(path).text)
    return tag


@pytest.mark.parametrize("path", ["/items/", "/checkouts/"])
def test_return_asks_for_confirmation_naming_the_item(app, alice, admin, path):
    check_out(alice, item(app)["id"])

    for client in (alice, admin):
        assert "confirm.js" in client.get(path).text
        assert ('data-confirm="Return &#34;Library Laptop&#34; (asset tag LIB-001)?"'
                in action_form(client, path, item(app)["id"], "return"))


@pytest.mark.parametrize("condition, outcome", [
    ("Good", ""),
    ("Needs repair", " It still needs repair."),
])
def test_retire_and_reactivate_ask_and_report_naming_the_item(app, alice, condition, outcome):
    item_id = item(app)["id"]
    set_condition(alice, item_id, condition)
    label = "&#34;Library Laptop&#34; (asset tag LIB-001)"

    assert (f'data-confirm="Retire {label}?"'
            in action_form(alice, "/items/", item_id, "retire"))
    page = alice.post(f"/items/{item_id}/retire", follow_redirects=True)
    assert f"Retired {label}." in flashes(page)

    assert (f'data-confirm="Reactivate {label}?{outcome}"'
            in action_form(alice, "/items/", item_id, "reactivate"))
    page = alice.post(f"/items/{item_id}/reactivate", follow_redirects=True)
    assert f"Reactivated {label}.{outcome}" in flashes(page)


def test_return_message_includes_the_asset_tag(app, alice):
    check_out(alice, item(app)["id"])

    response = give_back(alice, item(app)["id"], follow_redirects=True)

    assert "Returned &#34;Library Laptop&#34; (asset tag LIB-001)." in flashes(response)


@pytest.mark.parametrize("path", ["/items/", "/checkouts/"])
def test_item_name_cannot_become_code_in_the_confirmation(app, alice, path):
    name = """x'); alert(1); ('"><script>alert(2)</script>"""
    edit(alice, item(app), name=name)
    check_out(alice, item(app)["id"])

    page = alice.get(path).text

    assert "<script>alert(2)" not in page
    # No script is built from the name; it only appears as escaped text.
    assert not re.search(r"<[^>]*\son\w+=", page)


# --- Editing while checked out: only the condition --------------------------

LOCKED_NOTE = "This item is checked out, so only its condition can be changed."
EDIT_REFUSED = "This can&#39;t be changed while the item is checked out."


def edit(client, current, **changes):
    data = {key: current[key] for key in ("name", "category", "asset_tag", "condition")}
    return client.post(f"/items/{current['id']}/edit", data={**data, **changes})


@pytest.mark.parametrize("change", [
    pytest.param({"name": "Other name"}, id="name"),
    pytest.param({"category": "Other category"}, id="category"),
    pytest.param({"asset_tag": "LIB-999"}, id="asset-tag"),
    pytest.param({"asset_tag": "lib-001"}, id="asset-tag-capitalization"),
    pytest.param({"name": "Other name", "condition": "Fair"}, id="name-and-condition"),
])
def test_locked_fields_cannot_be_edited_while_checked_out(app, alice, change):
    """Also the old-page case: the form was opened before the checkout."""
    check_out(alice, item(app)["id"])
    before = item(app)

    response = edit(alice, before, **change)

    assert response.status_code == 400
    assert EDIT_REFUSED in response.text
    assert 'value="Library Laptop"' in response.text  # shows the real values again
    assert item(app) == before  # nothing saved, not even an allowed change


def test_condition_can_be_edited_while_checked_out_by_anyone_in_department(app, alice, colleague):
    check_out(alice, item(app)["id"])

    for client, condition in ((alice, "Fair"), (colleague, "Needs repair")):
        before = item(app)
        assert edit(client, before, condition=condition).status_code == 302
        assert item(app) == {**before, "condition": condition}


def test_all_fields_can_be_edited_after_return(app, alice):
    check_out(alice, item(app)["id"])
    give_back(alice, item(app)["id"])

    edit(alice, item(app), name="New name", category="New", asset_tag="LIB-999")

    assert item(app, "LIB-999")["name"] == "New name"
    assert item(app, "LIB-999")["category"] == "New"


def test_edit_form_greys_out_locked_fields_only_while_checked_out(app, alice):
    url = f"/items/{item(app)['id']}/edit"
    page = alice.get(url).text
    assert " readonly>" not in page
    assert LOCKED_NOTE not in page

    check_out(alice, item(app)["id"])
    page = alice.get(url).text
    assert page.count(" readonly>") == 4
    for field in ("name", "category", "brand", "asset_tag"):
        [line] = [line for line in page.splitlines() if f'id="{field}"' in line]
        assert line.endswith(" readonly>"), field
    assert '<select id="condition"' in page  # the only one that can still change
    assert LOCKED_NOTE in page


def test_edit_is_not_saved_if_item_is_checked_out_at_that_moment(app, alice, monkeypatch):
    available = item(app)
    check_out(alice, available["id"])
    before = item(app)
    # Pretend the edit request read the item just before the checkout saved.
    stale = {**available, "stored_status": "Available", "checkout_id": None}
    monkeypatch.setattr(items, "get_item_or_404", lambda _id: stale)

    response = edit(alice, available, name="Other name")

    assert response.status_code == 302
    assert "Your changes were not saved." in alice.get("/items/").text
    assert item(app) == before


# --- Retiring ---------------------------------------------------------------

def test_retiring_checked_out_item_is_refused(app, alice):
    check_out(alice, item(app)["id"])
    before = item(app), history(app)

    response = alice.post(f"/items/{item(app)['id']}/retire", follow_redirects=True)

    assert "Library Laptop&#34; is checked out." in flashes(response)
    assert (item(app), history(app)) == before


def test_item_can_be_retired_after_return(app, alice):
    check_out(alice, item(app)["id"])
    give_back(alice, item(app)["id"])

    alice.post(f"/items/{item(app)['id']}/retire")

    assert item(app)["status"] == "Retired"


# --- Buttons on the equipment list ------------------------------------------

def test_list_offers_the_right_actions_for_each_status(app, alice):
    url = f"/items/{item(app)['id']}"

    page = alice.get("/items/").text
    assert f"{url}/checkout" in page and f"{url}/retire" in page
    assert f"{url}/return" not in page

    check_out(alice, item(app)["id"])
    page = alice.get("/items/").text
    assert f"{url}/return" in page
    assert f"{url}/checkout" not in page and f"{url}/retire" not in page


CANNOT_CHECK_OUT = "needs repair and can&#39;t be checked out."


def buttons(page):
    """{label: None if it can be clicked, else the reason it is greyed out}"""
    row = page.split("<tbody>")[1].split("</tr>")[0]
    found = {label: None for label in
             re.findall(r'<a class="button"[^>]*>(.*?)</a>', row)}
    found.update({label: None for label in re.findall(r'<button type="submit">(.*?)</button>', row)})
    found.update({label: reason for reason, label in re.findall(
        r'<span title="([^"]+)"><button type="button" disabled>(.*?)</button></span>', row)})
    return found


def enabled(page):
    return {label for label, reason in buttons(page).items() if reason is None}


def test_every_row_has_the_same_buttons_with_the_right_ones_greyed_out(app, alice, colleague):
    item_id = item(app)["id"]
    same_place = {"Check out", "Return", "Edit", "Retire"}

    page = alice.get("/items/").text
    assert set(buttons(page)) == same_place
    assert enabled(page) == {"Check out", "Edit", "Retire"}

    set_condition(alice, item_id, "Needs repair")
    assert enabled(alice.get("/items/").text) == {"Edit", "Retire"}
    set_condition(alice, item_id, "Good")

    check_out(alice, item_id)
    page = alice.get("/items/").text
    assert set(buttons(page)) == same_place
    assert enabled(page) == {"Return", "Edit"}
    page = colleague.get("/items/").text
    assert enabled(page) == {"Edit"}
    assert buttons(page)["Return"] == "&#34;Library Laptop&#34; is checked out to alice."

    give_back(alice, item_id)
    alice.post(f"/items/{item_id}/retire")
    page = alice.get("/items/").text
    assert set(buttons(page)) == {"Check out", "Return", "Edit", "Reactivate"}
    assert enabled(page) == {"Reactivate"}


def status_texts(page):
    """The Status column of the equipment list, as words on screen; / is a line break."""
    rows = page.split("<tbody>")[1].split("</tbody>")[0].split("<tr")[1:]
    cells = [re.search(r'<td class="status">(.*?)</td>', row, re.S).group(1) for row in rows]
    return [" ".join(re.sub(r"<(?!br)[^>]+>", " ", cell).replace("<br>", " / ").split()) for cell in cells]


def test_list_shows_who_has_it_due_date_and_overdue(app, alice, set_today):
    check_out(alice, item(app)["id"])
    page = " ".join(alice.get("/items/").text.split())
    assert status_texts(page) == ["Checked out to alice / due 2026-12-15"]
    assert '<span class="nowrap">due 2026-12-15</span>' in page  # never split at a hyphen
    assert "(by " not in page  # she checked it out herself
    assert OVERDUE_BADGE.decode() not in page

    set_today(date(2026, 12, 16))
    assert OVERDUE_BADGE in alice.get("/items/").data


def set_condition(client, item_id, condition):
    client.post(f"/items/{item_id}/edit", data={
        "name": "Library Laptop", "category": "Misc",
        "asset_tag": "LIB-001", "condition": condition,
    })


def retire_and_reactivate(client, item_id):
    client.post(f"/items/{item_id}/retire")
    return client.post(f"/items/{item_id}/reactivate", follow_redirects=True).text


def test_reactivated_item_can_be_checked_out(app, alice):
    item_id = item(app)["id"]

    page = retire_and_reactivate(alice, item_id)

    assert "Reactivated" in page
    assert "still needs repair" not in page
    assert f"/items/{item_id}/checkout" in page
    assert CANNOT_CHECK_OUT not in page
    check_out(alice, item_id)
    assert item(app)["status"] == "Checked out"


def test_reactivated_item_needing_repair_explains_why_it_cannot_be_checked_out(app, alice):
    item_id = item(app)["id"]
    set_condition(alice, item_id, "Needs repair")

    page = retire_and_reactivate(alice, item_id)

    assert "(asset tag LIB-001). It still needs repair." in page
    assert CANNOT_CHECK_OUT in page
    assert f"/items/{item_id}/checkout" not in page


@pytest.mark.parametrize("condition", ["Good", "Fair"])
def test_repaired_item_offers_checkout_again(app, alice, condition):
    item_id = item(app)["id"]
    set_condition(alice, item_id, "Needs repair")
    retire_and_reactivate(alice, item_id)

    set_condition(alice, item_id, condition)

    page = alice.get("/items/").text
    assert f"/items/{item_id}/checkout" in page
    assert CANNOT_CHECK_OUT not in page


# --- Overview and overdue flag ----------------------------------------------

def test_overview_lists_checked_out_items_only(app, alice, make_user):
    pat_id = make_user("pat", PASSWORD)
    add(alice, "Shelf Scanner", "LIB-002")
    alice.get("/items/")  # clear the one-time "Added" messages
    check_out(alice, item(app)["id"], borrower_id=str(pat_id))

    page = alice.get("/checkouts/").data

    for text in (b"Library Laptop", b"LIB-001", b"<td>pat</td>", b"2026-12-15", b"<td>alice</td>"):
        assert text in page
    assert b"Shelf Scanner" not in page


def test_overview_greys_out_return_for_someone_elses_checkout(app, alice, colleague, admin):
    check_out(alice, item(app)["id"])

    assert buttons(colleague.get("/checkouts/").text) == {
        "Return": "&#34;Library Laptop&#34; is checked out to alice."}
    for client in (alice, admin):
        assert buttons(client.get("/checkouts/").text) == {"Return": None}
    assert "or an admin" not in colleague.get("/checkouts/").text


def test_returned_item_leaves_overview(app, alice):
    check_out(alice, item(app)["id"])
    give_back(alice, item(app)["id"])
    alice.get("/checkouts/")  # clear the one-time "Returned" message

    page = alice.get("/checkouts/").data

    assert b"Library Laptop" not in page
    assert b"Nothing is checked out." in page


@pytest.mark.parametrize("day, overdue", [
    pytest.param(date(2026, 12, 14), False, id="day-before-due"),
    pytest.param(date(2026, 12, 15), False, id="due-today"),
    pytest.param(date(2026, 12, 16), True, id="day-after-due"),
    pytest.param(date(2027, 1, 2), True, id="next-year"),
])
def test_overdue_flag(app, alice, set_today, day, overdue):
    check_out(alice, item(app)["id"], due_date="2026-12-15")
    set_today(day)

    page = alice.get("/checkouts/").data

    assert b"LIB-001" in page
    assert (OVERDUE_BADGE in page) is overdue


def test_only_the_overdue_row_is_flagged_and_earliest_due_is_first(app, alice, set_today):
    add(alice, "Shelf Scanner", "LIB-002")
    check_out(alice, item(app, "LIB-001")["id"], due_date="2026-12-30")
    check_out(alice, item(app, "LIB-002")["id"], due_date="2026-12-11")
    set_today(date(2026, 12, 20))

    rows = [r for r in alice.get("/checkouts/").data.split(b"<tr") if b"LIB-00" in r]

    assert len(rows) == 2
    assert [b"LIB-002" in r for r in rows] == [True, False]
    assert [OVERDUE_BADGE in r for r in rows] == [True, False]


# --- Overdue items are available to everyone again --------------------------

DUE = "2026-12-15"
DAY_DUE = date(2026, 12, 15)
DAY_AFTER = date(2026, 12, 16)


@pytest.fixture
def overdue_item(app, alice, set_today):
    """Alice's checkout, the day after it was due."""
    check_out(alice, item(app)["id"], due_date=DUE)
    set_today(DAY_AFTER)
    return item(app)


def test_item_is_not_released_on_its_due_date(app, alice, colleague, set_today):
    check_out(alice, item(app)["id"], due_date=DUE)
    set_today(DAY_DUE)

    response = check_out(colleague, item(app)["id"], due_date="2026-12-20", follow_redirects=True)

    assert "is already checked out." in flashes(response)
    assert len(history(app)) == 1
    assert history(app)[0]["returned_at"] is None


def test_request_that_saw_the_item_as_available_cannot_take_it_on_its_due_date(
        app, alice, colleague, set_today, monkeypatch):
    """Saving has its own due-date check, in case the item was taken meanwhile."""
    check_out(alice, item(app)["id"], due_date=DUE)
    set_today(DAY_DUE)
    before = item(app), history(app)
    monkeypatch.setattr(checkouts, "checkout_refusal", lambda _item: None)

    check_out(colleague, item(app)["id"], due_date="2026-12-20")

    assert (item(app), history(app)) == before


def test_overdue_item_can_be_checked_out_by_a_colleague(app, colleague, overdue_item):
    [before] = history(app)

    response = check_out(colleague, overdue_item["id"], due_date="2026-12-20")

    assert response.status_code == 302
    assert item(app)["status"] == "Checked out"
    old, new = history(app)
    datetime.fromisoformat(old["returned_at"])
    assert old == {**before, "returned_at": old["returned_at"], "ended_automatically": 1}
    assert new["returned_at"] is None
    assert new["ended_automatically"] == 0


def test_same_person_can_check_out_their_overdue_item_again(app, alice, overdue_item):
    check_out(alice, overdue_item["id"], due_date="2026-12-20")

    old, new = history(app)
    assert old["ended_automatically"] == 1
    assert new["due_date"] == "2026-12-20" and new["returned_at"] is None


def test_previous_person_cannot_return_the_new_checkout(app, alice, colleague, overdue_item):
    check_out(colleague, overdue_item["id"], borrower_id=user_id(app, "carol"),
              due_date="2026-12-20")
    before = item(app), history(app)

    give_back(alice, overdue_item["id"])

    assert (item(app), history(app)) == before


def test_returning_an_overdue_item_is_a_real_return(app, alice, overdue_item):
    give_back(alice, overdue_item["id"])

    assert item(app)["status"] == "Available"
    [record] = history(app)
    assert record["returned_at"] is not None
    assert record["ended_automatically"] == 0


def test_normal_return_is_not_marked_automatic(app, alice):
    check_out(alice, item(app)["id"])
    give_back(alice, item(app)["id"])

    assert history(app)[0]["ended_automatically"] == 0


def test_colleague_still_cannot_return_an_overdue_item(app, alice, colleague, overdue_item):
    # alice first, so she is account 1 and the borrower in overdue_item
    before = history(app)

    give_back(colleague, overdue_item["id"])

    assert (item(app), history(app)) == (overdue_item, before)


def test_list_shows_only_the_borrower_when_checked_out_for_someone_else(app, alice, colleague):
    check_out(colleague, item(app)["id"])  # carol checks out for alice

    for client in (alice, colleague):
        page = " ".join(client.get("/items/").text.split())
        assert status_texts(page) == ["Checked out to alice / due 2026-12-15"]
        assert "(by " not in page  # who did it is in the audit log


def test_overdue_item_names_who_has_it(app, alice, colleague, set_today):
    check_out(colleague, item(app)["id"], due_date="2026-12-15")  # for alice
    set_today(date(2026, 12, 16))

    page = " ".join(colleague.get("/items/").text.split())
    assert status_texts(page) == ["Overdue alice / due 2026-12-15"]


def test_list_shows_overdue_item_as_available(app, alice, colleague, overdue_item):
    page = " ".join(colleague.get("/items/").text.split())
    assert status_texts(page) == ["Overdue alice / due 2026-12-15"]  # the Check out button says it's available
    assert OVERDUE_BADGE.decode() in page
    assert enabled(page) == {"Check out", "Edit", "Retire"}
    assert enabled(alice.get("/items/").text) == {"Check out", "Return", "Edit", "Retire"}


def test_looking_at_an_overdue_item_changes_nothing(app, colleague, overdue_item):
    before = history(app)

    for path in ("/items/", "/checkouts/", f"/items/{overdue_item['id']}/checkout",
                 f"/items/{overdue_item['id']}/edit"):
        assert colleague.get(path).status_code == 200
    assert OVERDUE_BADGE in colleague.get("/checkouts/").data
    assert (item(app), history(app)) == (overdue_item, before)


def test_rejected_checkout_form_does_not_end_the_old_checkout(app, colleague, overdue_item):
    before = history(app)

    response = check_out(colleague, overdue_item["id"], due_date="2026-12-01")

    assert response.status_code == 400
    assert (item(app), history(app)) == (overdue_item, before)


def test_overdue_item_needing_repair_still_cannot_be_checked_out(app, colleague, overdue_item):
    set_condition(colleague, overdue_item["id"], "Needs repair")

    assert_checkout_refused(app, colleague, "needs repair and can&#39;t be checked out.")


def test_failed_takeover_leaves_the_old_checkout_open(app, colleague, overdue_item):
    """Ending the old checkout and starting the new one is all or nothing."""
    before = history(app)
    with app.app_context():
        db = get_db()
        db.execute("CREATE TRIGGER fail BEFORE INSERT ON checkout"
                   " BEGIN SELECT RAISE(ABORT, 'simulated failure'); END")
        db.commit()

    with pytest.raises(sqlite3.IntegrityError, match="simulated failure"):
        check_out(colleague, overdue_item["id"], due_date="2026-12-20")

    assert (item(app), history(app)) == (overdue_item, before)


def test_retiring_an_overdue_item_ends_its_checkout(app, colleague, overdue_item):
    colleague.post(f"/items/{overdue_item['id']}/retire")

    assert item(app)["status"] == "Retired"
    [record] = history(app)
    assert record["returned_at"] is not None
    assert record["ended_automatically"] == 1
    colleague.get("/items/")  # clear the one-time "Retired" message, which has the tag
    assert b"LIB-001" not in colleague.get("/checkouts/").data


def test_overdue_item_can_be_fully_edited_and_stays_overdue(app, colleague, overdue_item):
    before = history(app)

    assert edit(colleague, overdue_item, name="New name").status_code == 302

    assert item(app)["name"] == "New name"
    assert history(app) == before
    assert OVERDUE_BADGE in colleague.get("/checkouts/").data


def test_edit_is_not_saved_if_overdue_item_is_taken_at_that_moment(
        app, alice, colleague, overdue_item, monkeypatch):
    [old] = history(app)
    check_out(colleague, overdue_item["id"], due_date="2026-12-20")
    before = item(app), history(app)
    # Pretend Alice's edit read the item while it was still overdue.
    stale = {**overdue_item, "status": "Available", "stored_status": "Checked out",
             "checkout_id": old["id"]}
    monkeypatch.setattr(items, "get_item_or_404", lambda _id: stale)

    edit(alice, overdue_item, name="Other name")

    assert "Your changes were not saved." in alice.get("/items/").text
    assert (item(app), history(app)) == before


def test_taking_other_departments_overdue_item_is_not_found(app, bob, overdue_item):
    before = history(app)

    assert check_out(bob, overdue_item["id"], due_date="2026-12-20").status_code == 404
    assert bob.post(f"/items/{overdue_item['id']}/retire").status_code == 404
    assert (item(app), history(app)) == (overdue_item, before)


# --- Departments ------------------------------------------------------------

def test_overview_shows_only_own_department(app, alice, bob):
    check_out(alice, item(app, "LIB-001")["id"])
    check_out(bob, item(app, "FAC-001")["id"], borrower_id=user_id(app, "bob"))

    alice_page = alice.get("/checkouts/").data
    bob_page = bob.get("/checkouts/").data

    assert b"LIB-001" in alice_page and b"FAC-001" not in alice_page
    assert b"FAC-001" in bob_page and b"LIB-001" not in bob_page


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_checking_out_other_departments_item_is_not_found(app, alice, bob, method):
    fac = item(app, "FAC-001")

    response = alice.open(f"/items/{fac['id']}/checkout", method=method,
                          data={"borrower_id": ALICE_ID, "due_date": "2026-12-15"})

    assert response.status_code == 404
    assert item(app, "FAC-001") == fac
    assert history(app) == []


def test_returning_other_departments_item_is_not_found(app, alice, bob):
    check_out(bob, item(app, "FAC-001")["id"])
    before = item(app, "FAC-001"), history(app)

    response = give_back(alice, before[0]["id"])

    assert response.status_code == 404
    assert (item(app, "FAC-001"), history(app)) == before


def test_missing_item_is_not_found(alice):
    assert alice.get("/items/9999/checkout").status_code == 404
    assert give_back(alice, 9999).status_code == 404
