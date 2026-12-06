"""Run the Social Deduction Game System (sdgsystem) Discord bot:

    python -m sdgsystem                          both games (the normal setup)
    python -m sdgsystem secret_hitler | avalon   just one game

Settings come from environment variables or a .env file; see .env.example.
"""
import logging
import sys

import discord
from discord.ext import commands

from . import config
from .store import Store

GAMES = {
    "secret_hitler": "sdgsystem.secret_hitler.cog",
    "avalon": "sdgsystem.avalon.cog",
}


class SDGSystemBot(commands.Bot):
    def __init__(self, games: list[str]):
        intents = discord.Intents.default()
        intents.members = config.MEMBERS_INTENT        # replacement requests when players leave
        intents.message_content = config.TEXT_VOTES    # typed votes
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.games = games
        self.store = Store(config.DB_PATH)

    async def setup_hook(self):
        await self.store.open()
        for key in self.games:
            await self.load_extension(GAMES[key])
        await self.load_extension("sdgsystem.general")
        if config.DEV_GUILD_ID:
            guild = discord.Object(id=config.DEV_GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
        else:
            synced = await self.tree.sync()
        logging.info("Synced %d top-level command(s)%s", len(synced),
                     "" if config.DEV_GUILD_ID else " globally (can take a while to appear)")

    async def on_ready(self):
        logging.info("Social Deduction Game System logged in as %s in %d server(s)", self.user, len(self.guilds))

    async def close(self):
        await self.store.close()
        await super().close()


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    if which not in (*GAMES, "both"):
        print(__doc__)
        sys.exit(2)
    if not config.DISCORD_TOKEN:
        sys.exit("DISCORD_TOKEN is not set. Copy .env.example to .env and fill it in.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bot = SDGSystemBot(list(GAMES) if which == "both" else [which])
    bot.run(config.DISCORD_TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
