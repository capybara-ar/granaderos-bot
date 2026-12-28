"""Pure decision logic (no Discord, no network) so it is easy to test."""
import random
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional

import config
import constants as K
from warera_api import Donation

NON_MATCH_KEYS = ("foreigner", "diplomat", "visitor")

# Cached MU->role mapping (string keys) for O(1) lookups; built once at import time.
_MU_ROLES: dict[str, int] = {str(k): int(v) for k, v in config.MU_ROLES.items()}

# Cached country->role mapping (string keys) for O(1) lookups; built once at import time.
_COUNTRY_ROLES: dict[str, int] = {str(k): int(v) for k, v in config.COUNTRY_ROLES.items()}


@dataclass
class Outcome:
    needs_user_pick: bool             # kept for compatibility; always False now
    country_role_key: Optional[str]   # "country:<id>" | "visitor" | None (mu-only)
    mu_role_key: Optional[str]        # "mu:<id>" | None
    reason: str


def mu_approved(mu_id: Optional[str]) -> bool:
    return mu_id is not None and str(mu_id) in _MU_ROLES


def decide(country_id: Optional[str], mu_id: Optional[str]) -> Outcome:
    """
    Both roles require final admin approval:
    1. Nationality in COUNTRY_ROLES -> proposes that country's role (`country:<id>`).
    2. Otherwise, MU in MU_ROLES -> proposes that MU's role (`mu:<id>`), no status role.
    3. Neither -> proposes Visitor.
    """
    mu_key = f"mu:{mu_id}" if mu_approved(mu_id) else None

    if country_id and str(country_id) in _COUNTRY_ROLES:
        return Outcome(
            needs_user_pick=False,
            country_role_key=f"country:{country_id}",
            mu_role_key=mu_key,
            reason=f"nationality `{country_id}` matches",
        )

    if mu_key:
        return Outcome(
            needs_user_pick=False,
            country_role_key=None,
            mu_role_key=mu_key,
            reason=f"MU `{mu_id}` matches (nationality not on the list)",
        )

    return Outcome(
        needs_user_pick=False,
        country_role_key="visitor",
        mu_role_key=None,
        reason=f"nationality `{country_id or 'unknown'}` and MU not approved -> visitor",
    )


def build_role_keys(primary_key: Optional[str], mu_key: Optional[str] = None) -> list[str]:
    """Combine country/status role key with optional MU role key (preserving order, deduplicated)."""
    keys: list[str] = []
    for k in (primary_key, mu_key):
        if k and k not in keys:
            keys.append(k)
    return keys


def role_id_for(role_key: str) -> int:
    if role_key.startswith("country:"):
        return int(_COUNTRY_ROLES.get(role_key[8:], 0))
    if role_key.startswith("mu:"):
        return int(_MU_ROLES.get(role_key[3:], 0))
    return {
        "foreigner": config.ROLE_FOREIGNER,
        "diplomat": config.ROLE_DIPLOMAT,
        "visitor": config.ROLE_VISITOR,
    }.get(role_key, 0)


def managed_role_ids() -> set[int]:
    ids = {int(v) for v in config.COUNTRY_ROLES.values()}
    ids |= {int(v) for v in config.MU_ROLES.values()}
    ids |= {config.ROLE_FOREIGNER, config.ROLE_DIPLOMAT, config.ROLE_VISITOR}
    return {i for i in ids if i}


def generate_amount(taken: Iterable[float]) -> float:
    rng = random.SystemRandom()
    taken = set(taken)
    for _ in range(500):
        a = round(rng.uniform(config.DONATION_MIN, config.DONATION_MAX), K.AMOUNT_DECIMALS)
        if a >= config.DONATION_MIN and a > 0 and a not in taken:
            return a
    raise RuntimeError("No free donation amount left, widen DONATION_MIN/MAX")


def find_matching_donation(
    donations: Iterable[Donation],
    *,
    sender_id: str,
    receiver_ids: Iterable[str],
    amount: float,
    since: datetime,
    used: set[str],
) -> Optional[Donation]:
    """Donation from the user to one of `receiver_ids`, exact amount, made after `since`."""
    receivers = {str(r) for r in receiver_ids if r}
    for d in donations:
        if d.fingerprint in used or not d.is_country_donation:
            continue
        if d.sender_id != str(sender_id) or d.receiver_id not in receivers:
            continue
        if d.amount is None or round(d.amount * 100) != round(amount * 100):
            continue
        if d.created_at is None or d.created_at < since:  # fail closed on unknown time
            continue
        return d
    return None
