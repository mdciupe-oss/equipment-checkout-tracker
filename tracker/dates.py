from datetime import date


def today():
    """The server's current date. One place, so tests can set it."""
    return date.today()


def is_overdue(due_date):
    """due_date is text (YYYY-MM-DD). Due today is not overdue."""
    return date.fromisoformat(due_date) < today()
