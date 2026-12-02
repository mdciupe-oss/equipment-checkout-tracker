import getpass
import sqlite3
import time

import click
from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db

# cli_group=None: commands are "flask make-admin", not "flask auth make-admin".
bp = Blueprint("auth", __name__, url_prefix="/auth", cli_group=None)

ROLE_USER = "user"
ROLE_ADMIN = "admin"
ROLES = [ROLE_USER, ROLE_ADMIN]

MIN_PASSWORD_LENGTH = 8
LOGIN_FAILED_MESSAGE = "Incorrect username or password."


# --- Data access -----------------------------------------------------------

def list_departments():
    return get_db().execute(
        "SELECT id, name FROM department ORDER BY name COLLATE NOCASE"
    ).fetchall()


def get_user_by_username(username):
    return get_db().execute(
        "SELECT * FROM user_account WHERE username = ?", (username,)
    ).fetchone()


def get_user(user_id):
    return get_db().execute(
        "SELECT u.id, u.username, u.department_id, u.role, u.is_active,"
        " d.name AS department_name"
        " FROM user_account u JOIN department d ON d.id = u.department_id"
        " WHERE u.id = ?",
        (user_id,),
    ).fetchone()


def list_active_users():
    return get_db().execute(
        "SELECT u.id, u.username, d.name AS department_name"
        " FROM user_account u JOIN department d ON d.id = u.department_id"
        " WHERE u.is_active = 1 ORDER BY u.username COLLATE NOCASE"
    ).fetchall()


def create_user(username, password, department_id):
    db = get_db()
    db.execute(
        "INSERT INTO user_account (username, password_hash, department_id)"
        " VALUES (?, ?, ?)",
        (username, generate_password_hash(password), department_id),
    )
    db.commit()


# --- Command line ----------------------------------------------------------

@bp.cli.command("make-admin")
@click.argument("username")
def make_admin(username):
    """Give an existing, active account the admin role."""
    user = get_user_by_username(username.strip())
    if user is None:
        raise click.ClickException(f"There is no account named \"{username}\".")
    if not user["is_active"]:
        raise click.ClickException(f"The account \"{user['username']}\" is inactive.")
    if user["role"] == ROLE_ADMIN:
        click.echo(f"\"{user['username']}\" is already an admin.")
        return

    from . import audit  # here: audit imports this module

    db = get_db()
    with db:
        db.execute("UPDATE user_account SET role = ? WHERE id = ?", (ROLE_ADMIN, user["id"]))
        audit.record_account(audit.MAKE_ADMIN, user["id"], run_as=computer_account())
    click.echo(f"\"{user['username']}\" is now an admin.")


def computer_account():
    """The account the command was run under, for the audit log."""
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


# --- Login state -----------------------------------------------------------

def now():
    """Seconds since 1970. One place, so tests can set it."""
    return time.time()


# Don't rewrite the cookie for every request when someone clicks quickly.
ACTIVITY_RECORDED_EVERY = 5  # seconds


@bp.before_app_request
def load_logged_in_user():
    """Make the current user (or None) available as g.user on every request."""
    g.user = None
    user_id = session.get("user_id")
    if user_id is None or request.endpoint == "static":
        return

    minutes = current_app.config["IDLE_LOGOUT_MINUTES"]
    idle_seconds = now() - session.get("last_active", 0)
    if idle_seconds > minutes * 60:
        session.clear()
        flash(f"You were logged out after {minutes} minutes of inactivity. "
              "Please log in again.")
        return

    user = get_user(user_id)
    if user is None or not user["is_active"]:
        # Account was deactivated after logging in: end the session.
        session.clear()
        return

    g.user = user
    if idle_seconds >= ACTIVITY_RECORDED_EVERY:
        session["last_active"] = now()


PROTECTED_BLUEPRINTS = set()


def require_login_for_blueprint(blueprint):
    """Protect every route of a blueprint, including ones added later."""
    PROTECTED_BLUEPRINTS.add(blueprint.name)

    @blueprint.before_request
    def check_login():
        if g.user is None:
            return redirect_to_login()


def require_admin_for_blueprint(blueprint):
    """Like require_login_for_blueprint, and refuse anyone who isn't an admin."""
    require_login_for_blueprint(blueprint)

    @blueprint.before_request
    def check_admin():
        if g.user["role"] != ROLE_ADMIN:
            abort(403)


def redirect_to_login():
    """Login returns the visitor to the page they asked for, if it is a page
    (Retire or Return, for example, are actions that can't be opened)."""
    is_page = "GET" in request.url_rule.methods
    return redirect(url_for(
        "auth.login", next=request.full_path.rstrip("?") if is_page else None))


def is_safe_next(target):
    """Only allow redirects to paths on this site (blocks //evil.com etc.)."""
    return (
        bool(target)
        and target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
    )


# --- Validation ------------------------------------------------------------

def validate_registration(data):
    errors = {}
    if not data["username"]:
        errors["username"] = "Username is required."
    elif get_user_by_username(data["username"]) is not None:
        errors["username"] = f"Username \"{data['username']}\" is already taken."

    if len(data["password"]) < MIN_PASSWORD_LENGTH:
        errors["password"] = f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    elif data["password"] != data["confirm_password"]:
        errors["confirm_password"] = "Passwords do not match."

    if data["department_id"] not in [str(d["id"]) for d in list_departments()]:
        errors["department_id"] = "Choose a department from the list."
    return errors


# --- Views -----------------------------------------------------------------

@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user is not None:
        return redirect(url_for("items.index"))

    data = {"username": "", "department_id": ""}
    errors = {}

    if request.method == "POST":
        data = {
            "username": request.form.get("username", "").strip(),
            # Passwords are not stripped: spaces may be part of them.
            "password": request.form.get("password", ""),
            "confirm_password": request.form.get("confirm_password", ""),
            "department_id": request.form.get("department_id", "").strip(),
        }
        errors = validate_registration(data)
        if not errors:
            try:
                create_user(data["username"], data["password"], int(data["department_id"]))
            except sqlite3.IntegrityError:
                errors["username"] = f"Username \"{data['username']}\" is already taken."
            else:
                flash("Account created. Please log in.")
                return redirect(url_for("auth.login"))

    return render_template(
        "auth/register.html",
        data=data,
        errors=errors,
        departments=list_departments(),
        min_length=MIN_PASSWORD_LENGTH,
    ), (400 if errors else 200)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("items.index"))

    next_url = request.values.get("next", "")
    error = None

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = get_user_by_username(username)

        if user is None or not check_password_hash(user["password_hash"], password):
            error = LOGIN_FAILED_MESSAGE
        elif not user["is_active"]:
            error = "This account is inactive. Contact an administrator."
        else:
            session.clear()
            session["user_id"] = user["id"]
            session["last_active"] = now()
            return redirect(next_url if is_safe_next(next_url) else url_for("items.index"))

    # The username is not filled in again: we don't say which part was wrong.
    return render_template(
        "auth/login.html", error=error, next_url=next_url
    ), (401 if error else 200)


@bp.route("/ping")
def ping():
    """Called by idle_logout.js while someone is typing or moving the mouse.
    Like any request, it counts as activity (see load_logged_in_user)."""
    return "", (204 if g.user is not None else 401)


@bp.route("/logout", methods=["POST"])
def logout():
    # Works without a CSRF token (see create_app). A request without a login
    # must leave the session alone: a form on another site arrives without the
    # cookie, and replacing the cookie here would log the person out.
    if g.user is not None:
        session.clear()
        flash("You have been logged out.")
    return redirect(url_for("home"))
