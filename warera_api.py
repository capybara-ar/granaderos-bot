"""Minimal async client for the WarEra tRPC API (GET + JSON `input` query param)."""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

import aiohttp

import config
import constants as K

log = logging.getLogger("renaper.api")


class WarEraError(Exception):
    pass


# ----------------------------------------------------------------- helpers
def pick(d: Any, keys) -> Any:
    """First non-empty value of `d` under any of `keys`."""
    if not isinstance(d, dict):
        return None
    for k in keys:
        v = d.get(k)
        if v not in (None, "", []):
            return v
    return None


def as_id(v: Any) -> Optional[str]:
    """Turn 'abc', {'_id': 'abc'} or 123 into a string ID."""
    if v is None:
        return None
    if isinstance(v, dict):
        return as_id(pick(v, K.ID_KEYS))
    return str(v)


def parse_time(v: Any) -> Optional[datetime]:
    if v is None:
        return None
    try:
        if isinstance(v, (int, float)):
            seconds = v / 1000 if v > 1e11 else v
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def parse_amount(v: Any) -> Optional[float]:
    if isinstance(v, dict):
        v = pick(v, ("money", "amount"))
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ models
@dataclass
class Profile:
    id: str
    username: Optional[str]
    country_id: Optional[str]
    mu_id: Optional[str]
    avatar_url: Optional[str] = None
    level: Optional[int] = None
    raw: dict = field(repr=False, default_factory=dict)


@dataclass
class Donation:
    sender_id: Optional[str]
    receiver_id: Optional[str]
    amount: Optional[float]
    created_at: Optional[datetime]
    donation_id: Optional[str]
    is_country_donation: bool = True
    raw: dict = field(repr=False, default_factory=dict)

    @property
    def fingerprint(self) -> str:
        if self.donation_id:
            return f"id:{self.donation_id}"
        ts = self.created_at.isoformat() if self.created_at else "?"
        return f"{self.sender_id}|{self.receiver_id}|{self.amount}|{ts}"


def normalize_profile(raw: dict, requested_id: str) -> Profile:
    return Profile(
        id=as_id(pick(raw, K.ID_KEYS)) or requested_id,
        username=pick(raw, K.USER_NAME_KEYS),
        country_id=as_id(pick(raw, K.USER_COUNTRY_KEYS)),
        mu_id=as_id(pick(raw, K.USER_MU_KEYS)),
        avatar_url=raw.get("avatarUrl"),
        level=(raw.get("leveling") or {}).get("level") if isinstance(raw.get("leveling"), dict) else None,
        raw=raw,
    )


def normalize_donation(raw: dict) -> Donation:
    """Real transaction shape (from the working bot's logs):
    {_id, money, buyerId, sellerCountryId, transactionType:'donation', createdAt}
    Donations to an MU or a party carry muId/partyId-like fields and are NOT country donations."""
    to_other = any(raw.get(k) for k in ("muId", "sellerMuId", "partyId", "sellerPartyId"))
    return Donation(
        sender_id=as_id(raw.get("buyerId")),
        receiver_id=as_id(raw.get("sellerCountryId") or raw.get("countryId")),
        amount=parse_amount(raw.get("money")),
        created_at=parse_time(raw.get("createdAt")),
        donation_id=as_id(raw.get("_id")),
        is_country_donation=raw.get("transactionType") == "donation" and not to_other,
        raw=raw,
    )


def unwrap(payload: Any) -> Any:
    """tRPC wraps data in {"result": {"data": ...}} (maybe also {"json": ...})."""
    data = payload
    if isinstance(data, dict) and "result" in data:
        data = data["result"].get("data", data["result"])
    if isinstance(data, dict) and "json" in data and set(data) <= {"json", "meta"}:
        data = data["json"]
    return data


def extract_items(data: Any) -> list:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("items", "data", "donations", "results"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


# ------------------------------------------------------------------ client
class WarEraAPI:
    def __init__(self) -> None:
        self._session: Optional[aiohttp.ClientSession] = None
        self._sem = asyncio.Semaphore(3)
        self._country_cache: dict[str, tuple[float, dict]] = {}

    async def _http(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            headers = {"Accept": "application/json"}
            if config.WARERA_API_KEY:
                headers["Authorization"] = f"Bearer {config.WARERA_API_KEY}"
                headers["X-API-Key"] = config.WARERA_API_KEY
            self._session = aiohttp.ClientSession(
                headers=headers, timeout=aiohttp.ClientTimeout(total=15)
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def call(self, procedure: str, params: dict) -> Any:
        """POST with a JSON body, exactly like the working Node bot (gameApi.js)."""
        url = f"{K.WARERA_API_BASE}/{procedure}"
        last = "unknown error"
        for attempt in range(3):
            async with self._sem:
                try:
                    http = await self._http()
                    async with http.post(url, json=params) as resp:
                        text = await resp.text()
                        if resp.status == 429 or resp.status >= 500:
                            wait = float(resp.headers.get("ratelimit-reset", 2))
                            last = f"HTTP {resp.status}"
                            await asyncio.sleep(min(wait, 10))
                            continue
                        try:
                            payload = json.loads(text)
                        except ValueError:
                            raise WarEraError(f"{procedure}: HTTP {resp.status}: {text[:200]}")
                        if isinstance(payload, dict) and payload.get("error"):
                            msg = (payload["error"] or {}).get("message", payload["error"])
                            raise WarEraError(f"{procedure}: {msg}")
                        return unwrap(payload)
                except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                    last = repr(e)
                    await asyncio.sleep(1 + attempt)
        raise WarEraError(f"{procedure} failed: {last}")

    # ---- endpoints
    async def get_user_raw(self, user_id: str) -> dict:
        data = await self.call("user.getUserLite", {"userId": user_id})
        if not isinstance(data, dict):
            raise WarEraError("Unexpected response for user.getUserLite")
        return data

    async def get_country(self, country_id: Optional[str]) -> dict:
        """{'name': ..., 'code': 'AR'} (cached 6h). Never raises: falls back to the ID."""
        if not country_id:
            return {"name": None, "code": None}
        hit = self._country_cache.get(country_id)
        if hit and hit[0] > time.time():
            return hit[1]
        try:
            data = await self.call("country.getCountryById", {"countryId": country_id})
            info = {"name": (data or {}).get("name"), "code": (data or {}).get("code")}
        except WarEraError:
            return {"name": None, "code": None}
        self._country_cache[country_id] = (time.time() + 6 * 3600, info)
        return info

    async def get_mu_name(self, mu_id: Optional[str]) -> Optional[str]:
        if not mu_id:
            return None
        try:
            return ((await self.call("mu.getById", {"muId": mu_id})) or {}).get("name")
        except WarEraError:
            return None

    async def get_user(self, user_id: str) -> Profile:
        return normalize_profile(await self.get_user_raw(user_id), user_id)

    async def fetch_donations(self, sender_id: str, country_ids, since: datetime) -> list[Donation]:
        """Recent donations of `sender_id` to each country in `country_ids` (newest first)."""
        out: list[Donation] = []
        for country_id in {c for c in country_ids if c}:
            cursor = None
            for _ in range(3):
                params = {"userId": sender_id, "countryId": country_id,
                          "transactionType": "donation", "limit": 20}
                if cursor:
                    params["cursor"] = cursor
                data = await self.call("transaction.getPaginatedTransactions", params)
                page = [normalize_donation(i) for i in extract_items(data) if isinstance(i, dict)]
                out.extend(page)
                cursor = data.get("nextCursor") if isinstance(data, dict) else None
                times = [d.created_at for d in page if d.created_at]
                if not page or not cursor or (times and min(times) < since):
                    break
        return out

    async def get_donations_raw(self, sender_id: str, country_id: str, limit: int = 3) -> Any:
        return await self.call(
            "transaction.getPaginatedTransactions",
            {"userId": sender_id, "countryId": country_id, "transactionType": "donation", "limit": limit},
        )

    async def search_user(self, text: str) -> Optional[Profile]:
        """Find a user by name (donation still proves ownership, so a wrong match is harmless)."""
        data = await self.call("search.searchAnything", {"searchText": text})
        ids = (data or {}).get("userIds") or []
        fallback = None
        for uid in ids[:5]:
            try:
                p = await self.get_user(uid)
            except WarEraError:
                continue
            if (p.username or "").lower() == text.strip().lower():
                return p
            fallback = fallback or p
        return fallback
