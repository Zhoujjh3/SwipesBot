import time

import discord

from config import LOCATIONS
from state import LEADERBOARD_CATEGORIES, StateManager
from timeutil import day_options, format_local, parse_when

MAX_FIELD = 1024


def _fit(lines: list[str]) -> str:
    """Join lines into an embed field value, truncating with '…and N more'."""
    out: list[str] = []
    length = 0
    for i, line in enumerate(lines):
        extra = f"\n_…and {len(lines) - i} more_"
        if length + len(line) + 1 + len(extra) > MAX_FIELD:
            out.append(extra.strip("\n"))
            break
        out.append(line)
        length += len(line) + 1
    return "\n".join(out)


def _ts(ts: float, style: str) -> str:
    return f"<t:{int(ts)}:{style}>"


def _is_now(ts: float) -> bool:
    return ts <= time.time() + 60


def _when_text(ts: float) -> str:
    return "now" if _is_now(ts) else _ts(ts, "f")


# -----------------------------------------------------------------------------
# Panel
# -----------------------------------------------------------------------------

def build_panel_embed(state: StateManager) -> discord.Embed:
    embed = discord.Embed(
        title="🍽️ Meal Swipe Board",
        description=(
            "**Have extra swipes?** Check In — now or plan ahead.\n"
            "**Need a swipe?** Request one, or Ping checked-in users.\n"
            "**Have a swipe to give?** Claim an open request."
        ),
        color=discord.Color.gold(),
    )
    now = time.time()
    for location in LOCATIONS:
        checkins = state.get_checkins_at(location)
        here = [c for c in checkins if c["arrive_at"] <= now]
        upcoming = [c for c in checkins if c["arrive_at"] > now]
        if not checkins:
            embed.add_field(name=f"📍 {location}", value="_Nobody checked in_", inline=False)
            continue
        lines = []
        if here:
            lines.append("**Here now**")
            lines += [f"- {c['display_name']} (until {_ts(c['expires_at'], 't')})" for c in here]
        if upcoming:
            lines.append("**Upcoming**")
            lines += [
                f"- {c['display_name']} — {_ts(c['arrive_at'], 'f')} ({_ts(c['arrive_at'], 'R')})"
                for c in upcoming
            ]
        embed.add_field(name=f"📍 {location}", value=_fit(lines), inline=False)

    requests = state.get_open_requests()
    if requests:
        lines = []
        for r in requests:
            claims = r["claims"]
            names = ", ".join(c["display_name"] for c in claims)
            if len(claims) >= r["count"]:
                status = f"✅ claimed by {names}"
            elif claims:
                status = f"{len(claims)}/{r['count']} claimed by {names}"
            else:
                status = "⏳ open"
            plural = "swipe" if r["count"] == 1 else "swipes"
            lines.append(
                f"- {r['display_name']} · {r['count']} {plural} · {r['location']} · "
                f"{_when_text(r['time_at'])} — {status}"
            )
        embed.add_field(name="🙋 Active Requests", value=_fit(lines), inline=False)
    else:
        embed.add_field(name="🙋 Active Requests", value="_No open requests_", inline=False)

    embed.set_footer(text="Last updated")
    embed.timestamp = discord.utils.utcnow()
    return embed


_MEDALS = ["🥇", "🥈", "🥉"]
_CATEGORY_ICONS = {"requested": "🍽️", "claimed": "🤝", "checkins": "📍"}


def build_leaderboard_embed(state: StateManager) -> discord.Embed:
    embed = discord.Embed(
        title=f"🏆 Swipes Leaderboard · {state.get_season()}",
        color=discord.Color.gold(),
    )
    for label, field in LEADERBOARD_CATEGORIES:
        rows = state.get_leaderboard(field, 10)
        if rows:
            lines = [
                f"{_MEDALS[i] if i < 3 else f'**{i + 1}.**'} {name} — {score}"
                for i, (name, score) in enumerate(rows)
            ]
            value = _fit(lines)
        else:
            value = "_No entries yet_"
        embed.add_field(name=f"{_CATEGORY_ICONS[field]} {label}", value=value, inline=False)
    return embed


async def refresh_panel(bot: discord.Client) -> None:
    panel = bot.state.get_panel()
    if not panel:
        return
    try:
        channel = bot.get_channel(panel["channel_id"])
        if channel is None:
            channel = await bot.fetch_channel(panel["channel_id"])
        message = await channel.fetch_message(panel["message_id"])
        await message.edit(embed=build_panel_embed(bot.state), view=SwipeView())
    except discord.NotFound:
        bot.state.clear_panel()
    except Exception as e:
        print(f"[refresh_panel] Error: {e}")


async def _send_to_channel(bot: discord.Client, channel_id: int | None, message: str) -> bool:
    if not channel_id:
        return False
    try:
        channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
        await channel.send(message)
        return True
    except Exception as e:
        print(f"[send] Error: {e}")
        return False


async def send_log(bot: discord.Client, message: str) -> None:
    await _send_to_channel(bot, bot.state.get_log_channel_id(), message)


async def notify(bot: discord.Client, message: str) -> None:
    """Post to the ping channel, falling back to the log channel."""
    if not await _send_to_channel(bot, bot.state.get_ping_channel_id(), message):
        await send_log(bot, message)


# -----------------------------------------------------------------------------
# Shared modal pieces
# -----------------------------------------------------------------------------

def _location_select() -> discord.ui.Select:
    return discord.ui.Select(
        placeholder="Choose a dining hall",
        options=[discord.SelectOption(label=loc, value=loc) for loc in LOCATIONS],
    )


def _day_select() -> discord.ui.Select:
    return discord.ui.Select(
        placeholder="Choose a day",
        options=[
            discord.SelectOption(label=label, value=value, default=(value == "now"))
            for label, value in day_options()
        ],
    )


def _time_input() -> discord.ui.TextInput:
    return discord.ui.TextInput(
        placeholder="e.g. 6:30pm — leave blank for now (day defaults to today)",
        required=False,
        max_length=20,
    )


# -----------------------------------------------------------------------------
# Check in
# -----------------------------------------------------------------------------

class CheckInModal(discord.ui.Modal, title="Check In"):
    def __init__(self):
        super().__init__()
        self.hall = _location_select()
        self.day = _day_select()
        self.time = _time_input()
        self.add_item(discord.ui.Label(text="Dining hall", component=self.hall))
        self.add_item(discord.ui.Label(text="Day", component=self.day))
        self.add_item(discord.ui.Label(text="Time (optional if Now)", component=self.time))

    async def on_submit(self, interaction: discord.Interaction):
        location = self.hall.values[0]
        try:
            arrive_at = parse_when(self.day.values[0], self.time.value)
        except ValueError as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return

        state: StateManager = interaction.client.state
        user = interaction.user
        state.add_checkin(user.id, user.display_name, location, arrive_at)

        if _is_now(arrive_at):
            await interaction.response.send_message(
                f"Checked in to **{location}**! You'll auto-expire in 1 hour.", ephemeral=True
            )
            await send_log(interaction.client, f"{user.mention} checked in at **{location}**.")
        else:
            await interaction.response.send_message(
                f"Planned: **{location}** at {_ts(arrive_at, 'f')}.", ephemeral=True
            )
            await send_log(
                interaction.client,
                f"{user.mention} plans to be at **{location}** at {_ts(arrive_at, 'f')}.",
            )
        await refresh_panel(interaction.client)


# -----------------------------------------------------------------------------
# Ping
# -----------------------------------------------------------------------------

async def handle_ping(interaction: discord.Interaction, location: str) -> None:
    state: StateManager = interaction.client.state
    user = interaction.user

    if not state.can_ping(user.id, location):
        wait = int(state.seconds_until_can_ping(user.id, location))
        await interaction.response.send_message(
            f"You can ping **{location}** again in {wait} second(s).", ephemeral=True
        )
        return

    checkins = state.get_pingable_at(location)
    if not checkins:
        await interaction.response.send_message(
            f"Nobody is at **{location}** or arriving soon.", ephemeral=True
        )
        return

    state.record_ping(user.id, location)
    user_ids = list(dict.fromkeys(c["user_id"] for c in checkins))  # dedupe, keep order
    mentions = " ".join(f"<@{uid}>" for uid in user_ids)
    content = f"{user.mention} is looking for a swipe at **{location}**: {mentions}"

    ping_channel_id = state.get_ping_channel_id()
    if ping_channel_id:
        ping_channel = interaction.client.get_channel(ping_channel_id) or \
                       await interaction.client.fetch_channel(ping_channel_id)
        await ping_channel.send(content)
        await interaction.response.send_message(
            f"Pinged everyone at **{location}**!", ephemeral=True
        )
    else:
        await interaction.response.send_message(content)


class PingModal(discord.ui.Modal, title="Ping for a Swipe"):
    def __init__(self):
        super().__init__()
        self.hall = _location_select()
        self.add_item(discord.ui.Label(text="Dining hall", component=self.hall))

    async def on_submit(self, interaction: discord.Interaction):
        await handle_ping(interaction, self.hall.values[0])


# -----------------------------------------------------------------------------
# Request / claim
# -----------------------------------------------------------------------------

class RequestSwipesModal(discord.ui.Modal, title="Request Swipes"):
    def __init__(self):
        super().__init__()
        self.hall = _location_select()
        self.day = _day_select()
        self.time = _time_input()
        self.count = discord.ui.TextInput(
            placeholder="e.g. 1", default="1", min_length=1, max_length=2, required=True
        )
        self.add_item(discord.ui.Label(text="Dining hall", component=self.hall))
        self.add_item(discord.ui.Label(text="Day", component=self.day))
        self.add_item(discord.ui.Label(text="Time (optional if Now)", component=self.time))
        self.add_item(discord.ui.Label(text="How many swipes do you need?", component=self.count))

    async def on_submit(self, interaction: discord.Interaction):
        try:
            count = int(self.count.value.strip())
            if count < 1:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Swipe count must be a positive number.", ephemeral=True
            )
            return
        try:
            time_at = parse_when(self.day.values[0], self.time.value)
        except ValueError as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return

        location = self.hall.values[0]
        user = interaction.user
        interaction.client.state.add_request(user.id, user.display_name, location, count, time_at)

        await interaction.response.send_message("Your request has been posted!", ephemeral=True)
        await send_log(
            interaction.client,
            f"{user.mention} is requesting **{count}** swipe(s) at **{location}** — {_when_text(time_at)}.",
        )
        await refresh_panel(interaction.client)


def _request_summary(r: dict) -> str:
    plural = "swipe" if r["count"] == 1 else "swipes"
    return f"{r['count']} {plural} @ {r['location']}"


class ClaimSelect(discord.ui.Select):
    def __init__(self, requests: list[dict]):
        options = [
            discord.SelectOption(
                label=f"{r['display_name']} · {_request_summary(r)}"[:100],
                description=("Now" if _is_now(r["time_at"]) else format_local(r["time_at"]))[:100],
                value=r["id"],
            )
            for r in requests[:25]
        ]
        super().__init__(placeholder="Pick a request to claim", options=options)

    async def callback(self, interaction: discord.Interaction):
        state: StateManager = interaction.client.state
        user = interaction.user
        request_id = self.values[0]
        result = state.claim_request(request_id, user.id, user.display_name)

        messages = {
            "own": "You can't claim your own request.",
            "full": "That request was just fully claimed.",
            "already": "You've already claimed that request.",
            "missing": "That request is no longer available.",
        }
        if result != "ok":
            await interaction.response.edit_message(content=messages[result], view=None)
            return

        r = state.get_request(request_id)
        await interaction.response.edit_message(content="Claimed! The requester has been notified.", view=None)
        await notify(
            interaction.client,
            f"{user.mention} claimed <@{r['user_id']}>'s request "
            f"({_request_summary(r)}, {_when_text(r['time_at'])}).",
        )
        await refresh_panel(interaction.client)


class ClaimView(discord.ui.View):
    def __init__(self, requests: list[dict]):
        super().__init__(timeout=60)
        self.add_item(ClaimSelect(requests))


# -----------------------------------------------------------------------------
# Leave / cancel
# -----------------------------------------------------------------------------

def _manage_items(state: StateManager, user_id: int) -> list[tuple[str, str, str]]:
    """(value, label, kind) for everything the user can remove."""
    items = []
    for c in state.get_user_checkins(user_id):
        when = "now" if _is_now(c["arrive_at"]) else format_local(c["arrive_at"])
        items.append((f"checkin:{c['id']}", f"Check-in: {c['location']} · {when}", "checkin"))
    for r in state.get_user_requests(user_id):
        when = "now" if _is_now(r["time_at"]) else format_local(r["time_at"])
        items.append((f"request:{r['id']}", f"Request: {_request_summary(r)} · {when}", "request"))
    for r in state.get_user_claims(user_id):
        items.append((f"claim:{r['id']}", f"Claim: {r['display_name']}'s request ({_request_summary(r)})", "claim"))
    return items


async def _remove_item(interaction: discord.Interaction, value: str) -> str:
    """Remove one item owned by the interaction user. Returns a confirmation message."""
    state: StateManager = interaction.client.state
    user = interaction.user
    kind, _, item_id = value.partition(":")

    if kind == "checkin":
        entry = state.get_checkin(item_id)
        if not entry or entry["user_id"] != user.id:
            return "That check-in no longer exists."
        state.remove_checkin(item_id)
        await send_log(interaction.client, f"{user.mention} left **{entry['location']}**.")
        msg = f"You've left **{entry['location']}**."
    elif kind == "request":
        r = state.get_request(item_id)
        if not r or r["user_id"] != user.id:
            return "That request no longer exists."
        state.cancel_request(item_id)
        claimers = " ".join(f"<@{c['user_id']}>" for c in r["claims"])
        await send_log(
            interaction.client,
            f"{user.mention} cancelled their request ({_request_summary(r)}). {claimers}".strip(),
        )
        msg = "Request cancelled."
    elif kind == "claim":
        r = state.get_request(item_id)
        if not r or not state.unclaim_request(item_id, user.id):
            return "That claim no longer exists."
        await notify(
            interaction.client,
            f"{user.mention} un-claimed <@{r['user_id']}>'s request ({_request_summary(r)}).",
        )
        msg = "Claim removed."
    else:
        return "Unknown item."

    await refresh_panel(interaction.client)
    return msg


class ManageSelect(discord.ui.Select):
    def __init__(self, items: list[tuple[str, str, str]]):
        super().__init__(
            placeholder="Pick something to remove",
            options=[discord.SelectOption(label=label[:100], value=value) for value, label, _ in items[:25]],
        )

    async def callback(self, interaction: discord.Interaction):
        msg = await _remove_item(interaction, self.values[0])
        await interaction.response.edit_message(content=msg, view=None)


class ManageView(discord.ui.View):
    def __init__(self, items: list[tuple[str, str, str]]):
        super().__init__(timeout=60)
        self.add_item(ManageSelect(items))


# -----------------------------------------------------------------------------
# Main panel view
# -----------------------------------------------------------------------------

class SwipeView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)  # Required for persistence across restarts

    @discord.ui.button(label="Check In", style=discord.ButtonStyle.green, custom_id="swipe:checkin", row=0)
    async def check_in(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(CheckInModal())

    @discord.ui.button(label="Ping", style=discord.ButtonStyle.blurple, custom_id="swipe:ping", row=0)
    async def ping(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PingModal())

    @discord.ui.button(label="Request Swipe", style=discord.ButtonStyle.gray, custom_id="swipe:request", row=1)
    async def request_swipes(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RequestSwipesModal())

    @discord.ui.button(label="Claim Request", style=discord.ButtonStyle.blurple, custom_id="swipe:claim", row=1)
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        requests = interaction.client.state.get_claimable_requests(interaction.user.id)
        if not requests:
            await interaction.response.send_message("No open requests to claim right now.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Which request do you want to claim?", view=ClaimView(requests), ephemeral=True
        )

    @discord.ui.button(label="Leave / Cancel", style=discord.ButtonStyle.red, custom_id="swipe:leave", row=2)
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button):
        items = _manage_items(interaction.client.state, interaction.user.id)
        if not items:
            await interaction.response.send_message(
                "You have no check-ins, requests, or claims.", ephemeral=True
            )
        elif len(items) == 1:
            msg = await _remove_item(interaction, items[0][0])
            await interaction.response.send_message(msg, ephemeral=True)
        else:
            await interaction.response.send_message(
                "What do you want to remove?", view=ManageView(items), ephemeral=True
            )
