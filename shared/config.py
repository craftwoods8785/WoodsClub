import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


def env(name, default=""):
    return os.getenv(name, default)


DISCORD_TOKEN = env("DISCORD_TOKEN")
DISCORD_CLIENT_ID = env("DISCORD_CLIENT_ID")
DISCORD_CLIENT_SECRET = env("DISCORD_CLIENT_SECRET")
DISCORD_REDIRECT_URI = env("DISCORD_REDIRECT_URI", "http://127.0.0.1:5000/auth/callback")
DISCORD_LINK_REDIRECT_URI = env("DISCORD_LINK_REDIRECT_URI", env("WEB_URL", "http://127.0.0.1:5000").rstrip("/") + "/account/discord/callback")
DATABASE_URL = env("DATABASE_URL", "sqlite:///data/woodsclub.db")
SESSION_SECRET = env("SESSION_SECRET", "change-this-in-production")
OWNER_ID = int(env("OWNER_ID", "0") or 0)
WEB_URL = env("WEB_URL", "http://127.0.0.1:5000").rstrip("/")
MOBILE_REDIRECT_URI = env("MOBILE_REDIRECT_URI", WEB_URL + "/api/v1/mobile/auth/callback")
BOT_INVITE = env("BOT_INVITE", "")
PERSONAL_SITE = env("PERSONAL_SITE", "https://himanshus-information.onrender.com/").rstrip("/")
LOG_LEVEL = env("LOG_LEVEL", "INFO")
SUPPORT_CHANNEL_ID = int(env("SUPPORT_CHANNEL_ID", "0") or 0)
WEBSITE_SUPPORT_GUILD_ID = int(env("WEBSITE_SUPPORT_GUILD_ID", "0") or 0)

# FRIDAY AI is bot-side only. Never expose these values to the website frontend.
GROQ_API_KEY = env("GROQ_API_KEY")
GROQ_MODEL = env("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_FALLBACK_MODEL = env("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")

# Dedicated WoodsClub-only AI support channel
AI_HELP_CHANNEL_ID = int(env("AI_HELP_CHANNEL_ID", "0") or 0)
AI_HELP_GUILD_ID = int(env("AI_HELP_GUILD_ID", "0") or 0)
