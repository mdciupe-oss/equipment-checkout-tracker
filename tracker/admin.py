"""Admin pages. For now: the list of accounts, with password reset."""
from flask import (
    Blueprint, abort, flash, g, make_response, redirect, render_template, url_for,
)

from . import audit, auth, passwords
from .auth import get_user, require_admin_for_blueprint
from .db import get_db

bp = Blueprint("admin", __name__, url_prefix="/admin")
require_admin_for_blueprint(bp)


def list_users():
    return get_db().execute(
        "SELECT u.id, u.username, u.role, u.is_active, u.must_change_password,"
        " u.temp_password_expires_at, d.name AS department_name"
        " FROM user_account u JOIN department d ON d.id = u.department_id"
        " ORDER BY u.username COLLATE NOCASE"
    ).fetchall()


def reset_refusal(user):
    """Why this account's password can't be reset here, or None."""
    if user["id"] == g.user["id"]:
        return "Use Change password for your own account."
    if not user["is_active"]:
        return f"\"{user['username']}\" is inactive."
    return None


@bp.route("/users/")
def users():
    rows = [{**dict(u), "reset_refusal": reset_refusal(u),
             "temp_expired": passwords.temporary_password_expired(u, auth.now())}
            for u in list_users()]
    return render_template("admin/users.html", users=rows)


@bp.route("/users/<int:user_id>/reset-password", methods=["POST"])
def reset_password(user_id):
    user = get_user(user_id)
    if user is None:
        abort(404)
    refusal = reset_refusal(user)
    if refusal:
        flash(refusal)
        return redirect(url_for("admin.users"))

    db = get_db()
    with db:
        password, expires = passwords.set_temporary_password(user_id, auth.now())
        audit.record_account(audit.RESET_PASSWORD, user_id,
                             temporary_password_expires=f"{expires} UTC")
    # Shown on this page only: not stored, not put in a cookie, not cached.
    response = make_response(render_template(
        "admin/reset_done.html", user=user, password=password, expires=expires))
    response.headers["Cache-Control"] = "no-store"
    return response
