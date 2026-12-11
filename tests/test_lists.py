"""Category and brand lists (criteria 21 and 22).

Category is required and chosen from a list that includes "Other"; Brand is
optional and chosen from a list. Only admins keep the lists, and an entry
that items use is never deleted. Alice is a regular user, Dana an admin,
both in Library. The test app already has some categories (see conftest).
"""
import html
import re
from datetime import date

import pytest

from tracker import dates, items, lists
from tracker.db import get_db

from conftest import flashes, log_in


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2026, 12, 10))


def run(app, sql, params=()):
    with app.app_context():
        db = get_db()
        rows = [dict(r) for r in db.execute(sql, params)]
        db.commit()
        return rows


@pytest.fixture
def browser(app, make_user):
    def _browser(name, admin=False):
        make_user(name)
        if admin:
            run(app, "UPDATE user_account SET role = 'admin' WHERE username = ?", (name,))
        client = app.test_client()
        log_in(client, name)
        return client
    return _browser


@pytest.fixture
def alice(browser):
    return browser("alice")


@pytest.fixture
def dana(browser):
    return browser("dana", admin=True)


def said(response):
    return html.unescape(flashes(response))


def text(response):
    return html.unescape(response.text)


def entry(app, kind, name):
    table = lists.KINDS[kind]["table"]
    rows = run(app, f"SELECT * FROM {table} WHERE name = ?", (name,))
    return rows[0] if rows else None


def add_entry(admin, kind, name, **kwargs):
    return admin.post(f"/admin/lists/{kind}/add", data={"name": name}, **kwargs)


def add_item(client, tag="LIB-001", category="Laptop", brand="", **kwargs):
    return client.post("/items/new", data={"name": f"Item {tag}", "category": category,
                                           "brand": brand, "asset_tag": tag, "condition": "Good"},
                       **kwargs)


def item(app, tag="LIB-001"):
    rows = run(app, "SELECT * FROM equipment_item WHERE asset_tag = ?", (tag,))
    return rows[0] if rows else None


def edit(client, it, **changes):
    data = {key: it[key] or "" for key in ("name", "category", "brand", "asset_tag", "condition")}
    data.update(changes)
    return client.post(f"/items/{it['id']}/edit", data=data)


def options(page, select_id):
    """[(value, label, selected?)] of a dropdown."""
    select = page.split(f'<select id="{select_id}"')[1].split("</select>")[0]
    return [(html.unescape(v), html.unescape(label), bool(sel)) for v, sel, label in
            re.findall(r'<option value="([^"]*)"( selected)?>(.*?)</option>', select)]


def log(app):
    return run(app, "SELECT username, action, list_entry, department, details FROM audit_log"
                    " WHERE list_entry IS NOT NULL ORDER BY id")


def row_buttons(page, kind, name):
    section = page.split(f'<h2 id="{kind}">')[1].split("<h2")[0]
    row = re.search(rf"<td>{re.escape(name)}</td>(.*?)</tr>", section, re.S).group(1)
    found = {label: None for label in re.findall(r'<button type="submit">(.*?)</button>', row)}
    found.update({label: None for label in re.findall(r'<a class="button"[^>]*>(.*?)</a>', row)})
    found.update({label: html.unescape(reason) for reason, label in re.findall(
        r'<span title="([^"]+)"><button type="button" disabled>(.*?)</button></span>', row)})
    return found


# --- The item form ---------------------------------------------------------------

def test_new_database_has_other_and_no_brands(app):
    assert run(app, "SELECT name FROM category WHERE name = 'Other'") == [{"name": "Other"}]
    assert run(app, "SELECT * FROM brand") == []


def test_add_form_offers_active_entries_with_other_last(app, alice, dana):
    add_entry(dana, "brands", "Dell")
    add_entry(dana, "brands", "Acer")
    run(app, "UPDATE category SET is_active = 0 WHERE name = 'Hacked'")

    page = alice.get("/items/new").text

    category = options(page, "category")
    assert category[0] == ("", "Choose a category", False)
    assert category[-1] == ("Other", "Other", False)
    assert ("Laptop", "Laptop", False) in category
    assert "Hacked" not in [value for value, _, _ in category]
    assert options(page, "brand") == [("", "No brand", False), ("Acer", "Acer", False), ("Dell", "Dell", False)]
    [line] = [line for line in page.splitlines() if '<select id="category"' in line]
    assert " required" in line


@pytest.mark.parametrize("category, message", [
    pytest.param("", "Category is required.", id="missing"),
    pytest.param("Printers", "Choose a category from the list.", id="not-in-list"),
    pytest.param("Hacked", "Choose a category from the list.", id="inactive"),
])
def test_category_must_be_an_active_list_entry(app, alice, category, message):
    run(app, "UPDATE category SET is_active = 0 WHERE name = 'Hacked'")

    response = add_item(alice, category=category)

    assert response.status_code == 400
    assert message in text(response)
    assert item(app) is None


@pytest.mark.parametrize("brand", ["Nokia", "Retired brand"])
def test_brand_must_be_an_active_list_entry(app, alice, dana, brand):
    add_entry(dana, "brands", "Retired brand")
    run(app, "UPDATE brand SET is_active = 0 WHERE name = 'Retired brand'")

    response = add_item(alice, brand=brand)

    assert response.status_code == 400
    assert "Choose a brand from the list." in text(response)
    assert item(app) is None


def test_equipment_list_is_sorted_by_brand_and_name_as_shown(app, alice, dana):
    for brand in ("Dell", "Apple"):
        add_entry(dana, "brands", brand)
    for name, brand, tag in (("Latitude laptop", "Dell", "LIB-001"), ("book cart", "", "LIB-002"),
                             ("iPad", "Apple", "LIB-003"), ("Camera", "", "LIB-004"),
                             ("Latitude laptop", "Dell", "LIB-000")):
        alice.post("/items/new", data={"name": name, "category": "Laptop", "brand": brand,
                                       "asset_tag": tag, "condition": "Good"})

    body = alice.get("/items/").text.split("<tbody>")[1]

    shown = re.findall(r"<tr[^>]*>\s*<td>(.*?)</td>.*?<td class=\"nowrap\">(.*?)</td>", body, re.S)
    assert shown == [("Apple iPad", "LIB-003"), ("book cart", "LIB-002"), ("Camera", "LIB-004"),
                     ("Dell Latitude laptop", "LIB-000"), ("Dell Latitude laptop", "LIB-001")]


def test_add_button_sits_next_to_the_name_field(dana):
    """Checked in headless Edge: Add is about 6px from the field. Here: the
    three Add forms use that style."""
    page = dana.get("/admin/lists/").text

    assert page.count('class="filters add-entry"') == 3  # categories, brands, departments
    assert ".add-entry { gap: .4rem; }" in page


def test_checked_out_page_shows_the_brand_with_the_name_and_sorts_by_it(app, alice, dana):
    for brand in ("Dell", "Apple"):
        add_entry(dana, "brands", brand)
    for name, brand, tag in (("Latitude laptop", "Dell", "LIB-001"), ("book cart", "", "LIB-002"),
                             ("iPad", "Apple", "LIB-003")):
        alice.post("/items/new", data={"name": name, "category": "Laptop", "brand": brand,
                                       "asset_tag": tag, "condition": "Good"})
    alice_id = run(app, "SELECT id FROM user_account WHERE username = 'alice'")[0]["id"]
    for tag in ("LIB-001", "LIB-002", "LIB-003"):  # all due the same day
        alice.post(f"/items/{item(app, tag)['id']}/checkout",
                   data={"borrower_id": alice_id, "due_date": "2026-12-15"})

    body = alice.get("/checkouts/").text.split("<tbody>")[1]

    shown = re.findall(r"<tr[^>]*>\s*<td>(.*?)</td>\s*<td class=\"nowrap\">(.*?)</td>", body, re.S)
    assert shown == [("Apple iPad", "LIB-003"), ("book cart", "LIB-002"),
                     ("Dell Latitude laptop", "LIB-001")]


def test_check_out_heading_names_the_item_with_its_brand(app, alice, dana):
    add_entry(dana, "brands", "Dell")
    add_item(alice, "LIB-001", brand="Dell")
    add_item(alice, "LIB-002")

    with_brand = alice.get(f"/items/{item(app, 'LIB-001')['id']}/checkout").text
    without = alice.get(f"/items/{item(app, 'LIB-002')['id']}/checkout").text

    assert "<h1>Check out: Dell Item LIB-001</h1>" in with_brand
    assert "<h1>Check out: Item LIB-002</h1>" in without


def test_audit_log_shows_the_brand_of_that_moment_and_finds_it(app, alice, dana):
    add_entry(dana, "brands", "Dell")
    alice.post("/items/new", data={"name": "Latitude laptop", "category": "Laptop", "brand": "",
                                   "asset_tag": "LIB-001", "condition": "Good"})
    edit(alice, item(app), brand="Dell")  # the Add entry is from before the brand

    def items_shown(query=""):
        body = dana.get(f"/audit/?item={query}").text.split("<tbody>")[1]
        return re.findall(r"<td>([^<]*)</td>\s*<td class=\"nowrap\">LIB-001</td>", body)

    assert items_shown() == ["Dell Latitude laptop", "Latitude laptop"]  # newest first
    assert items_shown("dell lat") == ["Dell Latitude laptop"]
    assert items_shown("DELL") == ["Dell Latitude laptop"]
    assert items_shown("latitude") == ["Dell Latitude laptop", "Latitude laptop"]


def test_brand_is_optional_and_saved_when_chosen(app, alice, dana):
    add_entry(dana, "brands", "Dell")

    add_item(alice, "LIB-001")
    add_item(alice, "LIB-002", brand="Dell")

    assert item(app, "LIB-001")["brand"] is None
    assert item(app, "LIB-002")["brand"] == "Dell"
    page = " ".join(alice.get("/items/").text.split())
    assert "<th>Name</th><th>Category</th><th>Asset tag</th>" in page  # no Brand column
    assert '<td>Dell Item LIB-002</td> <td>Laptop</td> <td class="nowrap">LIB-002</td>' in page
    assert '<td>Item LIB-001</td> <td>Laptop</td>' in page
    details = [r["details"] for r in run(app, "SELECT details FROM audit_log WHERE action = 'Add' ORDER BY id")]
    assert details == ["category: Laptop; condition: Good",
                       "category: Laptop; brand: Dell; condition: Good"]


def test_choice_is_stored_with_the_lists_spelling(app, alice, dana):
    add_entry(dana, "brands", "Dell")

    add_item(alice, category="laptop", brand="DELL")

    assert (item(app)["category"], item(app)["brand"]) == ("Laptop", "Dell")


def test_edit_records_brand_changes(app, alice, dana):
    add_entry(dana, "brands", "Dell")
    add_entry(dana, "brands", "HP")
    add_item(alice)

    edit(alice, item(app), brand="Dell")
    edit(alice, item(app), brand="HP")
    edit(alice, item(app), brand="")

    details = [r["details"] for r in run(app, "SELECT details FROM audit_log WHERE action = 'Edit' ORDER BY id")]
    assert details == ["brand: (none) → Dell", "brand: Dell → HP", "brand: HP → (none)"]
    assert item(app)["brand"] is None


def test_item_keeps_a_deactivated_entry_and_can_still_be_saved(app, alice, dana):
    add_entry(dana, "brands", "Dell")
    add_item(alice, brand="Dell")
    add_item(alice, "LIB-002")
    run(app, "UPDATE category SET is_active = 0 WHERE name = 'Laptop'")
    run(app, "UPDATE brand SET is_active = 0 WHERE name = 'Dell'")

    page = alice.get(f"/items/{item(app)['id']}/edit").text
    assert ("Laptop", "Laptop (no longer in the list)", True) in options(page, "category")
    assert ("Dell", "Dell (no longer in the list)", True) in options(page, "brand")
    assert edit(alice, item(app), condition="Fair").status_code == 302
    assert (item(app)["category"], item(app)["brand"], item(app)["condition"]) == ("Laptop", "Dell", "Fair")

    # ...but another item can't be given it.
    response = edit(alice, item(app, "LIB-002"), category="Misc")
    assert response.status_code == 302
    response = edit(alice, item(app, "LIB-002"), category="Laptop")
    assert response.status_code == 400
    assert "Choose a category from the list." in text(response)
    assert "Laptop" not in [v for v, _, _ in options(alice.get(f"/items/{item(app, 'LIB-002')['id']}/edit").text, "category")]


def test_brand_is_locked_while_checked_out(app, alice, dana):
    add_entry(dana, "brands", "Dell")
    add_item(alice)
    alice.post(f"/items/{item(app)['id']}/checkout", data={"borrower_id": "1", "due_date": "2026-12-15"})
    before = item(app)

    response = edit(alice, item(app), brand="Dell")

    assert response.status_code == 400
    assert "This can't be changed while the item is checked out." in text(response)
    assert item(app) == before


def test_entry_deactivated_while_the_form_was_being_saved(app, alice, monkeypatch):
    """Another admin deactivates the category between the check and the save."""
    original = items.validate_item

    def then_deactivated(data, item=None):
        errors = original(data, item)
        run(app, "UPDATE category SET is_active = 0 WHERE name = 'Laptop'")
        return errors
    monkeypatch.setattr(items, "validate_item", then_deactivated)

    response = add_item(alice)

    assert response.status_code == 400
    assert "Choose a category from the list." in text(response)
    assert item(app) is None


def test_hint_on_the_form(alice, dana):
    assert "Ask an administrator to add it." in alice.get("/items/new").text
    assert 'href="/admin/lists/">Lists</a> page' in dana.get("/items/new").text


# --- The Lists page: who can use it ---------------------------------------------

def test_lists_page_is_for_admins_only(app, alice, dana, client):
    assert dana.get("/admin/lists/").status_code == 200
    assert 'href="/admin/lists/">Lists</a>' in dana.get("/items/").text
    assert alice.get("/admin/lists/").status_code == 403
    assert 'href="/admin/lists/"' not in alice.get("/items/").text
    assert client.get("/admin/lists/").headers["Location"].startswith("/auth/login")


@pytest.mark.parametrize("action", ["add", "1/rename", "1/deactivate", "1/reactivate", "1/delete"])
def test_regular_user_cannot_change_lists(app, alice, action):
    before = run(app, "SELECT * FROM category ORDER BY id")

    assert alice.post(f"/admin/lists/categories/{action}", data={"name": "X"}).status_code == 403
    assert run(app, "SELECT * FROM category ORDER BY id") == before


@pytest.mark.parametrize("path", ["/admin/lists/colors/add", "/admin/lists/categories/9999/rename",
                                  "/admin/lists/brands/9999/deactivate", "/admin/lists/brands/9999/delete"])
def test_unknown_list_or_entry_is_not_found(dana, path):
    assert dana.post(path, data={"name": "X"}).status_code == 404


# --- Adding ----------------------------------------------------------------------

@pytest.mark.parametrize("kind, label", [("categories", "Category"), ("brands", "Brand")])
def test_admin_adds_an_entry(app, dana, kind, label):
    response = add_entry(dana, kind, "  Printers  ", follow_redirects=True)

    assert f'Added "Printers" to {kind}.' in said(response)
    assert entry(app, kind, "Printers")["is_active"] == 1
    assert log(app) == [{"username": "dana", "action": "Add list entry", "list_entry": f"{label}: Printers",
                         "department": "All departments", "details": ""}]


@pytest.mark.parametrize("name, message", [
    pytest.param("", "Name is required.", id="missing"),
    pytest.param("   ", "Name is required.", id="blank"),
    pytest.param("x" * 41, "at most 40 characters.", id="too-long"),
    pytest.param("laptop", '"Laptop" is already in the list.', id="duplicate-other-case"),
    pytest.param("Hacked", '"Hacked" is already in the list, but inactive. Reactivate it instead.',
                 id="inactive-duplicate"),
])
def test_invalid_new_entry_is_rejected(app, dana, name, message):
    run(app, "UPDATE category SET is_active = 0 WHERE name = 'Hacked'")
    before = run(app, "SELECT * FROM category ORDER BY id")

    response = add_entry(dana, "categories", name)

    assert response.status_code == 400
    assert message in text(response)
    assert run(app, "SELECT * FROM category ORDER BY id") == before
    assert log(app) == []


def test_same_name_may_be_a_category_and_a_brand(app, dana):
    add_entry(dana, "brands", "Laptop")

    assert entry(app, "brands", "Laptop") is not None


# --- Renaming --------------------------------------------------------------------

def test_rename_updates_the_items_that_use_it(app, alice, dana):
    add_item(alice, "LIB-001")
    add_item(alice, "LIB-002")
    add_item(alice, "LIB-003", category="Misc")
    laptop_id = entry(app, "categories", "Laptop")["id"]

    response = dana.post(f"/admin/lists/categories/{laptop_id}/rename", data={"name": "Laptops PC"},
                         follow_redirects=True)

    assert 'Renamed "Laptop" to "Laptops PC" on 2 items.' in said(response)
    assert [item(app, t)["category"] for t in ("LIB-001", "LIB-002", "LIB-003")] == ["Laptops PC", "Laptops PC", "Misc"]
    assert log(app)[-1] == {"username": "dana", "action": "Rename list entry",
                            "list_entry": "Category: Laptops PC", "department": "All departments",
                            "details": "name: Laptop → Laptops PC; items updated: 2"}


def test_rename_may_change_only_capitals(app, alice, dana):
    add_item(alice, category="Y")
    y_id = entry(app, "categories", "Y")["id"]

    dana.post(f"/admin/lists/categories/{y_id}/rename", data={"name": "y"})

    assert item(app)["category"] == "y"


def test_rename_brand_updates_items(app, alice, dana):
    add_entry(dana, "brands", "Del")
    add_item(alice, brand="Del")

    dana.post(f"/admin/lists/brands/{entry(app, 'brands', 'Del')['id']}/rename", data={"name": "Dell"})

    assert item(app)["brand"] == "Dell"


def test_rename_page(app, alice, dana):
    add_item(alice)
    page = dana.get(f"/admin/lists/categories/{entry(app, 'categories', 'Laptop')['id']}/rename").text

    assert '<h1>Rename category "Laptop"</h1>' in html.unescape(page)
    assert "1 item will show the new name." in page
    assert "data-disable-until-changed" in page and "novalidate data-unsaved-guard" in page


@pytest.mark.parametrize("name, message", [
    pytest.param("", "Name is required.", id="missing"),
    pytest.param("misc", '"Misc" is already in the list.', id="duplicate"),
])
def test_invalid_rename_is_rejected(app, dana, name, message):
    laptop_id = entry(app, "categories", "Laptop")["id"]

    response = dana.post(f"/admin/lists/categories/{laptop_id}/rename", data={"name": name})

    assert response.status_code == 400
    assert message in text(response)
    assert entry(app, "categories", "Laptop") is not None
    assert log(app) == []


def test_rename_to_the_same_name_changes_nothing(app, dana):
    laptop_id = entry(app, "categories", "Laptop")["id"]

    response = dana.post(f"/admin/lists/categories/{laptop_id}/rename", data={"name": "Laptop"},
                         follow_redirects=True)

    assert '"Laptop" was not changed.' in said(response)
    assert log(app) == []


def test_rename_of_an_entry_changed_meanwhile_changes_nothing(app, alice, dana, monkeypatch):
    add_item(alice)
    with app.app_context():
        stale = dict(lists.get_entry("categories", entry(app, "categories", "Laptop")["id"]))
    run(app, "UPDATE category SET name = 'Notebook' WHERE name = 'Laptop'")  # another admin
    run(app, "UPDATE equipment_item SET category = 'Notebook'")
    monkeypatch.setattr(lists, "get_entry", lambda kind, entry_id: stale)

    response = dana.post(f"/admin/lists/categories/{stale['id']}/rename", data={"name": "PC"},
                         follow_redirects=True)

    assert "was just changed by someone else. Nothing was changed." in said(response)
    assert entry(app, "categories", "Notebook") is not None and item(app)["category"] == "Notebook"
    assert log(app) == []


# --- "Other" ---------------------------------------------------------------------

def test_other_cannot_be_renamed_deactivated_or_deleted(app, dana):
    other_id = entry(app, "categories", "Other")["id"]

    assert row_buttons(dana.get("/admin/lists/").text, "categories", "Other") == {
        "Rename": '"Other" can\'t be renamed.',
        "Deactivate": '"Other" is always available.',
        "Delete": '"Other" can\'t be deleted.'}
    for action, message in (("rename", "can't be renamed."), ("deactivate", "is always available."),
                            ("delete", "can't be deleted.")):
        response = dana.post(f"/admin/lists/categories/{other_id}/{action}", data={"name": "X"},
                             follow_redirects=True)
        assert message in said(response)
    assert entry(app, "categories", "Other")["is_active"] == 1
    assert log(app) == []


def test_a_brand_called_other_is_an_ordinary_entry(app, dana):
    add_entry(dana, "brands", "Other")

    assert row_buttons(dana.get("/admin/lists/").text, "brands", "Other") == {
        "Rename": None, "Deactivate": None, "Delete": None}


# --- Deactivating and reactivating -------------------------------------------------

def test_deactivate_and_reactivate(app, alice, dana):
    add_item(alice)
    add_item(alice, "LIB-002")
    laptop_id = entry(app, "categories", "Laptop")["id"]
    page = dana.get("/admin/lists/").text
    question = re.search(rf'action="/admin/lists/categories/{laptop_id}/deactivate" data-confirm="([^"]*)"',
                         page).group(1)
    assert html.unescape(question) == 'Deactivate category "Laptop"? The 2 items that have it keep it.'
    assert row_buttons(page, "categories", "Laptop")["Delete"] == \
        '"Laptop" is used by 2 items. Deactivate it instead.'

    response = dana.post(f"/admin/lists/categories/{laptop_id}/deactivate", follow_redirects=True)

    assert 'Deactivated "Laptop".' in said(response)
    assert entry(app, "categories", "Laptop")["is_active"] == 0
    assert item(app)["category"] == "Laptop"
    assert "Laptop" not in [v for v, _, _ in options(alice.get("/items/new").text, "category")]
    assert row_buttons(dana.get("/admin/lists/").text, "categories", "Laptop")["Reactivate"] is None

    response = dana.post(f"/admin/lists/categories/{laptop_id}/reactivate", follow_redirects=True)

    assert 'Reactivated "Laptop".' in said(response)
    assert ("Laptop", "Laptop", False) in options(alice.get("/items/new").text, "category")
    assert [(e["action"], e["details"]) for e in log(app)] == [
        ("Deactivate list entry", "used by items: 2"), ("Reactivate list entry", "")]


def test_deactivating_or_reactivating_twice_changes_nothing(app, dana):
    laptop_id = entry(app, "categories", "Laptop")["id"]

    response = dana.post(f"/admin/lists/categories/{laptop_id}/reactivate", follow_redirects=True)
    assert '"Laptop" is already active.' in said(response)
    dana.post(f"/admin/lists/categories/{laptop_id}/deactivate")
    response = dana.post(f"/admin/lists/categories/{laptop_id}/deactivate", follow_redirects=True)
    assert '"Laptop" is already inactive.' in said(response)

    assert [e["action"] for e in log(app)] == ["Deactivate list entry"]


# --- Deleting --------------------------------------------------------------------

def test_unused_entry_can_be_deleted(app, dana):
    add_entry(dana, "brands", "Typo")

    response = dana.post(f"/admin/lists/brands/{entry(app, 'brands', 'Typo')['id']}/delete",
                         follow_redirects=True)

    assert 'Deleted "Typo".' in said(response)
    assert entry(app, "brands", "Typo") is None
    assert log(app)[-1]["action"] == "Delete list entry" and log(app)[-1]["list_entry"] == "Brand: Typo"


@pytest.mark.parametrize("retired", [False, True])
def test_entry_in_use_is_never_deleted(app, alice, dana, retired):
    add_item(alice)
    if retired:  # a retired item still uses it
        alice.post(f"/items/{item(app)['id']}/retire")
    laptop_id = entry(app, "categories", "Laptop")["id"]

    assert row_buttons(dana.get("/admin/lists/").text, "categories", "Laptop")["Delete"] == \
        '"Laptop" is used by 1 item. Deactivate it instead.'
    response = dana.post(f"/admin/lists/categories/{laptop_id}/delete", follow_redirects=True)

    assert '"Laptop" is used by 1 item. Deactivate it instead.' in said(response)
    assert entry(app, "categories", "Laptop") is not None
    assert not [e for e in log(app) if e["action"] == "Delete list entry"]


def test_entry_that_became_used_meanwhile_is_not_deleted(app, alice, dana, monkeypatch):
    add_item(alice)
    monkeypatch.setattr(lists, "delete_refusal", lambda kind, e: None)  # the page was loaded before

    response = dana.post(f"/admin/lists/categories/{entry(app, 'categories', 'Laptop')['id']}/delete",
                         follow_redirects=True)

    assert "was not deleted." in said(response)
    assert entry(app, "categories", "Laptop") is not None
    assert log(app) == []


def test_list_page_shows_how_many_items_use_each_entry(app, alice, dana):
    add_item(alice, "LIB-001")
    add_item(alice, "LIB-002")

    section = dana.get("/admin/lists/").text.split('<h2 id="categories">')[1].split("<h2")[0]

    assert re.search(r"<td>Laptop</td>\s*<td>2</td>\s*<td>Active</td>", section)
    assert re.search(r"<td>Misc</td>\s*<td>0</td>", section)
    assert section.rindex("<td>Other</td>") > section.rindex("<td>Misc</td>")  # Other comes last


# --- Departments -----------------------------------------------------------------

def department(app, name):
    rows = run(app, "SELECT * FROM department WHERE name = ?", (name,))
    return rows[0] if rows else None


def dept_buttons(page, name):
    section = page.split('<h2 id="departments">')[1]
    row = re.search(rf"<td>{re.escape(name)}</td>(.*?)</tr>", section, re.S).group(1)
    found = {label: None for label in re.findall(r'<button type="submit">(.*?)</button>', row)}
    found.update({label: None for label in re.findall(r'<a class="button"[^>]*>(.*?)</a>', row)})
    found.update({label: html.unescape(reason) for reason, label in re.findall(
        r'<span title="([^"]+)"><button type="button" disabled>(.*?)</button></span>', row)})
    return found


def test_admin_adds_a_department_that_can_then_be_used(app, dana):
    response = dana.post("/admin/lists/departments/add", data={"name": " Music "}, follow_redirects=True)

    assert 'Added the department "Music".' in said(response)
    assert department(app, "Music") is not None
    assert ">Music</option>" in dana.get("/admin/users/new").text
    assert log(app) == [{"username": "dana", "action": "Add list entry", "list_entry": "Department: Music",
                         "department": "All departments", "details": ""}]


@pytest.mark.parametrize("name, message", [
    pytest.param("", "Name is required.", id="missing"),
    pytest.param("x" * 41, "at most 40 characters.", id="too-long"),
    pytest.param("library", '"Library" is already a department.', id="duplicate-other-case"),
])
def test_invalid_department_is_rejected(app, dana, name, message):
    before = run(app, "SELECT * FROM department ORDER BY id")

    response = dana.post("/admin/lists/departments/add", data={"name": name})

    assert response.status_code == 400
    assert message in text(response)
    assert run(app, "SELECT * FROM department ORDER BY id") == before
    assert log(app) == []


def test_rename_department_shows_everywhere(app, alice, dana):
    add_item(alice)
    library_id = department(app, "Library")["id"]
    page = dana.get(f"/admin/lists/departments/{library_id}/rename").text
    assert '<h1>Rename department "Library"</h1>' in html.unescape(page)
    assert "Its 2 accounts and 1 item will show the new name." in page

    response = dana.post(f"/admin/lists/departments/{library_id}/rename", data={"name": "Main Library"},
                         follow_redirects=True)

    assert 'Renamed the department "Library" to "Main Library".' in said(response)
    assert "alice (Main Library)" in alice.get("/items/").text
    assert log(app)[-1]["details"] == "name: Library → Main Library"
    # Past entries keep the name as it was then.
    assert run(app, "SELECT department FROM audit_log WHERE action = 'Add'") == [{"department": "Library"}]


def test_department_rename_to_an_existing_name_is_rejected(app, dana):
    response = dana.post(f"/admin/lists/departments/{department(app, 'Library')['id']}/rename",
                         data={"name": "facilities"})

    assert response.status_code == 400
    assert '"Facilities" is already a department.' in text(response)
    assert department(app, "Library") is not None


def test_department_in_use_is_never_deleted(app, alice, dana, make_user):
    make_user("bob", department="Facilities")  # an account, no items
    add_item(alice)                            # Library: accounts and an item
    page = dana.get("/admin/lists/").text

    assert dept_buttons(page, "Facilities")["Delete"] == '"Facilities" has 1 account.'
    assert dept_buttons(page, "Library")["Delete"] == '"Library" has 2 accounts and 1 item.'
    assert dept_buttons(page, "Computer Science")["Delete"] is None
    response = dana.post(f"/admin/lists/departments/{department(app, 'Library')['id']}/delete",
                         follow_redirects=True)

    assert "It can't be deleted." in said(response)
    assert department(app, "Library") is not None


def test_department_with_only_equipment_is_not_deleted(app, alice, dana):
    add_item(alice)
    run(app, "UPDATE user_account SET department_id = ?", (department(app, "Facilities")["id"],))

    dana.post(f"/admin/lists/departments/{department(app, 'Library')['id']}/delete")

    assert department(app, "Library") is not None


def test_empty_department_can_be_deleted(app, dana):
    dana.post("/admin/lists/departments/add", data={"name": "Typo dept"})

    response = dana.post(f"/admin/lists/departments/{department(app, 'Typo dept')['id']}/delete",
                         follow_redirects=True)

    assert 'Deleted the department "Typo dept".' in said(response)
    assert department(app, "Typo dept") is None
    assert log(app)[-1]["action"] == "Delete list entry"


def test_department_that_got_an_account_meanwhile_is_not_deleted(app, dana, make_user, monkeypatch):
    make_user("erin", department="Computer Science")
    monkeypatch.setattr(lists, "department_delete_refusal", lambda d: None)  # page loaded before

    response = dana.post(f"/admin/lists/departments/{department(app, 'Computer Science')['id']}/delete",
                         follow_redirects=True)

    assert "was not deleted." in said(response)
    assert department(app, "Computer Science") is not None


@pytest.mark.parametrize("path", ["/admin/lists/departments/add", "/admin/lists/departments/1/rename",
                                  "/admin/lists/departments/1/delete"])
def test_regular_user_cannot_change_departments(app, alice, path):
    before = run(app, "SELECT * FROM department ORDER BY id")

    assert alice.post(path, data={"name": "X"}).status_code == 403
    assert run(app, "SELECT * FROM department ORDER BY id") == before


@pytest.mark.parametrize("path", ["/admin/lists/departments/9999/rename",
                                  "/admin/lists/departments/9999/delete"])
def test_unknown_department_is_not_found(dana, path):
    assert dana.post(path, data={"name": "X"}).status_code == 404


# --- In the audit log ------------------------------------------------------------

def test_list_changes_can_be_found_in_the_audit_log(app, dana):
    add_entry(dana, "brands", "Dell")

    page = dana.get("/audit/?item=dell").text

    assert "<td>Brand: Dell</td>" in page
    for action in ("Add list entry", "Rename list entry", "Deactivate list entry",
                   "Reactivate list entry", "Delete list entry"):
        assert f"<option>{action}</option>" in page
