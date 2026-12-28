"""Discord handlers and UI for the WarEra verification bot."""
import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Optional

import discord

import config
import constants as K
import verification_logic as logic
from warera_api import WarEraAPI, WarEraError
from store import Store

log = logging.getLogger("renaper")

store = Store(K.STATE_FILE)
api = WarEraAPI()


def flag(code: Optional[str]) -> str:
    if not code or len(code) != 2:
        return ""
    return "".join(chr(0x1F1E6 - 65 + ord(c)) for c in code.upper())


def role_label(role_key: str, s: Optional[dict] = None) -> str:
    if role_key.startswith("country:"):
        name = (s or {}).get("country_name") or role_key[8:]
        return f"Ciudadano de {name}"
    if role_key.startswith("mu:"):
        return (s or {}).get("mu_name") or role_key[3:]
    return {
        "diplomat": "Embajador Diplomático",
        "foreigner": "Internacional",
        "visitor": "Visitante",
    }.get(role_key, role_key)


# ================================================================== helpers
def is_admin(user: discord.abc.User) -> bool:
    return user.id in config.ADMIN_USER_IDS


def is_staff(user: discord.abc.User) -> bool:
    return is_admin(user)


async def resolve_admin_members(guild: discord.Guild) -> list[discord.Member]:
    members: list[discord.Member] = []
    for uid in config.ADMIN_USER_IDS:
        m = guild.get_member(uid)
        if m is None:
            try:
                m = await guild.fetch_member(uid)
            except discord.HTTPException:
                m = None
        if m is not None:
            members.append(m)
    return members


async def sync_discord_setup(guild: discord.Guild) -> None:
    """Asegura el nombre del rol Verificado y restringe #logs solo a los admins."""
    if config.ROLE_VERIFIED and getattr(config, "ROLE_VERIFIED_NAME", ""):
        role = guild.get_role(config.ROLE_VERIFIED)
        if role and role.name != config.ROLE_VERIFIED_NAME:
            try:
                await role.edit(name=config.ROLE_VERIFIED_NAME, reason="Ajuste de nombre rol verificado")
                log.info("Rol %s renombrado a %s", role.id, config.ROLE_VERIFIED_NAME)
            except discord.HTTPException as e:
                log.warning("No pude renombrar ROLE_VERIFIED: %s", e)

    if config.LOG_CHANNEL_ID:
        log_ch = guild.get_channel(config.LOG_CHANNEL_ID)
        if isinstance(log_ch, discord.TextChannel):
            overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                guild.me: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True, embed_links=True
                ),
            }
            for rid in getattr(config, "HIDDEN_ROLE_IDS", ()):
                role = guild.get_role(rid)
                if role:
                    overwrites[role] = discord.PermissionOverwrite(view_channel=False)
            for admin in await resolve_admin_members(guild):
                overwrites[admin] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True
                )
            try:
                await log_ch.edit(overwrites=overwrites, reason="Canal de logs privado solo para admins")
                log.info("Permisos de #%s restringidos solo a admins", log_ch.name)
            except discord.HTTPException as e:
                log.warning("No pude actualizar permisos de logs: %s", e)


async def log_embed(guild: discord.Guild, title: str, color: int, s: Optional[dict] = None, extra: str = "") -> None:
    """Send an embed to the configured log channel."""
    log.info("%s %s", title, extra)
    if not config.LOG_CHANNEL_ID:
        return
    ch = guild.get_channel(config.LOG_CHANNEL_ID)
    if not ch:
        return
    e = discord.Embed(title=title, color=color, timestamp=datetime.now(timezone.utc))
    if s:
        e.add_field(name="Discord", value=f"<@{s['discord_id']}>", inline=True)
        e.add_field(
            name="WarEra",
            value=f"[{s.get('username')}](https://app.warera.io/user/{s['warera_id']})",
            inline=True,
        )
        e.add_field(name="País", value=f"{flag(s.get('country_code'))} {s.get('country_name') or s.get('country_id')}", inline=True)
        e.add_field(name="MU", value=s.get("mu_name") or s.get("mu_id") or "—", inline=True)
    if extra:
        e.description = extra
    try:
        await ch.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass


async def apply_roles(guild: discord.Guild, discord_id: int, role_keys: list[str]) -> None:
    """Reemplaza los roles gestionados por los de `role_keys` (+ Verificado solo si hay MU verificada)."""
    targets: list[discord.Role] = []
    for rk in role_keys:
        role_id = logic.role_id_for(rk)
        target = guild.get_role(role_id) if role_id else None
        if target is None:
            raise RuntimeError(f"El rol para '{rk}' no existe o no está configurado")
        if target not in targets:
            targets.append(target)
    try:
        member = guild.get_member(discord_id) or await guild.fetch_member(discord_id)
    except discord.NotFound:
        raise RuntimeError("El usuario ya no está en el servidor")

    target_ids = {t.id for t in targets}
    managed = logic.managed_role_ids()
    remove = [r for r in member.roles if r.id in managed and r.id not in target_ids]
    add = [t for t in targets if t not in member.roles]
    if config.ROLE_VERIFIED:
        extra = guild.get_role(config.ROLE_VERIFIED)
        if extra:
            if any(rk.startswith("mu:") for rk in role_keys):
                if extra not in member.roles and extra not in add:
                    add.append(extra)
            elif extra in member.roles:
                remove.append(extra)
    if remove:
        await member.remove_roles(*remove, reason="Verificación WarEra")
    if add:
        await member.add_roles(*add, reason="Verificación WarEra")


def rename_channel(channel, name: str) -> None:
    """Renombra el canal en segundo plano (Discord limita los renombres y no queremos bloquear)."""
    async def _go():
        try:
            await asyncio.wait_for(channel.edit(name=name[:90]), timeout=20)
        except Exception:
            pass
    # Fire‑and‑forget: the task lives until the bot shuts down.
    # If we wanted a guaranteed completion we could track it, but for renames
    # the small risk of loss on restart is acceptable.
    asyncio.create_task(_go())


async def close_ticket(guild: discord.Guild, session: dict, delay: int = 0) -> None:
    """Close a verification ticket: remove from store, delete channel, optional delay."""
    store.sessions.pop(session["sid"], None)
    store.save()
    if delay:
        await asyncio.sleep(delay)
    ch = guild.get_channel(session.get("channel_id", 0))
    if ch:
        try:
            await ch.delete(reason="Ticket de verificación cerrado")
        except discord.HTTPException:
            pass


def parse_warera_id(text: str) -> Optional[str]:
    """ID de 24 caracteres hex, o un link de perfil que lo contenga. Otra cosa = nombre de usuario."""
    m = re.search(r"\b[0-9a-fA-F]{24}\b", text)
    return m.group(0).lower() if m else None


# ============================================================ embeds / vistas
def panel_embed() -> discord.Embed:
    e = discord.Embed(
        title="Bienvenido a las Fuerzas Armadas",
        color=0x74ACDF,
        description=(
            "Para acceder al servidor debés identificarte.\n\n"
            "Vas a verificar tu cuenta donando una pequeña cantidad de monedas a tu país. Tené listo tu nombre de usuario, ID de jugador o enlace de perfil de WarEra.\n\n"
            "**Hacé clic en el botón de abajo para comenzar tu solicitud de ingreso.**"
        ),
        timestamp=datetime.now(timezone.utc),
    )
    e.set_footer(text="Argentina / Guinea / Puerto Rico / Liberia")
    return e


def profile_embed(
    s: dict,
    status: str,
    prompt: Optional[str] = None,
    role_field: Optional[tuple[str, str]] = None,
) -> discord.Embed:
    STATUS = {
        "confirm": ("🕐 Esperando que confirmes", 0x95A5A6),
        "donate": ("💸 Esperando tu donación", 0xF1C40F),
        "pick": ("🕐 Eligiendo tu rol", 0xF1C40F),
        "review": ("🔎 Esperando aprobación admin", 0x74ACDF),
        "approved": ("✅ Aprobado", 0x2ECC71),
        "denied": ("❌ Denegado", 0xED4245),
        "expired": ("⌛ Expirado", 0x95A5A6),
    }
    text, color = STATUS[status]
    fl = flag(s.get("country_code"))
    e = discord.Embed(
        title=f"{fl} {s.get('username') or '?'}".strip(),
        url=f"https://app.warera.io/user/{s['warera_id']}",
        color=color,
        description=prompt,
        timestamp=datetime.now(timezone.utc),
    )
    if (s.get("avatar_url") or "").startswith("http"):
        e.set_thumbnail(url=s["avatar_url"])
    cname = s.get("country_name") or s.get("country_id") or "Desconocido"
    country = f"{fl} [{cname}](https://app.warera.io/country/{s['country_id']})" if s.get("country_id") else cname
    mu = (
        f"[{s.get('mu_name') or s['mu_id']}](https://app.warera.io/mu/{s['mu_id']})"
        if s.get("mu_id")
        else "Ninguna"
    )
    e.add_field(name="Discord", value=f"<@{s['discord_id']}>", inline=True)
    e.add_field(name="Nivel", value=str(s.get("level") or "?"), inline=True)
    e.add_field(name="País", value=country, inline=True)
    e.add_field(name="MU", value=mu, inline=True)
    e.add_field(name="Estado", value=text, inline=True)
    if role_field:
        e.add_field(name=role_field[0], value=role_field[1], inline=True)
    return e


def donation_embed(s: dict) -> discord.Embed:
    expires = datetime.fromtimestamp(s["created_at"] + K.SESSION_TTL_MINUTES * 60, tz=timezone.utc)
    country = f"[{s.get('country_name') or s['donation_country_id']}](https://app.warera.io/country/{s['donation_country_id']})"
    e = discord.Embed(title="💸 Verificación por donación", color=0xF1C40F)
    e.description = (
        "Para verificar tu identidad, doná exactamente **{} monedas** a tu país desde tu cuenta de WarEra.\n\n"
        "Pasos:\n1️⃣ Doná el monto exacto a tu país (no a una MU ni a un partido).\n2️⃣ Presioná el botón **Verificar**.\n\n"
        "⚠️ Las monedas donadas no se devuelven."
    ).format(f"{s['amount']:.{K.AMOUNT_DECIMALS}f}")
    e.add_field(name="Monto exacto", value=f"**`{s['amount']:.{K.AMOUNT_DECIMALS}f}`**", inline=True)
    e.add_field(name="Tu país", value=country, inline=True)
    e.add_field(name="Vence", value=discord.utils.format_dt(expires, "R"), inline=True)
    return e


def make_row(sid: str, items: list[tuple[str, Optional[str]]]) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for act, arg in items:
        view.add_item(ActionButton(act, sid, arg))
    return view


S = discord.ButtonStyle
STYLES = {
    "start": ("Iniciar solicitud", S.primary),
    "confirm": ("Soy yo", S.success),
    "notme": ("No soy yo", S.danger),
    "check": ("Verificar", S.success),
    "cancel": ("Cancelar", S.secondary),
}
ARG_STYLES = {
    ("pick", "foreigner"): ("Internacional", S.primary),
    ("pick", "diplomat"): ("Embajador Diplomático", S.primary),
    ("pick", "visitor"): ("Visitante", S.primary),
    ("staff", "approve"): ("Aprobar propuesto", S.success),
    ("staff", "foreigner"): ("Asignar Internacional", S.secondary),
    ("staff", "diplomat"): ("Asignar Embajador Diplomático", S.secondary),
    ("staff", "visitor"): ("Asignar Visitante", S.secondary),
    ("staff", "deny"): ("Denegar", S.danger),
}


class ActionButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"rnp:(?P<act>[a-z]+):(?P<sid>[0-9a-f]+)(?::(?P<arg>[a-z]+))?",
):
    """Una sola clase de botón persistente para todo el flujo (sobrevive a reinicios)."""

    def __init__(self, act: str, sid: str, arg: Optional[str] = None) -> None:
        self.act, self.sid, self.arg = act, sid, arg
        label, style = ARG_STYLES[(act, arg)] if arg else STYLES[act]
        cid = f"rnp:{act}:{sid}" + (f":{arg}" if arg else "")
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=cid))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["act"], match["sid"], match["arg"])

    async def callback(self, interaction: discord.Interaction) -> None:
        handlers = {
            "start": lambda: handle_start(interaction),
            "confirm": lambda: handle_confirm(interaction, self.sid),
            "notme": lambda: handle_cancel(interaction, self.sid),
            "cancel": lambda: handle_cancel(interaction, self.sid),
            "check": lambda: handle_check(interaction, self.sid),
            "pick": lambda: handle_pick(interaction, self.sid, self.arg),
            "staff": lambda: handle_staff(interaction, self.sid, self.arg),
        }
        try:
            await handlers[self.act]()
        except Exception:
            log.exception("Fallo el handler del botón %s", self.act)
            msg = "Algo salió mal. Avisale a un miembro del staff."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)


class IdModal(discord.ui.Modal, title="Solicitud de ingreso"):
    warera_id = discord.ui.TextInput(
        label="Usuario, ID o link",
        placeholder="capybara  |  681cc6bc5a84696e4576436a  |  https://app.warera.io/user/...",
        min_length=2,
        max_length=200,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            await create_ticket(interaction, str(self.warera_id))
        except Exception:
            log.exception("create_ticket falló")
            await interaction.followup.send(
                "No pude abrir el ticket. Avisale al staff.",
                ephemeral=True,
            )


async def update_profile_message(guild: discord.Guild, s: dict, status: str, **kw) -> None:
    """Update the profile embed message in the ticket channel."""
    ch = guild.get_channel(s.get("channel_id", 0))
    if not ch or not s.get("embed_msg_id"):
        return
    try:
        msg = await ch.fetch_message(s["embed_msg_id"])
        await msg.edit(embed=profile_embed(s, status, **kw), view=None)
    except discord.HTTPException:
        pass


# ================================================================= handlers
async def handle_start(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Usalo dentro de este servidor.", ephemeral=True)
        return
    existing = store.open_session_for(interaction.user.id)
    if existing:
        ch = interaction.guild.get_channel(existing.get("channel_id", 0))
        if ch:
            await interaction.response.send_message(
                f"Ya tenés un ticket abierto: {ch.mention}",
                ephemeral=True,
            )
            return
        store.sessions.pop(existing["sid"], None)
        store.save()
    await interaction.response.send_modal(IdModal())


async def create_ticket(interaction: discord.Interaction, raw_input: str) -> None:
    guild, user = interaction.guild, interaction.user
    wid = parse_warera_id(raw_input)
    found = None
    if not wid:  # no es un ID/link: se busca por nombre de usuario
        try:
            found = await api.search_user(raw_input.strip())
        except WarEraError:
            found = None
        if not found:
            await interaction.followup.send(
                "No encontré a ese usuario de WarEra.", ephemeral=True
            )
            return
        wid = found.id

    linked = store.verified_wid_for(user.id)
    if linked and linked != wid:
        await interaction.followup.send(
            "Tu Discord ya está vinculado a otra cuenta de WarEra. Pedile al staff que te haga /unverify.",            
            ephemeral=True,
        )
        return
    owner = store.verified.get(wid)
    if owner and owner["discord_id"] != user.id:
        await interaction.followup.send(
            "Esa cuenta de WarEra ya está vinculada a otro usuario de Discord. Contactá al staff.",
            ephemeral=True,
        )
        return

    try:
        profile = found or await api.get_user(wid)
    except WarEraError as e:
        log.warning("get_user falló: %s", e)
        await interaction.followup.send(
            "No pude consultar ese usuario (¿la API está caída?).",
            ephemeral=True,
        )
        return
    if not profile.country_id:
        await interaction.followup.send(
            "Tu perfil no tiene país, así que no tenés a dónde donar. Contactá al staff.",
            ephemeral=True,
        )
        return

    country, mu_name = await asyncio.gather(api.get_country(profile.country_id), api.get_mu_name(profile.mu_id))

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, embed_links=True),
        user: discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=False),
    }
    for rid in getattr(config, "HIDDEN_ROLE_IDS", ()):
        role = guild.get_role(rid)
        if role:
            overwrites[role] = discord.PermissionOverwrite(view_channel=False)
    for admin in await resolve_admin_members(guild):
        overwrites[admin] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True
        )
    category = guild.get_channel(config.TICKETS_CATEGORY_ID) if config.TICKETS_CATEGORY_ID else None
    slug = re.sub(r"[^a-z0-9-]", "", user.name.lower()) or str(user.id)[-4:]
    channel = await guild.create_text_channel(
        f"applying-{slug}"[:90], category=category, overwrites=overwrites, reason=f"Verificación de {user}"
    )

    sid = store.new_sid()
    s = {
        "sid": sid,
        "discord_id": user.id,
        "channel_id": channel.id,
        "slug": slug,
        "warera_id": profile.id,
        "username": profile.username,
        "avatar_url": profile.avatar_url,
        "level": profile.level,
        "country_id": profile.country_id,
        "country_name": country["name"],
        "country_code": country["code"],
        "mu_id": profile.mu_id,
        "mu_name": mu_name,
        "donation_country_id": profile.country_id,
        "amount": None,
        "status": "awaiting_confirm",
        "created_at": time.time(),
        "last_check": 0,
        "requested_role": None,
        "requested_mu_role": None,
        "embed_msg_id": None,
    }
    msg = await channel.send(
        content=user.mention,
        embed=profile_embed(s, "confirm", prompt="¿Sos vos?"),
        view=make_row(sid, [("confirm", None), ("notme", None)]),
    )
    s["embed_msg_id"] = msg.id
    store.sessions[sid] = s
    store.save()
    await interaction.followup.send(
        f"Tu ticket: {channel.mention}", ephemeral=True
    )
    await log_embed(guild, "📝 Ticket abierto", 0x74ACDF, s)


async def handle_confirm(interaction: discord.Interaction, sid: str) -> None:
    s = store.sessions.get(sid)
    if not s or s["status"] != "awaiting_confirm":
        await interaction.response.send_message("Esta solicitud ya no está activa. Empezá de nuevo desde el panel.", ephemeral=True)
        return
    if interaction.user.id != s["discord_id"]:
        await interaction.response.send_message("Solo el solicitante puede confirmar.", ephemeral=True)
        return
    s["amount"] = logic.generate_amount(store.pending_amounts())
    s["status"] = "awaiting_donation"
    s["created_at"] = time.time()  # el reloj de 15 min y la ventana de donaciones empiezan ahora
    store.save()
    await interaction.response.edit_message(embed=profile_embed(s, "donate"), view=None)
    await interaction.channel.send(
        embed=donation_embed(s),
        view=make_row(sid, [("check", None), ("cancel", None)]),
    )


async def handle_cancel(interaction: discord.Interaction, sid: str) -> None:
    s = store.sessions.get(sid)
    if not s:
        await interaction.response.send_message("Este ticket ya no está activo.", ephemeral=True)
        return
    if interaction.user.id != s["discord_id"] and not is_admin(interaction.user):
        await interaction.response.send_message("Este no es tu ticket.", ephemeral=True)
        return
    await interaction.response.send_message("Solicitud cancelada. Cerrando...", ephemeral=True)
    await log_embed(interaction.guild, "🚫 Solicitud cancelada", 0x95A5A6, s)
    await close_ticket(interaction.guild, s, delay=3)


async def handle_check(interaction: discord.Interaction, sid: str) -> None:
    """EL CONTROL DE LA DONACION: se ejecuta cuando el usuario aprieta 'Verificar'."""
    s = store.sessions.get(sid)
    if not s or s["status"] != "awaiting_donation":
        await interaction.response.send_message(
            "Esta verificación ya no espera una donación.", ephemeral=True
        )
        return
    if interaction.user.id != s["discord_id"]:
        await interaction.response.send_message("Solo el solicitante puede verificar.", ephemeral=True)
        return
    now = time.time()
    if now - s["created_at"] > K.SESSION_TTL_MINUTES * 60:
        await interaction.response.send_message(
            "Este ticket expiró. Volvé a empezar desde el puerto de entrada.",
        )
        await update_profile_message(interaction.guild, s, "expired")
        await close_ticket(interaction.guild, s, delay=8)
        return
    wait = max(0, K.CHECK_COOLDOWN_SECONDS - (now - s["last_check"]))
    if wait:
        await interaction.response.send_message(
            f"Esperá {int(wait) + 1}s antes de volver a verificar.", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)
    s["last_check"] = now
    store.save()

    since = datetime.fromtimestamp(s["created_at"] - 120, tz=timezone.utc)
    try:
        profile = await api.get_user(s["warera_id"])  # nacionalidad y MU actuales
        receivers = {s["donation_country_id"], profile.country_id}  # su país al abrir, o el actual si se mudó
        donations = await api.fetch_donations(s["warera_id"], receivers, since)
    except WarEraError as e:
        log.warning("Error de API en la verificación: %s", e)
        await interaction.followup.send(
            "La API de WarEra falló. Probá de nuevo en un momento.", ephemeral=True
        )
        return

    match = logic.find_matching_donation(
        donations,
        sender_id=s["warera_id"],
        receiver_ids=receivers,
        amount=s["amount"],
        since=since,
        used=store.used_donations,
    )
    if not match:
        log.info("Sin coincidencia para %s. Última tx: %s", s["warera_id"], str(donations[0].raw)[:400] if donations else "ninguna")
        amount = f"{s['amount']:.{K.AMOUNT_DECIMALS}f}"
        await interaction.followup.send(
            f"No encontré tu donación de **`{amount}`** monedas.\n\n"
            "Revisá que:\n"
            "• El monto sea exacto (sin centavos de más o de menos)\n"
            "• Hayas donado a tu país, no a una MU ni a un partido\n"
            "• La donación sea después de confirmar tu solicitud\n\n"
            "Si todo está bien, esperá unos segundos y volvé a presionar **Verificar**.",
            ephemeral=True,
        )
        return

    store.used_donations.add(match.fingerprint)
    # datos frescos para el embed
    if profile.country_id != s["country_id"]:
        country = await api.get_country(profile.country_id)
        s.update(country_id=profile.country_id, country_name=country["name"], country_code=country["code"])
    if profile.mu_id != s["mu_id"]:
        s.update(mu_id=profile.mu_id, mu_name=await api.get_mu_name(profile.mu_id))
    s.update(username=profile.username, avatar_url=profile.avatar_url, level=profile.level)
    outcome = logic.decide(profile.country_id, profile.mu_id)
    s["requested_mu_role"] = outcome.mu_role_key

    await interaction.followup.send("✅ Donación confirmada.", ephemeral=True)
    if not outcome.needs_user_pick:
        s["requested_role"] = outcome.country_role_key or outcome.mu_role_key
        s["status"] = "awaiting_staff"
        store.save()
        await post_staff_request(interaction.guild, interaction.channel, s)
        return

    s["status"] = "awaiting_role_pick"
    store.save()
    await update_profile_message(interaction.guild, s, "pick")
    mu_note = (
        f"\n🛡️ MU aprobada detectada: **{role_label(outcome.mu_role_key, s)}** (se asignará junto con la aprobación)."
        if outcome.mu_role_key
        else ""
    )
    await interaction.channel.send(
        f"<@{s['discord_id']}> tu nacionalidad no está en nuestra lista de países aprobados, así que la administración definirá tu rol.{mu_note}\n"
        "**¿Qué rol querés solicitar?**",
        view=make_row(sid, [("pick", "diplomat"), ("pick", "foreigner"), ("pick", "visitor")]),
    )


async def handle_pick(interaction: discord.Interaction, sid: str, role_key: str) -> None:
    s = store.sessions.get(sid)
    if not s or s["status"] != "awaiting_role_pick" or role_key not in {
        "foreigner": "Internacional",
        "diplomat": "Embajador Diplomático",
        "visitor": "Visitante",
    }:
        await interaction.response.send_message("Esta solicitud ya no está activa.", ephemeral=True)
        return
    if interaction.user.id != s["discord_id"]:
        await interaction.response.send_message("Solo el solicitante puede elegir.", ephemeral=True)
        return
    s["requested_role"] = role_key
    s["status"] = "awaiting_staff"
    store.save()
    await interaction.response.edit_message(
        content=f"Elegiste: **{role_label(role_key, s)}**.", view=None
    )
    await post_staff_request(interaction.guild, interaction.channel, s)


async def post_staff_request(guild: discord.Guild, channel: discord.abc.Messageable, s: dict, note: str = "") -> None:
    requested = s["requested_role"]
    country_lbl = "—" if requested.startswith("mu:") else role_label(requested, s)
    mu_key = s.get("requested_mu_role")
    mu_lbl = role_label(mu_key, s) if mu_key else "Ninguna aprobada"
    await update_profile_message(
        guild, s, "review",
        role_field=("Roles propuestos", f"País/Estatus: {country_lbl}\nMU: {mu_lbl}"),
    )
    mentions = " ".join(f"<@{uid}>" for uid in config.ADMIN_USER_IDS)
    await channel.send(
        f"{mentions}\n\n🔎 **Se necesita aprobación de un administrador** {note}\n"
        f"Donación verificada · País/Estatus propuesto: **{country_lbl}** · MU: **{mu_lbl}**",
        view=make_row(
            s["sid"],
            [("staff", "approve"), ("staff", "diplomat"), ("staff", "foreigner"), ("staff", "visitor"), ("staff", "deny")],
        ),
        allowed_mentions=discord.AllowedMentions(users=True),
    )


async def handle_staff(interaction: discord.Interaction, sid: str, arg: str) -> None:
    if not is_admin(interaction.user):
        await interaction.response.send_message("Solo administradores.", ephemeral=True)
        return
    s = store.sessions.get(sid)
    if not s or s["status"] != "awaiting_staff":
        await interaction.response.send_message("Esta solicitud ya fue resuelta.", ephemeral=True)
        return
    await interaction.response.edit_message(view=None)  # saca los botones para evitar doble click
    if arg == "deny":
        await update_profile_message(interaction.guild, s, "denied")
        await interaction.channel.send(
            f"<@{s['discord_id']}> tu solicitud fue **denegada** por {interaction.user.mention}. Podés volver a intentarlo desde el puerto de entrada."
        )
        rename_channel(interaction.channel, f"denied-{s['slug']}")
        await log_embed(interaction.guild, "❌ Solicitud denegada", 0xED4245, s, f"Por {interaction.user.mention}")
        await close_ticket(interaction.guild, s, delay=K.CLOSE_AFTER_DENY_SECONDS)
        return
    primary_key = s["requested_role"] if arg == "approve" else arg
    role_keys = logic.build_role_keys(primary_key, s.get("requested_mu_role"))
    await finalize(interaction.guild, s, primary_key, role_keys, f"admin {interaction.user.mention}")


async def finalize(
    guild: discord.Guild,
    s: dict,
    primary_key: str,
    role_keys: list[str],
    decided_by: str,
) -> None:
    """Finalize verification: assign roles, update store, send messages, close ticket."""
    channel = guild.get_channel(s["channel_id"])
    try:
        await apply_roles(guild, s["discord_id"], role_keys)
    except Exception as e:  # permisos, mala config, el usuario se fue...
        log.exception("apply_roles falló")
        s["status"], s["requested_role"] = "awaiting_staff", primary_key
        store.save()
        if channel:
            await post_staff_request(
                guild, channel, s, note=f"\n⚠️ Falló la asignación del rol: {e}\nArreglalo y apretá un botón de nuevo."
            )
        return

    store.verified[s["warera_id"]] = {
        "discord_id": s["discord_id"],
        "role": primary_key,
        "roles": role_keys,
        "at": time.time(),
    }
    s["status"] = "done"
    store.save()
    roles_desc = ", ".join(role_label(rk, s) for rk in role_keys)
    if config.ROLE_VERIFIED and any(rk.startswith("mu:") for rk in role_keys):
        roles_desc += f" + {getattr(config, 'ROLE_VERIFIED_NAME', 'Verificado')}"
    mu_key = s.get("requested_mu_role")
    mu_text = role_label(mu_key, s) if mu_key else "Ninguno"
    country_text = "—" if primary_key.startswith("mu:") else role_label(primary_key, s)
    await update_profile_message(
        guild, s, "approved",
        role_field=("Roles asignados", f"País/Estatus: {country_text}\nMU: {mu_text}"),
    )
    if channel:
        await channel.send(
            f"<@{s['discord_id']}> ¡Verificado con **{roles_desc}**! Este ticket se cierra en {K.CLOSE_AFTER_APPROVE_SECONDS}s."
        )
        rename_channel(channel, f"approved-{s['slug']}")
    await log_embed(guild, f"✅ Verificado: {roles_desc}", 0x2ECC71, s, decided_by)
    await close_ticket(guild, s, delay=K.CLOSE_AFTER_APPROVE_SECONDS)
