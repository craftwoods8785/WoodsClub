"""Prefix-style WoodsClub fun actions with random local media clips."""
from __future__ import annotations

import random
from pathlib import Path

import discord

ROOT = Path(__file__).resolve().parents[1]
FUN_MEDIA_DIR = ROOT / "assets" / "fun_actions"
MEDIA_EXTENSIONS = {".gif", ".mp4", ".webm", ".mov", ".m4v"}

# action: (past-tense caption, emoji)
ACTIONS = {
    "kiss": [
        "kissed",
        "💋"
    ],
    "hug": [
        "hugged",
        "🤗"
    ],
    "cuddle": [
        "cuddled",
        "🫂"
    ],
    "pat": [
        "patted",
        "🫳"
    ],
    "slap": [
        "slapped",
        "🖐️"
    ],
    "poke": [
        "poked",
        "👉"
    ],
    "kill": [
        "eliminated",
        "💀"
    ],
    "punch": [
        "punched",
        "👊"
    ],
    "bite": [
        "bit",
        "🦷"
    ],
    "lick": [
        "licked",
        "👅"
    ],
    "tickle": [
        "tickled",
        "😂"
    ],
    "highfive": [
        "high-fived",
        "🙌"
    ],
    "wave": [
        "waved at",
        "👋"
    ],
    "stare": [
        "stared at",
        "👀"
    ]
}


async def handle_fun_action(message: discord.Message) -> None:
    if message.author.bot or message.guild is None:
        return

    content = (message.content or "").strip()
    if not content.lower().startswith("wc "):
        return

    parts = content.split(maxsplit=2)
    if len(parts) < 2:
        return

    action = parts[1].lower()

    if action in {"help", "commands"}:
        embed = discord.Embed(
            title="🌲 WoodsClub Fun Commands",
            description=(
                "Use `wc <action> @user` to interact with another member. "
                "Each action randomly selects a GIF/video from its own folder."
            ),
            color=0xD4AF37,
        )
        embed.add_field(
            name="💞 Friendly Actions",
            value="\n".join(
                f"`wc {name} @user`" for name in
                ("kiss", "hug", "cuddle", "pat", "poke", "tickle", "highfive", "wave")
            ),
            inline=True,
        )
        embed.add_field(
            name="😂 Mischief Actions",
            value="\n".join(
                f"`wc {name} @user`" for name in
                ("slap", "kill", "punch", "bite", "lick", "stare")
            ),
            inline=True,
        )
        embed.add_field(
            name="📁 Add Your Clips",
            value="`assets/fun_actions/<action>/`\n"
                  "Put GIF, MP4, WEBM, MOV, or M4V files in the matching action folder.",
            inline=False,
        )
        embed.set_footer(text="WoodsClub • Fun Actions")
        await message.reply(
            embed=embed,
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return

    if action not in ACTIONS:
        return

    if len(message.mentions) != 1:
        await message.reply(
            f"Usage: `wc {action} @user`",
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return

    target = message.mentions[0]
    if target.id == message.author.id:
        await message.reply(
            "You can't use this action on yourself.",
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return
    if target.bot:
        await message.reply(
            "You can't target bots with fun actions.",
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return

    folder = FUN_MEDIA_DIR / action
    try:
        clips = [
            path for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS
        ]
    except OSError:
        clips = []

    if not clips:
        await message.reply(
            f"📂 No clips found for **{action}** yet. Add GIF/video files to `assets/fun_actions/{action}/`.",
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return

    caption, emoji = ACTIONS[action]
    clip = random.choice(clips)
    try:
        await message.channel.send(
            content=f"{message.author.mention} {caption} {target.mention} {emoji}",
            file=discord.File(clip, filename=clip.name),
            allowed_mentions=discord.AllowedMentions(
                users=[message.author, target], roles=False, everyone=False
            ),
        )
    except discord.HTTPException:
        await message.reply(
            "I couldn't upload that clip. Check the file format and Discord's upload-size limit.",
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )


def register_fun_actions(bot) -> None:
    """Register the wc action message listener once during bot setup."""
    bot.add_listener(handle_fun_action, "on_message")
