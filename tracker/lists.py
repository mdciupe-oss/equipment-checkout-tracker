"""The category and brand lists: the choices on the item form, kept by admins.

Items store the entry's name. Renaming an entry renames it on its items too.
An entry that items use is never deleted, only deactivated: it stays on
those items but can't be chosen for others. "Other" (a category) can't be
renamed, deactivated or deleted, so there is always a category to choose.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import audit
from .auth import require_admin_for_blueprint
from .db import get_db

bp = Blueprint("lists", __name__, url_prefix="/admin/lists")
require_admin_for_blueprint(bp)

# Fixed names only: these are put into SQL, so they never come from a request.
KINDS = {
    "categories": {"table": "category", "column": "category",
                   "label": "Category", "plural": "Categories"},
    "brands": {"table": "brand", "column": "brand", "label": "Brand", "plural": "Brands"},
}
OTHER = "Other"
MAX_NAME_LENGTH = 40


def kind_or_404(kind):
    if kind not in KINDS:
        abort(404)
    return KINDS[kind]


# --- Data access -----------------------------------------------------------

def entries(kind):
    """Every entry with the number of items using it. "Other" comes last."""
    k = KINDS[kind]
    return get_db().execute(
        f"SELECT e.id, e.name, e.is_active,"
        f" (SELECT COUNT(*) FROM equipment_item i WHERE i.{k['column']} = e.name) AS item_count"
        f" FROM {k['table']} e ORDER BY e.name = ?, e.name COLLATE NOCASE",
        (OTHER,),
    ).fetchall()


def get_entry(kind, entry_id):
    k = KINDS[kind]
    return get_db().execute(
        f"SELECT e.id, e.name, e.is_active,"
        f" (SELECT COUNT(*) FROM equipment_item i WHERE i.{k['column']} = e.name) AS item_count"
        f" FROM {k['table']} e WHERE e.id = ?",
        (entry_id,),
    ).fetchone()


def find(kind, name):
    """The entry with this name, ignoring capitals, or None."""
    return get_db().execute(
        f"SELECT id, name, is_active FROM {KINDS[kind]['table']} WHERE name = ?", (name,)
    ).fetchone()


def choices(kind, current=None):
    """[(name, label)] for a dropdown: the active entries, plus the item's
    current entry if it has been deactivated, so the item can still be saved."""
    found = [(e["name"], e["name"]) for e in entries(kind) if e["is_active"]]
    if current and current not in [name for name, _ in found]:
        found.append((current, f"{current} (no longer in the list)"))
    return found


def resolve(kind, name, current=None):
    """The entry's name as stored, if name may be chosen: an active entry, or
    the item's current one (even if deactivated since). Otherwise None."""
    if current and name == current:
        return current
    entry = find(kind, name)
    return entry["name"] if entry and entry["is_active"] else None


# --- Rules (shared by the buttons and the actions) -------------------------

def is_protected(kind, entry):
    return kind == "categories" and entry["name"] == OTHER


def rename_refusal(kind, entry):
    if is_protected(kind, entry):
        return f"\"{OTHER}\" can't be renamed."
    return None


def deactivate_refusal(kind, entry):
    if is_protected(kind, entry):
        return f"\"{OTHER}\" is always available."
    if not entry["is_active"]:
        return f"\"{entry['name']}\" is already inactive."
    return None


def delete_refusal(kind, entry):
    if is_protected(kind, entry):
        return f"\"{OTHER}\" can't be deleted."
    if entry["item_count"]:
        used = "1 item" if entry["item_count"] == 1 else f"{entry['item_count']} items"
        return f"\"{entry['name']}\" is used by {used}. Deactivate it instead."
    return None


def validate_name(kind, name, exclude_id=None):
    """An error message for a new or changed entry name, or None."""
    if not name:
        return "Name is required."
    if len(name) > MAX_NAME_LENGTH:
        return f"Name can be at most {MAX_NAME_LENGTH} characters."
    existing = find(kind, name)
    if existing and existing["id"] != exclude_id:
        if not existing["is_active"]:
            return f"\"{existing['name']}\" is already in the list, but inactive. Reactivate it instead."
        return f"\"{existing['name']}\" is already in the list."
    return None


def label(kind, name):
    return f"{KINDS[kind]['label']}: {name}"


# --- Views -----------------------------------------------------------------

def render_index(errors=None, typed=None, status=200):
    sections = []
    for kind, k in KINDS.items():
        rows = [{**dict(e),
                 "rename_refusal": rename_refusal(kind, e),
                 "deactivate_refusal": deactivate_refusal(kind, e),
                 "delete_refusal": delete_refusal(kind, e)}
                for e in entries(kind)]
        sections.append({"kind": kind, **k, "entries": rows,
                         "error": (errors or {}).get(kind), "typed": (typed or {}).get(kind, "")})
    departments = [{**dict(d), "delete_refusal": department_delete_refusal(d)}
                   for d in departments_with_counts()]
    return render_template("lists/index.html", sections=sections, departments=departments,
                           department_error=(errors or {}).get("departments"),
                           department_typed=(typed or {}).get("departments", ""),
                           max_length=MAX_NAME_LENGTH,
                           # The Add forms send to addresses that only take forms.
                           after_post_url=url_for("lists.index")), status


def items_note(count):
    """For the rename page: who will see the new name."""
    return f"{count} item{'s' if count != 1 else ''} will show the new name." if count else None


@bp.route("/")
def index():
    return render_index()


@bp.route("/<kind>/add", methods=["POST"])
def add(kind):
    k = kind_or_404(kind)
    name = request.form.get("name", "").strip()
    error = validate_name(kind, name)
    if error:
        return render_index({kind: error}, {kind: name}, 400)
    db = get_db()
    with db:
        db.execute(f"INSERT INTO {k['table']} (name) VALUES (?)", (name,))
        audit.record_list(audit.ADD_LIST_ENTRY, label(kind, name))
    flash(f"Added \"{name}\" to {k['plural'].lower()}.")
    return redirect(url_for("lists.index"))


def entry_or_404(kind, entry_id):
    entry = get_entry(kind, entry_id)
    if entry is None:
        abort(404)
    return entry


@bp.route("/<kind>/<int:entry_id>/rename", methods=["GET", "POST"])
def rename(kind, entry_id):
    k = kind_or_404(kind)
    entry = entry_or_404(kind, entry_id)
    refusal = rename_refusal(kind, entry)
    if refusal:
        flash(refusal)
        return redirect(url_for("lists.index"))

    name, error = entry["name"], None
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        error = validate_name(kind, name, exclude_id=entry_id)
        if not error and name == entry["name"]:
            flash(f"\"{name}\" was not changed.")
            return redirect(url_for("lists.index"))
        if not error:
            db = get_db()
            with db:
                renamed = db.execute(
                    f"UPDATE {k['table']} SET name = ? WHERE id = ? AND name = ?",
                    (name, entry_id, entry["name"])).rowcount == 1
                if not renamed:
                    db.rollback()
                    flash(f"\"{entry['name']}\" was just changed by someone else. Nothing was changed.")
                    return redirect(url_for("lists.index"))
                updated = db.execute(
                    f"UPDATE equipment_item SET {k['column']} = ? WHERE {k['column']} = ?",
                    (name, entry["name"])).rowcount
                audit.record_list(audit.RENAME_LIST_ENTRY, label(kind, name),
                                  name=f"{entry['name']} → {name}",
                                  **({"items_updated": updated} if updated else {}))
            flash(f"Renamed \"{entry['name']}\" to \"{name}\""
                  + (f" on {updated} item{'s' if updated != 1 else ''}." if updated else "."))
            return redirect(url_for("lists.index"))

    return render_template("lists/rename.html", what=k["label"].lower(), entry=entry, name=name,
                           note=items_note(entry["item_count"]), error=error,
                           max_length=MAX_NAME_LENGTH), (400 if error else 200)


def set_active(kind, entry, active):
    k = KINDS[kind]
    db = get_db()
    with db:
        changed = db.execute(
            f"UPDATE {k['table']} SET is_active = ? WHERE id = ? AND is_active = ?",
            (int(active), entry["id"], int(not active))).rowcount == 1
        if changed:
            action = audit.REACTIVATE_LIST_ENTRY if active else audit.DEACTIVATE_LIST_ENTRY
            audit.record_list(action, label(kind, entry["name"]),
                              **({"used_by_items": entry["item_count"]} if entry["item_count"] and not active else {}))
    return changed


@bp.route("/<kind>/<int:entry_id>/deactivate", methods=["POST"])
def deactivate(kind, entry_id):
    kind_or_404(kind)
    entry = entry_or_404(kind, entry_id)
    refusal = deactivate_refusal(kind, entry)
    if refusal:
        flash(refusal)
    elif set_active(kind, entry, False):
        flash(f"Deactivated \"{entry['name']}\".")
    else:
        flash(f"\"{entry['name']}\" was just changed by someone else.")
    return redirect(url_for("lists.index"))


@bp.route("/<kind>/<int:entry_id>/reactivate", methods=["POST"])
def reactivate(kind, entry_id):
    kind_or_404(kind)
    entry = entry_or_404(kind, entry_id)
    if entry["is_active"]:
        flash(f"\"{entry['name']}\" is already active.")
    elif set_active(kind, entry, True):
        flash(f"Reactivated \"{entry['name']}\".")
    else:
        flash(f"\"{entry['name']}\" was just changed by someone else.")
    return redirect(url_for("lists.index"))


@bp.route("/<kind>/<int:entry_id>/delete", methods=["POST"])
def delete(kind, entry_id):
    k = kind_or_404(kind)
    entry = entry_or_404(kind, entry_id)
    refusal = delete_refusal(kind, entry)
    if refusal:
        flash(refusal)
        return redirect(url_for("lists.index"))
    db = get_db()
    with db:
        # Only while no item uses it: checked again here, in the same statement.
        deleted = db.execute(
            f"DELETE FROM {k['table']} WHERE id = ? AND NOT EXISTS"
            f" (SELECT 1 FROM equipment_item WHERE {k['column']} = {k['table']}.name)",
            (entry_id,)).rowcount == 1
        if deleted:
            audit.record_list(audit.DELETE_LIST_ENTRY, label(kind, entry["name"]))
    if deleted:
        flash(f"Deleted \"{entry['name']}\".")
    else:
        flash(f"\"{entry['name']}\" was just changed or used by someone else, so it was not deleted.")
    return redirect(url_for("lists.index"))


# --- Departments --------------------------------------------------------------
# Accounts and items refer to a department by its id, so a rename shows
# everywhere at once. A department with accounts or items can't be deleted.
# These routes are matched before the /<kind>/... ones above.

def departments_with_counts():
    return get_db().execute(
        "SELECT d.id, d.name,"
        " (SELECT COUNT(*) FROM user_account u WHERE u.department_id = d.id) AS account_count,"
        " (SELECT COUNT(*) FROM equipment_item i WHERE i.department_id = d.id) AS item_count"
        " FROM department d ORDER BY d.name COLLATE NOCASE"
    ).fetchall()


def get_department(department_id):
    return next((d for d in departments_with_counts() if d["id"] == department_id), None)


def department_or_404(department_id):
    department = get_department(department_id)
    if department is None:
        abort(404)
    return department


def counted(count, word):
    return f"{count} {word}{'s' if count != 1 else ''}"


def department_delete_refusal(department):
    uses = [counted(n, word) for n, word in ((department["account_count"], "account"),
                                             (department["item_count"], "item")) if n]
    if uses:
        return f"\"{department['name']}\" has {' and '.join(uses)}."
    return None


def validate_department_name(name, exclude_id=None):
    if not name:
        return "Name is required."
    if len(name) > MAX_NAME_LENGTH:
        return f"Name can be at most {MAX_NAME_LENGTH} characters."
    existing = get_db().execute("SELECT id, name FROM department WHERE name = ?", (name,)).fetchone()
    if existing and existing["id"] != exclude_id:
        return f"\"{existing['name']}\" is already a department."
    return None


@bp.route("/departments/add", methods=["POST"])
def add_department():
    name = request.form.get("name", "").strip()
    error = validate_department_name(name)
    if error:
        return render_index({"departments": error}, {"departments": name}, 400)
    db = get_db()
    with db:
        db.execute("INSERT INTO department (name) VALUES (?)", (name,))
        audit.record_list(audit.ADD_LIST_ENTRY, f"Department: {name}")
    flash(f"Added the department \"{name}\".")
    return redirect(url_for("lists.index"))


@bp.route("/departments/<int:department_id>/rename", methods=["GET", "POST"])
def rename_department(department_id):
    department = department_or_404(department_id)
    name, error = department["name"], None
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        error = validate_department_name(name, exclude_id=department_id)
        if not error and name == department["name"]:
            flash(f"\"{name}\" was not changed.")
            return redirect(url_for("lists.index"))
        if not error:
            db = get_db()
            with db:
                renamed = db.execute("UPDATE department SET name = ? WHERE id = ? AND name = ?",
                                     (name, department_id, department["name"])).rowcount == 1
                if renamed:
                    audit.record_list(audit.RENAME_LIST_ENTRY, f"Department: {name}",
                                      name=f"{department['name']} → {name}")
            if renamed:
                flash(f"Renamed the department \"{department['name']}\" to \"{name}\".")
            else:
                flash(f"\"{department['name']}\" was just changed by someone else. Nothing was changed.")
            return redirect(url_for("lists.index"))

    uses = [counted(n, word) for n, word in ((department["account_count"], "account"),
                                             (department["item_count"], "item")) if n]
    note = f"Its {' and '.join(uses)} will show the new name." if uses else None
    return render_template("lists/rename.html", what="department", entry=department, name=name,
                           note=note, error=error, max_length=MAX_NAME_LENGTH), (400 if error else 200)


@bp.route("/departments/<int:department_id>/delete", methods=["POST"])
def delete_department(department_id):
    department = department_or_404(department_id)
    refusal = department_delete_refusal(department)
    if refusal:
        flash(refusal + " It can't be deleted.")
        return redirect(url_for("lists.index"))
    db = get_db()
    with db:
        # Checked again in the same statement, in case someone was added meanwhile.
        deleted = db.execute(
            "DELETE FROM department WHERE id = ?"
            " AND NOT EXISTS (SELECT 1 FROM user_account WHERE department_id = department.id)"
            " AND NOT EXISTS (SELECT 1 FROM equipment_item WHERE department_id = department.id)",
            (department_id,)).rowcount == 1
        if deleted:
            audit.record_list(audit.DELETE_LIST_ENTRY, f"Department: {department['name']}")
    if deleted:
        flash(f"Deleted the department \"{department['name']}\".")
    else:
        flash(f"\"{department['name']}\" was just given an account or item, so it was not deleted.")
    return redirect(url_for("lists.index"))
