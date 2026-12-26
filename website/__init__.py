import logging
import os
from flask import Flask, render_template
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from shared.config import SESSION_SECRET
from database.core import init_db
from .routes import bp
from .api import api
from .mobile_api import mobile_api
from .assistant import assistant_bp
from .marketplace import marketplace_bp

logger = logging.getLogger(__name__)


def create_app():
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.secret_key = SESSION_SECRET
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("FLASK_SECURE_COOKIE", "0") == "1",
        SEND_FILE_MAX_AGE_DEFAULT=3600,
    )

    limiter = Limiter(
        key_func=get_remote_address,
        default_limits=["300 per hour"],
        storage_uri="memory://",
    )
    limiter.init_app(app)
    app.register_blueprint(bp)
    app.register_blueprint(api)
    app.register_blueprint(mobile_api)
    app.register_blueprint(assistant_bp)
    app.register_blueprint(marketplace_bp)

    # Initialize/migrate the database on startup by default. This is important
    # for fresh Neon databases, where the tables do not exist yet. Operators can
    # explicitly set INIT_DB_ON_START=0 to disable startup initialization.
    # database/core.py applies a bounded connection timeout for PostgreSQL.
    if os.getenv("INIT_DB_ON_START", "1").lower() not in {"0", "false", "no"}:
        try:
            init_db()
        except Exception:
            logger.exception("Database initialization failed during web startup")

    @app.errorhandler(404)
    def handle_not_found(error):
        return render_template(
            "error.html", code=404, title="Page not found",
            message="The requested page could not be found."
        ), 404

    @app.errorhandler(403)
    def handle_forbidden(error):
        return render_template(
            "error.html", code=403, title="Access denied",
            message="You do not have permission to view this page."
        ), 403

    @app.errorhandler(500)
    def handle_server_error(error):
        logger.exception("Unhandled WoodsClub website error", exc_info=error)
        return render_template(
            "error.html", code=500, title="Something went wrong",
            message="The request could not be completed. Please try again later."
        ), 500

    return app


app = create_app()
