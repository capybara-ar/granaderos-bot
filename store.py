"""Tiny JSON persistence (sessions, verified links, used donations)."""
import json
import os
import secrets
from pathlib import Path
from typing import Optional, Set


class Store:
    def __init__(self, path) -> None:
        self.path = Path(path)
        self.sessions: dict[str, dict] = {}
        self.verified: dict[str, dict] = {}  # warera_id -> {discord_id, role, at}
        self.used_donations: Set[str] = set()
        self.panel: dict | None = None  # {channel_id, message_id} of the entry panel
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            data = json.loads(self.path.read_text("utf-8"))
            self.sessions = data.get("sessions", {})
            self.verified = data.get("verified", {})
            # Convert stored list to set for O(1) lookups; keep truncated list for JSON
            stored = data.get("used_donations", [])
            self.used_donations = set(stored[-5000:])
            self.panel = data.get("panel")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "sessions": self.sessions,
                    "verified": self.verified,
                    "used_donations": list(self.used_donations)[-5000:],
                    "panel": self.panel,
                },
                indent=1,
            ),
            "utf-8",
        )
        os.replace(tmp, self.path)

    def new_sid(self) -> str:
        while True:
            sid = secrets.token_hex(4)
            if sid not in self.sessions:
                return sid

    def open_session_for(self, discord_id: int) -> Optional[dict]:
        return next((s for s in self.sessions.values() if s["discord_id"] == discord_id), None)

    def pending_amounts(self) -> set[float]:
        return {s["amount"] for s in self.sessions.values() if s["status"] == "awaiting_donation"}

    def verified_wid_for(self, discord_id: int) -> Optional[str]:
        return next((w for w, v in self.verified.items() if v["discord_id"] == discord_id), None)
