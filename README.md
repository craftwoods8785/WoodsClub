# 🌲 WoodsClub — Digital Studio + Discord Community Platform

WoodsClub combines a digital development services marketplace with the existing Discord bot, its premium systems and one shared PostgreSQL database.

## Customer website

Customers create a WoodsClub account using:
- Username
- First name and last name
- Email address
- Password and password confirmation

Discord is connected separately through OAuth2 only when a customer opens the WoodsClub Bot dashboard.

The signed-in portal includes:
- Website development
- Application development
- Discord bot development
- Minecraft servers
- Minecraft plugin development
- Minecraft server setups
- Minecraft development
- Discord server development
- Other custom projects

Customers submit project requirements on the website and receive a unique order reference. They connect Discord to their WoodsClub account, join the official Discord, open a support ticket and post the reference. The bot verifies the linked account and attaches the order to that active ticket. Pricing, payment and support continue in Discord. The website does not process payments.

## Admin dashboard

The private marketplace admin dashboard is available at `/admin/marketplace`. Access is restricted to the website account linked to the configured Discord `OWNER_ID`.

The owner dashboard includes customer account suspension/restoration, service catalogue editing and enable/disable controls, global Discord invite and announcement settings, order review and status updates. Orders and status events are stored in PostgreSQL.

## Existing Discord bot and Premium

The bot remains a separate 24/7 process on the VPS. The website does not replace the bot or Lavalink.

Existing user-based Premium remains keyed to Discord user IDs. Premium includes supported Ticket Studio controls, FRIDAY AI, Premium Custom Commands and Premium Welcome/Leave Embed Studio. Premium welcome and leave customizations are retained in the database and only become active while the configuring Discord account has active Premium.

Welcome placeholders:
- `{mention}`
- `{user}`
- `{server}`
- `{server_join_date}`

## Database

The website and bot use the existing SQLAlchemy database configuration. The marketplace adds new tables for website accounts, Discord links, orders and order history; it does not replace existing bot tables.

Do not expose PostgreSQL directly to the public internet without TLS, strict network controls and strong credentials. If the VPS database is private, use a secured API or private network path for the Vercel application.

## Vercel deployment

The Flask application entrypoint is configured in `pyproject.toml` as `website:app`. Vercel detects Flask from `requirements.txt` and runs it as a Python Function.

Connect this repository to Vercel and configure these environment variables:
- `DATABASE_URL`: connection to the existing PostgreSQL database, reachable securely from Vercel
- `SESSION_SECRET`: long random secret
- `WEB_URL`: the final Vercel deployment URL
- `DISCORD_CLIENT_ID` and `DISCORD_CLIENT_SECRET`
- `DISCORD_LINK_REDIRECT_URI`: `WEB_URL/account/discord/callback`
- `OWNER_ID`: WoodsClub owner Discord user ID
- `WEBSITE_SUPPORT_GUILD_ID`: optional official support server ID used to restrict automatic order-ticket linking
- `FLASK_SECURE_COOKIE=1`: enable secure session cookies on HTTPS
- `DISCORD_TOKEN`: bot token only where the server-side bot integration requires it

Register the Discord OAuth callback URL in the Discord Developer Portal. Keep secrets in Vercel Environment Variables and the VPS environment; never commit them to Git.

Vercel Python/Flask documentation: https://vercel.com/docs/frameworks/backend/flask

## Local development

Install dependencies:

```bash
pip install -r requirements.txt
```

Start the website:

```bash
python -m flask --app website run --host 0.0.0.0 --port 5000
```

Start the Discord bot separately:

```bash
python -m bot.main
```

Never commit `.env`.
