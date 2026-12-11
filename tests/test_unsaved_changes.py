"""The warning itself runs in the browser (JavaScript), which Flask's test
client can't execute. These tests check the server side of the contract:
the forms opt in to the guard, rejected forms start as "unsaved", and the
script is served. The click-and-leave behaviour is covered by manual steps."""

import pytest

pytestmark = pytest.mark.usefixtures("logged_in")


def add_item(client):
    client.post("/items/new", data={
        "name": "Dell Laptop", "category": "Laptop",
        "asset_tag": "LAP-001", "condition": "Good",
    })


def test_add_form_has_unsaved_changes_guard(client):
    response = client.get("/items/new")

    assert b"novalidate data-unsaved-guard" in response.data
    assert b"data-start-dirty" not in response.data
    assert b"unsaved_changes.js" in response.data


def test_edit_form_has_unsaved_changes_guard(client):
    add_item(client)

    response = client.get("/items/1/edit")

    assert b"novalidate data-unsaved-guard" in response.data
    assert b"data-start-dirty" not in response.data


def test_rejected_add_form_starts_as_unsaved(client):
    response = client.post("/items/new", data={
        "name": "", "category": "Laptop", "asset_tag": "LAP-001", "condition": "Good",
    })

    assert response.status_code == 400
    assert b"data-start-dirty" in response.data


def test_rejected_edit_form_starts_as_unsaved(client):
    add_item(client)

    response = client.post("/items/1/edit", data={
        "name": "Dell Laptop", "category": "", "asset_tag": "LAP-001", "condition": "Good",
    })

    assert response.status_code == 400
    assert b"data-start-dirty" in response.data


SAVE_WHEN_CHANGED = b'<button type="submit" data-disable-until-changed>Save changes</button>'


def test_only_the_edit_form_disables_its_button_until_changed(client):
    add_item(client)

    assert SAVE_WHEN_CHANGED in client.get("/items/1/edit").data
    for path in ("/items/new", "/items/1/checkout"):
        assert b"data-disable-until-changed" not in client.get(path).data


def test_add_form_disables_its_button_until_required_fields_are_set(client):
    page = client.get("/items/new").text

    assert '<button type="submit" data-disable-until-complete>Add item</button>' in page
    for field in ("name", "category", "asset_tag"):
        [line] = [line for line in page.splitlines() if f'id="{field}"' in line]
        assert " required" in line
    [condition] = [line for line in page.splitlines() if 'id="condition"' in line]
    assert "required" not in condition  # it always has a value


def test_edit_form_waits_for_a_change_not_for_completeness(client):
    add_item(client)

    page = client.get("/items/1/edit").text

    assert "data-disable-until-complete" not in page


def test_checkout_form_disables_its_button_until_both_fields_are_set(client):
    add_item(client)

    page = client.get("/items/1/checkout").text

    assert '<button type="submit" data-disable-until-complete>Check out</button>' in page
    for field in ("borrower_id", "due_date"):
        [line] = [line for line in page.splitlines() if f'id="{field}"' in line]
        assert " required>" in line


@pytest.mark.parametrize("path", ["/items/new", "/items/1/edit", "/items/1/checkout"])
def test_cancel_is_a_button_on_every_form(client, path):
    add_item(client)

    assert b'<a class="button" href="/items/">Cancel</a>' in client.get(path).data


def test_confirm_window_is_loaded_before_the_unsaved_changes_script(client):
    """unsaved_changes.js asks with window.askToConfirm from confirm.js."""
    add_item(client)
    page = client.get("/items/1/edit").text

    assert page.index("confirm.js") < page.index("unsaved_changes.js")
    assert "askToConfirm" in client.get("/static/confirm.js").text


def test_unsaved_changes_script_is_served(client):
    response = client.get("/static/unsaved_changes.js")

    assert response.status_code == 200
    assert b"beforeunload" in response.data
