import sqlite3

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import audit, dates, lists
from .auth import ROLE_ADMIN, list_departments, require_login_for_blueprint
from .db import get_db

bp = Blueprint("items", __name__, url_prefix="/items")
require_login_for_blueprint(bp)

CONDITION_NEEDS_REPAIR = "Needs repair"
CONDITIONS = ["Good", "Fair", CONDITION_NEEDS_REPAIR]
STATUS_AVAILABLE = "Available"
STATUS_CHECKED_OUT = "Checked out"
STATUS_RETIRED = "Retired"
STATUSES = [STATUS_AVAILABLE, STATUS_CHECKED_OUT, STATUS_RETIRED]


# --- Access rule -----------------------------------------------------------

def is_admin():
    return g.user["role"] == ROLE_ADMIN


def item_scope():
    """THE rule for which equipment the current user may see and change:
    admins every department, everyone else their own.

    Returns an SQL condition and its parameters. Every equipment query uses it.
    """
    if is_admin():
        return "1 = 1", []
    return "department_id = ?", [g.user["department_id"]]


def chosen_department(departments):
    """The department an admin picked in the filter (?department=<id>), or None.

    Regular users only see their own department, so they get no filter.
    """
    wanted = request.args.get("department", "")
    if not is_admin():
        return None
    return next((d for d in departments if str(d["id"]) == wanted), None)


def can_return(checkout):
    """THE rule for who may return an item: the borrower or an admin.

    checkout needs borrower (a username). Whoever checked it out for someone
    else can't return it, unless they are an admin.
    This comes on top of item_scope(), which decides who can reach the item.
    """
    return g.user["role"] == ROLE_ADMIN or g.user["username"] == checkout["borrower"]


# --- Data access -----------------------------------------------------------

ITEM_COLUMNS = "id, name, category, brand, asset_tag, condition, status, department_id"


def _select_items(ending, ending_params=()):
    """Items the user may access, each with its open checkout (or None)."""
    condition, params = item_scope()
    rows = get_db().execute(
        "SELECT i.*, d.name AS department_name, c.id AS checkout_id, c.due_date, c.borrower,"
        " c.checked_out_by AS checked_out_by_id, u.username AS checked_out_by"
        f" FROM (SELECT {ITEM_COLUMNS} FROM equipment_item WHERE {condition}) i"
        " JOIN department d ON d.id = i.department_id"
        " LEFT JOIN checkout c ON c.item_id = i.id AND c.returned_at IS NULL"
        f" LEFT JOIN user_account u ON u.id = c.checked_out_by {ending}",
        [*params, *ending_params],
    ).fetchall()
    return [_with_effective_status(row) for row in rows]


def _with_effective_status(row):
    """THE rule that an overdue item is available to everyone again.

    "status" is how the item behaves; "stored_status" is what the database
    says. They differ only while an overdue checkout is still open, which
    release_if_overdue() ends as soon as someone takes or retires the item.
    """
    item = {**dict(row), "stored_status": row["status"], "overdue": False}
    if row["status"] == STATUS_CHECKED_OUT and row["checkout_id"] is not None:
        item["overdue"] = dates.is_overdue(row["due_date"])
        if item["overdue"]:
            item["status"] = STATUS_AVAILABLE
    return item


def list_items(department_id=None):
    """Every item the user may access, or only one department's, in the order
    the list shows them: by brand and name together ("Dell Latitude 5440")."""
    return _select_items("WHERE ? IS NULL OR i.department_id = ?"
                         " ORDER BY COALESCE(i.brand || ' ', '') || i.name COLLATE NOCASE, i.asset_tag",
                         [department_id, department_id])


def get_item(item_id):
    """The item, or None if it doesn't exist OR the user may not access it."""
    return next(iter(_select_items("WHERE i.id = ?", [item_id])), None)


def asset_tag_exists(asset_tag, exclude_id=None):
    """True if another item uses this tag. exclude_id skips the item being edited.

    Deliberately NOT limited by item_scope(): asset tags are unique across
    all departments.
    """
    row = get_db().execute(
        "SELECT 1 FROM equipment_item WHERE asset_tag = ? AND id IS NOT ?",
        (asset_tag, exclude_id),
    ).fetchone()
    return row is not None


class ChoiceGone(Exception):
    """The chosen category or brand was deactivated or deleted a moment ago."""


def _check_choices_still_allowed(category, brand, item=None):
    """Inside the save's transaction: the list may have changed since the form
    was checked. Raises ChoiceGone (and nothing is saved) if so."""
    if lists.resolve("categories", category, item and item["category"]) != category:
        raise ChoiceGone("category")
    if brand and lists.resolve("brands", brand, item and item["brand"]) != brand:
        raise ChoiceGone("brand")


def insert_item(name, category, brand, asset_tag, condition):
    # New items always belong to the logged-in user's department.
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        _check_choices_still_allowed(category, brand)
        item_id = db.execute(
            "INSERT INTO equipment_item"
            " (name, category, brand, asset_tag, condition, status, department_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name, category, brand or None, asset_tag, condition, STATUS_AVAILABLE,
             g.user["department_id"]),
        ).lastrowid
        audit.record(audit.ADD, item_id, category=category,
                     **({"brand": brand} if brand else {}), condition=condition)


def _shown(value):
    return value if value else "(none)"


def update_item(item, name, category, brand, asset_tag, condition):
    """Returns False, changing nothing, if the item's status or checkout is no
    longer the same as in item.

    Which fields may be edited depends on those, so an item that was checked
    out or retired a moment ago must not be saved under the old rules.
    """
    # The scope is applied again here as a second line of defence.
    scope, params = item_scope()
    db = get_db()
    new = {"name": name, "category": category, "brand": brand or None,
           "asset_tag": asset_tag, "condition": condition}
    with db:
        # Lock first, so the old values recorded are the ones being replaced.
        db.execute("BEGIN IMMEDIATE")
        _check_choices_still_allowed(category, brand, item)
        old = db.execute(
            "SELECT name, category, brand, asset_tag, condition FROM equipment_item WHERE id = ?",
            (item["id"],),
        ).fetchone()
        cursor = db.execute(
            "UPDATE equipment_item SET name = ?, category = ?, brand = ?, asset_tag = ?,"
            " condition = ? WHERE id = ? AND status = ?"
            " AND (SELECT c.id FROM checkout c WHERE c.item_id = equipment_item.id"
            f" AND c.returned_at IS NULL) IS ? AND {scope}",
            [name, category, brand or None, asset_tag, condition,
             item["id"], item["stored_status"], item["checkout_id"], *params],
        )
        saved = cursor.rowcount == 1
        changes = {field: f"{_shown(old[field])} → {_shown(value)}"
                   for field, value in new.items() if saved and old[field] != value}
        if changes:
            audit.record(audit.EDIT, item["id"], **changes)
    return saved


def release_if_overdue(item_id):
    """End the item's open checkout if it is overdue. The caller commits.

    Call this first when taking or retiring an item, in the same transaction.
    """
    scope, params = item_scope()
    ended = get_db().execute(
        "UPDATE checkout SET returned_at = CURRENT_TIMESTAMP, ended_automatically = 1"
        " WHERE item_id = ? AND returned_at IS NULL AND due_date < ?"
        f" AND item_id IN (SELECT id FROM equipment_item WHERE {scope})"
        " RETURNING borrower, due_date,"
        " (SELECT username FROM user_account WHERE id = checked_out_by) AS checked_out_by",
        [item_id, dates.today().isoformat(), *params],
    ).fetchall()
    for checkout in ended:  # at most one
        change_status(item_id, STATUS_CHECKED_OUT, STATUS_AVAILABLE)
        audit.record(audit.ENDED_AUTOMATICALLY, item_id, **dict(checkout))


def change_status(item_id, from_status, to_status):
    """Move an item from one status to another. The caller commits.

    Returns False, changing nothing, if the item is no longer in from_status
    (e.g. someone else changed it a moment ago).
    """
    scope, params = item_scope()
    cursor = get_db().execute(
        f"UPDATE equipment_item SET status = ? WHERE id = ? AND status = ? AND {scope}",
        [to_status, item_id, from_status, *params],
    )
    return cursor.rowcount == 1


def get_item_or_404(item_id):
    """Every view that works on one item starts here.

    Another department's item gives the same 404 as a missing one, so users
    can't discover which item ids exist elsewhere.
    """
    item = get_item(item_id)
    if item is None:
        abort(404)
    return item


# --- Validation ------------------------------------------------------------

def clean_item_form(form):
    """Return the submitted fields with surrounding whitespace removed."""
    return {
        "name": form.get("name", "").strip(),
        "category": form.get("category", "").strip(),
        "brand": form.get("brand", "").strip(),
        "asset_tag": form.get("asset_tag", "").strip(),
        "condition": form.get("condition", "").strip(),
    }


MAX_NAME_LENGTH = 60
MAX_ASSET_TAG_LENGTH = 20


def duplicate_tag_message(asset_tag):
    return f"Asset tag \"{asset_tag}\" is already in use."


def validate_item(data, item=None):
    """Return a dict of {field: error message}. Empty dict means valid.

    Pass the item when editing: its own asset tag isn't a duplicate, and it may
    keep a category or brand that has been deactivated since. The category and
    brand in data are set to their spelling in the list.
    """
    errors = {}
    if not data["name"]:
        errors["name"] = "Name is required."
    elif len(data["name"]) > MAX_NAME_LENGTH:
        errors["name"] = f"Name can be at most {MAX_NAME_LENGTH} characters."
    if not data["category"]:
        errors["category"] = "Category is required."
    else:
        found = lists.resolve("categories", data["category"], item and item["category"])
        if found is None:
            errors["category"] = "Choose a category from the list."
        else:
            data["category"] = found
    if data["brand"]:  # optional
        found = lists.resolve("brands", data["brand"], item and item["brand"])
        if found is None:
            errors["brand"] = "Choose a brand from the list."
        else:
            data["brand"] = found
    if not data["asset_tag"]:
        errors["asset_tag"] = "Asset tag is required."
    elif len(data["asset_tag"]) > MAX_ASSET_TAG_LENGTH:
        errors["asset_tag"] = f"Asset tag can be at most {MAX_ASSET_TAG_LENGTH} characters."
    elif asset_tag_exists(data["asset_tag"], exclude_id=item and item["id"]):
        errors["asset_tag"] = duplicate_tag_message(data["asset_tag"])
    if data["condition"] not in CONDITIONS:
        errors["condition"] = "Choose a condition from the list."
    return errors


# These identify what was lent, so they can't change until the item is back.
LOCKED_WHILE_CHECKED_OUT = ("name", "category", "brand", "asset_tag")


def locked_field_errors(item, data):
    """Errors for locked fields that were changed on a checked-out item."""
    if item["status"] != STATUS_CHECKED_OUT:
        return {}
    return {
        field: "This can't be changed while the item is checked out."
        for field in LOCKED_WHILE_CHECKED_OUT
        if data[field] != (item[field] or "")
    }


# --- Which actions are refused, and why --------------------------------------
# Used by the views to refuse an action AND by the list page to grey out its
# button, so the two can't disagree. Each returns None if the action is fine.

def checkout_refusal(item):
    if item["status"] == STATUS_CHECKED_OUT:
        return f"\"{item['name']}\" is already checked out."
    if item["status"] == STATUS_RETIRED:
        return f"\"{item['name']}\" is retired and can't be checked out."
    if item["condition"] == CONDITION_NEEDS_REPAIR:
        return f"\"{item['name']}\" needs repair and can't be checked out."
    return None


def return_refusal(item, checkout):
    """checkout: the open checkout, or None if the item isn't checked out."""
    if checkout is None:
        return f"\"{item['name']}\" is not checked out."
    if not can_return(checkout):
        return f"\"{item['name']}\" is checked out to {checkout['borrower']}."
    return None


def edit_refusal(item):
    # Admins may prepare a retired item (e.g. its condition) before it is
    # reactivated; for everyone else retired items are read-only.
    if item["status"] == STATUS_RETIRED and not is_admin():
        return f"\"{item['name']}\" is retired."
    return None


def retire_refusal(item):
    if item["status"] == STATUS_RETIRED:
        return f"\"{item['name']}\" is already retired."
    if item["status"] == STATUS_CHECKED_OUT:
        return f"\"{item['name']}\" is checked out."
    return None


def list_row(item):
    """One line of the equipment list, with the reason each action is refused."""
    checkout = item if item["checkout_id"] is not None else None
    return {
        **item,
        "checkout_refusal": checkout_refusal(item),
        "return_refusal": return_refusal(item, checkout),
        "edit_refusal": edit_refusal(item),
        "retire_refusal": retire_refusal(item),
    }


# --- Views -----------------------------------------------------------------

@bp.route("/")
def index():
    departments = list_departments()
    chosen = chosen_department(departments)
    rows = list_items(chosen["id"] if chosen else None)
    return render_template("items/index.html", items=[list_row(i) for i in rows],
                           departments=departments, chosen=chosen)


@bp.route("/new", methods=["GET", "POST"])
def new():
    data = {"name": "", "category": "", "brand": "", "asset_tag": "", "condition": CONDITIONS[0]}
    errors = {}

    if request.method == "POST":
        data = clean_item_form(request.form)
        errors = validate_item(data)
        if not errors:
            try:
                insert_item(**data)
            except ChoiceGone as gone:
                errors[gone.args[0]] = f"Choose a {gone.args[0]} from the list."
            except sqlite3.IntegrityError:
                # Backstop in case another request added the same tag meanwhile.
                if not asset_tag_exists(data["asset_tag"]):
                    raise  # some other problem: don't report it as a duplicate
                errors["asset_tag"] = duplicate_tag_message(data["asset_tag"])
            else:
                flash(f"Added \"{data['name']}\".")
                return redirect(url_for("items.index"))

    return render_form(data, errors, heading="Add an item", submit_label="Add item")


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
def edit(item_id):
    item = get_item_or_404(item_id)
    refusal = edit_refusal(item)
    if refusal:
        flash(refusal)
        return redirect(url_for("items.index"))

    data = {key: item[key] or "" for key in ("name", "category", "brand", "asset_tag", "condition")}
    errors = {}

    if request.method == "POST":
        data = clean_item_form(request.form)
        errors = locked_field_errors(item, data)
        if errors:
            # Nothing is saved. Show the real values again in the locked fields.
            data.update({field: item[field] or "" for field in LOCKED_WHILE_CHECKED_OUT})
        else:
            errors = validate_item(data, item=item)
        if not errors:
            try:
                saved = update_item(item, **data)
            except ChoiceGone as gone:
                errors[gone.args[0]] = f"Choose a {gone.args[0]} from the list."
            except sqlite3.IntegrityError:
                if not asset_tag_exists(data["asset_tag"], exclude_id=item_id):
                    raise
                errors["asset_tag"] = duplicate_tag_message(data["asset_tag"])
            else:
                if saved:
                    flash(f"Saved \"{data['name']}\".")
                else:
                    flash(f"\"{item['name']}\" was just changed by someone else. "
                          "Your changes were not saved.")
                return redirect(url_for("items.index"))

    return render_form(data, errors, heading="Edit item", submit_label="Save changes",
                       locked=item["status"] == STATUS_CHECKED_OUT,
                       retired=item["status"] == STATUS_RETIRED,
                       disable_until_changed=True, item=item)


@bp.route("/<int:item_id>/retire", methods=["POST"])
def retire(item_id):
    item = get_item_or_404(item_id)
    refusal = retire_refusal(item)
    if refusal:
        flash(refusal)
    else:
        with get_db():
            release_if_overdue(item_id)
            retired = change_status(item_id, STATUS_AVAILABLE, STATUS_RETIRED)
            if retired:
                audit.record(audit.RETIRE, item_id)
        if retired:
            flash(f"Retired \"{item['name']}\" (asset tag {item['asset_tag']}).")
        else:
            flash(f"\"{item['name']}\" was just changed by someone else and was not retired.")
    return redirect(url_for("items.index"))


@bp.route("/<int:item_id>/reactivate", methods=["POST"])
def reactivate(item_id):
    item = get_item_or_404(item_id)
    if item["status"] != STATUS_RETIRED:
        flash(f"\"{item['name']}\" is not retired.")
    else:
        with get_db():
            reactivated = change_status(item_id, STATUS_RETIRED, STATUS_AVAILABLE)
            if reactivated:
                audit.record(audit.REACTIVATE, item_id)
        if not reactivated:
            flash(f"\"{item['name']}\" was just changed by someone else and was not reactivated.")
        else:
            flash(f"Reactivated \"{item['name']}\" (asset tag {item['asset_tag']})."
                  + (" It still needs repair." if item["condition"] == CONDITION_NEEDS_REPAIR else ""))
    return redirect(url_for("items.index"))


def render_form(data, errors, heading, submit_label, locked=False, retired=False,
                disable_until_changed=False, item=None):
    status_code = 400 if errors else 200
    return render_template(
        "items/form.html",
        data=data,
        errors=errors,
        conditions=CONDITIONS,
        # The item's own category and brand stay choosable if deactivated since.
        categories=lists.choices("categories", item and item["category"]),
        brands=lists.choices("brands", item and item["brand"]),
        heading=heading,
        submit_label=submit_label,
        locked=locked,
        retired=retired,
        disable_until_changed=disable_until_changed,
        max_name=MAX_NAME_LENGTH, max_asset_tag=MAX_ASSET_TAG_LENGTH,
    ), status_code
