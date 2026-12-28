"""
CONFIGURACION - este es el unico archivo que tenes que editar.
(El token de Discord y la API key de WarEra van en el archivo .env)
"""
import os

from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
WARERA_API_KEY = os.getenv("WARERA_API_KEY", "")

# ---------------------------------------------------------------- Discord
GUILD_ID = 1462096098112962693

# Roles de comandantes a ocultar explícitamente en tickets y logs (heredados de la categoría STAFF)
HIDDEN_ROLE_IDS = [
    1462903646571331685,  # Mariscal de Granaderos
    1462904142816088242,  # Coronel de Patricios
    1576358478950301896,  # Coronel del Regimiento Iriarte
    1576358907474092213,  # Director de Lucky 38
]
# Compatibilidad: ya no se otorgan permisos de staff por rol; solo los ADMIN_USER_IDS aprueban/ven tickets y logs.
STAFF_ROLE_IDS: list[int] = []

# Admins: únicos con acceso a aprobar/denegar, tickets, logs, /unverify, /setup_panel y /debugapi
ADMIN_USER_IDS = [
    432010083212328960,   # .elmutt
    529120855586898013,   # masterexegamer
    1079931266398429266,  # capybara.ar
    577196905529081877,   # .kevin_2002
]

TICKETS_CATEGORY_ID = 1579380423807606855  # categoria donde se crean los tickets (0 = sin categoria)
LOG_CHANNEL_ID = 1579380542787428442       # canal de logs (0 = sin logs)

# ------------------------------------------- Nacionalidad -> rol de ciudadano
# "ID del pais en WarEra": ID del rol de Discord
COUNTRY_ROLES = {
    "6813b6d546e731854c7ac89c": 1569897268725944502,  # Puerto Rico
    "6873d0ea1758b40e712b5f2b": 1547432421291462688,  # Guinea
    "6813b6d546e731854c7ac832": 1575348008751464590,  # Argentina
    "6873d0ea1758b40e712b5f79": 1575347853579124797,  # Liberia
}

# Nacionalidad NO listada arriba: el usuario elige uno de estos tres y un admin aprueba
ROLE_FOREIGNER = 1579381486157697188
ROLE_DIPLOMAT = 1579381569481875579
ROLE_VISITOR = 1476652275555369023

ROLE_VERIFIED = 1579381718861746186  # rol extra para todos los verificados (0 = ninguno)
ROLE_VERIFIED_NAME = "Verificado"    # nombre esperado en Discord para ROLE_VERIFIED

# ------------------------------------------------------ MU aprobadas -> rol de MU
# Verificación independiente de la nacionalidad: si pertenece a una de estas MUs, se propone su rol de MU.
MU_ROLES = {
    "6892c2a0b289f75a7db9da16": 1462903255460745420,  # Granaderos a Caballo -> Granadero a Caballo
    "69628d69b3318b3a581cadb9": 1462903303087067228,  # Rgto de Patricios -> Soldado de Patricios
    "699752d2d35968ac934a22c8": 1576358397215772762,  # Rgto Tomas Iriarte -> Soldado del Regimiento Iriarte
    "6b0b47d0710b7fa5ca7b4e81": 1579612863096426581,  # Lucky 38 -> Operador Lucky 38
}
APPROVED_MU_IDS = list(MU_ROLES.keys())

# ------------------------------------------------------ Donacion
# Rango del monto aleatorio que el usuario debe donar a SU pais
DONATION_MIN = 0.1
DONATION_MAX = 5.0
