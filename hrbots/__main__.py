"""Run the bot:  python -m hrbots            (both games, the normal setup)
               python -m hrbots secret_gov | quest   (just one game)

Environment variables:
  DISCORD_TOKEN   bot token (required)
  DEV_GUILD_ID    optional server id: slash commands sync there instantly while testing
  HRBOTS_DATA     optional folder for saved games (default ./data)
"""
import asyncio
import logging
import os
import sys

import discord
from discord.ext import commands

GAMES = {
    "secret_gov": "hrbots.secret_gov.cog",
    "quest": "hrbots.quest.cog",
}


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which not in (*GAMES, "both"):
        print(__doc__)
        sys.exit(2)
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        sys.exit("Set DISCORD_TOKEN first.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    intents = discord.Intents.default()  # no privileged intents needed
    bot = commands.Bot(command_prefix=commands.when_mentioned, intents=intents)
    dev_guild = os.environ.get("DEV_GUILD_ID")

    @bot.event
    async def setup_hook():
        for key in (GAMES if which == "both" else [which]):
            await bot.load_extension(GAMES[key])
        if dev_guild:
            guild = discord.Object(id=int(dev_guild))
            bot.tree.copy_global_to(guild=guild)
            synced = await bot.tree.sync(guild=guild)
        else:
            synced = await bot.tree.sync()
        logging.info("Synced %d command group(s)", len(synced))

    @bot.event
    async def on_ready():
        logging.info("Logged in as %s (%s)", bot.user, bot.user.id)

    bot.run(token, log_handler=None)


if __name__ == "__main__":
    main()
