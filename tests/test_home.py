def test_home_page_loads(client):
    response = client.get("/")

    assert response.status_code == 200
    assert b"Equipment Checkout Tracker" in response.data


def test_every_page_has_the_app_icon(client):
    page = client.get("/auth/login").text  # base.html: the same on every page

    assert '<link rel="icon" href="/static/icon.svg" type="image/svg+xml">' in page
    icon = client.get("/static/icon.svg")
    assert icon.status_code == 200
    assert icon.mimetype == "image/svg+xml"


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
