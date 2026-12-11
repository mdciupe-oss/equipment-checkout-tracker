# Equipment Checkout Tracker

A small internal web app a university office could use to keep track of shared equipment:
laptops, cameras, printers and the like. Staff check items out to colleagues with a due date,
check them back in, and see what's overdue. Each department manages its own equipment.

Built with Python, Flask, SQLite and pytest.

## Try the demo

**Demo link:** https://equipment-checkout-tracker.replit.app

The demo has two departments with sample equipment, a few checkouts (one of them overdue) and a
history in the audit log. Log in as either:

| Username | Password | |
|---|---|---|
| `demo-user` | `demo-user-pass` | a regular user in the Library department |
| `demo-admin` | `demo-admin-pass` | an admin: every department, plus the Users, Lists and Audit log pages |

These passwords are for the demo only. Everyone shares these two accounts, so their passwords
can't be changed or reset and they can't be deactivated. Everything else works as described below.
The demo starts again with fresh data, dated from that day, whenever the app restarts.

## Highlights

- **641 automated tests** (pytest). For the important rules, each test was confirmed to fail
  when its rule is deliberately broken.
- **Deployed on Replit:** a Reserved VM with secrets management, and demo data rebuilt
  automatically on every start.
- **Scripted operations:** command-line tools for admin accounts and password resets, and automatic
  database migrations with backups.
- **Audit log** that the database itself protects from changes.

## Features

**Home**

- After logging in: what is checked out to you, with overdue items flagged. Admins also see how
  many items are available, checked out and overdue.

**Equipment**

- Add and edit items: name, category, brand (optional), asset tag and condition.
  Asset tags are unique across all departments.
- Category is chosen from a list that always includes "Other"; brand from a separate list.
- Retire items that are no longer in use, and reactivate them later. Nothing is ever deleted.

**Checkout and return**

- Check an item out to a borrower from the item's department, with a due date up to 30 days ahead.
- An item that is already checked out, retired, or needs repair can't be checked out.
- While an item is checked out, only its condition can be changed, and it can't be retired.
- The Checked out page lists open checkouts, earliest due first, with overdue items flagged.
- After its due date, an overdue item is available to others again. Checking it out ends the old
  checkout automatically, and both steps are recorded.

**Accounts**

- There is no public registration. An admin creates each account with a temporary password,
  shown once; the user must choose their own at first login. Temporary passwords expire after 24 hours.
- Passwords are stored hashed. Users can change their own; changing or resetting a password
  logs that account out everywhere else.
- Users are logged out after 15 minutes of inactivity.

**Admin pages**

- Users: create and rename accounts, reset passwords, deactivate and reactivate accounts, change a user's
  department. Moving someone returns what they have checked out in their old department, so their
  colleagues there can use it again; the page lists those items first. Deactivating an account
  returns everything checked out to it.
- Lists: add, rename, deactivate and delete categories and brands; add, rename and delete
  departments. Renaming an entry updates every item that uses it.
- Audit log (see below).

**Safety in the browser**

- Every form is protected against cross-site request forgery.
- Pages aren't kept by the browser, so Back never shows equipment data after logging out,
  or a filled-in password after logging in. Back or refresh after a rejected form never asks
  to send it again.
- Leaving a form with unsaved changes asks first; Return, Retire, Reactivate, Deactivate and
  Delete ask for confirmation, naming what they act on.
- Buttons for actions that aren't allowed are greyed out, with the reason shown on hover.

The full list of agreed behaviour is in [ACCEPTANCE_CRITERIA.md](ACCEPTANCE_CRITERIA.md).

## Access rules

| | Regular user | Admin |
|---|---|---|
| See and change equipment | Own department only | Every department |
| Edit a retired item | No | Yes |
| Check out | Own department's items, to a borrower in that department | Any item, to a borrower in its department |
| Return an item | Only one checked out to them | Any item |
| Users and Lists pages, audit log | No | Yes |

- Each rule lives in one place in the code and is used both to grey out buttons and to refuse
  the request, so the page and the server can't disagree.
- Another department's item answers "Not Found", exactly like an item that doesn't exist, so
  users can't discover what other departments have.
- An admin can't deactivate their own account. "Other" can't be renamed, deactivated or deleted.
  A list entry or department that is in use is never deleted.
- The first admin is created from the command line (`create-admin`), since nobody can register.

## Audit log

Every change is recorded: adding, editing, retiring and reactivating items; checkouts, returns and
checkouts ended automatically; account changes and password resets; and every change to the lists.

- Each entry shows when, the action, the item (or account, or list entry), the user, the department,
  and details such as `condition: Good â†’ Needs repair` or `done by admin (dana), for alice`.
- An entry is saved in the same transaction as the change it describes: if one can't be saved,
  neither is.
- Entries can't be changed or deleted. The database itself refuses.
- Names are stored as they were at the time, so entries stay readable after renames.
- Passwords, including temporary ones, are never recorded.
- Only admins can read it, 50 entries a page, filtered by action, by item or list entry, or by
  user: what that person did and what was done to their account.

## Tests

641 automated tests, run with one command (see below). Besides the expected behaviour, they cover:

- **Refusals:** every rule is tested from both sides, including requests sent directly instead of
  through the page (another department's item, a missing CSRF token, an action behind a greyed-out button).
- **Two people at once:** what happens when something changes between loading a page and saving it.
- **Nothing half-done:** a change is never saved without its audit entry, and the other way round.
- **Database upgrades:** each migration runs on copies of older database layouts, keeps every
  existing value, and ends up with the same structure as a new database.

The tests use a temporary database and a test-only key, and never touch `instance/`.
Browser-side behaviour (confirmation windows, the unsaved-changes warning, idle logout) was also
checked by driving a headless browser.

## How I built it

I built this with [Claude Code](https://claude.com/claude-code), an AI coding assistant, acting as
product owner and tester: I decided what the app should do, and reviewed and tested everything it built.

- **Requirements first.** I wrote the acceptance criteria and kept them up to date as decisions
  changed, so the tests and the app always had a written target.
- **Explain, then build.** For each change, Claude Code explained what it would do and why before
  writing code. That is where most design decisions happened. For example, I wanted items returned
  automatically on their due date, because people queue for things like a printer. We settled on a
  middle ground: an overdue item becomes available to the next person, who takes it over in one step,
  while the original borrower can still return it until then.
- **Manual testing after every change.** I used each feature in the browser and reported what was
  wrong. That turned up real problems: another user could return an item they hadn't checked out,
  a reactivated item had no Check out button, and pressing Back after logging in showed the
  filled-in password. Each one was fixed with a test that would catch it again.
- **Reviewing the tests themselves.** For the important rules, Claude Code deliberately broke the rule
  in a scratch copy and confirmed a test failed. When one didn't, the test was strengthened.
- **Protecting real data.** Every database change is a numbered migration with an automatic backup,
  tested on copies of older database layouts. Before the latest ones reached my real database, they
  were rehearsed on a copy of it, so I could see exactly what would change.
- **Small commits.** I committed and pushed each finished feature myself, after testing it.

## Run it locally

You need Python 3.10 or later, with SQLite 3.35 or later (included in the official Python
installers since 3.10). It was developed and tested with Python 3.15. The commands below are for
Windows PowerShell; macOS and Linux equivalents follow each block.

### 1. Install

From the project folder:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

macOS / Linux: `python3 -m venv .venv` then `.venv/bin/python -m pip install -r requirements.txt`

### 2. Create a secret key

The app signs login sessions with a secret key, which is never stored in the code. Create
`instance/config.py` (git ignores the `instance` folder) with a random key:

```powershell
New-Item -ItemType Directory -Force instance | Out-Null
.\.venv\Scripts\python.exe -c "import secrets; print('SECRET_KEY = %r' % secrets.token_hex(32))" | Out-File -Encoding utf8 instance\config.py
```

macOS / Linux:
`mkdir -p instance && .venv/bin/python -c "import secrets; print('SECRET_KEY = %r' % secrets.token_hex(32))" > instance/config.py`

Alternatively, set the `TRACKER_SECRET_KEY` environment variable; it takes precedence over the
file. That is the way to go on a hosting service, using its secrets settings.

### 3. Create the first admin

```powershell
.\.venv\Scripts\python.exe -m flask --app tracker create-admin <username> --department "Library"
```

It prints a temporary password that works for 24 hours. The database starts with three
departments: Computer Science, Library and Facilities. Admins can add more on the Lists page.

### 4. Start the app

```powershell
.\.venv\Scripts\python.exe -m flask --app tracker run --debug
```

Open http://127.0.0.1:5000 and log in. The database (`instance/tracker.sqlite`) is created
automatically on first start.

### Other commands

```powershell
.\.venv\Scripts\python.exe -m flask --app tracker make-admin <username>      # make an existing account an admin
.\.venv\Scripts\python.exe -m flask --app tracker reset-password <username>  # e.g. an admin who forgot their password
```

Both are recorded in the audit log and take effect on that user's next click.

### Run the tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

macOS / Linux: `.venv/bin/python -m pytest`

## Project layout

```
tracker/
  __init__.py      app setup: configuration, security, error pages
  auth.py          log in and out, idle logout, passwords, command-line tools
  items.py         equipment, and the rule for who can see which department
  checkouts.py     check out, return, overdue items
  admin.py         Users page
  lists.py         categories, brands and departments
  audit.py         audit log: recording and the admin page
  demo.py          demo mode: sample data and the shared demo logins
  schema.sql       database structure for a new database
  migrations.py    numbered upgrades for databases made by older versions
  templates/       HTML pages
  static/          small scripts: confirmations, unsaved-changes warning, idle logout,
                   show password
tests/             pytest tests, one file per area
```

## Database upgrades

When the app starts, it brings an older database up to date automatically. It backs up the file
first (`instance/tracker.before-migration-N-â€¦.sqlite`) and makes each change in a single
transaction, so an upgrade either completes fully or changes nothing. Upgrades never delete data.

## Demo mode and hosting

Setting the environment variable `TRACKER_DEMO=1` turns on demo mode: the login page shows the
demo logins, and every start begins with fresh sample data, so the due dates never go stale.
Demo mode marks each database it fills, and only ever replaces a marked one. Any other database
(one with real accounts) is left exactly as it is, so demo mode can't overwrite real data.

The public demo runs on [Replit](https://replit.com), set up in [.replit](.replit): a Reserved VM
deployment runs the app under gunicorn with one worker process. The secret key is stored in
Replit's Secrets as `TRACKER_SECRET_KEY`.

## Status

Feature-complete for the current acceptance criteria.
