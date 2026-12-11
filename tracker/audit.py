from flask import Blueprint, g, render_template, request

from .auth import require_admin_for_blueprint
from .db import get_db

bp = Blueprint("audit", __name__, url_prefix="/audit")
require_admin_for_blueprint(bp)

ADD = "Add"
EDIT = "Edit"
RETIRE = "Retire"
REACTIVATE = "Reactivate"
CHECK_OUT = "Check out"
RETURN = "Return"
ENDED_AUTOMATICALLY = "Checkout ended automatically"
MAKE_ADMIN = "Make admin"
CHANGE_PASSWORD = "Change password"
RESET_PASSWORD = "Reset password"
CREATE_ACCOUNT = "Create account"
DEACTIVATE_ACCOUNT = "Deactivate account"
REACTIVATE_ACCOUNT = "Reactivate account"
CHANGE_DEPARTMENT = "Change department"
RENAME_ACCOUNT = "Rename account"
ADD_LIST_ENTRY = "Add list entry"
RENAME_LIST_ENTRY = "Rename list entry"
DEACTIVATE_LIST_ENTRY = "Deactivate list entry"
REACTIVATE_LIST_ENTRY = "Reactivate list entry"
DELETE_LIST_ENTRY = "Delete list entry"
ACTIONS = [ADD, EDIT, RETIRE, REACTIVATE, CHECK_OUT, RETURN, ENDED_AUTOMATICALLY,
           CREATE_ACCOUNT, MAKE_ADMIN, CHANGE_PASSWORD, RESET_PASSWORD,
           DEACTIVATE_ACCOUNT, REACTIVATE_ACCOUNT, CHANGE_DEPARTMENT, RENAME_ACCOUNT,
           ADD_LIST_ENTRY, RENAME_LIST_ENTRY, DEACTIVATE_LIST_ENTRY,
           REACTIVATE_LIST_ENTRY, DELETE_LIST_ENTRY]

COMMAND_LINE = "command line"  # shown as the user for commands run on the server
ALL_DEPARTMENTS = "All departments"  # the lists are shared by every department

PAGE_SIZE = 50


# --- Recording -------------------------------------------------------------

def _details(details, summary=None):
    parts = [summary] if summary else []
    parts += [f"{key.replace('_', ' ')}: {value}" for key, value in details.items()]
    return "; ".join(parts)


def for_whom(person, usually_done_by):
    """"for alice", or "done by admin (dana), for alice" when the current user
    acts in place of usually_done_by (the borrower, both when checking out
    and when returning)."""
    me = g.user["username"]
    if me == usually_done_by:
        return f"for {person}"
    who = f"admin ({me})" if g.user["role"] == "admin" else me
    return f"done by {who}, for {person}"


def _actor():
    """(user id, name) of whoever is acting: the logged-in user, or the
    command line, which has no user."""
    user = g.get("user")
    return (user["id"], user["username"]) if user else (None, COMMAND_LINE)


def record(action, item_id, summary=None, **details):
    """Add an entry about an item. The caller commits.

    Call it in the same transaction as the change itself, so that neither can
    be saved without the other. The summary, if any, comes first in the
    details, then the rest in the order given.
    """
    get_db().execute(
        "INSERT INTO audit_log (user_id, username, action, item_id,"
        " item_name, item_brand, asset_tag, department, details)"
        " SELECT ?, ?, ?, i.id, i.name, i.brand, i.asset_tag, d.name, ?"
        " FROM equipment_item i JOIN department d ON d.id = i.department_id"
        " WHERE i.id = ?",
        (*_actor(), action, _details(details, summary), item_id),
    )


def record_account(action, target_user_id, **details):
    """Add an entry about an account. The caller commits."""
    get_db().execute(
        "INSERT INTO audit_log (user_id, username, action,"
        " target_user_id, target_username, department, details)"
        " SELECT ?, ?, ?, u.id, u.username, d.name, ?"
        " FROM user_account u JOIN department d ON d.id = u.department_id"
        " WHERE u.id = ?",
        (*_actor(), action, _details(details), target_user_id),
    )


def record_list(action, entry, **details):
    """Add an entry about a category or brand, e.g. entry="Category: Laptop".
    The caller commits."""
    get_db().execute(
        "INSERT INTO audit_log (user_id, username, action, list_entry, department, details)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (*_actor(), action, entry, ALL_DEPARTMENTS, _details(details)),
    )


# --- Reading ---------------------------------------------------------------

def search(filters, page):
    """One page of entries, newest first, and whether there are older ones."""
    conditions, params = ["1 = 1"], []
    if filters["user"]:
        # What they did, and what was done to their account.
        conditions.append("(username = ? COLLATE NOCASE OR target_username = ? COLLATE NOCASE)")
        params += [filters["user"]] * 2
    if filters["action"]:
        conditions.append("action = ?")
        params.append(filters["action"])
    if filters["item"]:
        # instr, not LIKE: % and _ in the search text are ordinary characters.
        # The name as shown, with its brand: "Dell", "Latitude", "Dell Latitude".
        conditions.append(
            "(instr(lower(COALESCE(item_brand || ' ', '') || item_name), lower(?))"
            " OR instr(lower(asset_tag), lower(?))"
            " OR instr(lower(list_entry), lower(?)))")
        params += [filters["item"]] * 3
    rows = get_db().execute(
        f"SELECT * FROM audit_log WHERE {' AND '.join(conditions)}"
        " ORDER BY id DESC LIMIT ? OFFSET ?",
        [*params, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE],
    ).fetchall()
    return rows[:PAGE_SIZE], len(rows) > PAGE_SIZE


def usernames_in_log():
    """Everyone who did something, or whose account something was done to."""
    return [row["name"] for row in get_db().execute(
        "SELECT username AS name FROM audit_log"
        " UNION SELECT target_username FROM audit_log WHERE target_username IS NOT NULL"
        " ORDER BY name COLLATE NOCASE")]


# --- Views -----------------------------------------------------------------

@bp.route("/")
def index():
    filters = {key: request.args.get(key, "").strip() for key in ("user", "action", "item")}
    page = min(max(request.args.get("page", 1, type=int), 1), 1_000_000)
    entries, has_older = search(filters, page)
    return render_template(
        "audit/index.html", entries=entries, has_older=has_older, page=page,
        filters=filters, filtered=any(filters.values()),
        # Only the filters in use, for the Newer and Older links.
        active={key: value for key, value in filters.items() if value},
        usernames=usernames_in_log(), actions=ACTIONS,
    )
