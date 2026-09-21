import re
from collections import defaultdict, deque
from datetime import datetime, timezone
from groq import AsyncGroq
from database.core import SessionLocal
from database.models import PremiumUser, ServerConfig, Ticket

try:
    from shared.config import GROQ_API_KEY, GROQ_MODEL
except Exception:
    import os
    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
    GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")

client = AsyncGroq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
COOLDOWN = 5
histories = defaultdict(lambda: deque(maxlen=8))
last_calls = {}

def premium(uid):
    with SessionLocal() as db:
        row = db.get(PremiumUser, int(uid))
        if not row or not row.expires_at:
            return False
        dt = row.expires_at
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc) > datetime.now(timezone.utc)

def settings(gid):
    with SessionLocal() as db:
        c = db.get(ServerConfig, int(gid))
        data = (c.custom_data or {}).get("friday_ai", {}) if c else {}
    return data, data.get("features", {})

def allowed(data, item):
    owner = data.get("configured_by")
    return bool(owner and item.get("enabled") and premium(owner))

def channel_ok(item, cid):
    return not item.get("channel_id") or int(item["channel_id"]) == int(cid)

def cooldown(kind, gid, uid):
    key = "%s:%s:%s" % (kind, gid, uid)
    now = datetime.now(timezone.utc).timestamp()
    if now - last_calls.get(key, 0) < COOLDOWN:
        return True
    last_calls[key] = now
    return False

async def ask(system, prompt, history=None, tokens=700):
    if not client:
        return None
    messages = [{"role": "system", "content": system}]
    if history:
        messages += history
    messages.append({"role": "user", "content": prompt[:4000]})
    try:
        result = await client.chat.completions.create(
            model=GROQ_MODEL,
            messages=messages,
            max_completion_tokens=tokens,
            include_reasoning=False,
        )
        text = (result.choices[0].message.content or "").strip()
        return text[:1800] if text else None
    except Exception:
        return None

async def generate_reply(guild_id, user_id, username, content, config):
    if not client or not config.enabled or not config.configured_by or not premium(config.configured_by):
        return None
    if cooldown("chat", guild_id, user_id):
        return None
    personalities = {
        "friendly": "Be warm, helpful and concise.",
        "developer": "Act like a senior software developer.",
        "gaming": "Act like a knowledgeable gaming assistant.",
        "study": "Teach clearly with simple examples.",
        "professional": "Be polished and concise.",
        "funny": "Be playful while remaining helpful.",
        "moderator": "Be calm and focused on community safety.",
        "expert": "Be precise and technically strong.",
        "custom": "Follow the server custom instructions.",
    }
    system = "You are FRIDAY, WoodsClub's premium Discord AI assistant. Never claim to be human or Discord staff. " + personalities.get(config.personality, personalities["friendly"])
    if config.custom_instructions:
        system += "\nServer instructions:\n" + config.custom_instructions[:3000]
    key = (guild_id, user_id)
    history = list(histories[key])[-max(1, min(config.history_limit, 8)):]
    answer = await ask(system, username + ": " + content, history)
    if answer:
        histories[key].append({"role": "user", "content": content[:4000]})
        histories[key].append({"role": "assistant", "content": answer})
    return answer

async def handle_message(message, ai_cfg):
    if not message.guild or not client:
        return None
    gid, uid, text = message.guild.id, message.author.id, message.content.strip()
    data, features = settings(gid)
    owner = data.get("configured_by")
    if not owner or not premium(owner) or not text:
        return None

    if ai_cfg and ai_cfg.enabled and ai_cfg.channel_id == message.channel.id:
        if not ai_cfg.mention_only or (message.guild.me and message.guild.me in message.mentions):
            clean = re.sub(r"<@!?\d+>", "", text).strip()
            if clean:
                answer = await generate_reply(gid, uid, message.author.display_name, clean, ai_cfg)
                if answer:
                    return answer

    item = features.get("faq", {})
    if allowed(data, item) and channel_ok(item, message.channel.id):
        if any(x in text.lower() for x in ("faq", "how do i", "how can i", "rules", "help")) and not cooldown("faq", gid, uid):
            return await ask(
                "Answer from the supplied server FAQ. If it is missing, say so; never invent server rules.",
                "FAQ:\n" + (item.get("knowledge") or "No FAQ supplied.") + "\nQuestion: " + text
            )

    item = features.get("translation", {})
    if allowed(data, item) and channel_ok(item, message.channel.id):
        match = re.match(r"^(?:translate|tr)\s*[:=-]\s*(.+)$", text, re.I | re.S)
        if match and not cooldown("translation", gid, uid):
            return await ask(
                "Translate only. Preserve meaning and tone.",
                match.group(1) + "\nTarget language: " + item.get("language", "English"),
                tokens=500
            )

    item = features.get("code", {})
    if allowed(data, item) and channel_ok(item, message.channel.id):
        lower = text.lower()
        if lower.startswith(("code:", "debug:", "fix code:", "review code:")) and not cooldown("code", gid, uid):
            return await ask(
                "You are FRIDAY Code Helper. Diagnose code, explain briefly and provide a corrected example. Never claim to execute code.",
                text, tokens=1000
            )

    item = features.get("summary", {})
    if allowed(data, item) and channel_ok(item, message.channel.id):
        if re.match(r"^(?:summarize|summary|summarise)\b", text, re.I) and not cooldown("summary", gid, uid):
            lines = []
            try:
                async for m in message.channel.history(limit=25, before=message):
                    if not m.author.bot and m.content.strip():
                        lines.append(m.author.display_name + ": " + m.content[:500])
            except Exception:
                return None
            lines.reverse()
            return await ask(
                "Summarize this Discord conversation into concise bullets with decisions and action items.",
                "\n".join(lines) or "No messages.", tokens=700
            )

    item = features.get("stats", {})
    if allowed(data, item) and channel_ok(item, message.channel.id):
        if any(x in text.lower() for x in ("server stats", "server statistics", "how many members")) and not cooldown("stats", gid, uid):
            g = message.guild
            return await ask(
                "Explain only these server facts; never invent values.",
                "Server: %s\nMembers: %s\nChannels: %s\nRoles: %s\nQuestion: %s" %
                (g.name, g.member_count, len(g.channels), len(g.roles), text)
            )

    item = features.get("announcement", {})
    if allowed(data, item) and channel_ok(item, message.channel.id):
        match = re.match(r"^(?:announcement|announce)\s*[:=-]\s*(.+)$", text, re.I | re.S)
        if match and not cooldown("announcement", gid, uid):
            return await ask(
                "Write a polished Discord announcement with title, short body and call to action. Do not invent dates or links.",
                match.group(1), tokens=700
            )

    item = features.get("ticket", {})
    if allowed(data, item) and channel_ok(item, message.channel.id):
        with SessionLocal() as db:
            ticket = db.query(Ticket).filter_by(
                guild_id=gid, channel_id=message.channel.id, status="open"
            ).first()
        if ticket and not cooldown("ticket", gid, uid):
            return await ask(
                "You are a support ticket assistant. Ask focused questions, suggest safe next steps and escalate to human staff when needed. Never claim to change permissions or settings.",
                text
            )

    return None

async def welcome_assistant(member):
    if not client:
        return None
    data, features = settings(member.guild.id)
    item = features.get("welcome", {})
    if not allowed(data, item):
        return None
    channel = member.guild.get_channel(int(item["channel_id"])) if item.get("channel_id") else None
    if not channel:
        return None
    answer = await ask(
        "Write a short friendly Discord welcome. Use the member and server names.",
        "Member: %s\nServer: %s" % (member.display_name, member.guild.name),
        tokens=250
    )
    return channel, answer

async def moderation_suggestion(message):
    if not message.guild or not client:
        return None
    data, features = settings(message.guild.id)
    item = features.get("moderation", {})
    if not allowed(data, item):
        return None
    signals = ("kill yourself", "dox", "credit card", "password", "token", "raid", "mass ping")
    if not any(x in message.content.lower() for x in signals):
        return None
    if cooldown("moderation", message.guild.id, message.author.id):
        return None
    channel = message.guild.get_channel(int(item["log_channel"])) if item.get("log_channel") else None
    if not channel:
        return None
    answer = await ask(
        "Review the message and suggest a cautious moderation action. Do not make the final decision for staff. State signal, possible action and uncertainty.",
        "Author: %s\nMessage: %s" % (message.author.display_name, message.content),
        tokens=350
    )
    return channel, answer
