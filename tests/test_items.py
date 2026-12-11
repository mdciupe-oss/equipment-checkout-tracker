import pytest

from tracker.db import get_db

pytestmark = pytest.mark.usefixtures("logged_in")


def valid_item(**overrides):
    item = {
        "name": "Dell Laptop",
        "category": "Laptop",
        "asset_tag": "LAP-001",
        "condition": "Good",
    }
    item.update(overrides)
    return item


def item_count(app):
    with app.app_context():
        return get_db().execute("SELECT COUNT(*) FROM equipment_item").fetchone()[0]


def test_add_item_success(client, app):
    response = client.post("/items/new", data=valid_item(), follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/items/"
    assert b"Dell Laptop" in response.data
    assert b"LAP-001" in response.data

    with app.app_context():
        row = get_db().execute("SELECT * FROM equipment_item").fetchone()
    assert row["name"] == "Dell Laptop"
    assert row["category"] == "Laptop"
    assert row["asset_tag"] == "LAP-001"
    assert row["condition"] == "Good"
    assert row["status"] == "Available"


@pytest.mark.parametrize("name", ["", "   "])
def test_missing_name_is_rejected(client, app, name):
    response = client.post("/items/new", data=valid_item(name=name))

    assert response.status_code == 400
    assert b"Name is required." in response.data
    assert item_count(app) == 0


@pytest.mark.parametrize("category", ["", "   "])
def test_missing_category_is_rejected(client, app, category):
    response = client.post("/items/new", data=valid_item(category=category))

    assert response.status_code == 400
    assert b"Category is required." in response.data
    assert item_count(app) == 0


@pytest.mark.parametrize("duplicate_tag", ["LAP-001", "lap-001", " LAP-001 "])
def test_duplicate_asset_tag_is_rejected(client, app, duplicate_tag):
    client.post("/items/new", data=valid_item())
    assert item_count(app) == 1

    response = client.post(
        "/items/new", data=valid_item(name="Other Laptop", asset_tag=duplicate_tag)
    )

    assert response.status_code == 400
    assert b"is already in use." in response.data
    assert item_count(app) == 1


def test_missing_asset_tag_is_rejected(client, app):
    response = client.post("/items/new", data=valid_item(asset_tag=""))

    assert response.status_code == 400
    assert b"Asset tag is required." in response.data
    assert item_count(app) == 0


@pytest.mark.parametrize("field, value, message", [
    pytest.param("name", "x" * 61, b"Name can be at most 60 characters.", id="name"),
    pytest.param("asset_tag", "X" * 21, b"Asset tag can be at most 20 characters.", id="asset-tag"),
])
def test_too_long_value_is_rejected(client, app, field, value, message):
    response = client.post("/items/new", data=valid_item(**{field: value}))

    assert response.status_code == 400
    assert message in response.data
    assert item_count(app) == 0


def test_longest_name_and_asset_tag_are_fine(client, app):
    client.post("/items/new", data=valid_item(name="x" * 60, asset_tag="X" * 20))

    with app.app_context():
        row = get_db().execute("SELECT name, asset_tag FROM equipment_item").fetchone()
    assert (row["name"], row["asset_tag"]) == ("x" * 60, "X" * 20)


def test_form_stops_typing_at_the_limits(client):
    """The browser stops typing there; the server still checks (above),
    since a request can skip the form."""
    page = client.get("/items/new").text

    assert '<input id="name" name="name" value="" maxlength="60" required autofocus>' in page
    assert '<input id="asset_tag" name="asset_tag" value="" maxlength="20" required>' in page


def test_add_form_starts_in_the_name_field_and_edit_does_not(client):
    client.post("/items/new", data=valid_item())

    assert '<input id="name" name="name" value="" maxlength="60" required autofocus>' \
        in client.get("/items/new").text
    assert "autofocus" not in client.get("/items/1/edit").text


def test_hints_on_the_form_are_one_short_block(client):
    page = client.get("/items/new").text

    hints = page.split('<div class="hints">')[1].split("</div>")[0]
    assert "Missing a category or brand?" in hints


def test_rejected_form_keeps_entered_values(client):
    response = client.post("/items/new", data=valid_item(name=""))

    assert b'value="Laptop"' in response.data
    assert b'value="LAP-001"' in response.data
