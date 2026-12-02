# Deployment

A basic overview of how SwipesBot is run. It is a single long-running Python process (a Discord bot built on discord.py) with no web server, database, or build step.

## Requirements

- Python 3 (the current deployment runs 3.12)
- A Discord bot token
- An OpenRouter API key (used for the LLM-generated messages in `llm.py`)
- Outbound internet access (the bot connects out to Discord; no inbound ports need to be open)

## Configuration

Secrets are read from a `.env` file in the project root (gitignored):

```
DISCORD_TOKEN=...
OPENROUTER_API_KEY=...
```

Non-secret settings (locations, timings, timezone, personality) live in `config.py`.

## Setup

```bash
git clone <repo-url> SwipesBot
cd SwipesBot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt   # or: uv sync
# create .env as above
```

## Running

```bash
.venv/bin/python bot.py
```

The bot must be run from the project root, since `.env` and `swipe_state.json` are resolved relative to the working directory.

In production it runs as a Linux **systemd service** so it starts on boot and restarts automatically if it crashes. The unit is roughly:

```ini
[Unit]
Description=Swipes Bot
After=network.target

[Service]
User=<service user>
WorkingDirectory=<path to SwipesBot>
ExecStart=<path to SwipesBot>/.venv/bin/python bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Any process supervisor that keeps `bot.py` running and restarts it on failure (Docker with a restart policy, a PaaS worker process, etc.) would work equally well.

## Deploying changes

Deployment is manual; there is no CI/CD.

1. Pull or check out the desired commit on the host.
2. Install any new dependencies if `requirements.txt` changed.
3. Restart the process (with systemd: `sudo systemctl restart swipes-bot`). Python loads code once at startup, so changes take effect only after a restart.
4. Check the logs for errors and a successful connection to Discord (with systemd: `journalctl -u swipes-bot -f`).

Do not run a second copy of the bot with the same token while the service is up; both instances would respond to interactions.

## State

All persistent state is in `swipe_state.json` in the project root (gitignored). It holds:

- the IDs of the panel message and the ping/log channels
- active check-ins
- per-user ping cooldowns

The file is written atomically (temp file, then rename). It is low-stakes: if it is lost, re-run the `/setup` and `/setpingchannel` slash commands and the bot will recreate what it needs. Copy the file before deploying a version that changes `state.py`, in case you need to roll back.

## Rollback

Check out the previous commit, restore the previous `swipe_state.json` if the state format changed, and restart the process.
