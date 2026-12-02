import json
import os
import time
import uuid

from config import (
    CHECK_IN_DURATION_SECONDS,
    LEADERBOARD_SEASON,
    PING_COOLDOWN_SECONDS,
    PING_UPCOMING_WINDOW_SECONDS,
    REQUEST_GRACE_SECONDS,
    STATE_FILE,
)


# (display name, stats field) for each leaderboard category
LEADERBOARD_CATEGORIES = [
    ("The biggest", "requested"),
    ("The most generous", "claimed"),
    ("The most chronically at the dining hall", "checkins"),
]


def _new_id() -> str:
    return uuid.uuid4().hex[:8]


class StateManager:
    def __init__(self, filepath: str = STATE_FILE):
        self._filepath = filepath
        self._data: dict = self._empty()

    def _empty(self) -> dict:
        return {
            "panel": None,
            "ping_channel_id": None,
            "log_channel_id": None,
            "checkins": {},
            "requests": {},
            "ping_cooldowns": {},
            "persona": None,
            "stats": {"season": LEADERBOARD_SEASON, "users": {}},
        }

    # -------------------------------------------------------------------------
    # Persistence
    # -------------------------------------------------------------------------

    def load(self) -> None:
        if not os.path.exists(self._filepath):
            self._data = self._empty()
            return
        try:
            with open(self._filepath, "r") as f:
                data = json.load(f)
            # Basic schema validation
            if not isinstance(data.get("checkins"), dict):
                raise ValueError("bad schema")
            self._data = data
            self._data.setdefault("panel", None)
            self._data.setdefault("ping_channel_id", None)
            self._data.setdefault("log_channel_id", None)
            self._data.setdefault("requests", {})
            self._data.setdefault("ping_cooldowns", {})
            self._data.setdefault("persona", None)
            self._load_stats()
            self._migrate_checkins()
        except Exception as e:
            print(f"[state] Failed to load state ({e}), starting fresh.")
            self._data = self._empty()

    def _load_stats(self) -> None:
        """Ensure the leaderboard tally exists; archive it if the configured season changed."""
        stats = self._data.get("stats")
        if not isinstance(stats, dict) or not isinstance(stats.get("users"), dict):
            self._data["stats"] = {"season": LEADERBOARD_SEASON, "users": {}}
            return
        old_season = stats.get("season")
        if old_season != LEADERBOARD_SEASON:
            if stats["users"] and old_season:
                stats.setdefault("past", {})[old_season] = stats["users"]
            stats["users"] = {}
            stats["season"] = LEADERBOARD_SEASON

    def _migrate_checkins(self) -> None:
        """Old format was keyed by user id with no user_id/arrive_at fields."""
        migrated = {}
        for key, entry in self._data["checkins"].items():
            if "user_id" not in entry:
                entry = {
                    **entry,
                    "user_id": int(key),
                    "arrive_at": entry["expires_at"] - CHECK_IN_DURATION_SECONDS,
                }
                key = _new_id()
            migrated[key] = entry
        self._data["checkins"] = migrated

    # actually update the json by creating a temp file and replacing the current json
    def save(self) -> None:
        tmp = self._filepath + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, self._filepath)

    # -------------------------------------------------------------------------
    # Panel
    # -------------------------------------------------------------------------

    def get_panel(self) -> dict | None:
        return self._data.get("panel")

    def set_panel(self, channel_id: int | None, message_id: int | None) -> None:
        if channel_id is None or message_id is None:
            self._data["panel"] = None
        else:
            self._data["panel"] = {"channel_id": channel_id, "message_id": message_id}
        self.save()

    def clear_panel(self) -> None:
        self._data["panel"] = None
        self.save()

    # -------------------------------------------------------------------------
    # Channels
    # -------------------------------------------------------------------------

    def get_ping_channel_id(self) -> int | None:
        return self._data.get("ping_channel_id")

    def set_ping_channel_id(self, channel_id: int) -> None:
        self._data["ping_channel_id"] = channel_id
        self.save()

    def get_log_channel_id(self) -> int | None:
        return self._data.get("log_channel_id")

    def set_log_channel_id(self, channel_id: int) -> None:
        self._data["log_channel_id"] = channel_id
        self.save()

    # -------------------------------------------------------------------------
    # Bot persona
    # -------------------------------------------------------------------------

    def get_persona(self) -> dict | None:
        return self._data.get("persona")

    def set_persona(self, name: str, next_change_at: float) -> None:
        self._data["persona"] = {"name": name, "next_change_at": next_change_at}
        self.save()

    # -------------------------------------------------------------------------
    # Check-ins (a user may hold several, one per planned visit)
    # -------------------------------------------------------------------------

    def add_checkin(self, user_id: int, display_name: str, location: str, arrive_at: float) -> str:
        """Add a check-in. A plan by the same user at the same hall that overlaps in time is replaced."""
        replaced = False
        for cid, c in list(self._data["checkins"].items()):
            if (
                c["user_id"] == user_id
                and c["location"] == location
                and abs(c["arrive_at"] - arrive_at) < CHECK_IN_DURATION_SECONDS
            ):
                del self._data["checkins"][cid]
                replaced = True
        if not replaced:  # re-checking in at the same hall within the window doesn't score again
            self._bump(user_id, display_name, "checkins", 1)
        cid = _new_id()
        self._data["checkins"][cid] = {
            "user_id": user_id,
            "display_name": display_name,
            "location": location,
            "arrive_at": arrive_at,
            "expires_at": arrive_at + CHECK_IN_DURATION_SECONDS,
        }
        self.save()
        return cid

    def get_checkin(self, checkin_id: str) -> dict | None:
        return self._data["checkins"].get(checkin_id)

    def remove_checkin(self, checkin_id: str) -> dict | None:
        entry = self._data["checkins"].pop(checkin_id, None)
        if entry:
            self._bump(entry["user_id"], entry["display_name"], "checkins", -1)
            self.save()
        return entry

    def get_user_checkins(self, user_id: int) -> list[dict]:
        return sorted(
            ({"id": cid, **c} for cid, c in self._data["checkins"].items() if c["user_id"] == user_id),
            key=lambda c: c["arrive_at"],
        )

    def get_checkins_at(self, location: str) -> list[dict]:
        """All non-expired check-ins (here now and upcoming) at a hall, soonest first."""
        now = time.time()
        return sorted(
            (
                {"id": cid, **c}
                for cid, c in self._data["checkins"].items()
                if c["location"] == location and c["expires_at"] > now
            ),
            key=lambda c: c["arrive_at"],
        )

    def get_pingable_at(self, location: str) -> list[dict]:
        """Check-ins that are here now or arriving within the ping window."""
        cutoff = time.time() + PING_UPCOMING_WINDOW_SECONDS
        return [c for c in self.get_checkins_at(location) if c["arrive_at"] <= cutoff]

    # -------------------------------------------------------------------------
    # Swipe requests
    # -------------------------------------------------------------------------

    def add_request(self, user_id: int, display_name: str, location: str, count: int, time_at: float) -> str:
        rid = _new_id()
        self._data["requests"][rid] = {
            "user_id": user_id,
            "display_name": display_name,
            "location": location,
            "count": count,
            "time_at": time_at,
            "created_at": time.time(),
            "claims": [],
        }
        self._bump(user_id, display_name, "requested", count)
        self.save()
        return rid

    def get_request(self, request_id: str) -> dict | None:
        r = self._data["requests"].get(request_id)
        return {"id": request_id, **r} if r else None

    def cancel_request(self, request_id: str) -> dict | None:
        entry = self._data["requests"].pop(request_id, None)
        if entry:
            self._bump(entry["user_id"], entry["display_name"], "requested", -entry["count"])
            for c in entry["claims"]:
                self._bump(c["user_id"], c["display_name"], "claimed", -1)
            self.save()
        return entry

    def get_open_requests(self) -> list[dict]:
        """All listed requests (claimed or not), soonest first."""
        return sorted(
            ({"id": rid, **r} for rid, r in self._data["requests"].items()),
            key=lambda r: r["time_at"],
        )

    def get_user_requests(self, user_id: int) -> list[dict]:
        return [r for r in self.get_open_requests() if r["user_id"] == user_id]

    def get_claimable_requests(self, user_id: int) -> list[dict]:
        """Requests this user could claim: not their own, not full, not already claimed by them."""
        return [
            r for r in self.get_open_requests()
            if r["user_id"] != user_id
            and len(r["claims"]) < r["count"]
            and all(c["user_id"] != user_id for c in r["claims"])
        ]

    def claim_request(self, request_id: str, user_id: int, display_name: str) -> str:
        """Returns "ok" | "own" | "full" | "already" | "missing"."""
        r = self._data["requests"].get(request_id)
        if r is None:
            return "missing"
        if r["user_id"] == user_id:
            return "own"
        if any(c["user_id"] == user_id for c in r["claims"]):
            return "already"
        if len(r["claims"]) >= r["count"]:
            return "full"
        r["claims"].append({"user_id": user_id, "display_name": display_name})
        self._bump(user_id, display_name, "claimed", 1)
        self.save()
        return "ok"

    def unclaim_request(self, request_id: str, user_id: int) -> bool:
        r = self._data["requests"].get(request_id)
        if r is None:
            return False
        before = len(r["claims"])
        r["claims"] = [c for c in r["claims"] if c["user_id"] != user_id]
        if len(r["claims"]) != before:
            self._bump(user_id, None, "claimed", -1)
            self.save()
            return True
        return False

    def get_user_claims(self, user_id: int) -> list[dict]:
        """Requests the user has claimed."""
        return [r for r in self.get_open_requests() if any(c["user_id"] == user_id for c in r["claims"])]

    # -------------------------------------------------------------------------
    # Leaderboard (running tally that survives requests/check-ins being deleted)
    # -------------------------------------------------------------------------

    def _bump(self, user_id: int, display_name: str | None, field: str, delta: int) -> None:
        """Adjust a user's score (never below 0). Caller is responsible for save()."""
        users = self._data["stats"]["users"]
        u = users.setdefault(
            str(user_id),
            {"display_name": display_name or "someone", "requested": 0, "claimed": 0, "checkins": 0},
        )
        if display_name:
            u["display_name"] = display_name
        u[field] = max(0, u.get(field, 0) + delta)

    def get_season(self) -> str:
        return self._data["stats"]["season"]

    def get_leaderboard(self, field: str, limit: int = 10) -> list[tuple[str, int]]:
        """(display_name, score) pairs, highest first, zeros dropped."""
        rows = [
            (u["display_name"], u.get(field, 0))
            for u in self._data["stats"]["users"].values()
            if u.get(field, 0) > 0
        ]
        rows.sort(key=lambda r: (-r[1], r[0].lower()))
        return rows[:limit]

    def _rank(self, user_id: int, field: str) -> tuple[int, int] | None:
        """(rank, score) for a user in a category, or None if they have no score."""
        users = self._data["stats"]["users"]
        mine = users.get(str(user_id), {}).get(field, 0)
        if mine <= 0:
            return None
        return 1 + sum(1 for u in users.values() if u.get(field, 0) > mine), mine

    def standings_context(self, author_id: int | None = None) -> str:
        """Compact plain-text standings for the LLM: top 3 per category plus the author's own rank."""
        lines = [f"Leaderboard ({self.get_season()}):"]
        for label, field in LEADERBOARD_CATEGORIES:
            top = self.get_leaderboard(field, 3)
            body = ", ".join(f"{n} ({s})" for n, s in top) if top else "no entries yet"
            lines.append(f'- "{label}": {body}')
        if author_id is not None:
            mine = []
            for label, field in LEADERBOARD_CATEGORIES:
                r = self._rank(author_id, field)
                if r:
                    mine.append(f'#{r[0]} in "{label}" ({r[1]})')
            lines.append("The person talking: " + (", ".join(mine) if mine else "not on the leaderboard yet"))
        return "\n".join(lines)

    # -------------------------------------------------------------------------
    # Expiry
    # -------------------------------------------------------------------------

    def prune_expired(self) -> bool:
        """Remove expired check-ins and stale requests. Returns True if anything changed."""
        now = time.time()
        expired_checkins = [cid for cid, c in self._data["checkins"].items() if c["expires_at"] <= now]
        stale_requests = [
            rid for rid, r in self._data["requests"].items()
            if r["time_at"] + REQUEST_GRACE_SECONDS <= now
        ]
        for cid in expired_checkins:
            del self._data["checkins"][cid]
        for rid in stale_requests:
            del self._data["requests"][rid]
        changed = bool(expired_checkins or stale_requests)
        if changed:
            self.save()
        return changed

    # -------------------------------------------------------------------------
    # Ping cooldown
    # -------------------------------------------------------------------------

    def can_ping(self, user_id: int, location: str) -> bool:
        cooldowns = self._data["ping_cooldowns"].get(location, {})
        last = cooldowns.get(str(user_id), 0)
        return time.time() - last >= PING_COOLDOWN_SECONDS

    def record_ping(self, user_id: int, location: str) -> None:
        self._data["ping_cooldowns"].setdefault(location, {})
        self._data["ping_cooldowns"][location][str(user_id)] = time.time()
        self.save()

    def seconds_until_can_ping(self, user_id: int, location: str) -> float:
        cooldowns = self._data["ping_cooldowns"].get(location, {})
        last = cooldowns.get(str(user_id), 0)
        return max(0.0, PING_COOLDOWN_SECONDS - (time.time() - last))
