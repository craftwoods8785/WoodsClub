import logging
import os
from flask import Flask
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from shared.config import SESSION_SECRET
from database.core import init_db
from .routes import bp
from .api import api
from .mobile_api import mobile_api
from .assistant import assistant_bp

logger = logging.getLogger(__name__)


def create_app():
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.secret_key = SESSION_SECRET
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("FLASK_SECURE_COOKIE", "0") == "1",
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

    # Database initialization must never be allowed to hang Gunicorn forever.
    # database/core.py applies short PostgreSQL connection/statement timeouts.
    # If PostgreSQL is temporarily unavailable, let the web process start so
    # Render can detect the service; normal requests can retry the DB later.
    if os.getenv("INIT_DB_ON_START", "0").lower() not in {"0", "false", "no"}:
        try:
            init_db()
        except Exception:
            logger.exception("Database initialization failed during web startup")

    return app


app = create_app()
