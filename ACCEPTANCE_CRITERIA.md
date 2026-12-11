[ ] A visitor who is not logged in cannot see or change any equipment or checkout.
[ ] A user can log in and log out. Only an admin can create accounts. Passwords are stored hashed, never as plain text.
[ ] A regular user sees only their own department's equipment and checkouts; an admin sees every department's.
[ ] Adding an item with a missing name, a duplicate asset tag, or no category chosen is rejected with a clear message. A name can be up to 60 characters and an asset tag up to 20.
[ ] Checking out an item marks it unavailable and records the borrower and due date.
[ ] A retired item can be reactivated, and it becomes available again.
[ ] Leaving the add or edit form with unsaved changes shows a warning first.
[ ] A due date in the past is rejected at checkout.
[ ] Checking an item back in makes it available again.
[ ] The overview page lists checked-out items, and overdue items are flagged correctly.
[ ] All automated tests pass with one command (pytest).
[ ] The app runs at a public Replit link, and the README explains how to run it locally.
[ ] Every add, edit, retire, reactivate, checkout, and return is recorded with the user, the action, the item, and the time.
[ ] Only an admin can view the audit log.
[ ] An admin can deactivate a user; a deactivated user cannot log in. Items checked out to that user are returned automatically, and each return is recorded in the audit log.
[ ] An admin can change a user’s department; items checked out to them in their old department are returned automatically, and each return is recorded in the audit log.
[ ] An admin can view equipment in every department, including retired items, and edit or reactivate it.
[ ] An item that's already checked out, retired, or needs repair cannot be checked out.
[ ] A user can change their own password after entering the current one.
[ ] An admin can reset a user's password; the user must choose a new one at the next login.
[ ] Category is required and chosen from a list that includes "Other"; Brand is optional and chosen from a list.
[ ] Only an admin can add, rename, or deactivate categories and brands; an entry in use is never deleted.
[ ] A logged-in user who opens the login page is taken to the Home page.
[ ] After logging out, the browser's Back button never shows a page with equipment data; pages are not stored by the browser.
[ ] After logging in, pressing Back never shows a filled-in username or password.
[ ] Log out works even from a page that was open for a long time.
[ ] The borrower is chosen from the active accounts in the item's department; the due date can't be more than 30 days ahead.
[ ] Only the borrower or an admin can return an item.
[ ] While an item is checked out, only its condition can be changed, and it cannot be retired.
[ ] After the due date, an item is flagged overdue and anyone in the department can check it out; the old checkout is recorded as ended automatically.
[ ] Return, retire, and reactivate ask for confirmation, naming the item and asset tag.
[ ] A user is logged out automatically after 15 minutes of inactivity.
[ ] A temporary password from a reset stops working after 24 hours.
[ ] A new account gets a temporary password, shown once to the admin; the user must choose their own at first login. The first admin is created with the create-admin command.
[ ] Creating, deactivating, and reactivating an account and changing its department are recorded in the audit log; an admin can't deactivate their own account.
[ ] Renaming a category or brand renames it on every item that uses it; a deactivated entry stays on its items but can't be chosen for others. Every list change is recorded in the audit log.
[ ] An admin can add and rename departments; a department with accounts or equipment can't be deleted.
[ ] The demo starts with sample data (two departments, equipment, checkouts including one overdue) and shows a demo user and a demo admin login; their passwords can't be changed or reset and they can't be deactivated. Each start of the demo begins with fresh demo data; demo mode never changes a database it didn't create.
[ ] The Equipment, Checked out, and Audit pages show an item's brand before its name; the equipment list is sorted that way. The audit log shows the brand the item had at the time.
[ ] The audit log can be filtered by user (who acted, or whose account was changed), action, and item; the item search matches the name, brand, asset tag, or list entry.
[ ] After logging in, the Home page shows what is checked out to the user, with overdue items flagged; an admin also sees how many items are available, checked out, and overdue in every department.
[ ] An admin can rename an account, except their own; the user logs in with the new username and the same password, keeps their checkouts, and the rename is recorded in the audit log.