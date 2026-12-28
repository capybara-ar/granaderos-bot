# Bot de verificación WarEra por donación (Python)

Verifica usuarios **solo** con una donación en el juego y asigna roles según nacionalidad y MU.

## Cómo funciona
1. Un admin corre `/setup_panel` en el canal de entrada: publica el panel "Bienvenido a Argentina" (se refresca solo cada vez que arranca el bot).
2. El usuario aprieta **Iniciar solicitud**, escribe su usuario / ID / link de WarEra y se abre un ticket privado con su perfil (bandera, avatar, nivel, país, MU, estado).
3. Confirma con **Soy yo** y el bot le pide donar un monto exacto y único (entre `DONATION_MIN` y `DONATION_MAX`) **a su propio país**.
4. Dona en el juego y aprieta **Verificar**. Ese click dispara el control: el bot busca en la API una donación de ese usuario a su país, con ese monto, hecha después de confirmar (las donaciones a MU o partido no valen y cada donación se usa una sola vez).
5. Con la donación confirmada, evalúa **nacionalidad** y **MU** por separado (siempre con aprobación final de un administrador):

| Caso | Resultado |
|---|---|
| Nacionalidad en `COUNTRY_ROLES` | Propone rol de ese país y queda esperando aprobación de un **admin** |
| Nacionalidad no listada, MU en `MU_ROLES` | Propone rol de esa MU (sin rol de país/estatus) y queda esperando aprobación de un **admin** |
| Ni país ni MU verificada | Propone Visitante y queda esperando aprobación de un **admin** |
| MU en `MU_ROLES` (con país aprobado) | Se suma el rol de esa MU al rol del país |

El rol `ROLE_VERIFIED` (Verificado) solo se asigna si el jugador pertenece a una MU de `MU_ROLES`. El admin igual puede asignar manualmente Internacional / Embajador Diplomático / Visitante desde los botones del ticket.

El ticket se renombra (`applying-` → `approved-` / `denied-`), se cierra solo y todo queda en el canal de logs (privado solo para admins).
Una cuenta de WarEra solo puede vincularse a un Discord. Los tickets vencen a los 15 min (48 h esperando al admin).

## Puesta en marcha

### Con Docker (recomendado)
1. Copiá `.env.example` a `.env` y completá `DISCORD_TOKEN` y `WARERA_API_KEY`.
2. Revisá `config.py`: tiene los IDs del servidor, roles, categoría de tickets, canal de logs, admins, países y MUs.
3. Levantá el contenedor:
   ```bash
   docker compose up -d --build
   ```
4. Ver logs: `docker compose logs -f`.

### Sin Docker (Python local)
1. Instalá dependencias (`Python 3.12+`): `pip install -r requirements.txt`
2. Copiá `.env.example` a `.env` y completá `DISCORD_TOKEN` y `WARERA_API_KEY`.
3. Ejecutá: `python bot.py`

### Requisitos en Discord
- El rol del bot tiene que estar **por encima** de todos los roles que asigna (`COUNTRY_ROLES`, `MU_ROLES`, `Verificado`, Visitante/Internacional/Diplomático).
- Permisos necesarios: **Gestionar roles** y **Gestionar canales** (para tickets privados y permisos de logs). No necesita intents privilegiados.
- Comandos: `/verify`, `/setup_panel` (admin), `/unverify @usuario` (admin), `/debugapi` (admin).

## Datos persistentes
`data/state.json` guarda las cuentas verificadas, donaciones ya usadas y el panel actual. Se crea solo al ejecutar el bot y está en `.gitignore` (no se sube al repositorio); conservalo al migrar de servidor y borralo solo si querés reiniciar de cero.

## Subir a GitHub
`.env` y `data/` están en `.gitignore`, así que no se suben. Para publicar:
```bash
git add .
git commit -m "Initial commit"
git remote add origin https://github.com/TU_USUARIO/TU_REPO.git
git push -u origin main
```
