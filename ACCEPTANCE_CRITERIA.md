[ ] A visitor who is not logged in cannot see or change any equipment or checkout.
[ ] A user can register, log in, and log out. Passwords are stored hashed, never as plain text.
[ ] A user sees only their own department's equipment and checkouts, never another department's.
[ ] Adding an item with a missing name, a duplicate asset tag, or a blank category is rejected with a clear message.
[ ] Checking out an item marks it unavailable and records the borrower and due date.
[ ] An item that's already checked out, or retired, cannot be checked out again.
[ ] A retired item can be reactivated, and it becomes available again.
[ ] Leaving the add or edit form with unsaved changes shows a warning first.
[ ] A due date in the past is rejected at checkout.
[ ] Checking an item back in makes it available again.
[ ] The overview page lists checked-out items, and overdue items are flagged correctly.
[ ] All automated tests pass with one command (pytest).
[ ] The app runs at a public Replit link, and the README explains how to run it locally.
[ ] Every add, edit, retire, reactivate, checkout, and return is recorded with the user, the action, the item, and the time.
[ ] Only an admin can view the audit log.
[ ] An admin can deactivate a user; a deactivated user cannot log in.
[ ] An admin can change a user’s department.
[ ] An admin can view and edit equipment in every department, including retired items.
[ ] An item that's already checked out, retired, or needs repair cannot be checked out.
[ ] A user can change their own password after entering the current one.
[ ] An admin can reset a user's password; the user must choose a new one at the next login.
[ ] Category is required and chosen from a list that includes "Other"; Brand is optional and chosen from a list.
[ ] Only an admin can add, rename, or deactivate categories and brands; an entry in use is never deleted.