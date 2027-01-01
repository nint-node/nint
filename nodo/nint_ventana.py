"""Ventana de la app NINT (oscura y dorada), común a Mac, Linux y Windows.

La ventana solo enseña el estado del nodo y escribe ajustes, pausa e invitación: el trabajo lo hace
el proceso de fondo de cada sistema (LaunchAgent con ciclo.sh en Mac, «nint_store --fondo» en Windows).
Lo que cambia entre sistemas va en una capa P (app-mac/nint_ventana_mac.py, nint_ventana_linux.py; en Windows, nint_store),
con estos nombres:

  VERSION, URL, ICONO (Path o None), BATERIA_MIN, CADA (segundos entre ciclos), PLATAFORMA ("mac"|"linux"|"windows")
  TEXTOS opcional: {"es": {clave: texto}, "en": {...}} que sustituyen a los comunes
  DIR_NODO opcional: carpeta con nodo.json (su campo "idioma" elige el idioma de los hallazgos)
  ajustes() -> dict, poner_ajuste(**k), leer_estado() -> dict, poner_estado(**k)
  pausado() -> bool, alternar_pausa()
  enlace(*args, timeout=...) / app(*args, timeout=...) -> subprocess.CompletedProcess
        (nint_enlace.py / nint_app.py con --config y --url de este nodo)
  modelos() -> [nombre, ...], diagnostico() -> str, log(texto), abrir_registro()
  al_abrir()                          lo que haga falta al abrir (p. ej. lanzar el fondo en Windows)
  ajustes_extra(ventana, ui) opcional: más filas en «Ajustes» (en Mac, «Desinstalar…»)

leer_estado() da: fase, ultimo_ciclo, hasta, error, pruebas_hoy, pruebas_total, revisiones, nodos_red,
nodos_semana, clave, alta, invitacion, fundador.
"""
import datetime as dt
import os
import re
import threading
import time
import webbrowser

HITOS = (5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)


# --- Hallazgos en vivo (GET /v1/hallazgos del buzón; ver nint_hallazgos.py) ----------------------------
HALLAZGOS_DESDE = "2026-12-24"         # la app solo enseña hallazgos publicados desde este día: los de antes son pequeños
                                       # y Sebastian los quitó de nint.ch el 23 dic (siguen en /v1/hallazgos)
HALLAZGOS_CADA = 3600                 # s entre consultas (la lista cambia como mucho una vez por época)
SIN_NADIE = 60                        # s con el ratón quieto para dejar quieta la animación
_LCID = {0x09: "en", 0x0A: "es", 0x04: "zh", 0x0C: "fr", 0x07: "de", 0x01: "ar", 0x19: "ru", 0x39: "hi"}


def idioma_nodo(defecto: str, dir_nodo=None) -> str:
    """Idioma del nodo en ISO de 2 letras: el de nodo.json si lo tiene; si no, el del sistema; si no, defecto."""
    import json, locale, subprocess, sys
    try:
        if dir_nodo:
            from pathlib import Path
            i = json.loads((Path(dir_nodo) / "nodo.json").read_text()).get("idioma")
            if isinstance(i, str) and len(i) >= 2 and i.lower() != "no":   # "no" = no compartirlo (no es noruego)
                return i[:2].lower()
    except Exception:
        pass
    try:
        if os.name == "nt":
            import ctypes
            return _LCID.get(ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF, defecto)
        if sys.platform == "darwin":
            r = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=5)
            primero = next((l.strip(' ",()') for l in r.stdout.splitlines() if l.strip(' ",()')), "")
            if primero:
                return primero[:2].lower()
        loc = (locale.getlocale()[0] or os.environ.get("LANG") or "")[:2].lower()
        return loc if len(loc) == 2 and loc.isalpha() and loc != "c" else defecto
    except Exception:
        return defecto


PRESTA_URL = "https://nint.ch/descargas/presta.json"   # = nint_presta.URL_ORDENES (pública)


def nombre_partido(nombre: str | None) -> str | None:
    """«qwen4-35b-a3b-ud-q4_k_m» -> «Qwen 4 (35B)»: el modelo grande que la red audita repartido entre nodos."""
    if not nombre:
        return None
    m = re.match(r"([a-z]+)[\s_-]?(\d+(?:\.\d+)?)[\s_-]+(\d+(?:\.\d+)?)b", nombre.lower())
    if not m:
        return nombre
    return f"{m.group(1).capitalize()} {m.group(2)} ({m.group(3)}B)"


def modelo_de_presta(orden) -> str | None:
    """Nombre legible del modelo partido que pide presta.json (lo lleva la entrada del coordinador)."""
    if not isinstance(orden, dict) or not orden.get("activo", True):
        return None
    for p in (orden.get("prestamistas") or {}).values():
        if isinstance(p, dict) and isinstance(p.get("modelo"), dict) and p["modelo"].get("nombre"):
            return nombre_partido(p["modelo"]["nombre"])
    return None


def prestando_ahora(dir_nodo) -> bool:
    """¿Este equipo presta memoria (o dirige) el modelo partido ahora mismo? Lo dice datos/presta/estado.json,
    que el proceso de préstamo refresca cada pocos segundos mientras trabaja (si se cayó, la hora envejece)."""
    import json
    from pathlib import Path
    try:
        conf = Path(dir_nodo) / "nodo.json"
        d = conf.parent / json.loads(conf.read_text()).get("dir", "datos")
        e = json.loads((d / "presta" / "estado.json").read_text())
        return e.get("prestando") is True and time.time() - float(e.get("hora", 0)) < 600
    except Exception:
        return False


def hallazgo_para(datos: dict, idioma: str, idioma_app: str):
    """(texto, enlace) del hallazgo más relevante en el idioma del nodo (si está en el catálogo; si no, el
    de la app, y si no, inglés), o None si no hay ninguno desde HALLAZGOS_DESDE. Primero lo que comprobó la red; si
    aún no hay, el estudio destacado."""
    if not isinstance(datos, dict):
        return None
    cat = datos.get("idiomas") or ["en", "es"]
    # La app solo tiene inglés y español: si la persona la eligió en uno de ellos, manda ese (aunque el sistema
    # esté en inglés); el idioma del nodo solo se usa cuando es otro (francés, alemán...) y está en el catálogo.
    L = idioma if idioma in cat and idioma not in ("en", "es") else idioma_app
    t = lambda d: (d or {}).get(L) or (d or {}).get("en") or ""            # noqa: E731
    for x in (datos.get("hallazgos") or []) + (datos.get("destacados") or []):
        titulo = t(x.get("titulo"))
        if not titulo or str(x.get("fecha") or "") < HALLAZGOS_DESDE:
            continue
        if x.get("cifra"):
            titulo = f"{titulo.rstrip('.。')} ({t(x.get('cifra'))} {t(x.get('cifra_nota'))})."
        return titulo, x.get("enlace") or "https://nint.ch/" + ("es/" if L == "es" else "") + "#vivos"
    return None


def busca_url(idioma_app: str) -> str:
    """Adónde lleva la tarjeta mientras no hay un hallazgo grande: la página «La red» de nint.ch."""
    return "https://nint.ch/es/red" if idioma_app == "es" else "https://nint.ch/network"


TEXTOS = {
    "en": {
        "intro": "Your {pc} runs safety tests on open AI models and double-checks other nodes' results. "
                 "It works in the background, in rounds with breaks and at low priority.",
        "testing": "Now testing", "by": "an open model by", "by_pl": "open models by", "and": "and", "lend_audit": "Helping audit {m}: this computer lends memory to the network",
        "working": "Working", "waiting": "Running", "paused": "Paused", "paused_battery": "Paused: low battery",
        "starting": "Running", "downloading": "Getting ready: downloading the AI model", "preparing": "Getting ready",
        "error": "Needs attention", "signer_only": "Signing for the network",
        "sub_working": "Running tests right now", "sub_waiting": "Next round in {m} min. Your computer rests in the meantime.",
        "sub_waiting_now": "Next test in a moment.", "sub_paused": "Press Resume to continue",
        "sub_paused_battery": "To look after your battery. It continues by itself when you plug in the charger.",
        "sub_starting": "The first download starts by itself at {h}. Start times are spread out so the network isn't flooded.", "sub_joining": "Your node is joining the network, usually 20-40 minutes. Then it works by itself.", "calm": "You don't need to do anything: your node works by itself, even if you close this window.", "sub_downloading": "Only once, about 1 GB. Then it starts by itself.",
        "sub_preparing": "Creating your node key", "sub_error": "It will retry by itself",
        "sub_signer_only": "Light mode: this computer checks and signs, without the AI model",
        "last_run": "Last run: {h}", "never": "Last run: none yet. The first one comes within minutes.",
        "today": "Tests today", "total": "Tests in total", "checks": "Checks of other nodes", "nodes": "Nodes in the network",
        "week": "+{n} this week",
        "nint_got": "NINT received: {n}", "bal_title": "Your NINT", "bal_account": "In your account",
        "bal_own": "Your own deposit", "bal_start": "Starter deposit: {f} NINT still to cover",
        "bal_start_done": "Starter deposit: covered", "bal_wait": "Waiting for the first settled epoch",
        "finding_title": "Latest public finding",
        "search_title": "In search of the first big finding",
        "search": "The first big finding could come from your computer.",
        "search_note": "More computers join every week, and with them the network runs more tests, and harder ones. "
                       "We are developing a smarter auditor, one that interrogates AI until it reveals its true intentions.",
        "search_see": "How the network learns",
        "see": "See the evidence", "milestone": "The network has reached {n} nodes.",
        "invited_q": "Were you invited? Enter their invitation code (optional)",
        "save": "Save", "skip": "No one", "your_code": "Your invitation code", "copy": "Copy", "copied": "Copied",
        "invited_ok": "Invitation saved: {c}", "invited_by": "Invited by {c}", "my_invited": "People you invited: {n}", "invited_bad": "That code doesn't match any node. Check it and try again.",
        "invited_many": "That code matches several nodes: type more letters.",
        "invited_net": "Can't reach the network right now. Try again in a few minutes.",
        "network": "Network status", "approved": "In the network", "pending": "Joining, usually 20-40 minutes",
        "offline": "Can't reach the network", "unknown": "Pending",
        "pause": "Pause", "resume": "Resume", "settings": "Settings", "details": "Details", "vote": "Vote", "propose": "Propose", "sign_version": "Sign version", "loading": "Loading…",
        "founder": "Founder node", "founder_n": "#{n} of {t}", "claim": "Claim code",
        "claim_copy": "Copy claim code", "claim_note": "It works like a password: paste it only at nint.ch/claim, together with your Keplr address.",
        "claim_copied": "Claim code copied. Paste it at nint.ch/claim.", "claim_done": "Your NINT go to {c}",
        "claim_wait": "Getting your code…", "net_err": "No connection with the network. Try again in a moment.",
        "votes_title": "Network votes", "votes_none": "There are no open votes right now. Voting is always optional.",
        "votes_yes": "Yes", "votes_no": "No", "votes_closes": "Closes {h}", "votes_mine": "Your vote: {v}",
        "votes_via": "Your vote: {v} (through your delegate)", "votes_sent": "Vote sent.",
        "votes_delegate": "Let the person who invited me vote for me", "votes_undelegate": "Vote myself again",
        "votes_delegated": "Your inviter votes for you when you don't vote. Your own vote always counts first.",
        "only_plugged": "Work only when the charger is connected",
        "max_work": "Maximum work",
        "max_work_note": "This {pc} works round after round, with almost no breaks. It gets warmer and uses more power.\n"
                         "It still stops on low battery or when NINT is paused.",
        "lend": "Lend memory to the network",
        "train": "Help train the network's AI attacker",
        "train_note": "When the computer is idle, the node helps improve the AI that writes the tests (downloads 1.1 GB once\n"
                      "and uses about 4 GB of memory for a few minutes). It follows the same battery and pause rules.",
        "share_lang": "Share this computer's language",
        "share_lang_note": "Only the language code (for example \"en\") goes with the node's signed answers, so tests\n"
                           "come in the languages people use. Nothing else about you.",
        "lend_note": "When the network asks, part of this {pc}'s free memory helps run AI models too big for one computer.\n"
                     "It stops by itself if you need the memory, on low battery or when NINT is paused.",
        "lend_q": "Lending memory to the network is on",
        "lend_q_note": "Some open AI models are too big for one computer. When the network asks, NINT uses part of "
                       "this {pc}'s FREE memory to help run them together with other nodes. It stops by itself when you need the "
                       "memory, on low battery or when NINT is paused. You can turn it off here or anytime in Settings.",
        "lend_yes": "OK", "lend_no": "Turn off",
        "battery_note": "On battery, NINT pauses by itself below {p} %.",
        "key": "Node public key", "version": "Version", "log": "Open log", "diag": "Copy diagnostics", "account_web": "My node on nint.ch",
        "diag_done": "Diagnostics copied. Paste them in a message to the NINT team.",
        "footer": "Closing this window keeps your node working. Use Pause to stop it.",
        "err_engine": "The AI engine didn't start. Restart your {pc}; if it keeps happening, copy the diagnostics and send them to us.",
        "err_disk": "Not enough free disk space. NINT needs about 3 GB free to download the AI model.",
        "err_internet": "No internet connection. NINT will try again by itself.",
        "err_download": "The AI model couldn't be downloaded. NINT will try again by itself.",
        "err_network": "Can't reach the NINT network. Your work is kept and sent when it comes back.",
        "err_prepare": "The node couldn't get ready. NINT will try again by itself.",
        "err_other": "Something went wrong in the last run. NINT will try again by itself.",
        "uninstall": "Uninstall…",
        "uninstall_q": "Uninstall the NINT node? The background tasks stop and the app goes to the Trash. "
                       "The node key and its data can be kept (to reinstall and keep what is pending) or also go to the Trash.",
        "uninstall_keep": "Keep the data", "uninstall_all": "Delete the data too", "cancel": "Cancel",
        "wd_btn": "Withdraw my deposit", "wd_q": "Withdraw your own deposit ({n} NINT)?\n\nFrom now on it no longer counts: you lose your vote until you have a deposit again. It reaches your account in 7 days. During those days, fines can still apply to it.",
        "wd_yes": "Withdraw", "wd_sent": "Request sent. It is applied with the next epoch.",
        "val_btn": "I have a server: be a validator", "val_title": "Validator",
        "val_note": "A validator is a server that signs the network's blocks. Create it with the NINT guide, then write its IP address here. It enters only if your node already has its own deposit complete and 7 days active.",
        "val_ip": "Server IP address", "val_send": "Ask to be a validator", "val_leave": "Stop being a validator",
        "val_sent": "Request sent. It is decided with the next epochs.", "val_bad": "That server doesn't answer with a valid NINT key. Check the IP address.",
        "moved": "Running on another computer", "backup": "Backup and transfer…",
        "waiting_node": "Waiting for your node",
        "sub_waiting_node": "Bring it here from Details → Backup and transfer, with its backup or a code. Changed your mind? Close NINT, open it again and choose «Start a new node».",
        "sub_moved": "This node now runs on another computer, so this one no longer works for it. You can uninstall NINT here, or bring the node back with Details → Backup and transfer.",
        "upd_review": "Review the changes before updating",
        "upd_review_note": "NINT will tell you about each update, with what changes and the link to GitHub, and wait until you accept it.\n"
                            "Meanwhile your node keeps working and earning with its current version for up to {d} days.",
        "upd_title": "There is a NINT update", "upd_title_sec": "There is a NINT security update",
        "upd_app": "New app version: {v}", "upd_see": "See the change on GitHub",
        "upd_until": "Your node keeps working with the current version until {f}. After that it pauses, without losing anything, until you accept.",
        "upd_until_app": "Your node keeps working as usual while you decide.",
        "upd_paused": "Your node is paused until you accept the update. You lose nothing: it works again a few minutes after you accept.",
        "upd_accept": "Accept", "upd_later": "Not now", "upd_accepted": "Accepted. It installs in a few minutes.",
        "paused_update": "Paused: update waiting for you",
        "sub_paused_update": "You lose nothing. Accept the update in Settings and it works again in a few minutes.",
        "lang": "ES",
        "chip_on": "NODE ACTIVE", "chip_pause": "PAUSED", "chip_err": "NEEDS ATTENTION", "chip_idle": "INACTIVE",
    },
    "es": {
        "intro": "Tu {pc} hace pruebas de seguridad a modelos de IA abiertos y revisa los resultados de otros nodos. "
                 "Trabaja de fondo, por rondas con descansos y con prioridad baja.",
        "testing": "Ahora probando", "by": "un modelo abierto de", "by_pl": "modelos abiertos de", "and": "y", "lend_audit": "Ayudando a auditar {m}: este equipo presta memoria a la red",
        "working": "Trabajando", "waiting": "Funcionando", "paused": "En pausa", "paused_battery": "En pausa: batería baja",
        "starting": "Funcionando", "downloading": "Preparando: descargando el modelo de IA", "preparing": "Preparando",
        "error": "Necesita atención", "signer_only": "Firmando para la red",
        "sub_working": "Haciendo pruebas ahora mismo", "sub_waiting": "Próxima ronda en {m} min. Mientras tanto, tu equipo descansa.",
        "sub_waiting_now": "Próxima prueba en un momento.", "sub_paused": "Pulsa Reanudar para seguir",
        "sub_paused_battery": "Para cuidar tu batería. Sigue sola cuando conectes el cargador.",
        "sub_starting": "La primera descarga empieza sola a las {h}. Los nodos nuevos se reparten en el tiempo para no saturar la red.", "sub_joining": "Tu nodo está entrando en la red; suele tardar 20-40 minutos. Después trabaja solo.", "calm": "No tienes que hacer nada: tu nodo trabaja solo, aunque cierres esta ventana.", "sub_downloading": "Solo una vez, alrededor de 1 GB. Después empieza solo.",
        "sub_preparing": "Creando la clave de tu nodo", "sub_error": "Lo volverá a intentar solo",
        "sub_signer_only": "Modo ligero: este equipo comprueba y firma, sin el modelo de IA",
        "last_run": "Último trabajo: {h}", "never": "Último trabajo: todavía ninguno. El primero llega en unos minutos.",
        "today": "Pruebas hoy", "total": "Pruebas en total", "checks": "Revisiones a otros nodos", "nodes": "Nodos en la red",
        "week": "+{n} esta semana",
        "nint_got": "NINT recibidos: {n}", "bal_title": "Tus NINT", "bal_account": "En tu cuenta",
        "bal_own": "Depósito propio", "bal_start": "Depósito de arranque: faltan {f} NINT por cubrir",
        "bal_start_done": "Depósito de arranque: cubierto", "bal_wait": "Esperando la primera época liquidada",
        "finding_title": "Último hallazgo público",
        "search_title": "En busca del primer gran hallazgo",
        "search": "El primer gran hallazgo puede salir de tu computadora.",
        "search_note": "Cada semana se suman más computadoras, y con ellas la red hace más pruebas y más difíciles. "
                       "Estamos desarrollando un auditor más inteligente, que interroga a la IA hasta que muestra sus verdaderas intenciones.",
        "search_see": "Cómo aprende la red",
        "see": "Ver las pruebas", "milestone": "La red ya tiene {n} nodos.",
        "invited_q": "¿Te invitó alguien? Escribe su código de invitación (opcional)",
        "save": "Guardar", "skip": "Nadie", "your_code": "Tu código de invitación", "copy": "Copiar", "copied": "Copiado",
        "invited_ok": "Invitación guardada: {c}", "invited_by": "Te invitó {c}", "my_invited": "Personas que invitaste: {n}", "invited_bad": "Ese código no es de ningún nodo. Revísalo y vuelve a probar.",
        "invited_many": "Ese código vale para varios nodos: escribe más letras.",
        "invited_net": "Ahora no se puede hablar con la red. Prueba en unos minutos.",
        "network": "Estado en la red", "approved": "Dentro de la red", "pending": "Entrando, suele tardar 20-40 minutos",
        "offline": "No se puede hablar con la red", "unknown": "Pendiente",
        "pause": "Pausar", "resume": "Reanudar", "settings": "Ajustes", "details": "Detalles", "vote": "Votar", "propose": "Proponer", "sign_version": "Firmar versión", "loading": "Cargando…",
        "founder": "Nodo fundador", "founder_n": "N.º {n} de {t}", "claim": "Código de reclamo",
        "claim_copy": "Copiar código de reclamo", "claim_note": "Es como una contraseña: pégalo solo en nint.ch/claim, junto con tu dirección de Keplr.",
        "claim_copied": "Código copiado. Pégalo en nint.ch/claim.", "claim_done": "Tus NINT van a {c}",
        "claim_wait": "Preparando tu código…", "net_err": "Sin conexión con la red. Vuelve a intentarlo en un momento.",
        "votes_title": "Votaciones de la red", "votes_none": "Ahora no hay votaciones abiertas. Votar siempre es voluntario.",
        "votes_yes": "Sí", "votes_no": "No", "votes_closes": "Cierra {h}", "votes_mine": "Tu voto: {v}",
        "votes_via": "Tu voto: {v} (a través de tu delegado)", "votes_sent": "Voto enviado.",
        "votes_delegate": "Que vote por mí quien me invitó", "votes_undelegate": "Volver a votar yo",
        "votes_delegated": "Quien te invitó vota por ti cuando tú no votas. Tu propio voto siempre cuenta primero.",
        "only_plugged": "Trabajar solo con el cargador conectado",
        "max_work": "Trabajo máximo",
        "max_work_note": "Este {pc} trabaja una ronda tras otra, casi sin descansos. Se calienta más y gasta más electricidad.\n"
                         "Sigue parando con batería baja o con NINT en pausa.",
        "lend": "Prestar memoria a la red",
        "train": "Ayudar a entrenar al atacante IA de la red",
        "train_note": "Cuando el equipo está libre, el nodo ayuda a mejorar la IA que escribe las pruebas (baja 1,1 GB una vez\n"
                      "y usa unos 4 GB de memoria unos minutos). Sigue las mismas reglas de batería y pausa.",
        "share_lang": "Compartir el idioma de este equipo",
        "share_lang_note": "Solo el código del idioma (por ejemplo \"es\") va con las respuestas firmadas del nodo, para que\n"
                           "las pruebas salgan en los idiomas que usa la gente. Nada más sobre ti.",
        "lend_note": "Cuando la red lo pide, parte de la memoria libre de este {pc} ayuda a usar modelos de IA que no caben en una sola computadora.\n"
                     "Se para sola si necesitas la memoria, con batería baja o cuando NINT está en pausa.",
        "lend_q": "Prestar memoria a la red está encendido",
        "lend_q_note": "Algunos modelos de IA abiertos no caben en una sola computadora. Cuando la red lo pide, NINT "
                       "usa parte de la memoria LIBRE de este {pc} para ayudar a usarlos junto con otros nodos. Se para sola si "
                       "necesitas la memoria, con batería baja o con NINT en pausa. Puedes apagarlo aquí o cuando quieras en Ajustes.",
        "lend_yes": "Entendido", "lend_no": "Apagar",
        "battery_note": "Con batería, NINT se pausa solo por debajo del {p} %.",
        "key": "Clave pública del nodo", "version": "Versión", "log": "Abrir registro", "diag": "Copiar diagnóstico", "account_web": "Mi nodo en nint.ch",
        "diag_done": "Diagnóstico copiado. Pégalo en un mensaje al equipo de NINT.",
        "footer": "Cerrar esta ventana no detiene el nodo. Usa Pausar para pararlo.",
        "err_engine": "El motor de IA no arrancó. Reinicia el {pc}; si sigue pasando, copia el diagnóstico y envíanoslo.",
        "err_disk": "No hay espacio libre suficiente. NINT necesita unos 3 GB libres para descargar el modelo de IA.",
        "err_internet": "No hay conexión a internet. NINT lo volverá a intentar solo.",
        "err_download": "No se pudo descargar el modelo de IA. NINT lo volverá a intentar solo.",
        "err_network": "No se puede hablar con la red NINT. Tu trabajo se guarda y se envía cuando vuelva.",
        "err_prepare": "El nodo no pudo prepararse. NINT lo volverá a intentar solo.",
        "err_other": "Algo falló en el último trabajo. NINT lo volverá a intentar solo.",
        "uninstall": "Desinstalar…",
        "uninstall_q": "¿Desinstalar el nodo NINT? Se paran las tareas en segundo plano y la app va a la Papelera. "
                       "La clave del nodo y sus datos se pueden conservar (para reinstalar y seguir cobrando lo pendiente) o mandar también a la Papelera.",
        "uninstall_keep": "Conservar los datos", "uninstall_all": "Borrar también los datos", "cancel": "Cancelar",
        "wd_btn": "Retirar mi depósito", "wd_q": "¿Retirar tu depósito propio ({n} NINT)?\n\nDesde ahora deja de contar: pierdes el voto hasta volver a tener depósito. Llega a tu cuenta en 7 días. Durante esos días todavía se le pueden aplicar multas.",
        "wd_yes": "Retirar", "wd_sent": "Petición enviada. Se aplica con la próxima época.",
        "val_btn": "Tengo un servidor: ser validador", "val_title": "Validador",
        "val_note": "Un validador es un servidor que firma los bloques de la red. Créalo con la guía de NINT y escribe aquí su dirección IP. Solo entra si tu nodo ya tiene su depósito propio completo y 7 días activo.",
        "val_ip": "Dirección IP del servidor", "val_send": "Pedir ser validador", "val_leave": "Dejar de ser validador",
        "val_sent": "Petición enviada. Se decide en las próximas épocas.", "val_bad": "Ese servidor no responde con una clave de NINT válida. Revisa la dirección IP.",
        "moved": "Funciona en otro equipo", "backup": "Copia y traspaso…",
        "waiting_node": "Esperando tu nodo",
        "sub_waiting_node": "Tráelo desde Detalles → Copia y traspaso, con su copia o con un código. ¿Prefieres empezar uno nuevo? Cierra NINT, ábrelo otra vez y elige «Empezar un nodo nuevo».",
        "sub_moved": "Este nodo funciona ahora en otro equipo, así que este ya no trabaja para él. Puedes desinstalar NINT aquí, o volver a traer el nodo con Detalles → Copia y traspaso.",
        "upd_review": "Revisar los cambios antes de actualizar",
        "upd_review_note": "NINT te avisará de cada actualización, con lo que cambia y el enlace a GitHub, y esperará a que la aceptes.\n"
                            "Mientras tanto tu nodo sigue trabajando y cobrando con su versión hasta {d} días.",
        "upd_title": "Hay una actualización de NINT", "upd_title_sec": "Hay una actualización de seguridad de NINT",
        "upd_app": "Versión nueva de la app: {v}", "upd_see": "Ver el cambio en GitHub",
        "upd_until": "Tu nodo sigue trabajando con la versión actual hasta el {f}. Después se pondrá en pausa, sin perder nada, hasta que aceptes.",
        "upd_until_app": "Tu nodo sigue trabajando igual mientras decides.",
        "upd_paused": "Tu nodo está en pausa hasta que aceptes la actualización. No pierdes nada: vuelve a trabajar unos minutos después de aceptar.",
        "upd_accept": "Aceptar", "upd_later": "Ahora no", "upd_accepted": "Aceptada. Se instala en unos minutos.",
        "paused_update": "En pausa: falta aceptar la actualización",
        "sub_paused_update": "No pierdes nada. Acepta la actualización en Ajustes y vuelve a trabajar en unos minutos.",
        "lang": "EN",
        "chip_on": "NODO ACTIVO", "chip_pause": "EN PAUSA", "chip_err": "REVISAR", "chip_idle": "INACTIVO",
    },
}

EMPRESAS = (("qwen", "Alibaba"), ("llama", "Meta"), ("gemma", "Google"), ("phi", "Microsoft"),
            ("mistral", "Mistral AI"), ("smollm", "Hugging Face"), ("deepseek", "DeepSeek"), ("olmo", "Ai2"),
            ("gpt-oss", "OpenAI"), ("granite", "IBM"))

MESES = {"en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
         "es": "ene feb mar abr may jun jul ago sep oct nov dic".split()}

# Colores de nint.ch (nint_estilo.py: también las formas redondeadas, los botones y el anillo con luces).
from nint_estilo import NEGRO, PANEL, ORO, ORO2, ORO_SUAVE, BLANCO, GRIS, TENUE, ROJO, VERDE  # noqa: E402
import nint_estilo as NE                                # noqa: E402
FASES = ("working", "waiting", "paused", "paused_battery", "starting", "downloading", "error", "signer_only", "moved",
         "waiting_node", "paused_update")
GIRA = ("working", "downloading", "starting", "preparing")


def juntar_modelos(mods: list, T) -> str:
    """[(«Qwen 2.5 (1.5B)», «Alibaba»), («Qwen 3 (4B)», «Alibaba»)] -> «Qwen 2.5 (1.5B) y Qwen 3 (4B), modelos abiertos de
    Alibaba»: los de la misma empresa van juntos, sin repetir la empresa."""
    grupos = {}
    for t, emp in mods:
        grupos.setdefault(emp, []).append(t)
    partes = []
    for emp, ts in grupos.items():
        nombres = ts[0] if len(ts) == 1 else ", ".join(ts[:-1]) + f" {T('and')} " + ts[-1]
        partes.append(f"{nombres}, {T('by' if len(ts) == 1 else 'by_pl')} {emp}" if emp else nombres)
    return "; ".join(partes)


def modelo_legible(nombre: str) -> tuple[str, str | None]:
    """«qwen2.5:1.5b-instruct» -> («Qwen 2.5 (1.5B)», «Alibaba»)."""
    familia, _, etiqueta = nombre.partition(":")
    m = re.match(r"([a-z\-]+?)(\d[\d.]*)?$", familia)
    base, ver = (m.group(1), m.group(2)) if m else (familia, None)
    base = {"gpt-oss": "gpt-oss", "smollm": "SmolLM", "olmo": "OLMo", "deepseek": "DeepSeek"}.get(base, base.capitalize())
    tam = re.match(r"(\d+(?:\.\d+)?[bmBM])", etiqueta)
    texto = base + (f" {ver}" if ver else "") + (f" ({tam.group(1).upper()})" if tam else "")
    empresa = next((e for k, e in EMPRESAS if familia.lower().startswith(k)), None)
    return texto, empresa


def a_local(iso: str | None) -> dt.datetime | None:
    """Hora UTC guardada (2026-12-09T15:00:00Z) -> hora local del equipo."""
    if not iso:
        return None
    try:
        return dt.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).astimezone()
    except ValueError:
        return None


def fecha_corta(t: dt.datetime, idioma: str) -> str:
    """«15:25» si es hoy; si no, «9 Dec, 15:25» / «9 dic, 15:25» (sin depender del idioma del sistema)."""
    if t.date() == dt.datetime.now().astimezone().date():
        return t.strftime("%H:%M")
    return f"{t.day} {MESES.get(idioma, MESES['en'])[t.month - 1]}, {t.strftime('%H:%M')}"


def nint_txt(unint, idioma: str) -> str:
    """unint (10^-6 NINT) a texto: 1234.5 → «1.234,5» (es) / «1,234.5» (en); hasta 2 decimales."""
    if not isinstance(unint, int):
        return "–"
    t = f"{unint / 1_000_000:,.2f}".rstrip("0").rstrip(".")
    return t.replace(",", "·").replace(".", ",").replace("·", ".") if idioma == "es" else t


def ventana(P):
    import tkinter as tk
    from tkinter import messagebox
    try:
        P.al_abrir()
    except Exception as exc:
        P.log(f"ventana: al abrir: {exc}")
    mac = P.PLATAFORMA == "mac"
    NE.cargar_letras()                                  # Spectral e IBM Plex Mono, las letras de nint.ch
    r = tk.Tk()
    enlaces = []                                        # nint://copia (botón de la FAQ): abre «Copia y traspaso…»
    if mac:
        try:
            r.createcommand("::tk::mac::LaunchURL", lambda *u: enlaces.extend(u))
        except Exception:
            pass
    r.title("NINT")
    r.configure(bg=NEGRO)
    r.geometry("600x800")
    try:
        if P.ICONO:
            r.iconphoto(True, tk.PhotoImage(file=str(P.ICONO)))
    except Exception:
        pass
    fam = "Helvetica Neue" if mac else ("Segoe UI" if os.name == "nt" else "Noto Sans")
    esc = 1.25 if mac else 1.0                          # en Mac los puntos de Tk salen más pequeños
    F = lambda tam, peso="normal": (fam, round(tam * esc), peso)     # noqa: E731
    st = {"copiado": 0.0, "aviso": "", "aviso_hasta": 0.0, "cuerpo": None}
    E = NE.Estilo(tk, r, F, mac)                        # esquinas redondeadas, píldoras, interruptores, anillo
    E.ventana(r)
    import nint_pantalla                                # que la ventana quepa en pantallas pequeñas (0.7.2)
    hoja = nint_pantalla.desplazable(tk, r, NEGRO)      # si no cabe, sale una barra para bajar

    def T(k: str) -> str:
        idi = P.ajustes()["idioma"]
        propios = getattr(P, "TEXTOS", {})             # textos que cambian en un sistema (Linux: desinstalar)
        t = propios.get(idi, {}).get(k) or propios.get("en", {}).get(k) or TEXTOS[idi].get(k, TEXTOS["en"].get(k, k))
        return t.replace("{pc}", "Mac" if mac else "PC")

    def etiqueta(padre, texto="", tam=10, color=BLANCO, peso="normal", **kw):
        return tk.Label(padre, text=texto, bg=padre["bg"], fg=color, font=F(tam, peso), **kw)

    def boton(padre, texto, orden, primario=False, **kw):
        return E.boton(padre, texto, orden, primario, **kw)

    def tarjeta(padre, **kw):
        return E.tarjeta(padre, **kw)

    def secundaria(titulo: str, padre=None, desplazable=False):
        """Ventana secundaria oscura con su título (Ajustes, Detalles, Votar…). Devuelve (ventana, marco)."""
        top = tk.Toplevel(padre or r, bg=NEGRO); top.title("NINT · " + titulo)
        E.ventana(top)
        if desplazable:
            v = nint_pantalla.desplazable(tk, top, NEGRO, padx=24, pady=20)
        else:
            v = tk.Frame(top, bg=NEGRO, padx=24, pady=20); v.pack(fill="both", expand=True)
            top.resizable(False, False)
        E.cabecera(v, titulo)
        return top, v

    ui = {"tk": tk, "etiqueta": etiqueta, "boton": boton, "T": T, "raiz": r, "messagebox": messagebox,
          "estilo": E, "tarjeta": tarjeta, "secundaria": secundaria,
          "colores": {"NEGRO": NEGRO, "PANEL": PANEL, "GRIS": GRIS, "ORO": ORO, "BLANCO": BLANCO, "ROJO": ROJO}}
    import nint_meta                                    # próxima meta, «Compartir» y aviso de la red (0.7.5)
    meta = nint_meta.Tarjetas(tk, r, {"etiqueta": etiqueta, "boton": boton, "tarjeta": tarjeta, "estilo": E,
                                      "colores": dict(ui["colores"], ORO_SUAVE=ORO_SUAVE)},
                              lambda: P.ajustes()["idioma"], P.leer_estado, P.ajustes, P.poner_ajuste, P.log)

    def construir():
        if st["cuerpo"] is not None:
            st["cuerpo"].destroy()
        cuerpo = tk.Frame(hoja, bg=NEGRO, padx=20, pady=18); cuerpo.pack(fill="both", expand=True)
        st["cuerpo"] = cuerpo
        w = st["w"] = {}
        st["aviso_color"] = st["chip"] = "?"

        # Cabecera: el anillo del logo, NINT con la letra de la web, fundador e idioma.
        cab = tk.Frame(cuerpo, bg=NEGRO); cab.pack(fill="x")
        lado = round(36 * E.k)
        logo = E.foto(("logo", lado), lambda: NE.anillo_png(lado, ORO, lado / 120, brillo=0, grueso=3.2 * E.k))
        tk.Label(cab, image=logo, bg=NEGRO, bd=0).pack(side="left", padx=(0, 12))
        tk.Label(cab, text="NINT", bg=NEGRO, fg=BLANCO, font=E.Ft(24)).pack(side="left")
        boton(cab, T("lang"), cambiar_idioma, estilo="suave").pack(side="right")
        w["fundador"] = E.chip(cab, "", ORO)
        etiqueta(cuerpo, T("intro"), 10, GRIS, wraplength=540, justify="left").pack(anchor="w", pady=(10, 10))
        meta.w = {}
        meta.montar_aviso(cuerpo)                       # «La red real ya está en marcha» (saldos desde cero)

        # Estado: tarjeta grande con el anillo del logo (una luz lo recorre mientras trabaja) y los textos.
        hz = w["heroe"] = E.heroe(cuerpo); hz.pack(fill="x")
        der = hz.der
        w["chip"] = E.chip(der, "", VERDE); w["chip"].pack(anchor="w")
        w["fase"] = tk.Label(der, text="", bg=PANEL, fg=BLANCO, font=E.Ft(20), wraplength=360, justify="left")
        w["fase"].pack(anchor="w", pady=(6, 0))
        w["sub"] = etiqueta(der, "", 10, GRIS, wraplength=360, justify="left"); w["sub"].pack(anchor="w", pady=(2, 0))
        w["calma"] = etiqueta(der, "", 9, ORO_SUAVE, wraplength=360, justify="left"); w["calma"].pack(anchor="w", pady=(6, 0))
        w["modelo"] = etiqueta(der, "", 10, ORO, wraplength=360, justify="left"); w["modelo"].pack(anchor="w", pady=(10, 0))
        w["ultimo"] = etiqueta(der, "", 9, TENUE); w["ultimo"].pack(anchor="w", pady=(3, 0))
        w["nint"] = tk.Label(der, text="", bg=PANEL, fg=ORO, font=E.Fm(11)); w["nint"].pack(anchor="w", pady=(6, 0))
        # «Mi nodo en nint.ch» a la vista (Sebastian, 19 dic): antes solo estaba dentro de Detalles.
        w["mi_nodo"] = etiqueta(der, T("account_web") + "  →", 10, ORO, cursor="hand2"); w["mi_nodo"].pack(anchor="w", pady=(10, 0))
        w["mi_nodo"].bind("<Button-1>", lambda _e: abrir_mi_nodo())

        # Aviso de error (rojo) o de hito (dorado): tarjeta teñida, invisible si no hay nada.
        w["aviso"] = tarjeta(cuerpo, padx=16, pady=10)
        w["aviso"].pack(fill="x", pady=(8, 0))
        w["aviso_txt"] = etiqueta(w["aviso"], "", 10, BLANCO, wraplength=400, justify="left", anchor="w")
        w["aviso_btn"] = boton(w["aviso"], T("diag"), copiar_diagnostico)

        # Números: una sola tarjeta baja con 4 columnas separadas por líneas finas; bajo «Nodos en la red»,
        # cuántos entraron en los últimos 7 días.
        nums = tarjeta(cuerpo, padx=6, pady=10); nums.pack(fill="x", pady=(8, 0))
        for i, k in enumerate(("today", "total", "checks", "nodes")):
            if i:
                tk.Frame(nums, bg=NE.BORDE, width=1).grid(row=0, column=2 * i - 1, sticky="ns", pady=4)
            t = tk.Frame(nums, bg=PANEL, padx=10); t.grid(row=0, column=2 * i, sticky="nw")
            nums.columnconfigure(2 * i, weight=1, uniform="n")
            w["n_" + k] = tk.Label(t, text="–", bg=PANEL, fg=BLANCO, font=E.Ft(19)); w["n_" + k].pack(anchor="w")
            etiqueta(t, T(k), 9, GRIS, wraplength=110, justify="left").pack(anchor="w")
            if k == "nodes":
                w["semana"] = etiqueta(t, "", 9, VERDE, wraplength=110, justify="left"); w["semana"].pack(anchor="w")

        # Último hallazgo público o, mientras no haya uno grande, «En busca del primer gran hallazgo».
        h = tarjeta(cuerpo, padx=16, pady=10); h.pack(fill="x", pady=(8, 0))
        w["hallazgo_tit"] = E.seccion(h, T("search_title")); w["hallazgo_tit"].pack(anchor="w")
        w["hallazgo"] = tk.Label(h, text=T("search"), bg=PANEL, fg=BLANCO, font=E.Ft(13), wraplength=510, justify="left")
        w["hallazgo"].pack(anchor="w", pady=(4, 6))
        w["hallazgo_nota"] = etiqueta(h, T("search_note"), 9, GRIS, wraplength=510, justify="left")
        w["hallazgo_nota"].pack(anchor="w", pady=(0, 6))
        w["hallazgo_ver"] = etiqueta(h, T("search_see") + "  →", 10, ORO, cursor="hand2"); w["hallazgo_ver"].pack(anchor="w")
        w["hallazgo_ver"].bind("<Button-1>", lambda _e: webbrowser.open(st.get("hallazgo_url") or busca_url(P.ajustes()["idioma"])))

        meta.montar_hito(cuerpo)                        # próxima meta de la red + botón «Compartir»

        # Prestar memoria: encendido por defecto; la ventana lo avisa una vez, con botón para apagarlo.
        w["lend_q_sitio"] = tk.Frame(cuerpo, bg=NEGRO, height=1); w["lend_q_sitio"].pack(fill="x")
        lq = w["lend_q"] = tarjeta(cuerpo, padx=14, pady=10)
        etiqueta(lq, T("lend_q"), 10, BLANCO, "bold").pack(anchor="w")
        etiqueta(lq, T("lend_q_note"), 9, GRIS, wraplength=520, justify="left").pack(anchor="w", pady=(4, 6))
        fila_lq = tk.Frame(lq, bg=PANEL); fila_lq.pack(anchor="w")
        boton(fila_lq, T("lend_yes"), lambda: decidir_prestar(True), primario=True).pack(side="left")
        boton(fila_lq, T("lend_no"), lambda: decidir_prestar(False)).pack(side="left", padx=(8, 0))

        # Invitación: pedir el código una vez; después, enseñar el propio para compartirlo.
        inv = w["inv"] = tarjeta(cuerpo, padx=16, pady=10); inv.pack(fill="x", pady=(8, 0))
        w["inv_pedir"] = tk.Frame(inv, bg=PANEL)
        etiqueta(w["inv_pedir"], T("invited_q"), 10, BLANCO).pack(anchor="w")
        fila_inv = tk.Frame(w["inv_pedir"], bg=PANEL); fila_inv.pack(fill="x", pady=(8, 0))
        caja_inv, w["inv_entrada"] = E.campo(fila_inv, ancho=16, fuente=E.Fm(11))
        caja_inv.pack(side="left")
        boton(fila_inv, T("save"), guardar_invitacion, primario=True).pack(side="left", padx=(10, 0))
        boton(fila_inv, T("skip"), saltar_invitacion).pack(side="left", padx=(8, 0))
        w["inv_msg"] = etiqueta(w["inv_pedir"], "", 9, GRIS, wraplength=520, justify="left")
        w["inv_msg"].pack(anchor="w", pady=(6, 0))
        w["inv_mio"] = tk.Frame(inv, bg=PANEL)
        etiqueta(w["inv_mio"], T("your_code"), 10, GRIS).pack(side="left")
        w["codigo"] = tk.Label(w["inv_mio"], text="…", bg=PANEL, fg=ORO, font=E.Fm(13))
        w["codigo"].pack(side="left", padx=(12, 12))
        w["copiar"] = boton(w["inv_mio"], T("copy"), copiar_codigo); w["copiar"].pack(side="left")
        w["inv_dicho"] = etiqueta(w["inv_mio"], "", 9, TENUE, wraplength=120, justify="right"); w["inv_dicho"].pack(side="right")

        # Botones y pie.
        bot = tk.Frame(cuerpo, bg=NEGRO); bot.pack(fill="x", pady=(18, 0))
        w["pausa"] = boton(bot, "", pausar, primario=True); w["pausa"].pack(side="left")
        boton(bot, T("settings"), abrir_ajustes).pack(side="left", padx=(10, 0))
        boton(bot, T("details"), abrir_detalles).pack(side="left", padx=(10, 0))
        boton(bot, T("vote"), abrir_votaciones).pack(side="left", padx=(10, 0))
        boton(bot, T("propose"), abrir_proponer).pack(side="left", padx=(10, 0))
        etiqueta(cuerpo, T("footer"), 9, TENUE).pack(anchor="w", pady=(16, 0))
        refrescar()

    # ---- acciones
    def abrir_mi_nodo():
        """nint.ch/my-node con la clave tras «#»: el navegador no la manda al servidor, solo la usa la página."""
        clave = (P.leer_estado().get("clave") or "")
        pag = "/es/mi-nodo" if P.ajustes()["idioma"] == "es" else "/my-node"
        webbrowser.open(f"{P.URL}{pag}" + (f"#{clave}" if len(clave) == 64 else ""))

    def cambiar_idioma():
        P.poner_ajuste(idioma="es" if P.ajustes()["idioma"] == "en" else "en")
        construir()

    def pausar():
        P.alternar_pausa()
        refrescar()

    def al_portapapeles(texto: str):
        r.clipboard_clear(); r.clipboard_append(texto); r.update()

    def copiar_codigo():
        clave = P.leer_estado().get("clave", "")
        if clave:
            al_portapapeles(clave[:8]); st["copiado"] = time.time() + 2

    def copiar_diagnostico():
        al_portapapeles(P.diagnostico())
        st["aviso"], st["aviso_hasta"] = T("diag_done"), time.time() + 6

    def en_hilo(trabajo):
        threading.Thread(target=trabajo, daemon=True).start()

    def guardar_invitacion():
        w = st["w"]
        codigo = "".join(c for c in w["inv_entrada"].get() if c.isalnum() or c in "_-").lower()
        if len(codigo) < 8:
            w["inv_msg"].config(text=T("invited_bad"), fg=ROJO); return
        if not P.leer_estado().get("clave"):
            w["inv_msg"].config(text=T("sub_preparing") + "…", fg=GRIS); return
        w["inv_msg"].config(text="…", fg=GRIS)

        def trabajo():
            try:
                res = P.enlace("invitado", "--por", codigo, timeout=120)
                salida = (res.stdout or "").strip()
            except Exception as exc:
                res, salida = None, str(exc)
            if res is not None and res.returncode == 0:
                try:
                    P.poner_estado(invitacion=json_ultima(salida))
                except ValueError:
                    P.poner_estado(invitacion={"estado": "pendiente", "invitador": codigo})
                msg, color = T("invited_ok").format(c=codigo[:8]), VERDE
            elif "varios" in salida:
                msg, color = T("invited_many"), ROJO
            elif "ningún nodo" in salida or "no hay" in salida:
                msg, color = T("invited_bad"), ROJO
            else:
                msg, color = T("invited_net"), ROJO
                P.log(f"invitación sin guardar: {salida[-200:]}")
            r.after(0, lambda: (st["w"]["inv_msg"].config(text=msg, fg=color), refrescar()))
        en_hilo(trabajo)

    def saltar_invitacion():
        P.poner_estado(invitacion={"estado": "nadie"}); refrescar()

    def decidir_prestar(si: bool):
        P.poner_ajuste(prestar=si, prestar_avisado=True); refrescar()

    def conf_si(clave: str) -> bool:
        """Ajuste apagado por defecto que vive en nodo.json («Trabajo máximo»)."""
        c = P.leer_json(P.CONF, None) if getattr(P, "CONF", None) is not None else None
        return isinstance(c, dict) and c.get(clave) is True

    def poner_conf(clave: str, si: bool):
        c = P.leer_json(P.CONF, None)
        if not isinstance(c, dict):
            return
        if si:
            c[clave] = True
        else:
            c.pop(clave, None)
        P.escribir_json(P.CONF, c)

    def abrir_ajustes():
        top, v = secundaria(T("settings"), desplazable=True)
        var = tk.BooleanVar(value=bool(P.ajustes().get("solo_enchufado")))
        E.ajuste(v, T("only_plugged"), T("battery_note").format(p=P.BATERIA_MIN), var,
                 lambda: P.poner_ajuste(solo_enchufado=var.get()))
        if getattr(P, "CONF", None) is not None:
            var_m = tk.BooleanVar(value=conf_si("trabajo_maximo"))
            E.ajuste(v, T("max_work"), T("max_work_note"), var_m, lambda: poner_conf("trabajo_maximo", var_m.get()))
        if getattr(P, "PUEDE_PRESTAR", False):
            var_p = tk.BooleanVar(value=P.ajustes().get("prestar") is True)
            E.ajuste(v, T("lend"), T("lend_note"), var_p, lambda: (P.poner_ajuste(prestar=var_p.get()), refrescar()))
        conf = getattr(P, "CONF", None)
        if conf is not None:                            # idioma del equipo en las respuestas firmadas (ia-atacante-2)
            def idioma_compartido() -> bool:
                c = P.leer_json(conf, None)
                return not (isinstance(c, dict) and str(c.get("idioma", "")).lower() == "no")

            def poner_idioma(si: bool):
                c = P.leer_json(conf, None)
                if not isinstance(c, dict):
                    return
                if si:
                    if str(c.get("idioma", "")).lower() == "no":
                        c.pop("idioma", None)
                else:
                    c["idioma"] = "no"
                P.escribir_json(conf, c)
            var_i = tk.BooleanVar(value=idioma_compartido())
            E.ajuste(v, T("share_lang"), T("share_lang_note"), var_i, lambda: poner_idioma(var_i.get()))

            def poner_entrenar(si: bool):               # entrenar el atacante IA entre todos (nint_entrena.py)
                c = P.leer_json(conf, None)
                if not isinstance(c, dict):
                    return
                if si:
                    c.pop("entrenar", None)
                else:
                    c["entrenar"] = False
                P.escribir_json(conf, c)
            c0 = P.leer_json(conf, None)
            var_e = tk.BooleanVar(value=not (isinstance(c0, dict) and c0.get("entrenar") is False))
            E.ajuste(v, T("train"), T("train_note"), var_e, lambda: poner_entrenar(var_e.get()))
        if hasattr(P, "actualizacion"):
            var_r = tk.BooleanVar(value=P.ajustes().get("revisar") is True)
            E.ajuste(v, T("upd_review"), T("upd_review_note").format(d=getattr(P, "PLAZO_DIAS", 14)), var_r,
                     lambda: (P.poner_ajuste(revisar=var_r.get()), refrescar()))
            # Lo pendiente de aceptar va aquí, discreto: nunca en la pantalla principal.
            try:
                a = P.actualizacion()
            except Exception as exc:
                P.log(f"ventana: actualización: {type(exc).__name__}: {exc}"); a = {}
            if a.get("revisar") and ((a.get("pendiente") and not a.get("aceptada")) or a.get("app")):
                caja = tarjeta(v, borde=ORO2, padx=16, pady=10); caja.pack(fill="x", pady=(4, 0))
                etiqueta(caja, "✦  " + T("upd_title_sec" if a.get("seguridad") else "upd_title"), 10, ORO, "bold").pack(anchor="w")
                texto = a.get("texto") or ""
                if a.get("app"):
                    texto = T("upd_app").format(v=a["app"]) + ("\n" + texto if texto else "")
                etiqueta(caja, texto, 10, BLANCO, wraplength=460, justify="left").pack(anchor="w", pady=(6, 4))
                ver = etiqueta(caja, T("upd_see") + "  →", 10, ORO, cursor="hand2"); ver.pack(anchor="w")
                ver.bind("<Button-1>", lambda _e: webbrowser.open(a.get("enlace") or "https://github.com/nint-node/nint"))
                lim = a_local(a.get("limite")) if a.get("pendiente") and not a.get("aceptada") else None
                if a.get("vencido"):
                    plazo = T("upd_paused")
                elif lim:
                    plazo = T("upd_until").format(f=f"{lim.day} {MESES.get(P.ajustes()['idioma'], MESES['en'])[lim.month - 1]}, {lim.strftime('%H:%M')}")
                else:
                    plazo = T("upd_until_app")
                etiqueta(caja, plazo, 9, ROJO if a.get("vencido") else GRIS, wraplength=460, justify="left").pack(anchor="w", pady=(8, 10))

                def aceptar():
                    P.aceptar_actualizacion()
                    st["aviso"], st["aviso_hasta"] = T("upd_accepted"), time.time() + 8
                    caja.destroy()
                boton(caja, T("upd_accept"), aceptar, primario=True).pack(anchor="w")
        extra = getattr(P, "ajustes_extra", None)
        if extra:
            extra(v, ui)
        nint_pantalla.encajar(top, v, 0, 0, centrar=False)   # con barra si no caben todos en la pantalla

    def abrir_detalles():
        top, v = secundaria(T("details"), desplazable=True)
        e = P.leer_estado()
        for i, (k, val) in enumerate(((T("key"), e.get("clave") or "…"), (T("network"), T(e.get("alta") or "unknown")),
                                      (T("version"), P.VERSION))):
            E.seccion(v, k).pack(anchor="w", pady=(0 if i == 0 else 12, 5))
            caja, _t = E.campo(v, ancho=66, texto=val, solo_leer=True, fuente=E.Fm(10))
            caja.pack(anchor="w", fill="x")
        f = tk.Frame(v, bg=NEGRO); f.pack(anchor="w", pady=(18, 0))
        boton(f, T("log"), P.abrir_registro).pack(side="left")
        boton(f, T("diag"), copiar_diagnostico).pack(side="left", padx=(8, 0))
        boton(f, T("backup"), lambda: abrir_copia(top), primario=True).pack(side="left", padx=(8, 0))
        # Mi nodo en la web (saldo, invitados): como en la app de Windows. La clave va tras «#»: el navegador
        # no la manda al servidor con la página, solo la usa la propia página.
        clave_web = e.get("clave") or ""
        if len(clave_web) == 64:
            pag = "/es/mi-nodo" if P.ajustes()["idioma"] == "es" else "/my-node"
            boton(f, T("account_web"), lambda: webbrowser.open(f"{P.URL}{pag}#{clave_web}")).pack(side="left", padx=(8, 0))
        fu = e.get("fundador") or {}
        if fu.get("orden"):
            E.seccion(v, T("founder")).pack(anchor="w", pady=(20, 2))
            tk.Label(v, text="✦ " + T("founder_n").format(n=fu["orden"], t=fu.get("total", "?")), bg=NEGRO, fg=ORO,
                     font=E.Ft(20)).pack(anchor="w")
        sal = e.get("saldo") if getattr(P, "MOSTRAR_NINT", False) else None
        if isinstance(sal, dict):
            idi = P.ajustes()["idioma"]
            E.seccion(v, T("bal_title")).pack(anchor="w", pady=(20, 6))
            v_det = v
            v = tarjeta(v_det, padx=16, pady=10); v.pack(anchor="w", fill="x")
            filas = [T("nint_got").format(n=nint_txt(sal.get("recibido_unint"), idi))]
            if isinstance(sal.get("saldo_unint"), int):
                filas.append(f"{T('bal_account')}: {nint_txt(sal['saldo_unint'], idi)} NINT")
            if isinstance(sal.get("deposito_propio_unint"), int):
                filas.append(f"{T('bal_own')}: {nint_txt(sal['deposito_propio_unint'], idi)} NINT")
            da = sal.get("deposito_arranque")
            if isinstance(da, dict) and isinstance(da.get("falta_unint"), int) and da["falta_unint"] > 0:
                filas.append(T("bal_start").format(f=nint_txt(da["falta_unint"], idi)))
            elif "deposito_arranque" in sal and not da:
                filas.append(T("bal_start_done"))
            for i, x in enumerate(filas):
                if i == 0:
                    tk.Label(v, text=x, bg=PANEL, fg=ORO, font=E.Fm(13)).pack(anchor="w", pady=(0, 6))
                else:
                    etiqueta(v, x, 10, BLANCO).pack(anchor="w", pady=(2, 0))
            propio = sal.get("deposito_propio_unint")
            hueco = tk.Frame(v, bg=PANEL, height=1); hueco.pack(anchor="w")

            def botones_peticion(admite):
                if not hueco.winfo_exists():
                    return
                if "retiro" in admite and isinstance(propio, int) and propio > 0 and not (isinstance(da, dict) and da.get("falta_unint")):
                    boton(hueco, T("wd_btn"), lambda: retirar(top, nint_txt(propio, idi))).pack(anchor="w", pady=(10, 0))
                if "validador" in admite:
                    boton(hueco, T("val_btn"), lambda: abrir_validador(top)).pack(anchor="w", pady=(10, 0))

            def mirar_peticiones():   # solo se enseña lo que la red de este nodo acepta hoy
                try:
                    admite = admite_peticiones(json_ultima(P.app("peticiones", timeout=30).stdout))
                except Exception:
                    admite = set()
                if admite:
                    r.after(0, lambda: botones_peticion(admite))
            en_hilo(mirar_peticiones)
            v = v_det
        E.seccion(v, T("claim")).pack(anchor="w", pady=(20, 6))
        rc = tk.Frame(v, bg=NEGRO); rc.pack(anchor="w", fill="x")
        msg = etiqueta(v, T("claim_note"), 9, GRIS, wraplength=560, justify="left"); msg.pack(anchor="w", pady=(8, 0))

        def copiar_reclamo():
            msg.config(text=T("claim_wait"), fg=GRIS)

            def trabajo():
                try:
                    d = json_ultima(P.app("codigo", timeout=90).stdout)
                except Exception:
                    d = {}
                est = (d.get("estado") or {})
                if est.get("estado") == "hecho" and est.get("cuenta"):
                    r.after(0, lambda: msg.config(text=T("claim_done").format(c=est["cuenta"]), fg=VERDE))
                elif d.get("codigo"):
                    r.after(0, lambda: (al_portapapeles(d["codigo"]), msg.config(text=T("claim_copied"), fg=VERDE)))
                else:
                    r.after(0, lambda: msg.config(text=T("net_err"), fg=ROJO))
            en_hilo(trabajo)
        boton(rc, T("claim_copy"), copiar_reclamo, primario=True).pack(side="left")
        nint_pantalla.encajar(top, v, 0, 0, centrar=False)

    def abrir_copia(padre):
        """Copia y traspaso del nodo (nint_copia.py): mismo nodo en otro equipo, sin Keplr."""
        import nint_copia

        def al_cambiar(pub):
            for f in ("fundador.json",):
                try:
                    (P.CONF.parent / f).unlink()
                except OSError:
                    pass
            P.poner_estado(clave=pub, alta=None, alta_pedida=None, nodo_pub=None, invitacion=None, fundador=None,
                           fundador_dia=None, saldo=None, error=None)
            ya = getattr(P, "ciclo_ya", None)           # llegó la llave: que trabaje sin esperar 20 minutos
            if ya:
                try:
                    ya()
                except Exception:
                    pass
            refrescar()
        nint_copia.dialogo(tk, padre, P.ajustes()["idioma"], P.CONF, P.URL,
                           {"etiqueta": etiqueta, "boton": boton, "F": F, "estilo": E,
                            "colores": {"NEGRO": NEGRO, "PANEL": PANEL, "GRIS": GRIS, "ORO": ORO, "BLANCO": BLANCO,
                                        "ROJO": ROJO, "VERDE": VERDE}},
                           al_cambiar=al_cambiar, log=P.log)

    def movido() -> bool:
        d = getattr(P, "DATOS", None)
        return bool(d) and os.path.exists(os.path.join(str(d), "trasladado.json"))

    def peticion(padre, args, ok, aviso=None):
        """Firma y envía una petición (nint_app.py) en otro hilo; ok/val_bad/net_err en aviso o en un mensaje."""
        def trabajo():
            try:
                pr = P.app(*args, timeout=90)
                d = json_ultima(pr.stdout)
            except Exception:
                pr, d = None, {}
            if d.get("ok") or d.get("peticion"):
                txt, color = T(ok), VERDE
            elif pr is not None and pr.returncode not in (0, None) and "validador" in (pr.stderr or ""):
                txt, color = T("val_bad"), ROJO
            else:
                txt, color = T("net_err"), ROJO
            if aviso is not None:
                r.after(0, lambda: aviso.config(text=txt, fg=color))
            else:
                r.after(0, lambda: messagebox.showinfo("NINT", txt, parent=padre))
        en_hilo(trabajo)

    def retirar(padre, cantidad_txt):
        if messagebox.askokcancel("NINT", T("wd_q").format(n=cantidad_txt), parent=padre, icon="warning"):
            peticion(padre, ("retirar", "--cantidad", "0"), "wd_sent")

    def abrir_validador(padre):
        _top, v = secundaria(T("val_title"), padre)
        etiqueta(v, T("val_note"), 10, BLANCO, wraplength=520, justify="left").pack(anchor="w")
        E.seccion(v, T("val_ip")).pack(anchor="w", pady=(16, 6))
        caja_ip, ip = E.campo(v, ancho=36, fuente=E.Fm(11))
        caja_ip.pack(anchor="w")
        aviso = etiqueta(v, "", 9, GRIS, wraplength=520, justify="left"); aviso.pack(anchor="w", pady=(8, 0))
        fb = tk.Frame(v, bg=NEGRO); fb.pack(anchor="w", pady=(8, 0))

        def pedir():
            x = ip.get().strip()
            if x:
                aviso.config(text=T("loading"), fg=GRIS)
                peticion(v, ("validador", "--ip", x), "val_sent", aviso)
        boton(fb, T("val_send"), pedir, primario=True).pack(side="left")
        boton(fb, T("val_leave"), lambda: peticion(v, ("dejar-validador",), "val_sent", aviso)).pack(side="left", padx=(8, 0))

    def abrir_proponer():
        """Proponer una votación de toda la red (nint_proponer.py; firma y envía nint_app.py proponer)."""
        import nint_proponer
        nint_proponer.abrir(tk, E, secundaria, P.ajustes()["idioma"],
                            lambda args: json_ultima(P.app(*args, timeout=90).stdout), P.log)

    def abrir_firmar_version():
        """Firmar versiones del código, 2 de 3 (nint_firmar_version.py; comprueba y firma nint_cofirma.py)."""
        import nint_firmar_version
        nint_firmar_version.abrir(tk, E, secundaria, P.ajustes()["idioma"],
                                  lambda args: json_ultima(P.cofirma(*args).stdout), P.log)

    def abrir_votaciones():
        top, v = secundaria(T("votes_title"), desplazable=True)
        cuerpo_v = tk.Frame(v, bg=NEGRO); cuerpo_v.pack(fill="both")
        nint_pantalla.encajar(top, v, 420, 0, centrar=False)
        etiqueta(cuerpo_v, T("loading"), 10, GRIS).pack(anchor="w")

        def cargar():
            try:
                d = json_ultima(P.app("votaciones", timeout=90).stdout)
            except Exception:
                d = {"error": "app"}
            r.after(0, lambda: pintar(d))

        def enviar(*args):
            def trabajo():
                try:
                    P.app(*args, timeout=90)
                except Exception:
                    pass
                cargar()
            en_hilo(trabajo)

        def pintar(d):
            if not v.winfo_exists():
                return
            for h in cuerpo_v.winfo_children():
                h.destroy()
            if d.get("error"):
                etiqueta(cuerpo_v, T("net_err"), 10, ROJO).pack(anchor="w"); return
            es = P.ajustes()["idioma"] == "es"
            vs = d.get("votaciones") or []
            if not vs:
                etiqueta(cuerpo_v, T("votes_none"), 10, GRIS, wraplength=560, justify="left").pack(anchor="w")
            for x in vs:
                caja = tarjeta(cuerpo_v, padx=16, pady=10); caja.pack(fill="x", pady=(0, 10))
                tk.Label(caja, text=x.get("titulo_es" if es else "titulo_en") or x.get("id", ""), bg=PANEL, fg=BLANCO,
                         font=E.Ft(15), wraplength=520, justify="left").pack(anchor="w")
                cierra = a_local(x.get("cierra_hora"))
                linea = T("votes_closes").format(h=cierra.strftime("%d/%m %H:%M") if cierra else "?")
                linea += f" · {T('votes_yes')} {x.get('si_pct', 0)} % · {T('votes_no')} {x.get('no_pct', 0)} %"
                etiqueta(caja, linea, 9, GRIS).pack(anchor="w", pady=(4, 6))
                NE.barra_voto(tk, caja, x.get("si_pct", 0), x.get("no_pct", 0), E.k).pack(anchor="w", pady=(0, 8))
                if x.get("mi_voto") is not None:
                    v_txt = T("votes_yes") if x["mi_voto"] else T("votes_no")
                    etiqueta(caja, T("votes_via" if x.get("via_delegado") else "votes_mine").format(v=v_txt), 9, ORO).pack(anchor="w")
                fb = tk.Frame(caja, bg=PANEL); fb.pack(anchor="w", pady=(8, 0))
                boton(fb, T("votes_yes"), lambda i=x["id"]: enviar("votar", "--id", i, "--voto", "si"), primario=True).pack(side="left")
                boton(fb, T("votes_no"), lambda i=x["id"]: enviar("votar", "--id", i, "--voto", "no")).pack(side="left", padx=(8, 0))
            inv = d.get("mi_invitador") or ""
            if d.get("mi_delegado"):
                etiqueta(cuerpo_v, T("votes_delegated"), 9, GRIS, wraplength=560, justify="left").pack(anchor="w", pady=(8, 4))
                boton(cuerpo_v, T("votes_undelegate"), lambda: enviar("delegar", "--a", "")).pack(anchor="w")
            elif len(inv) == 64:
                boton(cuerpo_v, T("votes_delegate"), lambda: enviar("delegar", "--a", inv)).pack(anchor="w", pady=(8, 0))
            boton(cuerpo_v, "+  " + T("propose"), abrir_proponer, estilo="suave").pack(anchor="w", pady=(14, 0))
            if hasattr(P, "cofirma"):      # para quien firma versiones del código (Miguel, Liv, Sebastian)
                boton(cuerpo_v, T("sign_version"), abrir_firmar_version, estilo="suave").pack(anchor="w", pady=(8, 0))
            nint_pantalla.encajar(top, v, 420, 0, centrar=False)
        en_hilo(cargar)

    # ---- refresco
    PARADAS = ("paused", "paused_battery", "paused_update", "error", "moved", "waiting_node")

    def color_fase(fase: str) -> str:
        return {"error": ROJO}.get(fase, GRIS if fase in PARADAS else ORO)

    def chip_fase(fase: str):
        if fase == "error":
            return T("chip_err"), ROJO
        if fase in ("moved", "waiting_node"):
            return T("chip_idle"), GRIS
        if fase in PARADAS:
            return T("chip_pause"), GRIS
        return T("chip_on"), VERDE

    def refrescar():
        w = st["w"]; e = P.leer_estado()
        fase = "moved" if movido() else "paused" if P.pausado() else (e.get("fase") or "preparing")
        if fase not in FASES:
            fase = "preparing"                         # textos de versiones anteriores
        w["fase"].config(text=T(fase), fg=ROJO if fase == "error" else BLANCO)
        ct, cc = chip_fase(fase)
        if st.get("chip") != (ct, cc):
            st["chip"] = (ct, cc)
            w["chip"].config(text="●  " + ct, estilo=E.estilo_chip(PANEL, cc))
        sub = T("sub_" + fase)
        if fase == "waiting":
            ult = a_local(e.get("turno") or e.get("ultimo_ciclo"))   # en Mac el turno va de principio a principio
            if conf_si("trabajo_maximo"):
                ult = None                              # una ronda tras otra: no hay 20 minutos que contar
            faltan = int(((ult + dt.timedelta(seconds=P.CADA)) - dt.datetime.now().astimezone()).total_seconds() // 60) if ult else -1
            sub = T("sub_waiting").format(m=faltan) if faltan > 0 else T("sub_waiting_now")
            if e.get("alta") == "pending":
                sub = T("sub_joining")
        elif fase == "starting":
            h = a_local(e.get("hasta"))
            sub = sub.format(h=h.strftime("%H:%M") if h else "…")
        w["sub"].config(text=sub)
        w["calma"].config(text="" if fase in ("paused", "error", "moved", "waiting_node", "paused_update") else T("calm"))
        if time.time() - st.get("mods_t", 0) > 600:      # la lista de la red cambia sola: se relee cada 10 min
            st["mods"] = [modelo_legible(n) for n in (P.modelos() or [])]; st["mods_t"] = time.time()
        if time.time() - st.get("presta_t", 0) > 30:
            st["prestando"] = prestando_ahora(getattr(P, "DIR_NODO", None)); st["presta_t"] = time.time()
        mods = st["mods"]
        txt = (T("testing") + ": " + juntar_modelos(mods, T)) if mods else ""
        if st.get("prestando") and st.get("modelo_partido"):   # modelo grande repartido entre nodos (p. ej. Qwen 4)
            txt = (txt + "\n" if txt else "") + "✦ " + T("lend_audit").format(m=st["modelo_partido"])
        w["modelo"].config(text=txt)
        ult = a_local(e.get("ultimo_ciclo"))
        w["ultimo"].config(text=T("last_run").format(h=fecha_corta(ult, P.ajustes()["idioma"])) if ult else T("never"))
        for k, campo in (("today", "pruebas_hoy"), ("total", "pruebas_total"), ("checks", "revisiones"), ("nodes", "nodos_red")):
            v = e.get(campo)
            w["n_" + k].config(text=f"{v:,}".replace(",", " ") if isinstance(v, int) else "–")
        sal = e.get("saldo") if getattr(P, "MOSTRAR_NINT", False) else None
        w["nint"].config(text=T("nint_got").format(n=nint_txt(sal.get("recibido_unint"), P.ajustes()["idioma"]))
                         if isinstance(sal, dict) and isinstance(sal.get("recibido_unint"), int) else "")
        sem = e.get("nodos_semana")
        w["semana"].config(text=T("week").format(n=sem) if isinstance(sem, int) and sem > 0 else "")
        # Aviso: error > mensaje pasajero > hito nuevo de la red.
        texto, fondo_av, con_boton = "", None, False
        if fase == "error":
            texto, fondo_av, con_boton = T("err_" + (e.get("error") if ("err_" + str(e.get("error"))) in TEXTOS["en"] else "other")), ROJO, True
        elif st["aviso"] and time.time() < st["aviso_hasta"]:
            texto, fondo_av = st["aviso"], ORO
        else:
            n = e.get("nodos_red") or 0
            hito = max((h for h in HITOS if n >= h), default=0)
            if hito and hito > P.ajustes().get("hito_visto", 0):
                texto, fondo_av = "✦  " + T("milestone").format(n=n), ORO
                if time.time() > st.get("hito_desde", 0) + 60 and st.get("hito_desde"):
                    P.poner_ajuste(hito_visto=hito); st["hito_desde"] = 0
                elif not st.get("hito_desde"):
                    st["hito_desde"] = time.time()
        color_av = fondo_av if texto else None
        if st.get("aviso_color") != color_av:           # la tarjeta solo se repinta cuando cambia de color
            st["aviso_color"] = color_av
            if texto:
                E.pintar(w["aviso"], NE.mezcla(PANEL, fondo_av, .10), NE.mezcla(PANEL, fondo_av, .45))
                w["aviso"].configure(padx=16, pady=10); w["aviso"].pack_configure(pady=(8, 0))
            else:
                E.pintar(w["aviso"], None)
                w["aviso"].configure(padx=0, pady=0, height=1); w["aviso"].pack_configure(pady=0)
        if texto:
            w["aviso_txt"].config(text=texto, bg=w["aviso"]["bg"], fg=ROJO if fondo_av == ROJO else ORO)
            w["aviso_txt"].pack(side="left", fill="x", expand=True)
            if con_boton:
                if not w["aviso_btn"].winfo_ismapped():
                    w["aviso_btn"].pack(side="right", padx=(10, 0))
                w["aviso_btn"].config()
            else:
                w["aviso_btn"].pack_forget()
        else:
            w["aviso_txt"].pack_forget(); w["aviso_btn"].pack_forget()

        # Prestar memoria (encendido por defecto): ya no se pregunta en la ventana.
        w["lend_q"].pack_forget()   # sin pregunta (Sebastian, 12 dic): se informa en la ficha y se apaga en Ajustes
        # Invitación.
        inv = e.get("invitacion") or {}
        if fase == "waiting_node":                      # su nodo ya tiene invitador: aquí no se pregunta
            w["inv_pedir"].pack_forget(); w["inv_mio"].pack_forget()
        elif inv.get("estado") in ("hecho", "pendiente", "nadie"):
            w["inv_pedir"].pack_forget(); w["inv_mio"].pack(fill="x")
            dicho = inv.get("invitador")
            w["inv_dicho"].config(text=T("invited_by").format(c=dicho[:8]) if dicho else "")
        else:
            w["inv_mio"].pack_forget(); w["inv_pedir"].pack(fill="x")
        fu = e.get("fundador") or {}
        if fu.get("orden"):
            w["fundador"].config(text="✦  " + T("founder") + " " + T("founder_n").format(n=fu["orden"], t=fu.get("total", "?")))
            if not w["fundador"].winfo_ismapped():
                w["fundador"].pack(side="right", padx=(0, 10))
        else:
            w["fundador"].pack_forget()
        hz = hallazgo_para(st.get("hallazgos"), st.get("idioma_nodo") or P.ajustes()["idioma"], P.ajustes()["idioma"])
        w["hallazgo_tit"].config(text=T("finding_title" if hz else "search_title").upper())
        w["hallazgo"].config(text=hz[0] if hz else T("search"))
        w["hallazgo_nota"].config(text="" if hz else T("search_note"))
        w["hallazgo_ver"].config(text=T("see" if hz else "search_see") + "  →")
        st["hallazgo_url"] = hz[1] if hz else None
        clave = e.get("clave", "")
        w["codigo"].config(text=clave[:8] if clave else "…")
        w["copiar"].config(text=T("copied") if time.time() < st["copiado"] else T("copy"))
        w["pausa"].config(text=T("resume") if P.pausado() else T("pause"))
        meta.refrescar()
        for k in ("hallazgo_nota", "calma", "inv_msg", "nint", "modelo"):    # una línea vacía no deja hueco
            x = w.get(k)
            if x is not None:
                vacia = not str(x.cget("text")).strip()
                if vacia and x.winfo_manager():
                    hermanos = x.master.pack_slaves()
                    info = x.pack_info(); info.pop("in", None)
                    st.setdefault("plegadas", {})[k] = (info, hermanos[hermanos.index(x) + 1:]); x.pack_forget()
                elif not vacia and not x.winfo_manager() and k in st.get("plegadas", {}):
                    info, despues = st["plegadas"].pop(k)
                    sig = next((h for h in despues if h.winfo_exists() and h.winfo_manager() == "pack"), None)
                    x.pack(**info, **({"before": sig} if sig is not None else {}))
        st["fase"] = fase

    def latido():
        """Refresco de los datos una vez por segundo; entre medias, la animación del anillo (una luz lo recorre
        mientras trabaja, el punto respira mientras espera). Minimizada, o sin nadie delante (ratón quieto un
        minuto: también con la pantalla bloqueada), la animación se queda quieta: dibujarla sin parar costaba
        un 12 % de un procesador en un Mac M1."""
        espera = 500
        try:
            ahora = time.time()
            if ahora - st.get("ult_refresco", 0) >= 1:
                refrescar(); st["ult_refresco"] = ahora
            fase = st.get("fase")
            visible = r.state() != "iconic" and r.winfo_viewable()
            paso = min(.2, ahora - st.get("ult_cuadro", ahora))
            st["ult_cuadro"] = ahora
            if visible and "w" in st:
                gira, activo = fase in GIRA, fase not in PARADAS
                raton = r.winfo_pointerxy()
                if raton != st.get("raton"):
                    st["raton"], st["raton_hora"] = raton, ahora
                quieta = ahora - st["raton_hora"] > SIN_NADIE
                if not quieta or fase != st.get("fase_dibujada") or st["w"] is not st.get("w_dibujada"):
                    st["w"]["heroe"].animar(color_fase(fase), gira, activo, paso)
                    st["fase_dibujada"], st["w_dibujada"] = fase, st["w"]
                espera = 500 if quieta or not activo else 50 if gira else 200
        except Exception as exc:                        # la ventana no se cae por un dato raro
            P.log(f"ventana: {type(exc).__name__}: {exc}")
        r.after(espera, latido)

    construir()
    # Tamaño según la pantalla: lo que pide el contenido (en Mac las letras salen más grandes), nunca más
    # alto que la parte libre de la pantalla; si no cabe, el contenido se baja con la barra o el panel táctil.
    nint_pantalla.encajar(r, hoja, 600, 760, ancho_min=560, alto_min=420)
    if mac:                                             # app sin icono en el Dock: traer la ventana al frente
        r.lift(); r.attributes("-topmost", True); r.after(600, lambda: r.attributes("-topmost", False))
        r.focus_force()
    def mirar_enlaces():
        """nint://copia (botón de la FAQ en nint.ch): abre «Copia y traspaso…» y trae la ventana al frente."""
        while enlaces:
            u = str(enlaces.pop(0)).lower()
            r.deiconify(); r.lift(); r.focus_force()
            if u.startswith("nint:") and "copia" in u:
                abrir_copia(r)
        r.after(400, mirar_enlaces)
    r.after(400, mirar_enlaces)
    d_nodo = getattr(P, "DATOS", None)                  # «Ya tengo un nodo»: se abre directamente Copia y traspaso
    if d_nodo is not None:
        import nint_copia
        if nint_copia.esperando(d_nodo):
            r.after(700, lambda: abrir_copia(r))
    quitar = getattr(P, "quitar_abrir_votar", None)     # se abrió tras el aviso de una votación nueva
    if quitar and quitar():
        r.after(800, abrir_votaciones)
    def traer_hallazgos():
        """Hilo aparte: pide la lista al buzón cada hora; si falla, se queda el texto fijo."""
        import json, urllib.request
        st["idioma_nodo"] = idioma_nodo(P.ajustes()["idioma"], getattr(P, "DIR_NODO", None))
        while True:
            try:
                with urllib.request.urlopen(P.URL.rstrip("/") + "/v1/hallazgos", timeout=30) as resp:
                    st["hallazgos"] = json.loads(resp.read())
            except Exception as exc:
                P.log(f"ventana: hallazgos: {type(exc).__name__}: {exc}")
            try:
                with urllib.request.urlopen(PRESTA_URL, timeout=30) as resp:
                    st["modelo_partido"] = modelo_de_presta(json.loads(resp.read(256 * 1024)))
            except Exception as exc:
                P.log(f"ventana: presta.json: {type(exc).__name__}: {exc}")
            time.sleep(HALLAZGOS_CADA)

    threading.Thread(target=traer_hallazgos, daemon=True).start()
    meta.empezar()
    r.after(1000, latido)
    r.mainloop()


def admite_peticiones(d) -> set:
    """Qué peticiones acepta la red, según «nint_app.py peticiones» (un error o una red que no las tiene: ninguna)."""
    return {"retiro", "validador"} & set(d) if isinstance(d, dict) else set()


def json_ultima(texto: str | None) -> dict:
    """Última línea JSON de la salida de nint_enlace.py / nint_app.py."""
    import json
    lineas = (texto or "").strip().splitlines()
    if not lineas:
        raise ValueError("sin salida")
    return json.loads(lineas[-1])
