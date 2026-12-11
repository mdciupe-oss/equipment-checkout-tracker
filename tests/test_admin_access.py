"""Admins see and manage equipment in every department (criterion 18).

Alice works in Library and Bob in Facilities; each owns one item.
Dana is an admin in Computer Science, which has no equipment.
"""
from datetime import date

import pytest

from tracker import dates
from tracker.db import get_db

from conftest import log_in


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2026, 12, 10))


def run(app, sql, params=()):
    with app.app_context():
        db = get_db()
        rows = [dict(r) for r in db.execute(sql, params)]
        db.commit()
        return rows


def item(app, asset_tag):
    return run(app, "SELECT * FROM equipment_item WHERE asset_tag = ?", (asset_tag,))[0]


def department_id(app, name):
    return run(app, "SELECT id FROM department WHERE name = ?", (name,))[0]["id"]


@pytest.fixture
def people(app, make_user):
    def browser(name, department, admin=False):
        make_user(name, department=department)
        if admin:
            run(app, "UPDATE user_account SET role = 'admin' WHERE username = ?", (name,))
        client = app.test_client()
        log_in(client, name)
        return client

    alice = browser("alice", "Library")
    bob = browser("bob", "Facilities")
    dana = browser("dana", "Computer Science", admin=True)
    for client, name, tag in ((alice, "Library Laptop", "LIB-001"), (bob, "Facilities Drill", "FAC-001")):
        client.post("/items/new", data={"name": name, "category": "Misc",
                                        "asset_tag": tag, "condition": "Good"})
        client.get("/items/")  # clear the one-time message
    return alice, bob, dana


def text(client, path):
    return " ".join(client.get(path).text.split())


# --- Seeing -------------------------------------------------------------------

def test_admin_sees_every_departments_equipment_with_its_department(people):
    alice, bob, dana = people

    page = text(dana, "/items/")

    assert "<th>Department</th>" in page
    assert '<td class="nowrap">LIB-001</td> <td>Library</td>' in page
    assert '<td class="nowrap">FAC-001</td> <td>Facilities</td>' in page


def test_admin_sees_every_departments_checkouts(app, people):
    alice, bob, dana = people
    alice.post(f"/items/{item(app, 'LIB-001')['id']}/checkout", data={"borrower_id": "1", "due_date": "2026-12-15"})
    bob.post(f"/items/{item(app, 'FAC-001')['id']}/checkout", data={"borrower_id": "2", "due_date": "2026-12-15"})

    page = text(dana, "/checkouts/")

    assert '<td class="nowrap">LIB-001</td> <td>Library</td>' in page
    assert '<td class="nowrap">FAC-001</td> <td>Facilities</td>' in page


def test_admin_sees_retired_items_of_other_departments(app, people):
    alice, bob, dana = people
    bob.post(f"/items/{item(app, 'FAC-001')['id']}/retire")

    assert "Facilities Drill" in dana.get("/items/").text
    assert 'class="badge-retired">Retired' in dana.get("/items/").text


def test_regular_users_still_see_only_their_department(people):
    alice, bob, dana = people

    page = alice.get("/items/").text

    assert "LIB-001" in page and "FAC-001" not in page
    assert "<th>Department</th>" not in page
    assert 'name="department"' not in page
    # The filter is ignored: still exactly their own items.
    for path in ("/items/", "/checkouts/"):
        assert alice.get(f"{path}?department=2").text == alice.get(path).text
    filtered = alice.get("/items/?department=2").text
    assert "LIB-001" in filtered and "FAC-001" not in filtered


def test_admin_checks_out_only_to_the_items_department(app, people):
    alice, bob, dana = people
    url = f"/items/{item(app, 'LIB-001')['id']}/checkout"

    page = dana.get(url).text
    select = page.split('<select id="borrower_id"')[1].split("</select>")[0]
    assert ">alice</option>" in select
    assert ">bob</option>" not in select and ">dana</option>" not in select
    assert " selected>" not in select  # dana is not in Library: she must choose

    dana_id = run(app, "SELECT id FROM user_account WHERE username = 'dana'")[0]["id"]
    refused = dana.post(url, data={"borrower_id": str(dana_id), "due_date": "2026-12-15"})
    assert refused.status_code == 400
    assert dana.post(url, data={"borrower_id": "1", "due_date": "2026-12-15"}).status_code == 302
    assert item(app, "LIB-001")["status"] == "Checked out"


# --- The department filter ----------------------------------------------------------

@pytest.mark.parametrize("path", ["/items/", "/checkouts/"])
def test_admin_can_show_one_department(app, people, path):
    alice, bob, dana = people
    for tag, client, borrower in (("LIB-001", alice, "1"), ("FAC-001", bob, "2")):
        client.post(f"/items/{item(app, tag)['id']}/checkout",
                    data={"borrower_id": borrower, "due_date": "2026-12-15"})

    page = dana.get(f"{path}?department={department_id(app, 'Facilities')}").text

    assert "FAC-001" in page and "LIB-001" not in page
    assert f'<option value="{department_id(app, "Facilities")}" selected>Facilities</option>' in page


@pytest.mark.parametrize("path", ["/items/", "/checkouts/"])
def test_department_filter_applies_on_choice_with_show_only_without_javascript(people, path):
    alice, bob, dana = people

    page = dana.get(path).text
    form = page.split('<form method="get" class="filters"')[1].split("</form>")[0]

    assert form.startswith(" data-auto-submit>")
    assert "auto_submit.js" in page
    # The Show button is only for browsers with JavaScript turned off.
    assert '<noscript><div class="actions"><button type="submit">Show</button></div></noscript>' in form
    assert form.count("<button") == 1


@pytest.mark.parametrize("value", ["", "9999", "abc", "' OR 1=1 --"])
def test_unknown_department_shows_all(people, value):
    alice, bob, dana = people

    page = dana.get(f"/items/?department={value}").text

    assert "LIB-001" in page and "FAC-001" in page


def test_department_without_items_says_so(app, people):
    alice, bob, dana = people
    empty = department_id(app, "Computer Science")

    assert "No equipment in Computer Science." in dana.get(f"/items/?department={empty}").text
    assert "Nothing is checked out in Computer Science." in dana.get(f"/checkouts/?department={empty}").text


# --- Acting on other departments' items -----------------------------------------------

def test_admin_can_edit_another_departments_item(app, people):
    alice, bob, dana = people
    fac = item(app, "FAC-001")

    assert dana.get(f"/items/{fac['id']}/edit").status_code == 200
    dana.post(f"/items/{fac['id']}/edit", data={
        "name": "Drill 2", "category": "Misc", "asset_tag": "FAC-001", "condition": "Fair"})

    after = item(app, "FAC-001")
    assert (after["name"], after["condition"]) == ("Drill 2", "Fair")
    assert after["department_id"] == fac["department_id"]  # stays in Facilities


def test_admin_can_retire_and_reactivate_another_departments_item(app, people):
    alice, bob, dana = people
    fac_id = item(app, "FAC-001")["id"]

    dana.post(f"/items/{fac_id}/retire")
    assert item(app, "FAC-001")["status"] == "Retired"
    dana.post(f"/items/{fac_id}/reactivate")
    assert item(app, "FAC-001")["status"] == "Available"


def test_admin_can_check_out_and_return_another_departments_item(app, people):
    alice, bob, dana = people
    fac_id = item(app, "FAC-001")["id"]

    dana.post(f"/items/{fac_id}/checkout", data={"borrower_id": "2", "due_date": "2026-12-15"})
    assert item(app, "FAC-001")["status"] == "Checked out"
    assert "FAC-001" in bob.get("/checkouts/").text  # Bob's department sees it

    dana.post(f"/items/{fac_id}/return")
    assert item(app, "FAC-001")["status"] == "Available"


def test_admin_can_return_what_someone_else_checked_out_in_another_department(app, people):
    alice, bob, dana = people
    fac_id = item(app, "FAC-001")["id"]
    bob.post(f"/items/{fac_id}/checkout", data={"borrower_id": "2", "due_date": "2026-12-15"})

    dana.post(f"/items/{fac_id}/return")

    assert item(app, "FAC-001")["status"] == "Available"


def test_audit_log_shows_the_items_department(app, people):
    alice, bob, dana = people
    dana.post(f"/items/{item(app, 'FAC-001')['id']}/retire")

    entry = run(app, "SELECT * FROM audit_log ORDER BY id DESC LIMIT 1")[0]
    assert (entry["username"], entry["action"], entry["department"]) == ("dana", "Retire", "Facilities")


def test_admins_new_items_go_to_their_own_department(app, people):
    alice, bob, dana = people
    assert "The item will belong to your department (Computer Science)." in dana.get("/items/new").text
    assert "will belong to your department" not in alice.get("/items/new").text

    dana.post("/items/new", data={"name": "Server", "category": "Misc",
                                  "asset_tag": "CS-001", "condition": "Good"})

    assert item(app, "CS-001")["department_id"] == department_id(app, "Computer Science")


def test_asset_tags_stay_unique_for_admins(app, people):
    alice, bob, dana = people

    response = dana.post("/items/new", data={"name": "Copy", "category": "Misc",
                                             "asset_tag": "fac-001", "condition": "Good"})

    assert response.status_code == 400
    assert "is already in use." in response.text


# --- Retired items: admins can prepare them before reactivating ----------------------

def test_admin_can_edit_a_retired_item_which_stays_retired(app, people):
    alice, bob, dana = people
    fac_id = item(app, "FAC-001")["id"]
    bob.post(f"/items/{fac_id}/edit", data={
        "name": "Facilities Drill", "category": "Misc", "asset_tag": "FAC-001", "condition": "Needs repair"})
    bob.post(f"/items/{fac_id}/retire")

    page = dana.get(f"/items/{fac_id}/edit").text
    assert "This item is retired. Saving doesn't reactivate it" in page
    dana.post(f"/items/{fac_id}/edit", data={
        "name": "Facilities Drill", "category": "Misc", "asset_tag": "FAC-001", "condition": "Good"})

    after = item(app, "FAC-001")
    assert (after["condition"], after["status"]) == ("Good", "Retired")
    entry = run(app, "SELECT * FROM audit_log ORDER BY id DESC LIMIT 1")[0]
    assert (entry["username"], entry["action"], entry["details"]) == (
        "dana", "Edit", "condition: Needs repair → Good")

    dana.post(f"/items/{fac_id}/reactivate")
    assert item(app, "FAC-001")["status"] == "Available"
    page = dana.get("/items/").text
    assert "Reactivated" in page
    assert "still needs repair" not in page


def test_edit_button_on_retired_items_is_for_admins_only(app, people):
    alice, bob, dana = people
    lib_id = item(app, "LIB-001")["id"]
    alice.post(f"/items/{lib_id}/retire")
    alice.get("/items/")

    edit_link = f'<a class="button" href="/items/{lib_id}/edit">Edit</a>'
    assert edit_link in dana.get("/items/").text
    assert edit_link not in alice.get("/items/").text


def test_regular_user_still_cannot_edit_a_retired_item(app, people):
    alice, bob, dana = people
    lib_id = item(app, "LIB-001")["id"]
    alice.post(f"/items/{lib_id}/retire")
    before = item(app, "LIB-001")

    response = alice.post(f"/items/{lib_id}/edit", data={
        "name": "Changed", "category": "Misc", "asset_tag": "LIB-001", "condition": "Fair"},
        follow_redirects=True)

    assert "&#34;Library Laptop&#34; is retired." in response.text
    assert item(app, "LIB-001") == before


def test_admin_edit_is_not_saved_if_the_item_is_reactivated_at_that_moment(app, people, monkeypatch):
    from tracker import items
    alice, bob, dana = people
    lib_id = item(app, "LIB-001")["id"]
    alice.post(f"/items/{lib_id}/retire")
    with app.test_request_context():
        from flask import g
        g.user = {"role": "admin", "department_id": 0, "id": 0}
        stale = items.get_item(lib_id)
    alice.post(f"/items/{lib_id}/reactivate")
    before = item(app, "LIB-001")
    monkeypatch.setattr(items, "get_item_or_404", lambda _id: stale)

    dana.post(f"/items/{lib_id}/edit", data={
        "name": "Changed", "category": "Misc", "asset_tag": "LIB-001", "condition": "Fair"})

    assert item(app, "LIB-001") == before


# --- Losing the role -------------------------------------------------------------------

def test_admin_without_the_role_is_back_to_their_own_department(app, people):
    alice, bob, dana = people
    fac_id = item(app, "FAC-001")["id"]
    run(app, "UPDATE user_account SET role = 'user' WHERE username = 'dana'")

    assert "FAC-001" not in dana.get("/items/").text
    assert dana.get(f"/items/{fac_id}/edit").status_code == 404
    assert dana.post(f"/items/{fac_id}/retire").status_code == 404
    assert item(app, "FAC-001")["status"] == "Available"
