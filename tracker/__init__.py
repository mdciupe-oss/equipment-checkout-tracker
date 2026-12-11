import os

from flask import Flask, g, redirect, render_template, request, url_for
from flask_wtf.csrf import CSRFError, CSRFProtect

from . import admin, audit, auth, checkouts, db, demo, items, lists

csrf = CSRFProtect()

SECRET_KEY_ENV_VAR = "TRACKER_SECRET_KEY"

MISSING_SECRET_MESSAGE = f"""No secret key configured.
Set the {SECRET_KEY_ENV_VAR} environment variable, or create instance/config.py with:
    SECRET_KEY = "<a long random string>"
See "Run it locally" in the README for a one-line command that creates it.
"""


def create_app(test_config=None, instance_path=None):
    """Build and configure the Flask app.

    The secret key comes from, in order of precedence:
    test_config, the TRACKER_SECRET_KEY environment variable,
    then instance/config.py (which git ignores). It is never set in code.
    """
    app = Flask(__name__, instance_path=instance_path, instance_relative_config=True)
    app.config.from_mapping(
        DATABASE=os.path.join(app.instance_path, "tracker.sqlite"),
        # CSRF tokens stay valid for the whole browser session, so a form
        # left open for a long time can still be submitted.
        WTF_CSRF_TIME_LIMIT=None,
        # Browsers don't send the login cookie with forms posted by other sites.
        # This is what protects logging out, which needs no CSRF token.
        SESSION_COOKIE_SAMESITE="Lax",
        # Automatic logout after this long without activity.
        IDLE_LOGOUT_MINUTES=15,
        # The latest due date is this many days after the day of checkout.
        MAX_CHECKOUT_DAYS=30,
        # A temporary password from a reset stops working after this long.
        TEMP_PASSWORD_HOURS=24,
    )
    app.config.from_pyfile("config.py", silent=True)

    if os.environ.get(SECRET_KEY_ENV_VAR):
        app.config["SECRET_KEY"] = os.environ[SECRET_KEY_ENV_VAR]
    # Demo mode (sample data, shared logins) only when explicitly switched on.
    app.config["DEMO"] = os.environ.get(demo.ENV_VAR) == "1"

    if test_config is not None:
        app.config.update(test_config)

    if not app.config.get("SECRET_KEY"):
        raise RuntimeError(MISSING_SECRET_MESSAGE)

    os.makedirs(app.instance_path, exist_ok=True)

    # Demo mode starts with fresh demo data every time (see demo.py).
    if app.config["DEMO"] and demo.remove_old_demo_data(app):
        app.logger.warning("Demo mode: removed the previous demo data.")

    db.init_app(app)
    app.register_blueprint(auth.bp)

    # Every POST (and other data-changing request) must carry a valid token,
    # except logging out: an expired page must never stop someone doing that.
    # This comes after auth.bp so that g.user is already known during the check.
    csrf.init_app(app)
    csrf.exempt(auth.logout)

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        # The request itself is refused in every case; only the page differs.
        if g.user is None and request.blueprint in auth.PROTECTED_BLUEPRINTS:
            return auth.redirect_to_login()
        if g.user is not None and request.blueprint == auth.bp.name:
            return redirect(url_for("home"))  # already logged in
        return render_template("errors/csrf.html"), 400

    app.register_blueprint(items.bp)
    app.register_blueprint(checkouts.bp)
    app.register_blueprint(audit.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(lists.bp)

    @app.errorhandler(403)
    def not_allowed(error):
        return render_template("errors/403.html"), 403

    @app.route("/")
    def home():
        """Logged in: a dashboard (where logging in leads). Otherwise: what the app is."""
        return render_template("home.html", dash=checkouts.dashboard() if g.user else None)

    @app.context_processor
    def demo_logins():
        """The shared logins, shown on the login page in demo mode."""
        return {"demo_logins": demo.DEMO_PASSWORDS if app.config["DEMO"] else None}

    if app.config["DEMO"]:
        demo.seed_if_empty(app)

    return app
