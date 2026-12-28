"""
Bot de verificacion de WarEra por donacion (discord.py 2.x).

Flujo:
  1. Panel "Puerto de Entrada" -> boton -> el usuario escribe su usuario / ID / link de WarEra.
  2. Se abre un ticket privado con su perfil: "Es usted?" -> Soy yo.
  3. El bot pide donar un monto exacto y unico A SU PROPIO PAIS (el juego no permite otro).
  4. El usuario aprieta "Verificar": el bot busca la donacion en la API de WarEra.
  5. Con la donacion confirmada, evalua nacionalidad y MU por separado:
     - nacionalidad en COUNTRY_ROLES -> propone rol de ese pais
     - otra nacionalidad             -> el usuario elige Internacional/Diplomatico/Visitante
     - MU en MU_ROLES                -> propone ademas el rol de esa MU
  6. Siempre requiere aprobacion final de un administrador en el ticket.
"""
import json
import logging
import time

import discord
from discord import app_commands
from discord.ext import tasks

import config
import constants as K
import verification_logic as logic
from warera_api import WarEraError

from handlers import (
    ActionButton,
    make_row,
    handle_start,
    panel_embed,
    log_embed,
    update_profile_message,
    close_ticket,
    is_admin,
    sync_discord_setup,
    store,
    api,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("renaper")


class VerifyBot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self) -> None:
        self.add_dynamic_items(ActionButton)
        guild = discord.Object(id=config.GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        expire_sessions.start()

    async def close(self) -> None:
        await api.close()
        await super().close()


bot = VerifyBot()


@bot.event
async def on_ready() -> None:
    log.info("Conectado como %s", bot.user)
    if not config.MU_ROLES:
        log.warning("MU_ROLES está vacío: no se asignarán roles de MU")
    guild = bot.get_guild(config.GUILD_ID)
    if guild:
        await sync_discord_setup(guild)
    await refresh_panel()


async def refresh_panel() -> None:
    """Re-edita el panel guardado para que siempre tenga el diseño y los botones vigentes."""
    p = store.panel
    if not p:
        return
    ch = bot.get_channel(p["channel_id"])
    if not ch:
        return
    try:
        msg = await ch.fetch_message(p["message_id"])
        await msg.edit(embed=panel_embed(), view=make_row("0", [("start", None)]))
    except discord.NotFound:
        store.panel = None
        store.save()
    except discord.HTTPException:
        log.warning("No pude refrescar el panel")


@tasks.loop(minutes=1)
async def expire_sessions() -> None:
    guild = bot.get_guild(config.GUILD_ID)
    if not guild:
        return
    now = time.time()
    for s in list(store.sessions.values()):
        if not guild.get_channel(s["channel_id"]):  # ticket borrado a mano
            store.sessions.pop(s["sid"], None)
            store.save()
            continue
        limit = K.STAFF_TTL_HOURS * 3600 if s["status"] == "awaiting_staff" else K.SESSION_TTL_MINUTES * 60
        if now - s["created_at"] > limit:
            ch = guild.get_channel(s["channel_id"])
            await update_profile_message(guild, s, "expired")
            if ch:
                try:
                    await ch.send("⌛ Este ticket expiró. Podés volver a intentarlo desde el puerto de entrada.")
                except discord.HTTPException:
                    pass
            await log_embed(guild, "⌛ Ticket expirado", 0x95A5A6, s)
            await close_ticket(guild, s, delay=5)


# ================================================================== comandos
@bot.tree.command(name="verify", description="Verificá tu cuenta de WarEra / Verify your WarEra account")
async def verify_cmd(interaction: discord.Interaction) -> None:
    await handle_start(interaction)


@bot.tree.command(name="setup_panel", description="Publica el panel de entrada en este canal")
async def setup_panel(interaction: discord.Interaction) -> None:
    if not is_admin(interaction.user):
        await interaction.response.send_message("Solo admins.", ephemeral=True)
        return
    old = store.panel
    msg = await interaction.channel.send(embed=panel_embed(), view=make_row("0", [("start", None)]))
    store.panel = {"channel_id": interaction.channel.id, "message_id": msg.id}
    store.save()
    if old:  # borra el panel anterior para no duplicar
        try:
            prev_ch = bot.get_channel(old["channel_id"])
            if prev_ch:
                await (await prev_ch.fetch_message(old["message_id"])).delete()
        except discord.HTTPException:
            pass
    await interaction.response.send_message("Panel publicado en este canal.", ephemeral=True)


@bot.tree.command(name="unverify", description="Quita la verificación y los roles de un usuario")
@app_commands.describe(member="Miembro de Discord")
async def unverify(interaction: discord.Interaction, member: discord.Member) -> None:
    if not is_admin(interaction.user):
        await interaction.response.send_message("Solo admins.", ephemeral=True)
        return
    managed = logic.managed_role_ids() | ({config.ROLE_VERIFIED} if config.ROLE_VERIFIED else set())
    remove = [r for r in member.roles if r.id in managed]
    if remove:
        await member.remove_roles(*remove, reason=f"Unverify por {interaction.user}")
    for wid in [w for w, v in store.verified.items() if v["discord_id"] == member.id]:
        del store.verified[wid]
    store.save()
    await interaction.response.send_message(f"{member.mention} fue desverificado.", ephemeral=True)
    await log_embed(
        interaction.guild, "↩️ Usuario desverificado", 0xE67E22,
        extra=f"{member.mention} por {interaction.user.mention}",
    )


@bot.tree.command(name="debugapi", description="Admin: muestra respuestas crudas de la API de WarEra")
@app_commands.describe(kind="Qué consultar", warera_id="ID de usuario de WarEra (24 caracteres)")
@app_commands.choices(kind=[
    app_commands.Choice(name="perfil de usuario", value="user"),
    app_commands.Choice(name="últimas 3 donaciones", value="donations"),
])
async def debugapi(interaction: discord.Interaction, kind: app_commands.Choice[str], warera_id: str) -> None:
    if not is_admin(interaction.user):
        await interaction.response.send_message("Solo admins.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        if kind.value == "user":
            data = await api.get_user_raw(warera_id)
        else:
            prof = await api.get_user(warera_id)
            data = await api.get_donations_raw(warera_id, prof.country_id)
        text = json.dumps(data, indent=1, default=str)
    except WarEraError as e:
        text = f"Error: {e}"
    await interaction.followup.send(f"```json\n{text[:1850]}\n```", ephemeral=True)


if __name__ == "__main__":
    if not config.DISCORD_TOKEN:
        raise SystemExit("Falta DISCORD_TOKEN en el archivo .env")
    bot.run(config.DISCORD_TOKEN)
