import getpass
import time

import click
from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash

from . import passwords
from .db import get_db

# cli_group=None: commands are "flask make-admin", not "flask auth make-admin".
bp = Blueprint("auth", __name__, url_prefix="/auth", cli_group=None)

ROLE_USER = "user"
ROLE_ADMIN = "admin"
ROLES = [ROLE_USER, ROLE_ADMIN]

MIN_PASSWORD_LENGTH = 8
MAX_USERNAME_LENGTH = 40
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
        " u.must_change_password, u.temp_password_expires_at, u.session_version,"
        " d.name AS department_name"
        " FROM user_account u JOIN department d ON d.id = u.department_id"
        " WHERE u.id = ?",
        (user_id,),
    ).fetchone()


def list_active_users(department_id):
    """The active accounts of one department: who may borrow its items."""
    return get_db().execute(
        "SELECT id, username FROM user_account"
        " WHERE is_active = 1 AND department_id = ? ORDER BY username COLLATE NOCASE",
        (department_id,),
    ).fetchall()


def get_department_by_name(name):
    return get_db().execute(
        "SELECT id, name FROM department WHERE name = ?", (name,)  # NOCASE column
    ).fetchone()


def create_account(username, department_id, role=ROLE_USER):
    """A new account with a temporary password. The caller commits.

    Accounts are only made by an admin (or the create-admin command): the
    new user must choose their own password when they first log in.
    Returns (user id, temporary password, its expiry as UTC text).
    """
    user_id = get_db().execute(
        "INSERT INTO user_account (username, password_hash, department_id, role)"
        " VALUES (?, '', ?, ?)",  # the hash is set straight away, below
        (username, department_id, role),
    ).lastrowid
    password, expires = passwords.set_temporary_password(user_id, now())
    return user_id, password, expires


def validate_new_account(data):
    """{field: error message} for a new account's username and department_id."""
    errors = {}
    if not data["username"]:
        errors["username"] = "Username is required."
    elif len(data["username"]) > MAX_USERNAME_LENGTH:
        errors["username"] = f"Username can be at most {MAX_USERNAME_LENGTH} characters."
    elif get_user_by_username(data["username"]) is not None:
        errors["username"] = f"Username \"{data['username']}\" is already taken."
    if data["department_id"] not in [str(d["id"]) for d in list_departments()]:
        errors["department_id"] = "Choose a department from the list."
    return errors


# --- Command line ----------------------------------------------------------

@bp.cli.command("create-admin")
@click.argument("username")
@click.option("--department", required=True, help='The department\'s name, e.g. "Library".')
def create_admin(username, department):
    """Create an admin account, e.g. the very first one, with a temporary password."""
    username = username.strip()
    found = get_department_by_name(department.strip())
    data = {"username": username, "department_id": str(found["id"]) if found else ""}
    errors = validate_new_account(data)
    if "department_id" in errors:
        names = ", ".join(f'"{d["name"]}"' for d in list_departments())
        raise click.ClickException(f"There is no department named \"{department}\". Choose one of: {names}.")
    if errors:
        raise click.ClickException(errors["username"])

    from . import audit  # here: audit imports this module

    db = get_db()
    with db:
        user_id, password, expires = create_account(username, found["id"], ROLE_ADMIN)
        audit.record_account(audit.CREATE_ACCOUNT, user_id, run_as=computer_account(),
                             role=ROLE_ADMIN, temporary_password_expires=f"{expires} UTC")
    click.echo(f"Created admin \"{username}\" ({found['name']}).")
    click.echo(f"Temporary password: {password}")
    click.echo(f"It works until {expires} UTC. They must choose a new password when they log in.")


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


@bp.cli.command("reset-password")
@click.argument("username")
def reset_password_command(username):
    """Give an active account a temporary password, e.g. an admin who forgot theirs."""
    user = get_user_by_username(username.strip())
    if user is None:
        raise click.ClickException(f"There is no account named \"{username}\".")
    if not user["is_active"]:
        raise click.ClickException(f"The account \"{user['username']}\" is inactive.")

    from . import audit  # here: audit imports this module

    db = get_db()
    with db:
        password, expires = passwords.set_temporary_password(user["id"], now())
        audit.record_account(audit.RESET_PASSWORD, user["id"], run_as=computer_account(),
                             temporary_password_expires=f"{expires} UTC")
    click.echo(f"Temporary password for \"{user['username']}\": {password}")
    click.echo(f"It works until {expires} UTC. They must choose a new password when they log in.")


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
    if session.get("session_version", 0) != user["session_version"]:
        # The password was changed or reset since this session started.
        session.clear()
        flash("You were logged out because the password of this account was changed.")
        return

    g.user = user
    if idle_seconds >= ACTIVITY_RECORDED_EVERY:
        session["last_active"] = now()


# While a new password is required, only these can be used.
ALLOWED_BEFORE_NEW_PASSWORD = {"auth.change_password", "auth.logout", "auth.ping", "static"}


@bp.before_app_request
def require_new_password():
    """After a reset, the user must choose a password before anything else."""
    if (g.user is not None and g.user["must_change_password"]
            and request.endpoint not in ALLOWED_BEFORE_NEW_PASSWORD):
        return redirect(url_for("auth.change_password"))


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


# --- Views -----------------------------------------------------------------
# There is no Register page: only admins create accounts (see admin.py).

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
        elif passwords.temporary_password_expired(user, now()):
            error = "This temporary password has expired. Ask an admin for a new one."
        else:
            session.clear()
            session["user_id"] = user["id"]
            session["last_active"] = now()
            session["session_version"] = user["session_version"]
            if user["must_change_password"]:
                return redirect(url_for("auth.change_password"))
            return redirect(next_url if is_safe_next(next_url) else url_for("items.index"))

    # The username is not filled in again: we don't say which part was wrong.
    return render_template(
        "auth/login.html", error=error, next_url=next_url
    ), (401 if error else 200)


def validate_password_change(data, password_hash):
    errors = {}
    if not check_password_hash(password_hash, data["current_password"]):
        errors["current_password"] = "Current password is incorrect."
    if len(data["new_password"]) < MIN_PASSWORD_LENGTH:
        errors["new_password"] = f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    elif data["new_password"] != data["confirm_password"]:
        errors["confirm_password"] = "Passwords do not match."
    elif data["new_password"] == data["current_password"]:
        errors["new_password"] = "The new password must be different from the current one."
    return errors


@bp.route("/password", methods=["GET", "POST"])
def change_password():
    if g.user is None:
        return redirect_to_login()

    from . import demo  # here: demo imports audit, which imports this module

    if demo.is_protected(g.user):
        # Shown instead of the form; a form sent directly is refused too.
        return render_template(
            "auth/password.html", demo_refusal=demo.PROTECTED_MESSAGE, errors={},
            min_length=MIN_PASSWORD_LENGTH, required=False,
        ), (403 if request.method == "POST" else 200)

    errors = {}
    if request.method == "POST":
        # Passwords are not stripped: spaces may be part of them.
        data = {key: request.form.get(key, "")
                for key in ("current_password", "new_password", "confirm_password")}
        stored = get_user_by_username(g.user["username"])
        errors = validate_password_change(data, stored["password_hash"])
        if not errors:
            from . import audit  # here: audit imports this module

            db = get_db()
            with db:
                passwords.set_own_password(g.user["id"], data["new_password"])
                audit.record_account(audit.CHANGE_PASSWORD, g.user["id"],
                                     **({"after": "reset"} if g.user["must_change_password"] else {}))
            flash("Your password was changed. Anywhere else you were logged in, "
                  "you have been logged out.")
            return redirect(url_for("items.index"))

    return render_template(
        "auth/password.html", errors=errors, min_length=MIN_PASSWORD_LENGTH,
        required=bool(g.user["must_change_password"]),
    ), (400 if errors else 200)


@bp.after_app_request
def dont_store_pages(response):
    """Browsers must not keep copies of pages, so Back always shows the page
    as it is now: no filled-in password forms, no "Log in" while logged in,
    and no equipment data after logging out on a shared computer.
    Scripts and styles may still be stored."""
    if response.mimetype == "text/html":
        response.headers["Cache-Control"] = "no-store"
    return response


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
