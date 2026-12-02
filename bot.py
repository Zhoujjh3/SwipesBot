import os
import re

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from config import (
    EXPIRY_CHECK_INTERVAL_SECONDS,
    PANEL_REFRESH_EVERY_N_TICKS,
    ROTATE_PERSONALITIES,
    STATE_FILE,
)
from llm import get_leaderboard_answer, get_llm_response
from personalities import PERSONALITIES, current_persona, set_persona
from state import StateManager
from views import SwipeView, build_leaderboard_embed, build_panel_embed, refresh_panel

load_dotenv()

_LEADERBOARD_RE = re.compile(
    r"leader\s?-?board|who (leads|is leading|has the most|'?s got the most|is the most)|"
    r"\b(most|top)\b.{0,25}\b(swipes?|requests?|claims?|claimers?|requesters?|check-?ins?)\b|"
    r"\b(swipes?|requests?|claims?|check-?ins?)\b.{0,25}\b(record|ranking|rankings|standings)\b",
    re.IGNORECASE,
)


def _is_leaderboard_question(text: str) -> bool:
    return bool(_LEADERBOARD_RE.search(text))


def _fallback_leaderboard_answer(state: StateManager) -> str:
    top = state.get_leaderboard("requested", 1)
    if not top:
        return f"nobody is on the {state.get_season()} leaderboard yet."
    name, score = top[0]
    return f"{name} leads {state.get_season()} swipe requests at {score}."


class SwipeBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        self.state = StateManager(STATE_FILE)
        self._expiry_ticks = 0

    async def setup_hook(self):
        self.state.load()
        self.add_view(SwipeView())  # Register persistent view before any interactions arrive
        guild = discord.Object(id=1414800603686768676)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        self.expiry_task.start()
        print("[bot] Persistent view registered, slash commands synced.")

    async def on_ready(self):
        print(f"[bot] Logged in as {self.user} (ID: {self.user.id})")
        # Re-render so an existing panel picks up the current layout/buttons
        await refresh_panel(self)

    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        log_channel_id = self.state.get_log_channel_id()
        if message.channel.id != log_channel_id:
            await self.process_commands(message)
            return

        # LLM response — always reply to @mentions, conditionally reply to others
        is_mention = self.user in message.mentions
        _, style = current_persona(self.state)
        author = message.author.display_name
        standings = self.state.standings_context(message.author.id)

        if _is_leaderboard_question(message.content):
            response = await get_leaderboard_answer(
                message.content, standings, style=style, author_name=author
            )
            if not response or response.strip().upper() == "IGNORE":
                response = _fallback_leaderboard_answer(self.state)
            await message.channel.send(response, allowed_mentions=discord.AllowedMentions.none())
            await self.process_commands(message)
            return

        response = await get_llm_response(
            message.content,
            is_mention=is_mention,
            style=style,
            author_name=author,
            leaderboard_context=standings,
        )
        if response and response.strip().upper() != "IGNORE":
            await message.channel.send(response)

        await self.process_commands(message)

    @tasks.loop(seconds=EXPIRY_CHECK_INTERVAL_SECONDS)
    async def expiry_task(self):
        changed = self.state.prune_expired()
        self._expiry_ticks += 1
        # Also refresh periodically so upcoming plans move to "Here now"
        if changed or self._expiry_ticks % PANEL_REFRESH_EVERY_N_TICKS == 0:
            if changed:
                print("[expiry] Pruned expired check-ins/requests.")
            await refresh_panel(self)

    @expiry_task.before_loop
    async def before_expiry(self):
        await self.wait_until_ready()


bot = SwipeBot()


@bot.tree.command(name="setup", description="Post the swipe panel in this channel (admin only)")
@app_commands.default_permissions(administrator=True)
async def setup(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    panel_msg = await interaction.channel.send(embed=build_panel_embed(bot.state), view=SwipeView())
    bot.state.set_panel(interaction.channel_id, panel_msg.id)
    await interaction.followup.send("Panel posted!", ephemeral=True)


@bot.tree.command(name="leaderboard", description="Show the swipes leaderboard")
async def leaderboard(interaction: discord.Interaction):
    await interaction.response.send_message(embed=build_leaderboard_embed(bot.state))


@bot.tree.command(name="setpingchannel", description="Set the channel where ping messages are sent (admin only)")
@app_commands.default_permissions(administrator=True)
async def setpingchannel(interaction: discord.Interaction, channel: discord.TextChannel):
    bot.state.set_ping_channel_id(channel.id)
    await interaction.response.send_message(
        f"Ping messages will now be sent to {channel.mention}.", ephemeral=True
    )


@bot.tree.command(name="setlogchannel", description="Set the channel where check-in/leave activity is logged (admin only)")
@app_commands.default_permissions(administrator=True)
async def setlogchannel(interaction: discord.Interaction, channel: discord.TextChannel):
    bot.state.set_log_channel_id(channel.id)
    await interaction.response.send_message(
        f"Activity will now be logged in {channel.mention}.", ephemeral=True
    )


@bot.tree.command(name="setpersona", description="Force the bot's personality and restart its 1-4 day timer (admin only)")
@app_commands.default_permissions(administrator=True)
@app_commands.choices(
    persona=[app_commands.Choice(name=n, value=n) for n in list(PERSONALITIES)[:25]]
)
async def setpersona(interaction: discord.Interaction, persona: app_commands.Choice[str]):
    if not ROTATE_PERSONALITIES:
        await interaction.response.send_message(
            "Personality is fixed in config.py (ROTATE_PERSONALITIES = False).", ephemeral=True
        )
        return
    set_persona(bot.state, persona.value)
    await interaction.response.send_message(f"Personality set to **{persona.value}**.", ephemeral=True)


if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN not set. Create a .env file with DISCORD_TOKEN=your_token_here")
    bot.run(token)
