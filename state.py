import json
import os
import time
import uuid

from config import (
    CHECK_IN_DURATION_SECONDS,
    PING_COOLDOWN_SECONDS,
    PING_UPCOMING_WINDOW_SECONDS,
    REQUEST_GRACE_SECONDS,
    STATE_FILE,
)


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
            self._migrate_checkins()
        except Exception as e:
            print(f"[state] Failed to load state ({e}), starting fresh.")
            self._data = self._empty()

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
        for cid, c in list(self._data["checkins"].items()):
            if (
                c["user_id"] == user_id
                and c["location"] == location
                and abs(c["arrive_at"] - arrive_at) < CHECK_IN_DURATION_SECONDS
            ):
                del self._data["checkins"][cid]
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
        self.save()
        return rid

    def get_request(self, request_id: str) -> dict | None:
        r = self._data["requests"].get(request_id)
        return {"id": request_id, **r} if r else None

    def cancel_request(self, request_id: str) -> dict | None:
        entry = self._data["requests"].pop(request_id, None)
        if entry:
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
        self.save()
        return "ok"

    def unclaim_request(self, request_id: str, user_id: int) -> bool:
        r = self._data["requests"].get(request_id)
        if r is None:
            return False
        before = len(r["claims"])
        r["claims"] = [c for c in r["claims"] if c["user_id"] != user_id]
        if len(r["claims"]) != before:
            self.save()
            return True
        return False

    def get_user_claims(self, user_id: int) -> list[dict]:
        """Requests the user has claimed."""
        return [r for r in self.get_open_requests() if any(c["user_id"] == user_id for c in r["claims"])]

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
