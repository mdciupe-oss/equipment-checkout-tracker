"""Changing your own password, and temporary passwords made by a reset.

Passwords are only ever stored hashed. A temporary password is shown once,
to whoever made the reset, and is never stored or recorded as text.
"""
import secrets
from datetime import datetime, timezone

from flask import current_app, session
from werkzeug.security import generate_password_hash

from .db import get_db

# No 0/o, 1/l/i: easy to read out and type in.
TEMP_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def utc_text(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def utc_timestamp(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()


def new_temporary_password():
    """For example "k7mp-3xqa-r9tw": 12 random characters."""
    return "-".join("".join(secrets.choice(TEMP_ALPHABET) for _ in range(4)) for _ in range(3))


def temporary_password_expired(user, now):
    expires = user["temp_password_expires_at"]
    return bool(user["must_change_password"]) and expires is not None and now > utc_timestamp(expires)


def set_temporary_password(user_id, now):
    """Give the account a new temporary password. The caller commits.

    The user must choose their own password before doing anything else, and
    every session of the account ends. Returns (password, expiry as UTC text).
    """
    password = new_temporary_password()
    expires = utc_text(now + current_app.config["TEMP_PASSWORD_HOURS"] * 3600)
    get_db().execute(
        "UPDATE user_account SET password_hash = ?, must_change_password = 1,"
        " temp_password_expires_at = ?, session_version = session_version + 1"
        " WHERE id = ?",
        (generate_password_hash(password), expires, user_id),
    )
    return password, expires


def set_own_password(user_id, password):
    """Replace the password of the logged-in user. The caller commits.

    Every other session of the account ends; this one stays logged in.
    """
    version = get_db().execute(
        "UPDATE user_account SET password_hash = ?, must_change_password = 0,"
        " temp_password_expires_at = NULL, session_version = session_version + 1"
        " WHERE id = ? RETURNING session_version",
        (generate_password_hash(password), user_id),
    ).fetchone()[0]
    session["session_version"] = version
