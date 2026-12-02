# SwipesBot: Brittain, scheduled check-ins, claimable requests, unified buttons

## Context
Today the board has 3 halls, one check-in button and one ping button per hall, and check-in only means "I'm here now, for 1 hour". "Request Swipes" just sends a one-off message to the log channel, with nothing to follow up on. The goals:
- Add **Brittain** (Georgia Tech).
- Let people **plan check-ins in advance** (day + time), so group outings are easier. Users can have **multiple plans**.
- Make swipe requests **persistent and claimable**, shown in an **Active Requests** section on the main board, with who claimed each one.
- Merge the per-hall buttons into **one Check In** and **one Ping** button. Each opens a popup with a hall dropdown.

discord.py 2.7.1 is installed, so modals can contain dropdowns (`discord.ui.Label` wrapping `discord.ui.Select`). Every popup is a single modal.

## Decisions (from Q&A)
- Requests show on the **same main panel** (new embed section). No new channel.
- **Multiple** check-in plans per user.
- Check-in and Request popups both use **Hall dropdown + Day dropdown + Time text box**.
  - Day options: `Now`, `Today`, `Tomorrow`, then the next 5 dates (e.g. "Fri Oct 17"). Time blank = now/ASAP (only valid with Now/Today).
- Ping hits people **here now + arriving within 30 min**.

## Files to change

### `config.py`
- `LOCATIONS = ["Nav", "Willage", "DCT", "Brittain"]`. Every dropdown and embed section is built from this list, so Brittain appears everywhere automatically.
- New: `TIMEZONE = "America/New_York"`, `PING_UPCOMING_WINDOW_SECONDS = 1800`, `REQUEST_GRACE_SECONDS = 3600` (a request stays listed this long after its time), `SCHEDULE_DAYS_AHEAD = 7`.

### New `timeutil.py` (pure, no Discord)
- `day_options() -> list[tuple[label, value]]`: Now / Today / Tomorrow / next dates (value = ISO date or `"now"`).
- `parse_when(day_value, time_str) -> float` (unix ts) or raises `ValueError` with a user-facing message. Accepts `6pm`, `6:30 pm`, `18:30`, `noon`. Rejects times in the past (small grace) and times beyond `SCHEDULE_DAYS_AHEAD`. Uses `zoneinfo.ZoneInfo(TIMEZONE)`.

### `state.py`
Schema change: entries are keyed by a generated short id (`uuid4().hex[:8]`) instead of the user id.
- `checkins: {id: {user_id, display_name, location, arrive_at, expires_at}}`, where `expires_at = arrive_at + CHECK_IN_DURATION_SECONDS`.
- `requests: {id: {user_id, display_name, location, count, time_at, created_at, claims: [{user_id, display_name}]}}`
- `load()`: `setdefault("requests", {})`. **Migrate** old user-id-keyed checkins: if an entry lacks `user_id`, convert it using `arrive_at = expires_at - duration`.
- Check-in API: `add_checkin(user_id, name, location, arrive_at) -> id`. If the same user already has an overlapping plan at the same hall, replace it. Also `remove_checkin(id)`, `get_user_checkins(user_id)`, `get_checkins_at(location)` (returns here-now and upcoming, sorted by `arrive_at`), and `get_pingable_at(location)` (`arrive_at <= now + PING_UPCOMING_WINDOW` and not expired).
- Request API: `add_request(...) -> id`, `cancel_request(id)`, `get_open_requests()` (sorted by `time_at`), `get_user_requests(user_id)`, `claim_request(id, user_id, name) -> "ok" | "own" | "full" | "already" | "missing"` (number of claims capped at `count`), `unclaim_request(id, user_id)`, `get_user_claims(user_id)`.
- `prune_expired()` also prunes requests past `time_at + REQUEST_GRACE_SECONDS`. It returns whether anything changed.
- `check_in` / `check_out` / `is_checked_in` / `get_location` are replaced by the APIs above. Ping cooldown methods are unchanged.

### `views.py`
- **Remove** `LocationSelectView` and the 6 per-hall buttons. Keep `send_log`, `refresh_panel`, and the cooldown logic in `handle_ping`.
- Shared builders: `location_select()` and `day_select()` (from `timeutil.day_options()`), each wrapped in `discord.ui.Label`.
- `CheckInModal`: hall, day, time (optional). On submit: `parse_when`, then `add_checkin`, an ephemeral confirm ("Checked in at Nav now" / "Planned: Brittain, Fri 6:30pm"), `send_log`, and `refresh_panel`.
- `PingModal`: hall only. On submit: run the existing `handle_ping(interaction, location)` logic, but use `get_pingable_at`.
- `RequestSwipesModal` (reworked): hall, day, time, count. On submit: `add_request`, then `send_log` (keeps today's announcement), then `refresh_panel`.
- **Claim flow**: the button sends an ephemeral message with a `Select` of open, not-full requests that aren't the user's own (max 25). On pick: `claim_request`, then `refresh_panel`, then post `"<claimer> claimed <@requester>'s request (2 swipes @ Nav, Fri 6:30pm)"` to the ping channel (fallback: log channel) so the requester is notified.
- **Manage / Leave** (replaces Leave): an ephemeral `Select` listing the user's check-ins, requests, and claims (e.g. "❌ Check-in: Nav · now", "❌ Request: 2 @ Brittain · Fri 6pm", "❌ Claim: Dave's request"). Picking one removes it and refreshes the panel. If the user has exactly one item, remove it directly, like today's Leave.
- `SwipeView` buttons (persistent custom_ids):
  - Row 0: `Check In` (green, `swipe:checkin`) · `Ping` (blurple, `swipe:ping`)
  - Row 1: `Request Swipe` (gray, `swipe:request`) · `Claim Request` (blurple, `swipe:claim`)
  - Row 2: `Leave / Cancel` (red, `swipe:leave`)
- `build_panel_embed`: one field per hall, with **Here now** and **Upcoming** lines. Times use Discord timestamps (`<t:ts:t>`, `<t:ts:R>`), so each viewer sees their own local time. Then an **🙋 Active Requests** field, one line per request: `Dave · 2 swipes · Nav · <t:..:f> — ⏳ open` / `✅ claimed by Eve` / `1/2 claimed by Eve`. Add a helper that truncates a field to 1024 chars with "…and N more".

### `bot.py`
- `expiry_task`: call `refresh_panel` when `prune_expired()` changed anything. Also refresh every few ticks regardless, so "Upcoming" entries move to "Here now" and the relative times stay current.
- `on_ready`: call `refresh_panel(self)` once. The existing panel message still shows the old 9 buttons with old custom_ids until it is edited, so this swaps in the new view on boot.

## Verification
1. `uv run python -c "import timeutil; ..."`: spot-check `parse_when` with `6pm`, `18:30`, `noon`, `garbage`, and a past time, with day = today, tomorrow, and now.
2. `uv run python bot.py` against the test guild. Confirm the existing panel auto-updates to the new 5-button layout with 4 halls, including Brittain.
3. Check In → Brittain/Now → appears under "Here now". Check In → Nav/Tomorrow/6pm → appears under "Upcoming". Confirm both plans coexist.
4. Ping → Nav from a second account. Expect no one is pinged (the plan is tomorrow). Make a plan 15 min out and confirm it gets pinged. Confirm the cooldown still works.
5. Request Swipe → shows in Active Requests as open. Claim from another account: the panel shows "claimed by", the requester is mentioned, and claiming your own request is rejected.
6. Leave / Cancel lists all three item types, and removing each one updates the panel.
7. Temporarily lower the durations in config to confirm that expired check-ins and requests are pruned.
8. Restart the bot. State persists and buttons still respond (persistent view). Test old-format `swipe_state.json` migration with a hand-made entry.
