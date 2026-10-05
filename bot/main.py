        db.commit()
    await send_interaction(interaction,f"📅 Event **{title[:200]}** scheduled for <t:{int(starts.timestamp())}:F>.")


async def run():
    if not DISCORD_TOKEN: raise RuntimeError("DISCORD_TOKEN is not configured in .env")
    async with bot: await bot.start(DISCORD_TOKEN)

if __name__=="__main__":
    asyncio.run(run())
