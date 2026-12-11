from datetime import date, timedelta

from flask import (
    Blueprint, current_app, flash, g, redirect, render_template, request, url_for,
)

from . import audit, dates
from .auth import list_active_users, list_departments, require_login_for_blueprint
from .db import get_db
from .items import (
    STATUS_AVAILABLE, STATUS_CHECKED_OUT, can_return, change_status,
    checkout_refusal, chosen_department, get_item_or_404, item_scope, release_if_overdue, return_refusal,
)

bp = Blueprint("checkouts", __name__)
require_login_for_blueprint(bp)


# --- Data access -----------------------------------------------------------

def list_open_checkouts(department_id=None):
    """Open checkouts of the items this user may access, earliest due first;
    or only those of one department."""
    scope, params = item_scope()
    return get_db().execute(
        "SELECT c.item_id, c.borrower, c.due_date,"
        " i.name, i.brand, i.asset_tag, d.name AS department_name, u.username AS checked_out_by,"
        " c.checked_out_by AS checked_out_by_id"
        " FROM checkout c"
        " JOIN equipment_item i ON i.id = c.item_id"
        " JOIN department d ON d.id = i.department_id"
        " JOIN user_account u ON u.id = c.checked_out_by"
        " WHERE c.returned_at IS NULL"
        f" AND c.item_id IN (SELECT id FROM equipment_item WHERE {scope})"
        " AND (? IS NULL OR i.department_id = ?)"
        # Same day: by the name as shown, as on the Equipment page.
        " ORDER BY c.due_date, COALESCE(i.brand || ' ', '') || i.name COLLATE NOCASE, i.asset_tag",
        [*params, department_id, department_id],
    ).fetchall()


def dashboard():
    """What the Home page shows a logged-in user: what is checked out to them.
    Admins also get counts for every department (counts is None for others)."""
    open_checkouts = [{**dict(row), "overdue": dates.is_overdue(row["due_date"])}
                      for row in list_open_checkouts()]
    counts = None
    if g.user["role"] == "admin":
        scope, params = item_scope()
        counts = {
            "available": get_db().execute(
                f"SELECT COUNT(*) FROM equipment_item WHERE {scope} AND status = ?",
                [*params, STATUS_AVAILABLE],
            ).fetchone()[0],
            "checked_out": len(open_checkouts),
            "overdue": sum(c["overdue"] for c in open_checkouts),
        }
    return {"mine": [c for c in open_checkouts if c["borrower"] == g.user["username"]],
            "counts": counts}


def check_out_item(item_id, borrower, due_date):
    """borrower is a username. Returns False, changing nothing, if the item
    is no longer available."""
    db = get_db()
    with db:  # one transaction: commits at the end, rolls back on any error
        release_if_overdue(item_id)
        if not change_status(item_id, STATUS_AVAILABLE, STATUS_CHECKED_OUT):
            db.rollback()
            return False
        db.execute(
            "INSERT INTO checkout (item_id, borrower, due_date, checked_out_by)"
            " VALUES (?, ?, ?, ?)",
            (item_id, borrower, due_date.isoformat(), g.user["id"]),
        )
        audit.record(audit.CHECK_OUT, item_id, audit.for_whom(borrower, borrower),
                     due_date=due_date.isoformat())
    return True


def get_open_checkout(item_id):
    """The item's current checkout, or None. Check access to the item first."""
    return get_db().execute(
        "SELECT c.id, c.borrower, c.checked_out_by AS checked_out_by_id,"
        " u.username AS checked_out_by"
        " FROM checkout c JOIN user_account u ON u.id = c.checked_out_by"
        " WHERE c.item_id = ? AND c.returned_at IS NULL",
        (item_id,),
    ).fetchone()


def return_item(item_id, checkout_id):
    """Close this exact checkout, the one the user was allowed to return.

    Returns False, changing nothing, if it has been returned meanwhile (even
    if someone else has checked the item out again since).
    """
    db = get_db()
    with db:
        closed = db.execute(
            "UPDATE checkout SET returned_at = CURRENT_TIMESTAMP"
            " WHERE id = ? AND item_id = ? AND returned_at IS NULL"
            " RETURNING borrower,"
            " (SELECT username FROM user_account WHERE id = checked_out_by) AS checked_out_by",
            (checkout_id, item_id),
        ).fetchall()
        if not closed or not change_status(item_id, STATUS_CHECKED_OUT, STATUS_AVAILABLE):
            db.rollback()
            return False
        checkout = closed[0]
        audit.record(audit.RETURN, item_id,
                     audit.for_whom(checkout["borrower"], checkout["borrower"]),
                     checked_out_by=checkout["checked_out_by"])
    return True


# --- Validation ------------------------------------------------------------

def latest_due_date():
    return dates.today() + timedelta(days=current_app.config["MAX_CHECKOUT_DAYS"])


def validate_checkout(data, users):
    """Return ({field: error message}, borrower or None, due date or None).

    The borrower must be one of users, the active accounts of the item's department.
    """
    errors = {}
    due_date = None
    borrower = next((u for u in users if str(u["id"]) == data["borrower_id"]), None)
    if borrower is None:
        errors["borrower_id"] = "Choose a borrower from the list."
    try:
        due_date = date.fromisoformat(data["due_date"])
    except ValueError:
        errors["due_date"] = "Enter a valid due date."
    else:
        if due_date < dates.today():
            errors["due_date"] = "Due date can't be in the past."
        elif due_date > latest_due_date():
            errors["due_date"] = (
                f"Due date can't be later than {latest_due_date().isoformat()} "
                f"({current_app.config['MAX_CHECKOUT_DAYS']} days from today).")
    return errors, borrower, due_date


# --- Views -----------------------------------------------------------------

@bp.route("/checkouts/")
def index():
    departments = list_departments()
    chosen = chosen_department(departments)
    checkouts = [
        {**dict(row), "overdue": dates.is_overdue(row["due_date"])}
        for row in list_open_checkouts(chosen["id"] if chosen else None)
    ]
    return render_template("checkouts/index.html", checkouts=checkouts, can_return=can_return,
                           departments=departments, chosen=chosen)


@bp.route("/items/<int:item_id>/checkout", methods=["GET", "POST"])
def check_out(item_id):
    item = get_item_or_404(item_id)
    refusal = checkout_refusal(item)
    if refusal:
        flash(refusal)
        return redirect(url_for("items.index"))

    users = list_active_users(item["department_id"])  # borrowers: the item's department
    data = {"borrower_id": str(g.user["id"]), "due_date": ""}
    errors = {}

    if request.method == "POST":
        data = {key: request.form.get(key, "").strip() for key in data}
        errors, borrower, due_date = validate_checkout(data, users)
        if not errors:
            if check_out_item(item_id, borrower["username"], due_date):
                flash(f"Checked out \"{item['name']}\" to {borrower['username']}.")
                return redirect(url_for("checkouts.index"))
            # Someone else changed the item after we loaded it.
            flash(f"\"{item['name']}\" is no longer available.")
            return redirect(url_for("items.index"))

    return render_template(
        "checkouts/form.html", item=item, data=data, errors=errors, users=users,
        min_date=dates.today().isoformat(), max_date=latest_due_date().isoformat(),
        max_days=current_app.config["MAX_CHECKOUT_DAYS"],
    ), (400 if errors else 200)


@bp.route("/items/<int:item_id>/return", methods=["POST"])
def check_in(item_id):
    item = get_item_or_404(item_id)
    checkout = get_open_checkout(item_id)
    refusal = return_refusal(item, checkout)
    if refusal:
        flash(refusal)
    elif return_item(item_id, checkout["id"]):
        flash(f"Returned \"{item['name']}\" (asset tag {item['asset_tag']}).")
    else:
        flash(f"\"{item['name']}\" was just changed by someone else and was not returned.")
    return redirect(url_for("checkouts.index"))
