import os
from flask import Flask
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from shared.config import SESSION_SECRET
from database.core import init_db
from .routes import bp

def create_app():
    app=Flask(__name__,template_folder="templates",static_folder="static")
    app.secret_key=SESSION_SECRET
    app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Lax",SESSION_COOKIE_SECURE=os.getenv("FLASK_SECURE_COOKIE","0")=="1")
    limiter=Limiter(key_func=get_remote_address,default_limits=["300 per hour"],storage_uri="memory://")
    limiter.init_app(app)
    app.register_blueprint(bp)
    init_db()
    return app

app=create_app()
