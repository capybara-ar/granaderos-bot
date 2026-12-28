"""Valores internos. No hace falta tocar nada aca."""
from pathlib import Path

WARERA_API_BASE = "https://api2.warera.io/trpc"
STATE_FILE = Path(__file__).with_name("data") / "state.json"

AMOUNT_DECIMALS = 2
SESSION_TTL_MINUTES = 15       # tiempo para confirmar / donar antes de que el ticket expire
STAFF_TTL_HOURS = 48           # tiempo del staff para responder
CHECK_COOLDOWN_SECONDS = 15    # entre dos clicks en "Verificar"
CLOSE_AFTER_APPROVE_SECONDS = 30
CLOSE_AFTER_DENY_SECONDS = 10

# Campos del perfil de usuario (user.getUserLite)
USER_COUNTRY_KEYS = ("country", "countryId")
USER_MU_KEYS = ("mu", "muId")
USER_NAME_KEYS = ("username", "name")
ID_KEYS = ("_id", "id")
