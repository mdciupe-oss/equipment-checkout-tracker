"""Admin pages: the list of accounts, and what admins can do with them.

Admins create accounts (there is no Register page), reset passwords, change
a user's department, and deactivate or reactivate accounts. Every change is
recorded in the audit log, in the same transaction as the change itself.
"""
import sqlite3

from flask import (
    Blueprint, abort, flash, g, make_response, redirect, render_template, request, url_for,
)

from . import audit, auth, demo, items, passwords
from .auth import get_user, list_departments, require_admin_for_blueprint
from .db import get_db

bp = Blueprint("admin", __name__, url_prefix="/admin")
require_admin_for_blueprint(bp)


# --- Data access -----------------------------------------------------------

def list_users():
    return get_db().execute(
        "SELECT u.id, u.username, u.role, u.is_active, u.must_change_password,"
        " u.temp_password_expires_at, d.name AS department_name,"
        " (SELECT COUNT(*) FROM checkout c"
        "  WHERE c.borrower = u.username AND c.returned_at IS NULL) AS open_checkouts"
        " FROM user_account u JOIN department d ON d.id = u.department_id"
        " ORDER BY u.username COLLATE NOCASE"
    ).fetchall()


def open_checkouts_of(username):
    """Items still checked out to this person, earliest due first."""
    return get_db().execute(
        "SELECT i.name, i.asset_tag, d.name AS department_name, c.due_date"
        " FROM checkout c JOIN equipment_item i ON i.id = c.item_id"
        " JOIN department d ON d.id = i.department_id"
        " WHERE c.borrower = ? AND c.returned_at IS NULL"
        " ORDER BY c.due_date, i.name COLLATE NOCASE",
        (username,),
    ).fetchall()


def get_user_or_404(user_id):
    user = get_user(user_id)
    if user is None:
        abort(404)
    return user


def set_active(user_id, active):
    """Returns False, changing nothing, if the account was already like that."""
    return get_db().execute(
        "UPDATE user_account SET is_active = ? WHERE id = ? AND is_active = ?",
        (int(active), user_id, int(not active)),
    ).rowcount == 1


def change_department(user_id, old_id, new_id):
    """Returns False, changing nothing, if someone changed it meanwhile."""
    return get_db().execute(
        "UPDATE user_account SET department_id = ? WHERE id = ? AND department_id = ?",
        (new_id, user_id, old_id),
    ).rowcount == 1


def rename_account(user_id, old, new):
    """Returns False, changing nothing, if someone changed it meanwhile.
    Checkouts name their borrower by username, so they follow the account:
    the person can still return what they have. The caller commits."""
    db = get_db()
    if db.execute("UPDATE user_account SET username = ? WHERE id = ? AND username = ?",
                  (new, user_id, old)).rowcount != 1:
        return False
    db.execute("UPDATE checkout SET borrower = ? WHERE borrower = ?", (new, old))
    return True


def return_items_left_behind(username, new_department):
    """When someone moves: return what they have checked out from other
    departments, which they could no longer see or return. The caller commits.

    Items of the new department (possible in data from before borrowers came
    from the item's department) stay checked out. Returns the returned items.
    """
    return return_checkouts(username, f"moved to {new_department['name']}",
                            keep_department_id=new_department["id"])


def return_checkouts(username, reason, keep_department_id=None):
    """Return everything checked out to this person (except items of
    keep_department_id, if given). The caller commits. Each return is
    recorded, done by the admin for that person, with the reason.
    Returns the returned items, by name."""
    db = get_db()
    closed = db.execute(
        "UPDATE checkout SET returned_at = CURRENT_TIMESTAMP"
        " WHERE borrower = ? AND returned_at IS NULL"
        " AND item_id IN (SELECT id FROM equipment_item WHERE department_id IS NOT ?)"
        " RETURNING item_id",
        (username, keep_department_id),
    ).fetchall()
    returned = []
    for checkout in closed:
        if not items.change_status(checkout["item_id"], items.STATUS_CHECKED_OUT,
                                   items.STATUS_AVAILABLE):
            # An open checkout always has a checked-out item: undo everything.
            raise RuntimeError(f"item {checkout['item_id']} has an open checkout"
                               " but isn't checked out")
        audit.record(audit.RETURN, checkout["item_id"], audit.for_whom(username, username),
                     reason=reason)
        returned.append(items.get_item(checkout["item_id"]))
    return sorted(returned, key=lambda i: (i["name"].lower(), i["asset_tag"].lower()))


# --- Refusals (shared by the buttons and the actions) ----------------------

def reset_refusal(user):
    """Why this account's password can't be reset here, or None."""
    if user["id"] == g.user["id"]:
        return "Use Change password for your own account."
    if demo.is_protected(user):
        return demo.PROTECTED_MESSAGE
    if not user["is_active"]:
        return f"\"{user['username']}\" is inactive."
    return None


def deactivate_refusal(user):
    if user["id"] == g.user["id"]:
        return "You can't deactivate your own account."
    if demo.is_protected(user):
        return demo.PROTECTED_MESSAGE
    if not user["is_active"]:
        return f"\"{user['username']}\" is already inactive."
    return None


def rename_refusal(user):
    if user["id"] == g.user["id"]:
        return "You can't rename your own account."
    if demo.is_protected(user):
        return demo.PROTECTED_MESSAGE
    return None


def validate_username(username, user):
    """Error message for a new username of this account, or None."""
    if not username:
        return "Username is required."
    if len(username) > auth.MAX_USERNAME_LENGTH:
        return f"Username can be at most {auth.MAX_USERNAME_LENGTH} characters."
    other = auth.get_user_by_username(username)  # ignores capitals
    if other is not None and other["id"] != user["id"]:
        return f"Username \"{username}\" is already taken."
    return None


def reactivate_refusal(user):
    if user["is_active"]:
        return f"\"{user['username']}\" is already active."
    return None


def checkouts_warning(username, count):
    """The part of the Deactivate question about the items it returns."""
    if not count:
        return ""
    if count == 1:
        return " The item checked out to this account will be returned."
    return f" {count} items checked out to this account will be returned."


def returned_list(returned):
    """' Returned: Laptop (LIB-001), Camera (LIB-002).' or ''."""
    if not returned:
        return ""
    return " Returned: " + ", ".join(f"{i['name']} ({i['asset_tag']})" for i in returned) + "."


# --- Views -----------------------------------------------------------------

@bp.route("/users/")
def users():
    rows = [{**dict(u),
             "reset_refusal": reset_refusal(u),
             "deactivate_refusal": deactivate_refusal(u),
             "rename_refusal": rename_refusal(u),
             "checkouts_warning": checkouts_warning(u["username"], u["open_checkouts"]),
             "temp_expired": passwords.temporary_password_expired(u, auth.now())}
            for u in list_users()]
    return render_template("admin/users.html", users=rows)


def show_temporary_password(user, password, expires, created):
    """Shown on this page only: not stored, not put in a cookie, not cached."""
    response = make_response(render_template(
        "admin/temporary_password.html", user=user, password=password,
        expires=expires, created=created,
        # Back or refresh shows the Users page: the password is shown once.
        after_post_url=url_for("admin.users")))
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.route("/users/new", methods=["GET", "POST"])
def new_user():
    data = {"username": "", "department_id": ""}
    errors = {}
    if request.method == "POST":
        data = {key: request.form.get(key, "").strip() for key in data}
        errors = auth.validate_new_account(data)
        if not errors:
            db = get_db()
            try:
                with db:
                    user_id, password, expires = auth.create_account(
                        data["username"], int(data["department_id"]))
                    audit.record_account(audit.CREATE_ACCOUNT, user_id, role=auth.ROLE_USER,
                                         temporary_password_expires=f"{expires} UTC")
            except sqlite3.IntegrityError:
                # Someone created the same username at that very moment.
                if auth.get_user_by_username(data["username"]) is None:
                    raise
                errors["username"] = f"Username \"{data['username']}\" is already taken."
            else:
                return show_temporary_password(get_user(user_id), password, expires, created=True)

    return render_template(
        "admin/new_user.html", data=data, errors=errors, departments=list_departments(),
        max_length=auth.MAX_USERNAME_LENGTH,
    ), (400 if errors else 200)


@bp.route("/users/<int:user_id>/reset-password", methods=["POST"])
def reset_password(user_id):
    user = get_user_or_404(user_id)
    refusal = reset_refusal(user)
    if refusal:
        flash(refusal)
        return redirect(url_for("admin.users"))

    db = get_db()
    with db:
        password, expires = passwords.set_temporary_password(user_id, auth.now())
        audit.record_account(audit.RESET_PASSWORD, user_id,
                             temporary_password_expires=f"{expires} UTC")
    return show_temporary_password(user, password, expires, created=False)


@bp.route("/users/<int:user_id>/deactivate", methods=["POST"])
def deactivate(user_id):
    user = get_user_or_404(user_id)
    refusal = deactivate_refusal(user)
    if refusal:
        flash(refusal)
        return redirect(url_for("admin.users"))

    db = get_db()
    with db:  # the deactivation and the returns: all of it, or none of it
        if not set_active(user_id, False):
            db.rollback()
            flash(f"\"{user['username']}\" was just changed by someone else.")
            return redirect(url_for("admin.users"))
        returned = return_checkouts(user["username"], "account deactivated")
        audit.record_account(audit.DEACTIVATE_ACCOUNT, user_id,
                             **({"items_returned": len(returned)} if returned else {}))
    flash(f"Deactivated \"{user['username']}\"." + returned_list(returned))
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:user_id>/reactivate", methods=["POST"])
def reactivate(user_id):
    user = get_user_or_404(user_id)
    refusal = reactivate_refusal(user)
    if refusal:
        flash(refusal)
        return redirect(url_for("admin.users"))

    db = get_db()
    with db:
        if not set_active(user_id, True):
            db.rollback()
            flash(f"\"{user['username']}\" was just changed by someone else.")
            return redirect(url_for("admin.users"))
        audit.record_account(audit.REACTIVATE_ACCOUNT, user_id)
    flash(f"Reactivated \"{user['username']}\".")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:user_id>/rename", methods=["GET", "POST"])
def rename(user_id):
    user = get_user_or_404(user_id)
    refusal = rename_refusal(user)
    if refusal:
        flash(refusal)
        return redirect(url_for("admin.users"))

    username = user["username"]
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        if username == user["username"]:
            return redirect(url_for("admin.users"))  # nothing to change
        error = validate_username(username, user)
        if not error:
            db = get_db()
            try:
                with db:  # the account and its checkouts: all of it, or none of it
                    if not rename_account(user_id, user["username"], username):
                        db.rollback()
                        flash(f"\"{user['username']}\" was just changed by someone else. "
                              "Nothing was changed.")
                        return redirect(url_for("admin.users"))
                    audit.record_account(audit.RENAME_ACCOUNT, user_id,
                                         username=f"{user['username']} → {username}")
            except sqlite3.IntegrityError:
                # Someone took the same username at that very moment.
                if auth.get_user_by_username(username) is None:
                    raise
                error = f"Username \"{username}\" is already taken."
            else:
                flash(f"Renamed \"{user['username']}\" to \"{username}\".")
                return redirect(url_for("admin.users"))

    return render_template(
        "admin/rename.html", user=user, username=username, error=error,
        max_length=auth.MAX_USERNAME_LENGTH,
    ), (400 if error else 200)


@bp.route("/users/<int:user_id>/department", methods=["GET", "POST"])
def department(user_id):
    user = get_user_or_404(user_id)
    departments = list_departments()
    data = {"department_id": str(user["department_id"])}
    errors = {}

    if request.method == "POST":
        data = {"department_id": request.form.get("department_id", "").strip()}
        new = next((d for d in departments if str(d["id"]) == data["department_id"]), None)
        if new is None:
            errors["department_id"] = "Choose a department from the list."
        elif new["id"] == user["department_id"]:
            flash(f"\"{user['username']}\" is already in {new['name']}.")
            return redirect(url_for("admin.users"))
        else:
            db = get_db()
            with db:  # the move and the returns: all of it, or none of it
                if not change_department(user_id, user["department_id"], new["id"]):
                    db.rollback()
                    flash(f"\"{user['username']}\" was just changed by someone else. "
                          "Nothing was changed.")
                    return redirect(url_for("admin.users"))
                returned = return_items_left_behind(user["username"], new)
                audit.record_account(audit.CHANGE_DEPARTMENT, user_id,
                                     department=f"{user['department_name']} → {new['name']}",
                                     **({"items_returned": len(returned)} if returned else {}))
            flash(f"Moved \"{user['username']}\" from {user['department_name']} to {new['name']}."
                  + returned_list(returned))
            return redirect(url_for("admin.users"))

    return render_template(
        "admin/department.html", user=user, data=data, errors=errors, departments=departments,
        checkouts=open_checkouts_of(user["username"]),
    ), (400 if errors else 200)
