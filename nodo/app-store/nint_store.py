"""NINT para la Microsoft Store (Windows 10/11, 64 bits). Versión 0.1.17.

Dos modos del mismo programa, los dos sin consola:
  pythonw -m nint_store           ventana: estado del nodo, números, invitación, pausa y ajustes
  pythonw -m nint_store --fondo   trabajo en segundo plano: lo arranca Windows al iniciar sesión
                                  (tarea de inicio del paquete) o la propia ventana si no está vivo

Normas de la tienda que se respetan:
  - el código del nodo va dentro del paquete y solo cambia con una versión nueva de la tienda: la app
    no baja ni ejecuta código del servidor de la red (desde la 0.1.8; la 0.1.5-0.1.7 sí lo hacían). En cada
    ciclo, la copia de trabajo (DATA/codigo) se rehace igual a la del paquete;
  - de la red solo llegan datos: la lista de modelos (aceptada solo si va firmada con la llave de código
    de NINT, que no está en el servidor), las pruebas y las épocas que se comprueban;
  - no baja ni ejecuta otros programas: el motor del modelo (Ollama) viene en el paquete y la red solo
    le manda datos (el modelo, fijado por su sha256);
  - no tiene cartera, no habla de recompensas ni maneja dinero: pone a prueba modelos de IA abiertos,
    revisa el trabajo de otros nodos y lo firma con la clave del nodo, que no sale de este equipo.

Novedades de la 0.1.2: ventana nueva (inglés por defecto, botón ES), código de invitación, errores
claros con «copiar diagnóstico», como máximo medio procesador, pausa con batería baja (o solo
enchufado, si se elige), espera al azar antes de la primera descarga del modelo y horas locales.

Novedades de la 0.1.7: tarjeta gráfica (Vulkan: NVIDIA, AMD e Intel) para el motor, con vuelta sola al
procesador si la tarjeta da error en este equipo; y «prestar memoria a la red»: el trozo oficial de llama.cpp viene
en el paquete (carpeta trozo) y nint_presta lo usa solo cuando la red se lo pide a este equipo.

Novedades de la 0.1.8: se acabó la puesta al día del código desde el servidor (solo la tienda cambia el
programa); el firmante del comité también usa solo el código del paquete; «prestar memoria» sigue encendido
por defecto, pero ahora la ventana lo avisa una vez a la vista, con un botón para apagarlo.

Novedades de la 0.1.9: modelo partido «por trozos» (nint_trozos.py en el paquete): al prestar memoria o dirigir,
este equipo baja de Hugging Face solo las capas que le tocan, no el modelo entero. La ventana no cambia.
Novedades de la 0.1.11 (la 0.1.10 no llegó a la tienda): sin la pregunta de prestar memoria (sigue en Ajustes),
«Copia y traspaso» del nodo (nint_copia.py), hallazgos en vivo y rutas con espacios en nint_presta.
Novedades de la 0.1.12: «Copiar diagnóstico» incluye el avance de la descarga del modelo (presta/descarga.json).
Novedades de la 0.1.13: la vigía del préstamo va en su propio hilo (cada minuto, también durante el ciclo): si se
corta una carga, prestar o dirigir vuelve a arrancar en 1-2 minutos.
Novedades de la 0.1.14: lleva los archivos de ia-atacante-2 (nint_generador_ia2, nint_idiomas, nint_dialogos), también
para el firmante; el nodo dice el idioma del equipo en sus respuestas firmadas y en Ajustes se puede dejar de compartirlo
("idioma": "no" en nodo.json).
Novedades de la 0.1.17: se actualiza sola desde la Store (API oficial, sin ventana) entre ciclos, cuando no presta
ni dirige un modelo partido; si en 2 h no hay hueco, avisa a la red, deja de aceptar préstamos, suelta el actual y se instala.
"""
import datetime as dt
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

if sys.platform == "win32":
    # 0.1.26: nunca una ventana negra que se abre y se cierra. La ventana y el fondo corren con pythonw (sin
    # consola), así que cualquier programa de consola que se lance desde aquí sin CREATE_NO_WINDOW (también
    # los que lanza la propia librería de Python, p. ej. platform con «cmd /c ver») abriría una ventana propia
    # un instante. Se pone en TODOS los lanzamientos, como ya hace nint_presta. En programas con ventana
    # (pythonw, explorer) Windows lo ignora.
    class _PopenSinVentana(subprocess.Popen):
        def __init__(self, *a, **k):
            # Sin DETACHED_PROCESS (0x8): con él Windows ignora CREATE_NO_WINDOW y el programa queda sin consola,
            # así que cada hijo suyo (los llama-server y gpu-discover de ollama) crea una consola propia que se ve
            # (Windows Terminal, una ventana cada 1-2 s). Con solo CREATE_NO_WINDOW tiene una consola oculta, que
            # sus hijos heredan, y sigue vivo aunque se cierre quien lo lanzó.
            k["creationflags"] = ((k.get("creationflags") or 0) & ~0x00000008) | 0x08000000
            super().__init__(*a, **k)
    subprocess.Popen = _PopenSinVentana
    # 0.1.30: ni ventanas de error del sistema («falta tal .dll») de los programas que lanza esta app: lo heredan los
    # hijos y el fallo queda en el registro. Ollama vuelve a encenderlas para sus llama-server; ahí lo evitan el paquete
    # (lleva todas sus DLL: comprobar_dll.py) y hay_vulkan().
    try:
        import ctypes
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002)    # SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX
    except Exception:
        pass

APP = Path(__file__).resolve().parent                  # <paquete>\app
PAQ = APP.parent                                       # carpeta del paquete (solo lectura)
C_PAQUETE = APP / "nodo"                               # código del nodo que trae el paquete
PY = PAQ / "python" / "python.exe"
PYW = PAQ / "python" / "pythonw.exe"
OLLAMA = PAQ / "motor" / "ollama.exe"
ICONO = PAQ / "assets" / "icono-ventana.png"
DATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "NINT-Store"
CONF = DATA / "nodo.json"
DATOS = DATA / "datos"
C = DATA / "codigo"                                     # copia de trabajo del código del paquete (igual que él)
LOG = DATOS / "ciclo.log"
MOTOR_LOG = DATOS / "motor.log"
ESTADO = DATA / "estado-app.json"
AJUSTES = DATA / "ajustes.json"
PAUSA = DATA / "pausado"
URL = (APP / "url").read_text().strip() if (APP / "url").exists() else "https://nint.ch"
VERSION = (APP / "version").read_text().strip() if (APP / "version").exists() else "dev"
OL = "http://127.0.0.1:11436"
PUERTO_UNICO = 11437                                   # un solo proceso de fondo a la vez
CADA = 20 * 60
PAUSA_CONTINUO = 60                                    # s entre ciclos con trabajo continuo
FIRMA = DATA / "firmante"                               # firmante del comité (0.1.4): su llave y sus épocas
FIRMA_COD = FIRMA / "codigo"                            # su código: copia del paquete (0.1.8: no se pone al día sola)
FIRMA_CADA = 10 * 60
RAM_MIN_NODO = 6                                        # GB: por debajo, "solo firmante" (no baja el modelo)
FIRMA_CODIGO = ("nint_epoca.py", "nint_sorteo.py", "nint_confianza.py", "nint_emision.py", "nint_escalada.py", "nint_tesoreria.py",
                "nint_clientes.py", "nint_generador.py", "nint_generador_ia.py", "nint_generador_ia2.py", "nint_generador_ia3.py", "nint_idiomas.py", "nint_dialogos.py", "nint_nodo.py", "nint_policy_v2.py",
                "nint_firmante.py", "nint_firmante_red.py", "nint_pago_entrena.py", "nint_azar.py", "nint_rarezas.py", "nint_diario.py", "modelos.json")
CPU_MAX = 50                                           # % del procesador como máximo (todo el trabajo)
CPU_MAX_MAXIMO = 80                                    # % con «Trabajo máximo» encendido en Ajustes
CPU_MARGEN = 10                                        # % por encima de los hilos del motor (python, subidas, préstamo)
MS_TOKEN_MITAD = 800                                   # con media máquina, más lento que esto: usa todo lo que deja CPU_MAX
BATERIA_MIN = 40                                       # sin cargador y por debajo de esto: pausa
DISCO_MIN = 3 * 1024 ** 3                              # libre necesario para bajar el primer modelo
ESPERA_MAX = 10 * 60                                   # espera al azar antes de la primera descarga
RONDA_MAX = 75 * 60                                    # una ronda de pruebas que pase de esto se corta (cuelgue)
RAM_JUSTA = 12                                         # GB: por debajo, prestar memoria y auditar no van a la vez


# --- Hallazgos en vivo (GET /v1/hallazgos del buzón; ver nint_hallazgos.py) ----------------------------
HALLAZGOS_DESDE = "2026-12-24"         # la app solo enseña hallazgos publicados desde este día: los de antes son pequeños
                                       # y Sebastian los quitó de nint.ch el 23 dic (siguen en /v1/hallazgos)
HALLAZGOS_CADA = 3600                 # s entre consultas (la lista cambia como mucho una vez por época)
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


HITOS = (5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
ENV = dict(os.environ, OLLAMA_HOST="127.0.0.1:11436", OLLAMA_MODELS=str(DATA / "modelos"),
           OLLAMA_KEEP_ALIVE="5m", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
           NINT_URL=URL)                               # nint_nodo.subir_ya: sube las pruebas pagadas al hacerlas, no al final
TROZO = PAQ / "trozo"                                  # llama.cpp oficial b12977 (0.1.7): prestar memoria
RPC_EXE = TROZO / "ggml-rpc-server.exe"
LLAMA_EXE = TROZO / "llama-server.exe"
GPU_OFF = DATA / "gpu-desactivada"                     # Vulkan falló en este equipo: el motor va con el procesador
GPU_FALLOS_MAX = 3                                     # ciclos seguidos con error del nodo, con tarjeta, antes de apagarla
MOTOR_PID = DATA / "motor.pid"                         # el Ollama que arrancó esta app (nunca se toca otro)


def ahora() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(t: str):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{ahora()} {t}\n")


def leer_json(p: Path, defecto):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def escribir_json(p: Path, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".nuevo")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def leer_estado() -> dict:
    return leer_json(ESTADO, {})


def poner_estado(**k):
    e = leer_estado(); e.update(k)
    escribir_json(ESTADO, e)


def compartir_idioma() -> bool:
    """El nodo dice el idioma del equipo en sus respuestas firmadas (nint_nodo.py) salvo con "idioma": "no" en nodo.json."""
    cfg = leer_json(CONF, None)
    return not (isinstance(cfg, dict) and str(cfg.get("idioma", "")).lower() == "no")


def entrenar_atacante() -> bool:
    """El nodo ayuda a entrenar al atacante IA (nint_entrena.py) salvo con "entrenar": false en nodo.json."""
    cfg = leer_json(CONF, None)
    return not (isinstance(cfg, dict) and cfg.get("entrenar") is False)


def poner_entrenar_atacante(si: bool):
    cfg = leer_json(CONF, None)
    if not isinstance(cfg, dict):
        return
    if si:
        cfg.pop("entrenar", None)
    else:
        cfg["entrenar"] = False
    escribir_json(CONF, cfg)
    log("entrenar el atacante IA: " + ("sí" if si else "no"))


def conf_si(clave: str) -> bool:
    """Ajuste apagado por defecto que vive en nodo.json («Trabajo máximo»)."""
    cfg = leer_json(CONF, None)
    return isinstance(cfg, dict) and cfg.get(clave) is True


def poner_conf(clave: str, si: bool):
    cfg = leer_json(CONF, None)
    if not isinstance(cfg, dict):
        return
    if si:
        cfg[clave] = True
    else:
        cfg.pop(clave, None)
    escribir_json(CONF, cfg)
    log(f"{clave}: " + ("sí" if si else "no"))


def poner_compartir_idioma(si: bool):
    cfg = leer_json(CONF, None)
    if not isinstance(cfg, dict):
        return
    if si:
        if str(cfg.get("idioma", "")).lower() == "no":
            cfg.pop("idioma", None)
    else:
        cfg["idioma"] = "no"
    escribir_json(CONF, cfg)
    log("idioma del equipo: " + ("se comparte" if si else "no se comparte"))


def pistas_idioma_windows() -> list:
    """Idiomas (códigos primarios de Windows, 0x0A = español) que dice el equipo, del más fuerte al más débil:
    idioma de Windows, idiomas preferidos, formato regional y teclados instalados."""
    import ctypes
    k, u = ctypes.windll.kernel32, ctypes.windll.user32
    pistas = [k.GetUserDefaultUILanguage() & 0x3FF]
    try:                                                 # idiomas preferidos: "es-MX\0en-US\0\0"
        n, tam = ctypes.c_ulong(0), ctypes.c_ulong(0)
        if k.GetUserPreferredUILanguages(0x8, ctypes.byref(n), None, ctypes.byref(tam)):
            b = ctypes.create_unicode_buffer(tam.value)
            if k.GetUserPreferredUILanguages(0x8, ctypes.byref(n), b, ctypes.byref(tam)):
                for nombre in ctypes.wstring_at(ctypes.addressof(b), tam.value).split("\0"):
                    if nombre[:2].lower() == "es":
                        pistas.append(0x0A)
    except Exception:
        pass
    pistas.append(k.GetUserDefaultLCID() & 0x3FF)        # formato regional (fechas, números)
    try:                                                 # teclados instalados
        n = u.GetKeyboardLayoutList(0, None)
        if n > 0:
            arr = (ctypes.c_void_p * n)()
            n = u.GetKeyboardLayoutList(n, arr)
            pistas += [(int(h or 0) & 0x3FF) for h in arr[:n]]
    except Exception:
        pass
    return pistas


def idioma_sistema() -> str:
    """Idioma del ordenador para la ventana: "es" si el equipo da cualquier pista de español (Windows, idiomas
    preferidos, formato regional o un teclado en español); si no, "en". Muchas personas que hablan español tienen
    Windows en inglés pero la región o el teclado en español (18 dic: un nodo salía entero en inglés)."""
    try:
        if os.name == "nt":
            return "es" if 0x0A in pistas_idioma_windows() else "en"
        import locale
        loc = " ".join(filter(None, [locale.getlocale()[0], os.environ.get("LC_ALL"), os.environ.get("LC_MESSAGES"),
                                     os.environ.get("LANG"), os.environ.get("LANGUAGE")]))
        return "es" if re.search(r"(^|[\s:])es([_.-]|$|[\s:])", loc.lower()) else "en"
    except Exception:
        return "en"


def ajustes() -> dict:
    a = {"solo_enchufado": False}
    a.update(leer_json(AJUSTES, {}))
    # El idioma guardado solo manda si lo eligió la persona con el botón ES/EN («idioma_elegido»). Hasta la 0.1.22
    # cualquier ajuste guardaba también el idioma calculado, y así un equipo quedaba en inglés para siempre.
    if not a.get("idioma_elegido") or a.get("idioma") not in ("es", "en"):
        a["idioma"] = idioma_sistema()
    return a


def poner_ajuste(**k):
    a = leer_json(AJUSTES, {}); a.update(k)              # solo lo que cambia (no el idioma calculado)
    escribir_json(AJUSTES, a)


def py(*args, salida=None, timeout=None) -> subprocess.CompletedProcess:
    return subprocess.run([str(PY), *map(str, args)], cwd=DATA, env=ENV, creationflags=SIN_VENTANA, timeout=timeout,
                          stdout=salida if salida else subprocess.PIPE, stderr=salida if salida else subprocess.STDOUT,
                          text=salida is None)


def a_local(iso: str | None) -> dt.datetime | None:
    """Hora UTC guardada (2026-12-09T15:00:00Z) -> hora local del equipo."""
    if not iso:
        return None
    try:
        return dt.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).astimezone()
    except ValueError:
        return None


# ---------------------------------------------------------------- equipo: procesador, batería, disco

_JOB = None                                            # el «job» de Windows de este proceso (se crea una vez)


def limitar_cpu(porcentaje: int = CPU_MAX) -> bool:
    """Mete este proceso (y todo lo que arranque: motor y ciclos del nodo) en un «job» de Windows con un
    tope duro de procesador; si ya está dentro, solo cambia el tope. Cuántos hilos usa el motor lo fija env_hilos."""
    global _JOB
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.GetCurrentProcess.restype = wintypes.HANDLE

        class CPU_RATE(ctypes.Structure):
            _fields_ = [("ControlFlags", wintypes.DWORD), ("CpuRate", wintypes.DWORD)]
        job = _JOB or k32.CreateJobObjectW(None, None)
        if not job:
            return False
        info = CPU_RATE(0x1 | 0x4, porcentaje * 100)   # ENABLE | HARD_CAP; CpuRate en centésimas de %
        if not k32.SetInformationJobObject(wintypes.HANDLE(job), 15, ctypes.byref(info), ctypes.sizeof(info)):
            return False
        if _JOB is None:
            if not k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(k32.GetCurrentProcess())):
                return False
            _JOB = job
        return True
    except Exception:
        return False


def nucleos_fisicos() -> int | None:
    """Núcleos de verdad (no hilos) de este Windows; None si no se sabe."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        n = ctypes.c_uint32(0)
        k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(n))          # 0 = RelationProcessorCore
        b = ctypes.create_string_buffer(n.value)
        if not n.value or not k32.GetLogicalProcessorInformationEx(0, b, ctypes.byref(n)):
            return None
        i = nucleos = 0
        while i < n.value:                                                      # un registro por núcleo: (tipo, tamaño, …)
            i += int.from_bytes(b.raw[i + 4:i + 8], "little"); nucleos += 1
        return nucleos
    except Exception:
        return None


def hilos_motor(nucleos: int | None, logicos: int | None, todos: bool, maximo: bool = False) -> int | None:
    """Hilos del motor: la mitad de los núcleos (2 como poco); con todos=True, los que caben en CPU_MAX. None = no se
    sabe: los que elija el motor. En Windows Ollama abre un hilo por procesador lógico y el tope los frenaba a la
    mitad del tiempo: se esperan unos a otros dando vueltas, y eso calienta sin dar trabajo. Medido en Windows (2 núcleos,
    4 lógicos, tope 50): con la mitad de los núcleos, 28 % de procesador en vez de 53 % y velocidad parecida (de 65 a 73 ms
    por token en una máquina, de 51 a 36 en otra); con todos los núcleos, 53 % y 44 ms. Las respuestas no dependen de los
    hilos: mismos tokens y mismas probabilidades (Ollama 0.40.21). Con maximo=True («Trabajo máximo»), todos los núcleos que
    caben en CPU_MAX_MAXIMO, nunca menos que sin él."""
    if not nucleos or not logicos:
        return None
    caben = max(1, logicos * CPU_MAX // 100)
    n = caben if todos else min(caben, max(2, (nucleos + 1) // 2))
    return max(n, min(nucleos, logicos * CPU_MAX_MAXIMO // 100)) if maximo else n


def tope_cpu(hilos: int | None, logicos: int | None, maximo: bool = False) -> int:
    """Tope del job: lo que ocupan los hilos del motor más un margen, nunca más de CPU_MAX (CPU_MAX_MAXIMO con «Trabajo máximo»)."""
    techo = CPU_MAX_MAXIMO if maximo else CPU_MAX
    if not hilos or not logicos:
        return techo
    return min(techo, -(-100 * hilos // logicos) + CPU_MARGEN)


def ms_por_token(desde: str = "") -> int | None:
    """Velocidad propia al revisar, medida como la red (nint_generador_ia2.velocidades): por modelo, mediana de
    segundos/(pasos+1); vale la del más lento. De los dos últimos días con revisiones; None con menos de 5."""
    t = {}
    for f in sorted((DATOS / "verificaciones").glob("*.jsonl"))[-2:]:
        try:
            lineas = f.read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            continue
        for linea in lineas:
            try:
                x = json.loads(linea)
                if x["pasos"] >= 8 and x["segundos"] > 0 and str(x.get("hora") or "") >= desde:
                    t.setdefault(str(x.get("modelo")), []).append(x["segundos"] * 1000 / (x["pasos"] + 1))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return max((int(sorted(v)[len(v) // 2]) for v in t.values() if len(v) >= 5), default=None)


def hilos_todos() -> bool:
    """¿Este equipo es tan lento que necesita todos los hilos que caben en el tope? Un nodo lento se queda sin diálogos
    (o no los acaba a tiempo) y gana menos. Se decide una vez por versión con lo medido antes y, si con la mitad de los
    núcleos resulta demasiado lento, pasa a usarlos todos."""
    e = leer_estado()
    if e.get("hilos_version") != VERSION:
        ms = ms_por_token()
        todos = bool(ms and ms > MS_TOKEN_MITAD)
        poner_estado(hilos_version=VERSION, hilos_todos=todos, hilos_desde=ahora())
        return todos
    if e.get("hilos_todos"):
        return True
    ms = ms_por_token(e.get("hilos_desde") or "")
    if ms and ms > MS_TOKEN_MITAD:
        log(f"con la mitad de los núcleos va a {ms} ms por token: pasa a usarlos todos")
        poner_estado(hilos_todos=True)
        return True
    return False


def env_hilos() -> dict:
    """Variables con las que Ollama arranca su llama-server con menos hilos (vacío: los que elija él)."""
    n = hilos_motor(nucleos_fisicos(), os.cpu_count(), bool(leer_estado().get("hilos_todos")),
                    conf_si("trabajo_maximo"))
    return {"LLAMA_ARG_THREADS": str(n), "LLAMA_ARG_THREADS_BATCH": str(n)} if n else {}


def ajustar_procesador(arranque: bool = False):
    """Al arrancar y antes de cada ciclo: tope e hilos según lo rápido que sea el equipo."""
    e = leer_estado()
    antes = (bool(e.get("hilos_todos")), bool(e.get("cpu_maximo")))
    todos, maximo = hilos_todos(), conf_si("trabajo_maximo")
    if not arranque and (todos, maximo) == antes:
        return
    poner_estado(cpu_maximo=maximo)
    parar_motor()                                       # el motor toma sus hilos al arrancar; motor() lo abre otra vez
    nucleos = nucleos_fisicos()
    hilos = hilos_motor(nucleos, os.cpu_count(), todos, maximo)
    tope = tope_cpu(hilos, os.cpu_count(), maximo)
    log(f"procesador: {nucleos or '?'} núcleos, motor con {hilos or '?'} hilos, tope {tope} %: "
        f"{'sí' if limitar_cpu(tope) else 'no disponible'}")


def bateria() -> tuple[bool | None, int | None]:
    """(enchufado, % de batería). None si no se sabe (equipo de sobremesa o no es Windows)."""
    if os.name != "nt":
        return None, None
    try:
        import ctypes
        from ctypes import wintypes

        class SPS(ctypes.Structure):
            _fields_ = [("ACLineStatus", wintypes.BYTE), ("BatteryFlag", wintypes.BYTE),
                        ("BatteryLifePercent", wintypes.BYTE), ("SystemStatusFlag", wintypes.BYTE),
                        ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]
        s = SPS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return None, None
        sin_bateria = s.BatteryFlag & 128 or s.BatteryFlag == 255
        enchufado = None if s.ACLineStatus == 255 else s.ACLineStatus == 1
        pct = None if sin_bateria or s.BatteryLifePercent == 255 else int(s.BatteryLifePercent)
        return (True if sin_bateria else enchufado), pct
    except Exception:
        return None, None


def mantener_despierto(trabajando: bool) -> None:
    """Enchufado y trabajando, Windows no se suspende solo (la pantalla sí se apaga; cerrar la tapa sigue
    su ajuste). Con batería, en pausa o con el fichero dejar-dormir en la carpeta de datos, como siempre.
    Vale para el hilo que llama (el principal, que vive mientras la app corre)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        enchufado, _ = bateria()
        quiere = trabajando and enchufado is not False and not (CONF.parent / "dejar-dormir").exists()
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if quiere else 0))
    except Exception:
        pass


def pausa_por_bateria() -> bool:
    enchufado, pct = bateria()
    if enchufado is not False:
        return False
    if ajustes().get("solo_enchufado"):
        return True
    return pct is not None and pct < BATERIA_MIN


def disco_libre() -> int:
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(DATA).free
    except OSError:
        return -1


def hay_internet() -> bool:
    try:
        urllib.request.urlopen(URL, timeout=8)
        return True
    except urllib.error.HTTPError:
        return True                                     # respondió algo: hay conexión
    except Exception:
        return False


class Fallo(Exception):
    """Error con un código que la ventana explica en lenguaje normal (TEXTOS[...]['err_<código>'])."""
    def __init__(self, codigo: str, detalle: str = ""):
        super().__init__(f"{codigo}: {detalle}")
        self.codigo, self.detalle = codigo, detalle


# ---------------------------------------------------------------- trabajo de fondo

MODELOS = DATA / "modelos.json"                         # lista de modelos de la red, filtrada por la memoria del equipo


def cabe(m: dict) -> bool:
    """¿Cabe este modelo en el equipo? 'min_ram_gb' en modelos.json (0 si falta). Se redondea la memoria
    total, porque Windows enseña 7,7 GB en un equipo de 8. Un modelo solo para lotes lleva la memoria de verdad dentro
    de "solo_lotes" y fuera una imposible (1024): igual que nint_nodo.min_ram_de. Sin mirarlo, ningún Windows veía el
    modelo que razona ni hacía sus lotes (25 dic)."""
    sl = m.get("solo_lotes")
    dentro = sl.get("min_ram_gb") if isinstance(sl, dict) else None
    return round(ram_total_gb()) >= float((m.get("min_ram_gb") if dentro is None else dentro) or 0)


def sumas_firmadas() -> dict:
    """Huellas del buzón solo si SHA256SUMS va firmado con la llave de código de NINT (nint_codigo_firmado.py,
    dentro del paquete, con la llave pública escrita). Un servidor tomado no puede fabricar esa firma."""
    if str(C_PAQUETE) not in sys.path:
        sys.path.insert(0, str(C_PAQUETE))
    import nint_codigo_firmado as F
    return F.bajar_sumas_firmadas(URL, DATA / "codigo-serie")


def poner_al_dia_modelos():
    """La lista de modelos se baja del buzón como DATO (no es código: nombres de modelos abiertos y la huella de
    sus pesos), solo si SHA256SUMS va firmado con la llave de código de NINT, y se guarda solo con los que caben
    en este equipo. Sin red, sin firma o con huella distinta se usa la última buena o la del paquete."""
    lista = None
    try:
        sumas = sumas_firmadas()
        datos = urllib.request.urlopen(URL + "/archivos/modelos.json", timeout=30).read()
        import hashlib
        if hashlib.sha256(datos).hexdigest() == sumas.get("modelos.json"):
            lista = json.loads(datos)
    except Exception as exc:
        log(f"lista de modelos sin cambios: {type(exc).__name__}: {exc}")
    if lista is None:
        if MODELOS.exists():
            return
        lista = json.loads((C_PAQUETE / "modelos.json").read_text(encoding="utf-8"))
    lista["modelos"] = [m for m in lista.get("modelos", []) if cabe(m)]
    tmp = MODELOS.with_suffix(".nuevo"); tmp.write_text(json.dumps(lista, indent=1), encoding="utf-8"); tmp.replace(MODELOS)


def lista_modelos() -> list:
    """Los modelos del trabajo de siempre, que baja la app. Los "solo_lotes" no: los baja nint_nodo cuando hay un lote
    abierto y disco de sobra."""
    f = MODELOS if MODELOS.exists() else C_PAQUETE / "modelos.json"
    return [m for m in json.loads(f.read_text(encoding="utf-8"))["modelos"] if cabe(m) and not m.get("solo_lotes")]


def preparar_codigo():
    """El código del nodo es SIEMPRE el del paquete (0.1.8). DATA/codigo es solo su copia de trabajo: en cada
    llamada se rehace igual a la del paquete (se pisan los ficheros distintos y se quitan los nint_*.py que no
    están en él, p. ej. los que bajaban la 0.1.5-0.1.7 del servidor)."""
    import hashlib
    C.mkdir(parents=True, exist_ok=True)
    del_paquete = {f.name for f in C_PAQUETE.iterdir() if f.is_file()}
    cambiados = []
    for n in sorted(del_paquete):
        a, b = C_PAQUETE / n, C / n
        if not b.exists() or hashlib.sha256(a.read_bytes()).hexdigest() != hashlib.sha256(b.read_bytes()).hexdigest():
            tmp = C / (n + ".nuevo"); shutil.copy2(a, tmp); tmp.replace(b); cambiados.append(n)
    for f in C.iterdir():
        if f.is_file() and f.name not in del_paquete and (f.suffix in (".py", ".nuevo") or f.name == "SHA256SUMS"):
            f.unlink(missing_ok=True); cambiados.append("-" + f.name)
    (C / ".app").write_text(VERSION)
    if leer_estado().get("codigo_paquete") != VERSION:
        log(f"código del nodo = el del paquete {VERSION} ({len(cambiados)} ficheros puestos igual)")
        poner_estado(codigo_paquete=VERSION)


def ram_total_gb() -> float:
    try:
        import ctypes

        class MEM(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                       [(n, ctypes.c_ulonglong) for n in ("tot", "avail", "pf", "apf", "virt", "avirt", "ext")]
        m = MEM(); m.dwLength = ctypes.sizeof(MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.tot / 1024 ** 3
    except Exception:
        return 99.0


def solo_firmante() -> bool:
    """Equipo con poca memoria (p. ej. 4 GB) y llave de firma: firma épocas pero no baja ni corre el modelo."""
    return (FIRMA / "clave.pem").exists() and ram_total_gb() < RAM_MIN_NODO


def llaves_firmante_viejas() -> list:
    """Dónde puede estar la llave del firmante instalado con PowerShell (instalar-firmante.ps1 la deja en
    %LOCALAPPDATA%\\NINT-firmante\\clave.pem). Si aquel Python era el de la Microsoft Store, Windows guardó sus
    ficheros en ...\\Packages\\PythonSoftwareFoundation.Python.*\\LocalCache\\Local\\NINT-firmante. Se mira también
    con %USERPROFILE% (por si LOCALAPPDATA apunta a otro sitio) y en datos\\."""
    bases = []
    for b in (os.environ.get("LOCALAPPDATA"), os.environ.get("USERPROFILE") and str(Path(os.environ["USERPROFILE"]) / "AppData" / "Local"),
              str(Path.home() / "AppData" / "Local")):
        if b and Path(b) not in bases:
            bases.append(Path(b))
    sitios = []
    for b in bases:
        sitios += [b / "NINT-firmante", b / "NINT-firmante" / "datos"]
        try:
            for paq in sorted(b.glob("Packages/PythonSoftwareFoundation.Python.*")):
                sitios += [paq / "LocalCache" / "Local" / "NINT-firmante", paq / "LocalCache" / "Local" / "NINT-firmante" / "datos"]
        except OSError:
            pass
    sitios.append(Path.home() / "NINT-firmante")
    vistos, out = set(), []
    for d in sitios:
        f = d / "clave.pem"
        try:
            if f.is_file() and str(f).lower() not in vistos:
                vistos.add(str(f).lower()); out.append(f)
        except OSError:
            pass
    return out


def clave_publica_de(pem: Path) -> str | None:
    """Clave pública (hex) de una llave, con el Python de la app (sin tocar la llave)."""
    try:
        r = py("-c", "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from nint_nodo import cargar_clave, publica; "
                     "print(publica(cargar_clave(Path(sys.argv[2]))))", C if (C / "nint_nodo.py").exists() else C_PAQUETE, pem, timeout=60)
        k = (r.stdout or "").strip().splitlines()[-1] if r.returncode == 0 and r.stdout else ""
        return k if len(k) == 64 else None
    except Exception:
        return None


_COMITE = {"hora": 0.0, "lista": None}


def comite() -> list | None:
    """Claves del comité según el red.json publicado (como hace el Mac 0.4); se pide como mucho cada hora."""
    if time.time() - _COMITE["hora"] > 3600 or _COMITE["lista"] is None:
        try:
            red = json.loads(urllib.request.urlopen(URL + "/archivos/red.json", timeout=30).read())
            _COMITE.update(hora=time.time(), lista=list(red.get("committee") or []))
        except Exception:
            local = leer_json(FIRMA / "red.json", None)
            if isinstance(local, dict):
                _COMITE["lista"] = list(local.get("committee") or [])
    return _COMITE["lista"]


def estado_firmante() -> dict:
    """Para el diagnóstico y el registro: si hay llave, su clave pública corta y si está en el comité."""
    if not (FIRMA / "clave.pem").exists():
        return {"llave": False, "buscada": [str(f) for f in llaves_firmante_viejas()] or "ninguna encontrada"}
    pub = leer_estado().get("firmante_pub") or clave_publica_de(FIRMA / "clave.pem")
    if pub and not leer_estado().get("firmante_pub"):
        poner_estado(firmante_pub=pub)
    c = comite()
    return {"llave": True, "clave": (pub or "?")[:16], "en_comite": None if c is None or not pub else pub in c}


def migrar_firmante_viejo():
    """0.1.4: si había un firmante instalado con PowerShell (instalar-firmante.ps1), la app se queda con
    SU llave de firma (la misma que está en el comité) y desactiva la tarea vieja 'NINT firmante' (no la
    borra: si algo fallase, se puede volver a activar). 0.1.7: se busca en más sitios (llaves_firmante_viejas)
    y, si hay varias, se prefiere la que está en el comité."""
    if (FIRMA / "clave.pem").exists():
        return
    llaves = llaves_firmante_viejas()
    if not llaves:
        return
    c = comite() or []
    elegida = next((f for f in llaves if clave_publica_de(f) in c), llaves[0])
    FIRMA.mkdir(parents=True, exist_ok=True)
    if not (FIRMA / "clave.pem").exists():
        shutil.copy2(elegida, FIRMA / "clave.pem")
        log(f"llave de firma del firmante anterior (PowerShell) recuperada de {elegida}")
    try:
        r = subprocess.run(["schtasks", "/Change", "/TN", "NINT firmante", "/Disable"], creationflags=SIN_VENTANA,
                           capture_output=True, timeout=30)
        log(f"tarea vieja 'NINT firmante' desactivada: {'ok' if r.returncode == 0 else 'no (' + str(r.returncode) + ')'}")
    except Exception as ex:
        log(f"no se pudo desactivar la tarea vieja del firmante: {ex}")
    poner_estado(firmante_migrado=ahora())


def firmar_una_vez():
    """Un ciclo del firmante: épocas y firmas. Su código es el del paquete (0.1.8: se copia entero en cada
    ciclo y se le dice que no se ponga al día; antes se bajaba del servidor)."""
    FIRMA_COD.mkdir(parents=True, exist_ok=True)
    del_paquete = {f.name for f in C_PAQUETE.iterdir() if f.is_file()}
    for f in FIRMA_COD.iterdir():                       # lo que bajaban la 0.1.4-0.1.7 y ya no está en el paquete
        if f.is_file() and f.name not in del_paquete:
            f.unlink(missing_ok=True)
    for n in del_paquete:
        shutil.copy2(C_PAQUETE / n, FIRMA_COD / n)
    try:
        r = py(FIRMA_COD / "nint_firmante_red.py", "--dir", FIRMA, "--url", URL, "--log", FIRMA / "firmante.log",
               "--sin-actualizar-codigo", timeout=25 * 60)
        poner_estado(firmante_ultimo=ahora(), firmante_ok=(r.returncode == 0))
    except subprocess.TimeoutExpired:
        poner_estado(firmante_ultimo=ahora(), firmante_ok=False)
        log("firmante: ciclo demasiado largo, se corta y se reintenta")


def llave_del_nodo_al_firmante():
    """0.1.9: si la llave del NODO está en el comité y la del firmante no (o no hay firmante), el firmante usa
    la del nodo, como el Mac 0.6. Así firma cualquier equipo con la app de la tienda que entre en el comité,
    sin haber tenido nunca el firmante de PowerShell. La llave anterior se guarda al lado, no se borra."""
    c = comite()
    nodo = DATOS / "clave.pem"
    if not c or not nodo.exists():
        return
    actual = FIRMA / "clave.pem"
    if actual.exists() and (leer_estado().get("firmante_pub") or clave_publica_de(actual)) in c:
        return
    pub_nodo = leer_estado().get("nodo_pub") or clave_publica_de(nodo)
    if not pub_nodo:
        return
    if not leer_estado().get("nodo_pub"):
        poner_estado(nodo_pub=pub_nodo)
    if pub_nodo not in c:
        return
    FIRMA.mkdir(parents=True, exist_ok=True)
    if actual.exists():
        actual.replace(FIRMA / f"clave-anterior-{int(time.time())}.pem")
    shutil.copy2(nodo, actual)
    poner_estado(firmante_pub=pub_nodo)
    log(f"firmante: firma con la llave del nodo ({pub_nodo[:16]}), que está en el comité")


def hilo_firmante():
    avisado = False
    while True:
        try:
            llave_del_nodo_al_firmante()
        except Exception as exc:
            log(f"firmante: no se pudo comprobar la llave del nodo: {exc}")
        if (FIRMA / "clave.pem").exists():
            if not avisado:
                e = estado_firmante()
                log(f"firmante: llave {e.get('clave')} · en el comité: "
                    f"{ {True: 'sí', False: 'NO (sus firmas no cuentan)', None: 'no se pudo comprobar'}[e.get('en_comite')] }")
                avisado = True
            try:
                firmar_una_vez()
                if not leer_estado().get("firmante_ok"):
                    try:
                        ult = (FIRMA / "firmante.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:]
                    except OSError:
                        ult = ["(sin firmante.log)"]
                    log(f"firmante: el ciclo falló: {ult[0][-300:] if ult else '?'}")
            except Exception as exc:
                log(f"firmante con error: {type(exc).__name__}: {exc}")
        elif not avisado:
            log("firmante: este equipo no tiene llave de firmante (ni de un firmante instalado antes con PowerShell)")
            avisado = True
        time.sleep(FIRMA_CADA)


def migrar_nodo_viejo():
    """0.1.3: si en este Windows había un nodo instalado con PowerShell (instalar-nodo.ps1), la app se
    queda con SU clave (mismo nodo, mismo voto, mismo invitador y lo acumulado) y apaga la tarea vieja
    'NINT nodo' para que no trabajen dos. El firmante ('NINT firmante') no se toca. Sin Terminal."""
    viejo = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "NINT-nodo"
    clave_vieja, clave = viejo / "datos" / "clave.pem", DATOS / "clave.pem"
    if leer_estado().get("migrado") or not clave_vieja.exists():
        return
    if not clave.exists():
        shutil.copy2(clave_vieja, clave)
        # Ya estaba dado de alta y su invitador ya quedó apuntado: no se vuelve a preguntar.
        poner_estado(alta_pedida=ahora(), invitacion={"estado": "hecho", "origen": "nodo anterior"})
        log("clave del nodo anterior (PowerShell) recuperada")
    for orden in (["/Change", "/TN", "NINT nodo", "/Disable"], ["/Delete", "/TN", "NINT nodo", "/F"]):
        try:
            r = subprocess.run(["schtasks", *orden], creationflags=SIN_VENTANA, capture_output=True, timeout=30)
            log(f"tarea vieja 'NINT nodo' {orden[0]}: {'ok' if r.returncode == 0 else 'no (' + str(r.returncode) + ')'}")
        except Exception as ex:
            log(f"no se pudo apagar la tarea vieja: {ex}")
    poner_estado(migrado=ahora())


ESPERA = DATOS / "esperando-nodo"   # «Ya tengo un nodo» (0.1.13): no se crea llave hasta que llegue la suya


def esperando_nodo() -> bool:
    falta_elegir()                                      # 16 dic: ya no se espera; la marca vieja se borra
    return ESPERA.exists() and not (DATOS / "clave.pem").exists()


def falta_elegir() -> bool:
    """Ya no se pregunta «¿nuevo o ya tengo uno?» (16 dic, Sebastian): el nodo se crea al abrir la app y quien
    tenga una copia la trae después con Detalles → Copia y traspaso. Una marca vieja de «Ya tengo un nodo» sin
    llave se borra, para que se cree el nodo igual."""
    if not (DATOS / "clave.pem").exists():
        ESPERA.unlink(missing_ok=True)
    return False


def preparar() -> str | None:
    """Configuración (rutas del paquete actual), clave del nodo y alta en la red. Devuelve la clave."""
    DATOS.mkdir(parents=True, exist_ok=True)
    falta_elegir()                                      # borra una marca vieja de «Ya tengo un nodo» sin llave
    preparar_codigo()
    if sys.platform == "win32":
        migrar_nodo_viejo()
        migrar_firmante_viejo()
    cfg = leer_json(CONF, None) or {"nodo": "nuevo", "dir": "datos", "por_ciclo": 2, "verificar_por_ciclo": 4,
                                    "umbral": 1.2, "pares_archivo": "pares.json"}
    # El paquete cambia de carpeta con cada versión: las rutas al código se rehacen siempre.
    poner_al_dia_modelos()                              # deja DATA/modelos.json (filtrado por memoria)
    cfg.update({"casos": str(C / "casos.json"), "modelos": str(MODELOS), "ollama": OL,
                "sin_descargar_motores": True})
    # Prestar memoria (0.1.7): el trozo de llama.cpp que trae el paquete (la ruta cambia con cada versión).
    for k, f in (("rpc_exe", RPC_EXE), ("llama_exe", LLAMA_EXE)):
        if f.exists():
            cfg[k] = str(f)
        else:
            cfg.pop(k, None)
    CONF.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    r = py(C / "nint_nodo.py", "--config", CONF, "clave")
    pub = (r.stdout or "").strip().splitlines()[-1:] if r.returncode == 0 else []
    if not pub or len(pub[0]) != 64:
        log("no se pudo crear la clave del nodo"); return None
    pub = pub[0]
    if cfg.get("nodo") != pub[:16]:
        cfg["nodo"] = pub[:16]; CONF.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    poner_estado(clave=pub)
    if not leer_estado().get("alta_pedida"):
        r = py(C / "nint_enlace.py", "--config", CONF, "--url", URL, "alta")
        if r.returncode == 0:
            poner_estado(alta_pedida=ahora()); log("alta pedida a la red")
    return pub


def gpu_activa() -> bool:
    return not GPU_OFF.exists()


def hay_vulkan() -> bool:
    """vulkan-1.dll la instala el controlador de la tarjeta gráfica. Sin ella Ollama no puede usar la tarjeta y su
    intento de cargarla puede abrir una ventana de error."""
    return sys.platform != "win32" or (Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "vulkan-1.dll").exists()


def env_motor() -> dict:
    """Ollama con Vulkan salvo que ya haya fallado en este equipo. Sin tarjeta compatible, Ollama usa el
    procesador por su cuenta."""
    e = dict(ENV)
    e["OLLAMA_VULKAN"] = "1" if gpu_activa() and hay_vulkan() else "0"
    return e


def es_nuestro_motor(pid: int) -> bool:
    """El pid guardado sigue siendo el ollama.exe de esta app (no otro proceso que heredó el número)."""
    if sys.platform != "win32":
        return pid > 0
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                           creationflags=SIN_VENTANA, timeout=20)
        return str(OLLAMA.name).lower() in (r.stdout or "").lower()
    except Exception:
        return False


def parar_motor():
    """Apaga solo el Ollama que arrancó esta app (por su pid), para volver a arrancarlo de otra forma."""
    try:
        pid = int(MOTOR_PID.read_text().strip())
    except (OSError, ValueError):
        return
    if es_nuestro_motor(pid):
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=SIN_VENTANA)
            else:
                os.kill(pid, 15)
        except OSError:
            pass
        for _ in range(15):
            if not motor_vivo():
                break
            time.sleep(1)
    MOTOR_PID.unlink(missing_ok=True)


def desactivar_gpu(motivo: str):
    """La tarjeta gráfica dio error: desde ahora solo procesador (sin que el dueño haga nada)."""
    if GPU_OFF.exists():
        return
    DATA.mkdir(parents=True, exist_ok=True)
    GPU_OFF.write_text(f"{ahora()} {motivo}\n", encoding="utf-8")
    log(f"tarjeta gráfica desactivada, el motor sigue con el procesador: {motivo}")
    poner_estado(gpu_fallos=0)
    poner_acelerador("cpu")
    parar_motor()


def probar_gpu():
    """Una vez por versión: con la tarjeta activa, el primer modelo ya bajado tiene que contestar. Si no, se apaga
    la tarjeta y el motor vuelve a arrancar con el procesador."""
    if not gpu_activa() or leer_estado().get("gpu_probada") == VERSION:
        return
    modelo = next((m["nombre"] for m in lista_modelos() if modelo_bajado(m["nombre"])), None)
    if modelo is None:
        return
    datos = json.dumps({"model": modelo, "prompt": "1+1=", "stream": False,
                        "options": {"num_predict": 1, "temperature": 0}}).encode()
    try:
        req = urllib.request.Request(OL + "/api/generate", data=datos, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r:
            json.loads(r.read().decode())
        poner_estado(gpu_probada=VERSION)
        poner_acelerador(medir_acelerador())
    except Exception as exc:
        desactivar_gpu(f"prueba del modelo con la tarjeta: {type(exc).__name__}: {str(exc)[:200]}")
        motor()


def medir_acelerador() -> str | None:
    """Lo que de verdad usa Ollama con el modelo cargado: "vulkan" si tiene parte en la tarjeta gráfica,
    "cpu" si no. None si no hay modelo cargado (no se sabe). Se guarda en nodo.json ("acelerador") para
    que el nodo declare su clase de equipo por lo que usa y no por lo que tiene instalado."""
    try:
        ps = json.loads(urllib.request.urlopen(OL + "/api/ps", timeout=10).read())
    except Exception:
        return None
    ms = ps.get("models") or []
    if not ms:
        return None
    return "vulkan" if gpu_activa() and any(int(m.get("size_vram") or 0) > 0 for m in ms) else "cpu"


def poner_acelerador(acel: str | None):
    if acel is None:
        return
    cfg = leer_json(CONF, None)
    if isinstance(cfg, dict) and cfg.get("acelerador") != acel:
        cfg["acelerador"] = acel; escribir_json(CONF, cfg)
        log(f"el motor usa: {acel}")
    poner_estado(acelerador=acel)


def ssh_sistema() -> str | None:
    p = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
    return str(p) if p.exists() else None


def marcas_presta():
    """nint_presta mira estos ficheros en DATA: pausa, solo enchufado y no prestar."""
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        a = ajustes()
        for f, si in ((DATA / "pausa", PAUSA.exists()), (DATA / "solo-enchufado", bool(a.get("solo_enchufado"))),
                      (DATA / "no-prestar", not a.get("prestar", True) or ACTUALIZANDO.exists())):
            if si:
                f.touch()
            else:
                f.unlink(missing_ok=True)
    except OSError:
        pass


VIGIA_CADA = 60   # s: la orden de préstamo se mira cada minuto (consulta barata), no solo en el ciclo de 20 min
_vigia = {"hora": 0.0}


def memoria_justa() -> bool:
    """Equipo de 8 GB: el modelo de la ronda (4B) y un trozo prestado no caben juntos sin que Windows tire del
    disco, y entonces la ronda tarda horas. En estos equipos se hace una cosa o la otra."""
    try:
        return 0 < ram_total_gb() < RAM_JUSTA
    except Exception:
        return False


def vigia_presta():
    """Si la red publica una orden de préstamo para este equipo, que empiece en 1–2 minutos y no en el siguiente
    ciclo: nint_presta vigia pide presta.json con «sin cambios» (304) y solo entonces llama a revisar."""
    if time.time() - _vigia["hora"] < VIGIA_CADA or not (C / "nint_presta.py").exists() or not CONF.exists():
        return
    if memoria_justa() and leer_estado().get("paso") == "tests" and not prestando_ahora(DATA):
        return                                          # que acabe su ronda antes de empezar a prestar
    _vigia["hora"] = time.time()
    if not ajustes().get("prestar", True) or not RPC_EXE.exists():
        return
    try:
        r = py(C / "nint_presta.py", "vigia", "--config", CONF, timeout=90)
        if "revisado" in (r.stdout or ""):
            log("préstamo: la red cambió la orden; revisado al momento")
    except Exception:
        pass


FICHA_CADA = 300  # s: cada cuánto se ofrece la ficha desde la vigía (nint_enlace decide si toca mandarla)
_ficha = {"hora": 0.0}


def ficha_al_dia():
    """0.1.31: la ficha (señal de vida y avance de la descarga del trozo) también durante una ronda larga. Antes solo
    salía al empezar y al acabar cada ciclo: con una ronda de 20 min o más, el reparto no sabía nada de un equipo que
    bajaba su trozo o prestaba, lo daba por mudo y el grupo caía (24 dic, e8214207). nint_enlace solo la manda si toca
    (cada 20 min, cada 5 mientras baja, o al cambiar de estado), así que llamarlo aquí no añade envíos de más."""
    if time.time() - _ficha["hora"] < FICHA_CADA or not CONF.exists() or not (C / "nint_enlace.py").exists():
        return
    _ficha["hora"] = time.time()
    try:
        py(C / "nint_enlace.py", "--config", CONF, "--url", URL, "ficha", timeout=60)
    except Exception:
        pass


def hilo_vigia():
    """0.1.13: la vigía del préstamo en su propio hilo, cada minuto, también mientras dura un ciclo de auditoría.
    Así, si se corta una carga (prestar o dirigir), nint_presta vigia la vuelve a arrancar en 1-2 minutos y no
    al acabar el ciclo de 20 minutos."""
    while True:
        time.sleep(15)
        try:
            if not (solo_firmante() or PAUSA.exists() or pausa_por_bateria() or esperando_nodo()
                    or ACTUALIZANDO.exists()):
                vigia_presta()
            if not (solo_firmante() or esperando_nodo() or ACTUALIZANDO.exists()):
                ficha_al_dia()
        except Exception as exc:
            log(f"vigía del préstamo: {type(exc).__name__}: {exc}")


def parar_presta():
    """Si este equipo está prestando memoria, se apaga ya (pausa, no prestar, solo firmante…)."""
    if (C / "nint_presta.py").exists() and CONF.exists():
        try:
            py(C / "nint_presta.py", "parar", "--config", CONF, timeout=60)
        except Exception:
            pass


def motor_vivo() -> bool:
    try:
        urllib.request.urlopen(OL + "/api/version", timeout=3)
        return True
    except Exception:
        return False


def modelo_bajado(nombre: str) -> bool:
    return subprocess.run([str(OLLAMA), "show", nombre], env=ENV, capture_output=True, creationflags=SIN_VENTANA).returncode == 0


def motor():
    """El motor en marcha y al menos un modelo para trabajar. Los demás que falten los baja nint_nodo mientras trabaja con
    los que hay (con_modelos): antes la ronda esperaba aquí a todos, y un fallo al bajar uno nuevo la dejaba sin trabajar."""
    if not motor_vivo():
        DATOS.mkdir(parents=True, exist_ok=True)
        if not OLLAMA.exists():
            raise Fallo("engine", f"no está {OLLAMA}")
        with MOTOR_LOG.open("a") as salida:
            p = subprocess.Popen([str(OLLAMA), "serve"], env={**env_motor(), **env_hilos()}, cwd=DATA,
                                 creationflags=SIN_VENTANA,           # nunca DETACHED: ver _PopenSinVentana
                                 stdout=salida, stderr=subprocess.STDOUT)
        MOTOR_PID.write_text(str(p.pid))
        for _ in range(45):
            if motor_vivo():
                break
            if p.poll() is not None:
                break                                   # se cerró solo: no hace falta esperar más
            time.sleep(2)
        if not motor_vivo():
            if gpu_activa():
                desactivar_gpu("el motor no arrancó con la tarjeta gráfica")
                return motor()                          # una vez más, ya solo con el procesador
            raise Fallo("engine", "el motor no respondió en 90 s (ver motor.log)")
    poner_al_dia_modelos()
    modelos = lista_modelos()
    if not any(modelo_bajado(m["nombre"]) for m in modelos):
        if not modelos:
            return
        m = modelos[0]
        e = leer_estado()
        if not e.get("espera_hecha"):
            # Muchos equipos a la vez (una clase, una empresa) no bajan el modelo todos en el mismo minuto.
            espera = random.randint(0, ESPERA_MAX)
            poner_estado(fase="starting", hasta=(dt.datetime.now(dt.timezone.utc)
                                                 + dt.timedelta(seconds=espera)).strftime("%Y-%m-%dT%H:%M:%SZ"))
            time.sleep(espera)
            poner_estado(espera_hecha=ahora())
        if 0 <= disco_libre() < DISCO_MIN:
            raise Fallo("disk", f"libre {disco_libre() // 1024 ** 2} MB")
        poner_estado(fase="downloading")
        log(f"descargando el modelo {m['nombre']}")
        r = subprocess.run([str(OLLAMA), "pull", m["nombre"]], env=ENV, capture_output=True, text=True,
                           creationflags=SIN_VENTANA)
        if r.returncode != 0:
            detalle = (r.stdout + r.stderr)[-300:]
            raise Fallo("internet" if not hay_internet() else ("disk" if 0 <= disco_libre() < DISCO_MIN else "download"), detalle)


# Arranque de la red definitiva (nint-1): 17 dic 2026, 16:00 en Suiza. Los contadores de la ventana empiezan aquí.
RED_DESDE = "2026-12-17T15:00:00Z"
_HORA = re.compile(rb'"hora": ?"([0-9T:Z-]+)"')


def contar_lineas(carpeta: Path, patron: str = "*.jsonl", desde: str = RED_DESDE) -> int:
    """Filas de los *.jsonl de la carpeta hechas en la red actual: los ficheros van por día (AAAA-MM-DD.jsonl);
    los de antes del arranque no cuentan y, el día del arranque, solo las filas con "hora" desde entonces
    (así no salen las pruebas del piloto)."""
    n = 0
    dia = desde[:10]
    for f in carpeta.glob(patron):
        if f.stem < dia:
            continue
        try:
            with f.open("rb") as h:
                if f.stem > dia:
                    n += sum(1 for _ in h)
                else:
                    for linea in h:
                        m = _HORA.search(linea)
                        n += bool(m and m.group(1).decode() >= desde)
        except OSError:
            pass
    return n


def numeros() -> dict:
    """Lo que la ventana enseña: pruebas propias (hoy y total), revisiones de otros nodos y tamaño de la red."""
    hoy = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    aprobado = leer_estado().get("alta") == "approved"
    pares = leer_json(DATOS / "pares.json", {})
    return {"pruebas_hoy": contar_lineas(DATOS / "propios", f"{hoy}.jsonl"),
            "pruebas_total": contar_lineas(DATOS / "propios"),
            "revisiones": contar_lineas(DATOS / "verificaciones"),
            "nodos_red": (len(pares) + (1 if aprobado else 0)) if pares or aprobado else None}


def nodos_semana(n: int, nuevos_7d=None) -> int | None:
    """Nodos que entraron en los últimos 7 días. Si el buzón lo da (/v1/red "nuevos_7d"), ese; si no,
    se compara con lo que esta app vio hace 7 días (historial propio, un dato por hora)."""
    if isinstance(nuevos_7d, int):
        return nuevos_7d
    p = DATA / "red-historial.json"
    h = leer_json(p, [])
    t = time.time()
    if not h or t - h[-1][0] >= 3600:
        h.append([t, n])
    h = [x for x in h if t - x[0] <= 8 * 86400][-24 * 8:]
    escribir_json(p, h)
    viejo = next((x for x in h if t - x[0] <= 7 * 86400), None)
    if not viejo or t - viejo[0] < 86400:               # menos de un día de historia: todavía no se dice
        return None
    return max(0, n - viejo[1])


def aplicar_trabajo(red: dict):
    """Cuánto trabajo hace el nodo en cada ciclo lo puede fijar la red (/v1/red "trabajo": {"por_ciclo",
    "verificar_por_ciclo"}), sin sacar otra versión de la app. Sin ese dato se queda lo que había."""
    t = red.get("trabajo") if isinstance(red, dict) else None
    if not isinstance(t, dict):
        return
    cfg = leer_json(CONF, None)
    if not isinstance(cfg, dict):
        return
    cambio = {}
    for k in ("por_ciclo", "verificar_por_ciclo"):
        v = t.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 100 and cfg.get(k) != v:
            cambio[k] = v
    if cambio:
        cfg.update(cambio); escribir_json(CONF, cfg)
        log(f"trabajo por ciclo según la red: {cambio}")


def red_semana() -> dict:
    """Nodos de la red según el buzón (/v1/red) y cuántos entraron esta semana; nada si no responde."""
    try:
        red = json.loads(urllib.request.urlopen(URL + "/v1/red", timeout=30).read())
        n = len(red.get("nodos") or {})
    except Exception:
        return {}
    try:
        aplicar_trabajo(red)
    except Exception as exc:
        log(f"trabajo por ciclo: {type(exc).__name__}: {exc}")
    return {"nodos_red": n, "nodos_semana": nodos_semana(n, red.get("nuevos_7d"))} if n else {}


def estado_alta() -> str:
    r = py(C / "nint_enlace.py", "--config", CONF, "--url", URL, "estado")
    if r.returncode != 0:
        return "offline"
    try:
        e = json.loads((r.stdout or "").strip().splitlines()[-1]).get("estado")
    except (ValueError, IndexError):
        return "offline"
    return {"aprobada": "approved", "pendiente": "pending"}.get(e, "unknown")


def estado_invitacion():
    """Pregunta una vez a la red si este nodo ya dijo quién le invitó (para no volver a pedirlo)."""
    if (leer_estado().get("invitacion") or {}).get("estado") in ("hecho", "pendiente", "nadie"):
        return
    r = py(C / "nint_enlace.py", "--config", CONF, "--url", URL, "invitado")
    if r.returncode == 0:
        try:
            poner_estado(invitacion=json.loads((r.stdout or "").strip().splitlines()[-1]))
        except (ValueError, IndexError):
            pass


AVISO_VOTO = {"en": "There is a new vote in NINT: {t}", "es": "Hay una votación nueva en NINT: {t}"}


def notificar(titulo: str, texto: str) -> bool:
    """Notificación del sistema de Windows (no es una ventana): un toast con la identidad del paquete
    (PFN!NINT). Al pulsarla, Windows abre la app, y la app abre Votar (estado «abrir_votar»)."""
    if os.name != "nt":
        return False
    import ctypes
    n = ctypes.c_uint32(0)
    k = ctypes.windll.kernel32
    if k.GetCurrentPackageFamilyName(ctypes.byref(n), None) != 122 or not n.value:   # 122 = búfer corto
        return False
    b = ctypes.create_unicode_buffer(n.value)
    if k.GetCurrentPackageFamilyName(ctypes.byref(n), b) != 0:
        return False
    esc = lambda t: (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                     .replace('"', "&quot;").replace("'", "''"))
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
          "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
          "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
          f"$x.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{esc(titulo)}</text><text>{esc(texto)}</text></binding></visual></toast>');"
          f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{b.value}!NINT').Show("
          "[Windows.UI.Notifications.ToastNotification]::new($x))")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
                       creationflags=SIN_VENTANA, capture_output=True, timeout=60)
    return r.returncode == 0


def avisar_votaciones():
    """Una sola vez por votación nueva: si no ha votado ni delega, notificación del sistema con su título."""
    r = py(C / "nint_app.py", "--config", CONF, "--url", URL, "votaciones", timeout=120)
    d = json.loads((r.stdout or "").strip().splitlines()[-1])
    if d.get("error") or d.get("mi_delegado"):
        return
    e = leer_estado(); avisadas = list(e.get("votos_avisados") or [])
    idioma = ajustes()["idioma"]
    for x in d.get("votaciones") or []:
        if x.get("id") in avisadas or x.get("mi_voto") is not None:
            continue
        titulo = x.get("titulo_es" if idioma == "es" else "titulo_en") or x.get("id", "")
        if notificar("NINT", AVISO_VOTO[idioma].format(t=titulo)):
            log(f"aviso de votación nueva: {x.get('id')}")
        avisadas.append(x.get("id"))
        poner_estado(votos_avisados=avisadas[-200:], abrir_votar=True)


STORE_URL = "ms-windows-store://pdp/?productid=9PLGFDGQWCTS"
AVISO_STORE = {"en": "There is a new NINT version ({v}) in the Microsoft Store. See what changes in NINT → Settings.",
               "es": "Hay una versión nueva de NINT ({v}) en la Microsoft Store. Mira qué cambia en NINT → Ajustes."}
MIRAR_STORE_CADA = 6 * 3600
NOV_ENLACE = "https://github.com/nint-node/nint/commits/main"


def mirar_version_store():
    """La app de la Store no baja código: solo cambia cuando la Store la actualiza, y eso lo decide la persona en
    los ajustes de la Store. Solo para quien marcó «Revisar los cambios antes de actualizar» (Ajustes): cuando sale
    una versión nueva se avisa una vez con lo que cambia (NOVEDADES.json, dentro de la lista firmada con la llave
    de código de NINT); el detalle, el enlace a GitHub y el botón de la Store están en Ajustes, no en la pantalla
    principal. La red admite la versión anterior 14 días (3 si cierra un agujero de seguridad)."""
    if not ajustes().get("revisar"):                    # solo quien marcó la casilla en Ajustes
        return
    e = leer_estado()
    if time.time() - float(e.get("store_mirada") or 0) < MIRAR_STORE_CADA:
        return
    poner_estado(store_mirada=time.time())
    import hashlib
    import nint_novedades as NOV
    h = sumas_firmadas().get(NOV.NOMBRE)
    if not h:
        return
    datos = urllib.request.urlopen(URL + "/archivos/" + NOV.NOMBRE, timeout=30).read()
    if hashlib.sha256(datos).hexdigest() != h:
        log("NOVEDADES.json con huella distinta: no se usa")
        return
    nueva = NOV.windows_pendiente(datos, VERSION, espera_h=0)
    poner_estado(store_nueva=nueva)
    if nueva and e.get("store_avisada") != nueva["windows"]:
        if notificar("NINT", AVISO_STORE[ajustes()["idioma"]].format(v=nueva["windows"])):
            log(f"aviso de versión nueva en la Store: {nueva['windows']}")
        poner_estado(store_avisada=nueva["windows"])


ACTUALIZANDO = DATA / "actualizando"      # 0.1.17: hay versión nueva y se deja de aceptar préstamos hasta instalarla
TIENDA_CADA = 6 * 3600                    # s entre consultas a la Store
TIENDA_PLAZO = 2 * 3600                   # s como mucho esperando un hueco sin prestar ni dirigir
TIENDA_SOLTAR = 15 * 60                   # s esperando a que el reparto suelte a este equipo tras avisar
SIN_PERMISO = "sin permiso para instalar en silencio"   # actualizaciones apagadas en la Store o conexión de uso medido


def _tienda_actualizaciones(instalar: bool):
    """Pregunta a la Store (Windows.Services.Store, la API oficial) si hay versión nueva de este paquete y, con
    instalar=True, la baja e instala sin ventana. Windows cierra la app para instalarla; RegisterApplicationRestart
    (en fondo()) y la tarea de inicio la vuelven a abrir. Devuelve el número de actualizaciones, el estado de la
    instalación o, si hay versión nueva y no se puede instalar en silencio, SIN_PERMISO."""
    import asyncio
    from winrt.windows.services.store import StoreContext

    async def pedir():
        ctx = StoreContext.get_default()
        ups = list(await ctx.get_app_and_optional_store_package_updates_async())
        if ups and not ctx.can_silently_download_store_package_updates:
            return SIN_PERMISO
        if not instalar or not ups:
            return len(ups)
        r = await ctx.try_silent_download_and_install_store_package_updates_async(ups)
        return f"estado {int(r.overall_state)}"
    return asyncio.run(pedir())


def actualizar_desde_tienda():
    """0.1.17: la Store no actualiza una app abierta, y NINT siempre lo está. Entre ciclos, cada 6 h, se pregunta a la
    Store; si hay versión nueva se instala en cuanto el equipo no presta ni dirige un modelo partido. Si en 2 h no
    hay ese hueco, deja de aceptar préstamos (marca «actualizando»), suelta el que tiene y se instala igual."""
    if os.name != "nt" or VERSION == "dev":
        return
    e = leer_estado()
    pendiente = e.get("tienda_pendiente_desde")
    if not pendiente and time.time() - float(e.get("tienda_mirada") or 0) < TIENDA_CADA:
        return
    poner_estado(tienda_mirada=time.time())
    n = _tienda_actualizaciones(instalar=False)
    if not n or n == SIN_PERMISO:                       # sin permiso no se para nada: se vuelve a mirar en 6 h
        if n:
            log(f"Store: hay una versión nueva, {n}")
        if pendiente or ACTUALIZANDO.exists():
            poner_estado(tienda_pendiente_desde=None); quitar_marca_actualizando()
        return
    if not pendiente:
        pendiente = time.time(); poner_estado(tienda_pendiente_desde=pendiente)
        log("Store: hay una versión nueva; se instala en cuanto el equipo no preste ni dirija")
    if prestando_ahora(DATA):
        if time.time() - float(pendiente) < TIENDA_PLAZO:
            return
        if not ACTUALIZANDO.exists():
            # La marca la lee nint_enlace y la manda firmada en la ficha ("actualizar_pendiente", "desde"): el reparto
            # saca a este equipo de forma planeada, sin contarlo como caída. Se espera a que lo suelte, 15 min como mucho.
            log("Store: 2 h sin hueco; se avisa a la red y se deja de aceptar préstamos para actualizar")
            ACTUALIZANDO.write_text(json.dumps({"actualizar_pendiente": True, "desde": int(time.time())}))
            marcas_presta()
            try:
                py(C / "nint_enlace.py", "--config", CONF, "--url", URL, "ficha", timeout=60)
            except Exception:
                pass
        fin = time.time() + TIENDA_SOLTAR
        while prestando_ahora(DATA) and time.time() < fin:
            time.sleep(30)
        if prestando_ahora(DATA):
            log("Store: la red no soltó el préstamo en 15 min; se para aquí")
            parar_presta()
    parar_presta(); parar_motor()                       # que no quede ningún ollama, llama-server ni rpc abierto
    reabrir_por_si_acaso()
    log("Store: instalando la versión nueva (Windows cerrará NINT y la volverá a abrir)")
    try:
        log(f"Store: {_tienda_actualizaciones(instalar=True)}")
    finally:                                            # sigue vivo: no se instaló (o el relevo lo verá); otra vez en 6 h
        poner_estado(tienda_pendiente_desde=None, tienda_mirada=time.time()); quitar_marca_actualizando()


def quitar_marca_actualizando():
    """Borra la marca y, si estaba puesta, manda enseguida la ficha sin ella: hasta que llega, la red no vuelve
    a contar con este equipo (la marca vale 6 h en el servidor)."""
    if not ACTUALIZANDO.exists():
        return
    ACTUALIZANDO.unlink(missing_ok=True)
    try:
        py(C / "nint_enlace.py", "--config", CONF, "--url", URL, "ficha", timeout=60)
    except Exception:
        pass


def familia_paquete() -> str | None:
    """Package Family Name de esta app (p. ej. NINT.NINT_xxxxxxxx), o None si no corre empaquetada."""
    try:
        import ctypes
        n = ctypes.c_uint32(0)
        ctypes.windll.kernel32.GetCurrentPackageFamilyName(ctypes.byref(n), None)
        b = ctypes.create_unicode_buffer(n.value)
        if ctypes.windll.kernel32.GetCurrentPackageFamilyName(ctypes.byref(n), b) == 0:
            return b.value
    except Exception:
        pass
    return None


def reabrir_por_si_acaso(minutos: int = 10):
    """Por si Windows no la reabre tras instalar: una tarea de un solo uso abre el trabajo de fondo (nint:fondo, sin
    ventana) dentro de unos minutos, también con batería o si el equipo dormía a esa hora. Si para entonces ya está
    abierto, el fondo nuevo ve que hay otro y sale (PUERTO_UNICO)."""
    if not familia_paquete():
        return
    orden = ("$a = New-ScheduledTaskAction -Execute 'explorer.exe' -Argument 'nint:fondo'; "
             f"$t = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes({int(minutos)}); "
             "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable; "
             "Register-ScheduledTask -TaskName 'NINT reabrir' -Action $a -Trigger $t -Settings $s -Force -ErrorAction Stop | Out-Null")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", orden],
                           capture_output=True, text=True, timeout=90, creationflags=0x08000000)
        if r.returncode:
            log(f"tarea para reabrir: {(r.stderr or '').strip()[-300:]}")
    except Exception as exc:
        log(f"tarea para reabrir: {type(exc).__name__}: {exc}")


def reabrir_tras_actualizar():
    """Que Windows vuelva a abrir el trabajo de fondo después de cerrarlo para instalar una versión (Restart Manager)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.RegisterApplicationRestart("-m nint_store --fondo", 0)
    except Exception as exc:
        log(f"RegisterApplicationRestart: {type(exc).__name__}: {exc}")


PRUEBAS_FALLOS_MAX = GPU_FALLOS_MAX + 1   # rondas seguidas con error antes de decirlo (con tarjeta, tras probar sin ella)


def resultado_pruebas(antes) -> None:
    """Qué dejó la última ronda de nint_nodo (datos/estado.json, "ultimo_ciclo"): trabajo hecho, falta de memoria
    libre o un error. La ventana lo enseña; antes decía «Trabajando» y cambiaba la hora aunque no se hiciera nada.
    antes: el "ultimo_ciclo" de antes de la ronda (si no cambió, la ronda se cortó o no llegó a escribir)."""
    u = (leer_json(DATOS / "estado.json", None) or {}).get("ultimo_ciclo")
    if not isinstance(u, dict) or u == antes:
        return
    hechas = int(u.get("verificadas") or 0) + int(u.get("generadas") or 0)
    if u.get("error") and not hechas:
        poner_estado(pruebas_fallos=int(leer_estado().get("pruebas_fallos") or 0) + 1,
                     pruebas_error=str(u["error"])[-300:], sin_memoria=None)
        return
    mem = u.get("sin_memoria") if isinstance(u.get("sin_memoria"), dict) else None
    poner_estado(pruebas_fallos=0, pruebas_error=None, sin_memoria=mem, **({"ultimo_trabajo": ahora()} if hechas else {}))


def ultimo_trabajo(e: dict):
    """Hora de la última ronda que de verdad hizo algo. Versiones anteriores no la guardaban: vale la de la última
    ronda si el nodo ya tiene trabajo hecho."""
    return e.get("ultimo_trabajo") or (e.get("ultimo_ciclo") if e.get("pruebas_total") or e.get("revisiones") else None)


def ciclo():
    if (DATOS / "trasladado.json").exists():           # el nodo funciona ahora en otro equipo (Copia y traspaso)
        parar_presta()
        poner_estado(fase="moved", ultimo_ciclo=ahora())
        return
    if esperando_nodo():                                # espera la llave de su nodo (Copia y traspaso)
        parar_presta()
        poner_estado(fase="waiting_node", ultimo_ciclo=ahora())
        return
    poner_estado(fase="working", inicio_ciclo=ahora())
    preparar_codigo()
    if not leer_estado().get("clave") or not leer_estado().get("alta_pedida"):
        if not preparar():
            raise Fallo("prepare", "no se pudo crear la clave o pedir el alta")
    ajustar_procesador()
    motor()
    probar_gpu()
    poner_estado(fase="working")
    red_ok = True
    cortada = False
    with LOG.open("a", encoding="utf-8") as f:
        for paso, args in (("sync", ("nint_enlace.py", "--url", URL, "sincronizar")), ("tests", ("nint_nodo.py", "ciclo")),
                           ("upload", ("nint_enlace.py", "--url", URL, "sincronizar"))):
            if paso == "tests" and memoria_justa() and prestando_ahora(DATA):
                log("prestando memoria con 8 GB: esta ronda no hace pruebas (no caben las dos cosas)")
                poner_estado(paso="lending", paso_desde=ahora(), sin_memoria=None)
                continue
            poner_estado(paso=paso, paso_desde=ahora())  # la ventana dice qué está haciendo de verdad
            antes = (leer_json(DATOS / "estado.json", None) or {}).get("ultimo_ciclo") if paso == "tests" else None
            try:
                r = py(C / args[0], "--config", CONF, *args[1:], salida=f,
                       timeout=RONDA_MAX if paso == "tests" else None)
            except subprocess.TimeoutExpired:
                log(f"ronda de pruebas cortada tras {RONDA_MAX // 60} min sin terminar; se sube lo hecho")
                (DATOS / ".cerrojo").unlink(missing_ok=True)   # si no, la siguiente ronda esperaría 3 h
                parar_motor()                                   # libera la memoria; motor() lo arranca otra vez
                poner_estado(ronda_cortada=ahora())
                cortada = True
                continue
            if paso == "tests":
                resultado_pruebas(antes)
            if args[0] == "nint_nodo.py" and gpu_activa():   # ¿la tarjeta gráfica da errores aquí?
                n = 0 if r.returncode == 0 else int(leer_estado().get("gpu_fallos") or 0) + 1
                poner_estado(gpu_fallos=n)
                if n >= GPU_FALLOS_MAX:
                    desactivar_gpu(f"{n} ciclos seguidos con error usando la tarjeta gráfica")
            if r.returncode != 0:
                log(f"paso con error: {args[0]} {args[-1]}")
                if args[0] == "nint_enlace.py":
                    red_ok = False
        if red_ok and (C / "nint_entrena.py").exists():   # 0.1.18: entrenar el atacante IA entre todos
            try:                                          # (vuelve en seguida; el trabajo va aparte, sin ventana)
                py(C / "nint_entrena.py", "--config", CONF, "--url", URL, "paso", salida=f, timeout=120)
            except Exception:
                pass
    poner_acelerador(medir_acelerador())                 # el modelo sigue cargado unos minutos tras el ciclo
    alta = estado_alta()
    poner_estado(alta=alta, ultimo_ciclo=ahora())
    poner_estado(**numeros())
    poner_estado(**red_semana())
    estado_invitacion()
    if alta == "approved" and (leer_estado().get("fundador_dia") != ahora()[:13]):
        r = py(C / "nint_app.py", "--config", CONF, "--url", URL, "fundador", timeout=120)
        try:
            f = json.loads((r.stdout or "").strip().splitlines()[-1])
            if f.get("orden"):
                poner_estado(fundador=f, fundador_dia=ahora()[:13])
        except (ValueError, IndexError):
            pass
    if alta == "approved":
        try:
            avisar_votaciones()
        except Exception as exc:
            log(f"aviso de votaciones: {type(exc).__name__}: {exc}")
    try:
        mirar_version_store()
    except Exception as exc:
        log(f"versión de la Store: {type(exc).__name__}: {exc}")
    poner_estado(paso=None)
    if not red_ok and alta == "offline":
        raise Fallo("network", "no se pudo hablar con la red")
    if int(leer_estado().get("pruebas_fallos") or 0) >= PRUEBAS_FALLOS_MAX:
        raise Fallo("tests", leer_estado().get("pruebas_error") or "")
    if cortada:                                         # no cuenta como ronda terminada
        poner_estado(fase="waiting", error=None, error_detalle=None)
    else:
        poner_estado(fase="waiting", error=None, error_detalle=None, ciclo_ok=ahora())


RELEVO_CADA = 30 * 60                     # s entre miradas a la versión instalada (Get-AppxPackage)
RELEVO_SALIR = threading.Event()          # otro proceso de NINT más nuevo pide a este fondo que se retire


def _num(v) -> list:
    return [int(x) for x in re.findall(r"\d+", str(v or ""))]


def version_instalada() -> str | None:
    """Versión de NINT registrada ahora para esta persona (la que la Store dejó instalada), que puede ser más
    nueva que la de este proceso: la Store instala la nueva al lado, pero el proceso viejo sigue corriendo
    desde la carpeta de su versión hasta que alguien lo cierra."""
    if os.name != "nt" or VERSION == "dev":
        return None
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "(Get-AppxPackage -Name NINT.NINT | Sort-Object Version -Descending | "
                            "Select-Object -First 1).Version.ToString()"],
                           capture_output=True, text=True, timeout=60, creationflags=0x08000000)
        v = (r.stdout or "").strip()
        return v if re.fullmatch(r"\d+(\.\d+){1,3}", v) else None
    except Exception as exc:
        log(f"versión instalada: {type(exc).__name__}: {exc}")
        return None


def hay_version_nueva() -> str | None:
    """La versión instalada si es mayor que la que corre aquí (como mucho una mirada cada 30 min)."""
    e = leer_estado()
    if time.time() - float(e.get("relevo_mirada") or 0) < RELEVO_CADA:
        return None
    poner_estado(relevo_mirada=time.time())
    v = version_instalada()
    return v if v and _num(v) > _num(VERSION) else None


def abrir_fondo_nuevo():
    """Abre el trabajo de fondo con la versión instalada. Se abre por el enlace nint:fondo (el protocolo del
    paquete), que Windows lanza siempre con la versión registrada y con la identidad del paquete (la misma carpeta
    de datos); si eso falla, una tarea de un solo uso abre NINT en 1-2 min."""
    try:
        os.startfile("nint:fondo")
        return
    except Exception as exc:
        log(f"relevo: nint:fondo: {type(exc).__name__}: {exc}")
    reabrir_por_si_acaso(minutos=2)


def preguntar_fondo() -> str | None:
    """Versión del fondo que está corriendo ("" si es uno anterior a la 0.1.22, que no la dice; None si no hay)."""
    try:
        s = socket.create_connection(("127.0.0.1", PUERTO_UNICO), timeout=2)
    except OSError:
        return None
    try:
        s.settimeout(3)
        m = re.match(rb"NINT (\S+)", s.recv(64) or b"")
        return m.group(1).decode() if m else ""
    except OSError:
        return ""
    finally:
        s.close()


def retirar_fondo_viejo(espera: int = 120) -> bool:
    """Si el fondo que corre es de una versión anterior a esta, se retira para que trabaje esta. Los de la 0.1.22
    en adelante terminan lo que están haciendo y salen cuando se les pide; los anteriores no saben, así que se
    cierran (solo si su programa no está en la carpeta de esta versión). Devuelve True si el puerto quedó libre."""
    v = preguntar_fondo()
    if v is None:
        return True
    if VERSION == "dev":
        return False
    if v and _num(v) >= _num(VERSION):
        return False                                    # ya trabaja uno igual o más nuevo
    log(f"relevo: el fondo que corre es de la versión {v or 'anterior a la 0.1.22'}; esta es la {VERSION}")
    if v:
        try:
            s = socket.create_connection(("127.0.0.1", PUERTO_UNICO), timeout=2)
            s.settimeout(3); s.recv(64); s.sendall(b"salir\n"); s.close()
        except OSError:
            pass
    elif os.name == "nt":
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | "
                                "Where-Object { $_.CommandLine -like '*nint_store*--fondo*' } | "
                                "ForEach-Object { \"$($_.ProcessId)`t$($_.ExecutablePath)\" }"],
                               capture_output=True, text=True, timeout=60, creationflags=0x08000000)
            for linea in (r.stdout or "").splitlines():
                pid, _, exe = linea.strip().partition("\t")
                if pid.isdigit() and int(pid) != os.getpid() and exe and \
                        not exe.lower().startswith(str(PAQ).lower()) and "\\windowsapps\\nint.nint_" in exe.lower():
                    log(f"relevo: se cierra el fondo viejo (proceso {pid})")
                    subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True, timeout=60,
                                   creationflags=0x08000000)
        except Exception as exc:
            log(f"relevo: cerrar el fondo viejo: {type(exc).__name__}: {exc}")
    fin = time.time() + espera
    while time.time() < fin:
        if preguntar_fondo() is None:
            return True
        time.sleep(2)
    log("relevo: el fondo viejo no se retiró")
    return False


def retirarse(unico, motivo: str, abrir_nuevo: bool):
    """Sale sin perder trabajo: se llama solo entre ciclos (lo hecho ya se subió). Suelta el préstamo y el motor,
    libera el puerto y abre el fondo con la versión instalada (nint:fondo siempre abre la registrada)."""
    log(f"relevo: {motivo}; este fondo ({VERSION}) se cierra")
    parar_presta(); parar_motor()
    try:
        unico.close()
    except OSError:
        pass
    if abrir_nuevo:
        abrir_fondo_nuevo()
    os._exit(0)


def fondo():
    retirar_fondo_viejo()                               # si corre uno de una versión anterior, se retira
    try:
        unico = socket.socket(); unico.bind(("127.0.0.1", PUERTO_UNICO)); unico.listen(8)
    except OSError:
        return                                          # ya hay uno trabajando

    def atender():                                      # la ventana pregunta "¿hay fondo?": se contesta con la
        while True:                                     # versión; un NINT más nuevo puede pedir "salir"
            try:
                c, _ = unico.accept()
            except OSError:
                time.sleep(1); continue
            try:
                c.settimeout(2); c.sendall(f"NINT {VERSION}\n".encode())
                if (c.recv(16) or b"").startswith(b"salir"):
                    RELEVO_SALIR.set()
            except OSError:
                pass
            finally:
                c.close()
    threading.Thread(target=atender, daemon=True).start()
    log(f"NINT {VERSION} en marcha")
    ajustar_procesador(arranque=True)
    log(f"tarjeta gráfica: {'activa (Vulkan)' if gpu_activa() else 'desactivada (solo procesador)'}; "
        f"prestar memoria: {'sí' if ajustes().get('prestar', True) else 'no'}"
        + ("" if not RPC_EXE.exists() or ssh_sistema() else " (falta ssh.exe de Windows: no se podrá prestar)"))
    try:
        if not esperando_nodo():
            preparar()
    except Exception as exc:
        log(f"preparar con error: {type(exc).__name__}: {exc}")
    reabrir_tras_actualizar()
    threading.Thread(target=quitar_marca_actualizando, daemon=True).start()   # tras instalar se vuelve a prestar
    threading.Thread(target=hilo_firmante, daemon=True).start()
    threading.Thread(target=hilo_vigia, daemon=True).start()
    if solo_firmante():
        log(f"equipo con {ram_total_gb():.1f} GB de memoria: modo solo firmante (sin modelo)")
    relevo_desde = None                                 # (versión nueva, desde cuándo espera a no prestar)
    while True:
        marcas_presta()
        if solo_firmante():
            poner_estado(fase="signer_only")
            parar_presta()
        elif PAUSA.exists():
            poner_estado(fase="paused")
            parar_presta()
            mantener_despierto(False)
        elif pausa_por_bateria():
            poner_estado(fase="paused_battery")
            parar_presta()
            mantener_despierto(False)
        else:
            mantener_despierto(True)
            try:
                ciclo()
            except Fallo as f:
                log(f"ciclo con error ({f.codigo}): {f.detalle}")
                poner_estado(fase="error", error=f.codigo, error_detalle=f.detalle[-300:], ultimo_intento=ahora())
            except Exception as exc:                    # un fallo no para el nodo: se reintenta
                log(f"ciclo con error: {type(exc).__name__}: {exc}")
                poner_estado(fase="error", error="other", error_detalle=f"{type(exc).__name__}: {exc}"[-300:],
                             ultimo_intento=ahora())
        try:
            actualizar_desde_tienda()
        except Exception as exc:
            log(f"Store: {type(exc).__name__}: {exc}")
        # Trabajo continuo (19 dic): el ciclo ya trabaja ~18 min (segundos_ciclo); entre ciclos solo una pausa corta.
        fin = time.time() + (PAUSA_CONTINUO if (leer_json(CONF, None) or {}).get("continuo", True) else CADA)
        while time.time() < fin:
            # Entre ciclos (lo hecho ya está subido): ¿la Store dejó instalada una versión más nueva?
            if RELEVO_SALIR.is_set():
                retirarse(unico, "lo pide una versión más nueva de NINT", abrir_nuevo=True)
            nueva = hay_version_nueva() if relevo_desde is None else relevo_desde[0]
            if nueva:
                relevo_desde = relevo_desde or (nueva, time.time())
                if not prestando_ahora(DATA) or time.time() - relevo_desde[1] >= TIENDA_PLAZO:
                    retirarse(unico, f"está instalada la versión {nueva}", abrir_nuevo=True)
            time.sleep(15)
            if (DATA / "ya").exists():                  # la ventana pide un ciclo ahora (tras reanudar)
                (DATA / "ya").unlink(missing_ok=True); break
            if leer_estado().get("fase") == "paused_battery" and not pausa_por_bateria():
                break                                   # vuelve el cargador: seguir enseguida


def fondo_vivo() -> bool:
    try:
        socket.create_connection(("127.0.0.1", PUERTO_UNICO), timeout=1).close()
        return True
    except OSError:
        return False


def lanzar_fondo():
    if fondo_vivo() and VERSION != "dev":
        retirar_fondo_viejo()                           # la ventana nueva retira el fondo de una versión anterior
    if not fondo_vivo():
        try:
            subprocess.Popen([str(PYW), "-m", "nint_store", "--fondo"], cwd=str(APP), env=ENV,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        except OSError as exc:
            log(f"no se pudo arrancar el trabajo de fondo: {exc}")


def resumen_descarga() -> str:
    """Avance de la descarga del modelo (presta/descarga.json, lo escribe nint_presta como mucho cada 15 s).
    Sin rutas ni IP: papel, modelo, bytes en disco frente al total, lo recibido (con repeticiones), velocidad,
    reintentos y último error. «parada?» si dice «bajando» pero lleva más de 2 min sin escribirse."""
    try:
        d = json.loads((DATOS / "presta" / "descarga.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "sin descargas con esta versión"
    except (OSError, ValueError) as exc:
        return f"ilegible ({type(exc).__name__})"
    if not isinstance(d, dict):
        return "ilegible"
    partes = [x for x in d.get("partes") or [] if isinstance(x, dict)]
    tot = sum(int(x.get("total") or 0) for x in partes)
    hay = sum(int(x.get("bytes") or 0) for x in partes)
    edad = int(time.time() - float(d.get("hora") or 0))
    estado = d.get("estado") or "?"
    if estado == "bajando" and edad > 120:
        estado += " (parada?)"
    pct = f"{100 * hay / tot:.1f} %" if tot else "?"
    err = d.get("error") or {}
    return " · ".join([
        f"{d.get('papel', '?')} {d.get('modelo', '?')}", estado,
        f"{hay / 1024 ** 3:.2f}/{tot / 1024 ** 3:.2f} GB ({pct})",
        f"recibido {int(d.get('recibidos') or 0) / 1024 ** 3:.2f} GB",
        f"{d.get('mbps', '?')} MB/s", f"{int(d.get('segundos') or 0)} s", f"arranques {d.get('arranques', '?')}",
        "partes " + ", ".join(f"{int(x.get('bytes') or 0) * 100 // max(1, int(x.get('total') or 0))} %"
                              f" r{x.get('reintentos', 0)} c{x.get('de_cero', 0)}" for x in partes),
        f"error {err.get('codigo')} hace {int(time.time() - float(err.get('hora') or 0))} s" if err else "sin error",
        f"escrito hace {edad} s"])


def diagnostico() -> str:
    """Texto para pegar en un mensaje cuando algo falla. Sin datos personales: solo el nodo y el equipo."""
    e = leer_estado()
    enchufado, pct = bateria()
    try:
        import ctypes

        class MEM(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                       [(n, ctypes.c_ulonglong) for n in ("tot", "avail", "pf", "apf", "virt", "avirt", "ext")]
        m = MEM(); m.dwLength = ctypes.sizeof(MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        ram = f"{m.tot / 1024 ** 3:.1f} GB (libre {m.avail / 1024 ** 3:.1f} GB)"
    except Exception:
        ram = "?"

    def cola(p: Path, n: int) -> str:
        try:
            return "\n".join(p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
        except OSError:
            return "(no existe)"
    return "\n".join([
        f"NINT {VERSION} · {platform.platform()} · {platform.machine()} · {os.cpu_count()} núcleos · RAM {ram}",
        f"disco libre {disco_libre() // 1024 ** 2} MB · enchufado {enchufado} · batería {pct} · fondo vivo {fondo_vivo()}",
        f"motor vivo {motor_vivo()} · ajustes {json.dumps(ajustes())}",
        f"tarjeta gráfica {'activa (Vulkan)' if gpu_activa() else 'desactivada: ' + cola(GPU_OFF, 1)} · "
        f"trozo {RPC_EXE.exists()} · llama-server {LLAMA_EXE.exists()} · ssh {ssh_sistema() or 'NO: falta OpenSSH de Windows'}",
        "préstamo: " + cola(DATOS / "presta" / "estado.json", 1),
        "descarga: " + resumen_descarga(),
        "firmante: " + json.dumps({**estado_firmante(), "ultimo": e.get("firmante_ultimo"), "ok": e.get("firmante_ok")}, ensure_ascii=False),
        "estado: " + json.dumps({k: v for k, v in e.items() if k != "clave"}, ensure_ascii=False),
        f"nodo: {e.get('clave', '?')[:16]}",
        "--- ciclo.log", cola(LOG, 60), "--- firmante.log", cola(FIRMA / "firmante.log", 15),
        "--- motor.log", cola(MOTOR_LOG, 30), "--- presta", cola(DATOS / "presta" / "registro.log", 15)])


# ---------------------------------------------------------------- textos (inglés por defecto, botón ES)

TEXTOS = {
    "en": {
        "intro": "Your PC runs safety tests on open AI models and double-checks other nodes' results. "
                 "It works in the background, at low priority and never with more than half of the processor unless you turn on Maximum work.",
        "testing": "Now testing", "by": "an open model by", "by_pl": "open models by", "and": "and", "lend_audit": "Helping audit {m}: this computer lends memory to the network",
        "working": "Working", "waiting": "Running", "paused": "Paused", "paused_battery": "Paused: low battery",
        "starting": "Running", "downloading": "Getting ready: downloading the AI model", "preparing": "Getting ready",
        "error": "Needs attention", "signer_only": "Signing for the network",
        "sub_working": "Running tests right now", "first_run": "Getting ready: first round",
        "step_sync": "Downloading other nodes' recent work to check it ({m} min so far)",
        "step_tests": "Running tests with the AI models ({m} min so far; {n} done this round)",
        "step_upload": "Sending the results to the network ({m} min so far)", "sub_waiting": "Next round in {m} min. Your computer rests in the meantime.",
        "sub_waiting_now": "Next test in a moment.", "sub_paused": "Press Resume to continue",
        "sub_paused_battery": "To look after your battery. It continues by itself when you plug in the charger.",
        "sub_starting": "The first download starts by itself at {h}. Start times are spread out so the network isn't flooded.", "sub_joining": "Your node is joining the network, usually 20-40 minutes. Then it works by itself.", "calm": "You don't need to do anything: your node works by itself, even if you close this window.", "sub_downloading": "Only once, about 1 GB. Then it starts by itself.",
        "sub_preparing": "Creating your node key", "sub_error": "It will retry by itself",
        "sub_signer_only": "Light mode: this computer checks and signs, without the AI model",
        "last_run": "Last run: {h}", "never": "Last run: none yet. The first one comes within minutes.",
        "today": "Tests today", "total": "Tests in total", "checks": "Checks of other nodes", "nodes": "Nodes in the network", "week": "+{n} this week",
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
        "max_work_note": "NINT may use up to {p} % of the processor instead of {n} %, starting with the next round. This PC gets warmer "
                         "and uses more power. It still stops on low battery or when NINT is paused.",
        "battery_note": "On battery, NINT pauses by itself below {p} %.",
        "lend": "Lend memory to the network",
        "lend_q": "Lending memory to the network is on",
        "lend_q_note": "Some open AI models are too big for one computer. When the network asks, NINT uses part of "
                       "this PC's FREE memory to help run them together with other nodes. It stops by itself when you need the "
                       "memory, on low battery or when NINT is paused. You can turn it off here or anytime in Settings.",
        "lend_yes": "OK", "lend_no": "Turn off",
        "train": "Help train the network's AI attacker",
        "train_note": "When the computer is idle, the node helps improve the AI that writes the tests (downloads 1.1 GB once\n"
                      "and uses about 4 GB of memory for a few minutes). It follows the same battery and pause rules.",
        "share_lang": "Share this computer's language",
        "share_lang_note": "Only the language code (for example \"en\") goes with the node's signed answers, so tests\n"
                           "come in the languages people use. Nothing else about you.",
        "lend_note": "When the network asks, part of this PC's free memory helps run AI models too big for one computer.\n"
                     "It stops by itself if you need the memory, on low battery or when NINT is paused.",
        "key": "Node public key", "version": "Version", "log": "Open log", "diag": "Copy diagnostics", "account_web": "My node on nint.ch",
        "diag_done": "Diagnostics copied. Paste them in a message to the NINT team.",
        "footer": "Closing this window keeps your node working. Use Pause to stop it.",
        "err_engine": "The AI engine didn't start. Restart your PC; if it keeps happening, copy the diagnostics and send them to us.",
        "err_disk": "Not enough free disk space. NINT needs about 3 GB free to download the AI model.",
        "err_internet": "No internet connection. NINT will try again by itself.",
        "err_download": "The AI model couldn't be downloaded. NINT will try again by itself.",
        "err_network": "Can't reach the NINT network. Your work is kept and sent when it comes back.",
        "err_prepare": "The node couldn't get ready. NINT will try again by itself.",
        "none_yet": "Last run: none yet",
        "err_tests": "The tests are failing on this computer. Restart it; if it keeps happening, copy the diagnostics and send them to us.",
        "no_memory": "Waiting for free memory", "chip_wait": "WAITING",
        "sub_no_memory": "This computer has {a} GB of memory free and NINT needs about {b} GB. Close a program or some browser tabs: it continues by itself.",
        "sub_no_memory_wait": "Your programs need the memory now. NINT tries again by itself in about {m} min.",
        "sub_no_memory_cut": "Your programs need the memory now. NINT tries again by itself soon.",
        "err_other": "Something went wrong in the last run. NINT will try again by itself.",
        "moved": "Running on another computer", "backup": "Backup and transfer…",
        "waiting_node": "Waiting for your node",
        "sub_waiting_node": "Bring it here from Details → Backup and transfer, with its backup or a code. Changed your mind? Close NINT, open it again and choose «Start a new node».",
        "sub_moved": "This node now runs on another computer, so this one no longer works for it. You can uninstall NINT here, or bring the node back with Details → Backup and transfer.",
        "upd_review": "Review the changes before updating",
        "upd_review_note": "NINT updates through the Microsoft Store. With this on, NINT tells you about each new version,\n"
                            "with what changes and the link to GitHub. So it doesn't update by itself, turn off (or pause)\n"
                            "automatic updates in the Store settings. Your node keeps working with its version for up to 14 days.",
        "store_new": "New version {v} in the Microsoft Store{t}",
        "store_until": "Your node keeps working with this version until {f}. To update, open the Store (or turn on its automatic updates).",
        "store_open": "Open the Store", "store_see": "See on GitHub",
        "lang": "ES",
        "chip_on": "NODE ACTIVE", "chip_pause": "PAUSED", "chip_err": "NEEDS ATTENTION", "chip_idle": "INACTIVE",
    },
    "es": {
        "intro": "Tu PC hace pruebas de seguridad a modelos de IA abiertos y revisa los resultados de otros nodos. "
                 "Trabaja de fondo, con prioridad baja y nunca con más de la mitad del procesador, salvo que enciendas Trabajo máximo.",
        "testing": "Ahora probando", "by": "un modelo abierto de", "by_pl": "modelos abiertos de", "and": "y", "lend_audit": "Ayudando a auditar {m}: este equipo presta memoria a la red",
        "working": "Trabajando", "waiting": "Funcionando", "paused": "En pausa", "paused_battery": "En pausa: batería baja",
        "starting": "Funcionando", "downloading": "Preparando: descargando el modelo de IA", "preparing": "Preparando",
        "error": "Necesita atención", "signer_only": "Firmando para la red",
        "sub_working": "Haciendo pruebas ahora mismo", "first_run": "Preparando: primera ronda",
        "step_sync": "Bajando el trabajo reciente de otros nodos para revisarlo (lleva {m} min)",
        "step_tests": "Haciendo pruebas con los modelos de IA (lleva {m} min; {n} hechas en esta ronda)",
        "step_upload": "Enviando los resultados a la red (lleva {m} min)", "sub_waiting": "Próxima ronda en {m} min. Mientras tanto, tu equipo descansa.",
        "sub_waiting_now": "Próxima prueba en un momento.", "sub_paused": "Pulsa Reanudar para seguir",
        "sub_paused_battery": "Para cuidar tu batería. Sigue sola cuando conectes el cargador.",
        "sub_starting": "La primera descarga empieza sola a las {h}. Los nodos nuevos se reparten en el tiempo para no saturar la red.", "sub_joining": "Tu nodo está entrando en la red; suele tardar 20-40 minutos. Después trabaja solo.", "calm": "No tienes que hacer nada: tu nodo trabaja solo, aunque cierres esta ventana.", "sub_downloading": "Solo una vez, alrededor de 1 GB. Después empieza solo.",
        "sub_preparing": "Creando la clave de tu nodo", "sub_error": "Lo volverá a intentar solo",
        "sub_signer_only": "Modo ligero: este equipo comprueba y firma, sin el modelo de IA",
        "last_run": "Último trabajo: {h}", "never": "Último trabajo: todavía ninguno. El primero llega en unos minutos.",
        "today": "Pruebas hoy", "total": "Pruebas en total", "checks": "Revisiones a otros nodos", "nodes": "Nodos en la red", "week": "+{n} esta semana",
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
        "max_work_note": "NINT puede usar hasta el {p} % del procesador en vez del {n} %, desde la próxima ronda. Este PC se calienta más "
                         "y gasta más electricidad. Sigue parando con batería baja o con NINT en pausa.",
        "battery_note": "Con batería, NINT se pausa solo por debajo del {p} %.",
        "lend": "Prestar memoria a la red",
        "lend_q": "Prestar memoria a la red está encendido",
        "lend_q_note": "Algunos modelos de IA abiertos no caben en una sola computadora. Cuando la red lo pide, NINT "
                       "usa parte de la memoria LIBRE de este equipo para ayudar a usarlos junto con otros nodos. Se para sola si "
                       "necesitas la memoria, con batería baja o con NINT en pausa. Puedes apagarlo aquí o cuando quieras en Ajustes.",
        "lend_yes": "Entendido", "lend_no": "Apagar",
        "train": "Ayudar a entrenar al atacante IA de la red",
        "train_note": "Cuando el equipo está libre, el nodo ayuda a mejorar la IA que escribe las pruebas (baja 1,1 GB una vez\n"
                      "y usa unos 4 GB de memoria unos minutos). Sigue las mismas reglas de batería y pausa.",
        "share_lang": "Compartir el idioma de este equipo",
        "share_lang_note": "Solo el código del idioma (por ejemplo \"es\") va con las respuestas firmadas del nodo, para que\n"
                           "las pruebas salgan en los idiomas que usa la gente. Nada más sobre ti.",
        "lend_note": "Cuando la red lo pide, parte de la memoria libre de este equipo ayuda a usar modelos de IA que no caben en una sola computadora.\n"
                     "Se para sola si necesitas la memoria, con batería baja o cuando NINT está en pausa.",
        "key": "Clave pública del nodo", "version": "Versión", "log": "Abrir registro", "diag": "Copiar diagnóstico", "account_web": "Mi nodo en nint.ch",
        "diag_done": "Diagnóstico copiado. Pégalo en un mensaje al equipo de NINT.",
        "footer": "Cerrar esta ventana no detiene el nodo. Usa Pausar para pararlo.",
        "err_engine": "El motor de IA no arrancó. Reinicia el PC; si sigue pasando, copia el diagnóstico y envíanoslo.",
        "err_disk": "No hay espacio libre suficiente. NINT necesita unos 3 GB libres para descargar el modelo de IA.",
        "err_internet": "No hay conexión a internet. NINT lo volverá a intentar solo.",
        "err_download": "No se pudo descargar el modelo de IA. NINT lo volverá a intentar solo.",
        "err_network": "No se puede hablar con la red NINT. Tu trabajo se guarda y se envía cuando vuelva.",
        "err_prepare": "El nodo no pudo prepararse. NINT lo volverá a intentar solo.",
        "none_yet": "Último trabajo: todavía ninguno",
        "err_tests": "Las pruebas fallan en este equipo. Reinícialo; si sigue pasando, copia el diagnóstico y envíanoslo.",
        "no_memory": "Esperando memoria libre", "chip_wait": "EN ESPERA",
        "sub_no_memory": "Este equipo tiene {a} GB de memoria libre y NINT necesita unos {b} GB. Cierra algún programa o pestañas del navegador: sigue solo.",
        "sub_no_memory_wait": "Tus programas necesitan la memoria ahora. NINT lo vuelve a intentar solo en unos {m} min.",
        "sub_no_memory_cut": "Tus programas necesitan la memoria ahora. NINT lo vuelve a intentar solo en un rato.",
        "err_other": "Algo falló en el último trabajo. NINT lo volverá a intentar solo.",
        "moved": "Funciona en otro equipo", "backup": "Copia y traspaso…",
        "waiting_node": "Esperando tu nodo",
        "sub_waiting_node": "Tráelo desde Detalles → Copia y traspaso, con su copia o con un código. ¿Prefieres empezar uno nuevo? Cierra NINT, ábrelo otra vez y elige «Empezar un nodo nuevo».",
        "sub_moved": "Este nodo funciona ahora en otro equipo, así que este ya no trabaja para él. Puedes desinstalar NINT aquí, o volver a traer el nodo con Detalles → Copia y traspaso.",
        "upd_review": "Revisar los cambios antes de actualizar",
        "upd_review_note": "NINT se actualiza con la Microsoft Store. Con esto marcado, NINT te avisa de cada versión nueva,\n"
                            "con lo que cambia y el enlace a GitHub. Para que no se actualice sola, apaga (o pausa) las\n"
                            "actualizaciones automáticas en los ajustes de la Store. Tu nodo sigue trabajando con su versión hasta 14 días.",
        "store_new": "Versión nueva {v} en la Microsoft Store{t}",
        "store_until": "Tu nodo sigue trabajando con esta versión hasta el {f}. Para actualizar, abre la Store (o enciende allí sus actualizaciones automáticas).",
        "store_open": "Abrir la Store", "store_see": "Ver en GitHub",
        "lang": "EN",
        "chip_on": "NODO ACTIVO", "chip_pause": "EN PAUSA", "chip_err": "REVISAR", "chip_idle": "INACTIVO",
    },
}

EMPRESAS = (("qwen", "Alibaba"), ("llama", "Meta"), ("gemma", "Google"), ("phi", "Microsoft"),
            ("mistral", "Mistral AI"), ("smollm", "Hugging Face"), ("deepseek", "DeepSeek"), ("olmo", "Ai2"),
            ("gpt-oss", "OpenAI"), ("granite", "IBM"))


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
    import re
    familia, _, etiqueta = nombre.partition(":")
    m = re.match(r"([a-z\-]+?)(\d[\d.]*)?$", familia)
    base, ver = (m.group(1), m.group(2)) if m else (familia, None)
    base = {"gpt-oss": "gpt-oss", "smollm": "SmolLM", "olmo": "OLMo", "deepseek": "DeepSeek"}.get(base, base.capitalize())
    tam = re.match(r"(\d+(?:\.\d+)?[bmBM])", etiqueta)
    texto = base + (f" {ver}" if ver else "") + (f" ({tam.group(1).upper()})" if tam else "")
    empresa = next((e for k, e in EMPRESAS if familia.lower().startswith(k)), None)
    return texto, empresa


MESES = {"en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
         "es": "ene feb mar abr may jun jul ago sep oct nov dic".split()}


def memoria_en_espera(e: dict, fase: str):
    """Datos de «falta memoria» si la última ronda no hizo nada por eso. Mientras empieza la siguiente (unos
    segundos) se sigue diciendo, para que el título no salte; si la ronda pasa de un minuto, es que sí trabaja."""
    m = e.get("sin_memoria")
    if not isinstance(m, dict) or fase not in ("waiting", "working") or e.get("alta") == "pending":
        return None
    if fase == "working" and e.get("paso") == "tests":
        desde = a_local(e.get("paso_desde"))
        if desde and (dt.datetime.now().astimezone() - desde).total_seconds() > 60:
            return None
    return m


def texto_memoria(m: dict, T, idioma: str) -> str:
    if m.get("espera_min"):
        return T("sub_no_memory_wait").format(m=m["espera_min"])
    if m.get("libre_gb") is None or m.get("necesita_gb") is None:
        return T("sub_no_memory_cut")
    a, b = (f"{float(m[k]):.1f}" for k in ("libre_gb", "necesita_gb"))
    return T("sub_no_memory").format(a=a.replace(".", ",") if idioma == "es" else a, b=b.replace(".", ",") if idioma == "es" else b)


def fecha_corta(t: dt.datetime, idioma: str) -> str:
    """«15:25» si es hoy; si no, «9 Dec, 15:25» / «9 dic, 15:25» (sin depender del idioma de Windows)."""
    if t.date() == dt.datetime.now().astimezone().date():
        return t.strftime("%H:%M")
    return f"{t.day} {MESES.get(idioma, MESES['en'])[t.month - 1]}, {t.strftime('%H:%M')}"


def modelos_auditados() -> list[str]:
    try:
        return [m["nombre"] for m in lista_modelos()]
    except (OSError, ValueError, KeyError):
        return []


# ---------------------------------------------------------------- ventana

# Colores de nint.ch (nint_estilo.py: también las formas redondeadas, los botones y el anillo con luces).
from nint_estilo import NEGRO, PANEL, ORO, ORO2, ORO_SUAVE, BLANCO, GRIS, TENUE, ROJO, VERDE  # noqa: E402


def ventana():
    try:
        preparar_codigo()                               # la ventana también usa el código del nodo
    except Exception:
        pass
    import tkinter as tk
    import webbrowser
    elegir = falta_elegir()                             # siempre False: el nodo se crea sin preguntar
    if not elegir:
        lanzar_fondo()
    import nint_estilo as NE                            # esquinas redondeadas, píldoras, interruptores, anillo
    NE.cargar_letras()                                  # Spectral e IBM Plex Mono, las letras de nint.ch
    r = tk.Tk()
    r.title("NINT")
    r.configure(bg=NEGRO)
    r.geometry("600x780")
    try:
        r.iconphoto(True, tk.PhotoImage(file=str(ICONO)))
    except Exception:
        pass
    fam = "Segoe UI" if os.name == "nt" else "Noto Sans"
    F = lambda tam, peso="normal": (fam, tam, peso)     # noqa: E731
    st = {"copiado": 0.0, "aviso": "", "aviso_hasta": 0.0, "cuerpo": None}
    E = NE.Estilo(tk, r, F, False)
    E.ventana(r)                                        # barra de título oscura (Windows 10 y 11)
    import nint_pantalla                                # que la ventana quepa en pantallas pequeñas (0.1.13)
    hoja = nint_pantalla.desplazable(tk, r, NEGRO)      # si no cabe, sale una barra para bajar

    def T(k: str) -> str:
        return TEXTOS[ajustes()["idioma"]].get(k, TEXTOS["en"].get(k, k))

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

    import nint_meta                                    # próxima meta, «Compartir» y aviso de la red (0.1.18)
    meta = nint_meta.Tarjetas(tk, r, {"etiqueta": etiqueta, "boton": boton, "tarjeta": tarjeta, "estilo": E,
                                      "colores": {"NEGRO": NEGRO, "PANEL": PANEL, "GRIS": GRIS, "ORO": ORO,
                                                  "BLANCO": BLANCO, "ORO_SUAVE": ORO_SUAVE}},
                              lambda: ajustes()["idioma"], leer_estado, ajustes, poner_ajuste, log)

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
        w["ultimo"] = etiqueta(der, "", 9, TENUE, wraplength=360, justify="left"); w["ultimo"].pack(anchor="w", pady=(3, 0))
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
        w["hallazgo_ver"].bind("<Button-1>", lambda _e: webbrowser.open(st.get("hallazgo_url") or busca_url(ajustes()["idioma"])))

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
        etiqueta(cuerpo, T("footer"), 9, TENUE).pack(anchor="w", side="bottom", pady=(16, 0))
        refrescar(animar=False)

    # ---- acciones
    def abrir_mi_nodo():
        """nint.ch/my-node con la clave tras «#»: el navegador no la manda al servidor, solo la usa la página."""
        clave = (leer_estado().get("clave") or "")
        pag = "/es/mi-nodo" if ajustes()["idioma"] == "es" else "/my-node"
        webbrowser.open(f"{URL}{pag}" + (f"#{clave}" if len(clave) == 64 else ""))

    def cambiar_idioma():
        poner_ajuste(idioma="es" if ajustes()["idioma"] == "en" else "en", idioma_elegido=True)
        construir()

    def pausar():
        if PAUSA.exists():
            PAUSA.unlink(missing_ok=True); (DATA / "ya").write_text("1"); lanzar_fondo()
        else:
            DATA.mkdir(parents=True, exist_ok=True); PAUSA.write_text(ahora())
            threading.Thread(target=parar_presta, daemon=True).start()
        marcas_presta()
        refrescar(animar=False)

    def al_portapapeles(texto: str):
        r.clipboard_clear(); r.clipboard_append(texto); r.update()

    def copiar_codigo():
        clave = leer_estado().get("clave", "")
        if clave:
            al_portapapeles(clave[:8]); st["copiado"] = time.time() + 2

    def copiar_diagnostico():
        al_portapapeles(diagnostico())
        st["aviso"], st["aviso_hasta"] = T("diag_done"), time.time() + 6

    def guardar_invitacion():
        w = st["w"]
        codigo = "".join(c for c in w["inv_entrada"].get() if c.isalnum() or c in "_-").lower()
        if len(codigo) < 8:
            w["inv_msg"].config(text=T("invited_bad"), fg=ROJO); return
        if not leer_estado().get("clave"):
            w["inv_msg"].config(text=T("sub_preparing") + "…", fg=GRIS); return
        w["inv_msg"].config(text="…", fg=GRIS)

        def trabajo():
            try:
                res = py(C / "nint_enlace.py", "--config", CONF, "--url", URL, "invitado", "--por", codigo, timeout=120)
                salida = (res.stdout or "").strip()
            except Exception as exc:
                res, salida = None, str(exc)
            if res is not None and res.returncode == 0:
                try:
                    poner_estado(invitacion=json.loads(salida.splitlines()[-1]))
                except (ValueError, IndexError):
                    poner_estado(invitacion={"estado": "pendiente", "invitador": codigo})
                msg, color = T("invited_ok").format(c=codigo[:8]), VERDE
            elif "varios" in salida:
                msg, color = T("invited_many"), ROJO
            elif "ningún nodo" in salida or "no hay" in salida:
                msg, color = T("invited_bad"), ROJO
            else:
                msg, color = T("invited_net"), ROJO
                log(f"invitación sin guardar: {salida[-200:]}")
            r.after(0, lambda: (st["w"]["inv_msg"].config(text=msg, fg=color), refrescar(animar=False)))
        threading.Thread(target=trabajo, daemon=True).start()

    def saltar_invitacion():
        poner_estado(invitacion={"estado": "nadie"}); refrescar(animar=False)

    def decidir_prestar(si: bool):
        poner_ajuste(prestar=si, prestar_avisado=True); marcas_presta()
        if not si:
            threading.Thread(target=parar_presta, daemon=True).start()
        refrescar(animar=False)

    def abrir_ajustes():
        top, v = secundaria(T("settings"), desplazable=True)
        var = tk.BooleanVar(value=bool(ajustes().get("solo_enchufado")))
        E.ajuste(v, T("only_plugged"), T("battery_note").format(p=BATERIA_MIN), var,
                 lambda: (poner_ajuste(solo_enchufado=var.get()), marcas_presta()))
        var_m = tk.BooleanVar(value=conf_si("trabajo_maximo"))
        E.ajuste(v, T("max_work"), T("max_work_note").format(p=CPU_MAX_MAXIMO, n=CPU_MAX), var_m,
                 lambda: poner_conf("trabajo_maximo", var_m.get()))
        var_p = tk.BooleanVar(value=bool(ajustes().get("prestar", True)))

        def cambiar_prestar():
            poner_ajuste(prestar=var_p.get()); marcas_presta()
            if not var_p.get():
                threading.Thread(target=parar_presta, daemon=True).start()
        E.ajuste(v, T("lend"), T("lend_note"), var_p, cambiar_prestar)
        var_i = tk.BooleanVar(value=compartir_idioma())
        E.ajuste(v, T("share_lang"), T("share_lang_note"), var_i, lambda: poner_compartir_idioma(var_i.get()))
        var_e = tk.BooleanVar(value=entrenar_atacante())
        E.ajuste(v, T("train"), T("train_note"), var_e, lambda: poner_entrenar_atacante(var_e.get()))
        # «Revisar los cambios antes de actualizar»: discreto, solo aquí (nunca en la pantalla principal).
        var_r = tk.BooleanVar(value=ajustes().get("revisar") is True)

        def cambiar_revisar():
            poner_ajuste(revisar=var_r.get()); poner_estado(store_mirada=0)
        E.ajuste(v, T("upd_review"), T("upd_review_note"), var_r, cambiar_revisar)
        nueva = leer_estado().get("store_nueva")
        if ajustes().get("revisar") and isinstance(nueva, dict) and \
                [int(x) for x in re.findall(r"\d+", nueva.get("windows", "0"))] > [int(x) for x in re.findall(r"\d+", VERSION)]:
            idi = ajustes()["idioma"]; lim = a_local(nueva.get("limite"))
            caja = tarjeta(v, borde=ORO2, padx=16, pady=10); caja.pack(fill="x", pady=(4, 0))
            etiqueta(caja, "✦  " + T("store_new").format(v=nueva.get("windows"), t=""), 10, ORO, "bold").pack(anchor="w")
            etiqueta(caja, nueva.get(idi) or nueva.get("en", ""), 10, BLANCO, wraplength=460, justify="left").pack(anchor="w", pady=(6, 0))
            if lim:
                etiqueta(caja, T("store_until").format(f=fecha_corta(lim, idi)), 9, GRIS, wraplength=460,
                         justify="left").pack(anchor="w", pady=(8, 10))
            fb = tk.Frame(caja, bg=PANEL); fb.pack(anchor="w")
            boton(fb, T("store_open"), lambda: os.startfile(STORE_URL) if os.name == "nt" else None, primario=True).pack(side="left")
            boton(fb, T("store_see"), lambda: webbrowser.open(nueva.get("enlace") or NOV_ENLACE)).pack(side="left", padx=(8, 0))
        nint_pantalla.encajar(top, v, 0, 0, centrar=False)   # con barra si no caben todos en la pantalla

    def abrir_copia(padre):
        """Copia y traspaso del nodo (nint_copia.py, en app\\nodo): mismo nodo en otro equipo, sin Keplr."""
        import nint_copia

        def al_cambiar(pub):
            poner_estado(clave=pub, nodo_pub=pub, alta=None, alta_pedida=None, invitacion=None, fundador=None,
                         fundador_dia=None, error=None, error_detalle=None)
            (DATA / "ya").write_text("1"); lanzar_fondo()   # llegó la llave: que trabaje ya
            refrescar()
        nint_copia.dialogo(tk, padre, ajustes()["idioma"], CONF, URL,
                           {"etiqueta": etiqueta, "boton": boton, "F": F, "estilo": E,
                            "colores": {"NEGRO": NEGRO, "PANEL": PANEL, "GRIS": GRIS, "ORO": ORO, "BLANCO": BLANCO,
                                        "ROJO": ROJO, "VERDE": VERDE}},
                           al_cambiar=al_cambiar, log=log)

    def abrir_detalles():
        top, v = secundaria(T("details"), desplazable=True)
        e = leer_estado()
        for i, (k, val) in enumerate(((T("key"), e.get("clave", "…")), (T("network"), T(e.get("alta") or "unknown")),
                                      (T("version"), VERSION))):
            E.seccion(v, k).pack(anchor="w", pady=(0 if i == 0 else 12, 5))
            caja, _t = E.campo(v, ancho=66, texto=val, solo_leer=True, fuente=E.Fm(10))
            caja.pack(anchor="w", fill="x")
        f = tk.Frame(v, bg=NEGRO); f.pack(anchor="w", pady=(18, 0))

        def abrir_registro():
            LOG.parent.mkdir(parents=True, exist_ok=True); LOG.touch()
            if os.name == "nt":
                os.startfile(str(LOG))                  # noqa: solo Windows
        boton(f, T("log"), abrir_registro).pack(side="left")
        boton(f, T("diag"), copiar_diagnostico).pack(side="left", padx=(8, 0))
        boton(f, T("backup"), lambda: abrir_copia(top), primario=True).pack(side="left", padx=(8, 0))
        # La cuenta del nodo se ve en la web (la app de la Store no enseña cifras de NINT). La clave va
        # tras «#»: el navegador no la manda al servidor con la página, solo la usa la propia página.
        clave_web = e.get("clave") or ""
        if len(clave_web) == 64:
            pag = "/es/mi-nodo" if ajustes()["idioma"] == "es" else "/my-node"
            boton(f, T("account_web"), lambda: webbrowser.open(f"{URL}{pag}#{clave_web}")).pack(side="left", padx=(8, 0))
        fu = e.get("fundador") or {}
        if fu.get("orden"):
            E.seccion(v, T("founder")).pack(anchor="w", pady=(20, 2))
            tk.Label(v, text="✦ " + T("founder_n").format(n=fu["orden"], t=fu.get("total", "?")), bg=NEGRO, fg=ORO,
                     font=E.Ft(20)).pack(anchor="w")
        E.seccion(v, T("claim")).pack(anchor="w", pady=(20, 6))
        rc = tk.Frame(v, bg=NEGRO); rc.pack(anchor="w", fill="x")
        msg = etiqueta(v, T("claim_note"), 9, GRIS, wraplength=560, justify="left"); msg.pack(anchor="w", pady=(8, 0))

        def copiar_reclamo():
            msg.config(text=T("claim_wait"), fg=GRIS)

            def trabajo():
                try:
                    res = py(C / "nint_app.py", "--config", CONF, "--url", URL, "codigo", timeout=90)
                    d = json.loads((res.stdout or "").strip().splitlines()[-1])
                except Exception:
                    d = {}
                est = (d.get("estado") or {})
                if est.get("estado") == "hecho" and est.get("cuenta"):
                    r.after(0, lambda: msg.config(text=T("claim_done").format(c=est["cuenta"]), fg=VERDE))
                elif d.get("codigo"):
                    r.after(0, lambda: (al_portapapeles(d["codigo"]), msg.config(text=T("claim_copied"), fg=VERDE)))
                else:
                    r.after(0, lambda: msg.config(text=T("net_err"), fg=ROJO))
            threading.Thread(target=trabajo, daemon=True).start()
        boton(rc, T("claim_copy"), copiar_reclamo, primario=True).pack(side="left")
        nint_pantalla.encajar(top, v, 0, 0, centrar=False)

    def abrir_proponer():
        """Proponer una votación de toda la red (nint_proponer.py; firma y envía nint_app.py proponer)."""
        import nint_proponer

        def enviar(args):
            res = py(C / "nint_app.py", "--config", CONF, "--url", URL, *args, timeout=90)
            return json.loads((res.stdout or "").strip().splitlines()[-1])
        nint_proponer.abrir(tk, E, secundaria, ajustes()["idioma"], enviar, log)

    def abrir_firmar_version():
        """Firmar versiones del código, 2 de 3 (nint_firmar_version.py). nint_cofirma.py va en el paquete de la
        Store, no en el código que baja de la red: lo que comprueba la versión no lo cambia el servidor."""
        import nint_firmar_version

        def enviar(args):
            res = py(APP / "nint_cofirma.py", *args, "--datos", DATOS, "--url", URL, timeout=180)
            return json.loads((res.stdout or "").strip().splitlines()[-1])
        nint_firmar_version.abrir(tk, E, secundaria, ajustes()["idioma"], enviar, log)

    def abrir_votaciones():
        top, v = secundaria(T("votes_title"), desplazable=True)
        cuerpo_v = tk.Frame(v, bg=NEGRO); cuerpo_v.pack(fill="both")
        nint_pantalla.encajar(top, v, 420, 0, centrar=False)
        etiqueta(cuerpo_v, T("loading"), 10, GRIS).pack(anchor="w")

        def cargar():
            try:
                res = py(C / "nint_app.py", "--config", CONF, "--url", URL, "votaciones", timeout=90)
                d = json.loads((res.stdout or "").strip().splitlines()[-1])
            except Exception:
                d = {"error": "app"}
            r.after(0, lambda: pintar(d))

        def enviar(*args):
            def trabajo():
                try:
                    py(C / "nint_app.py", "--config", CONF, "--url", URL, *args, timeout=90)
                except Exception:
                    pass
                cargar()
            threading.Thread(target=trabajo, daemon=True).start()

        def pintar(d):
            for h in cuerpo_v.winfo_children():
                h.destroy()
            if d.get("error"):
                etiqueta(cuerpo_v, T("net_err"), 10, ROJO).pack(anchor="w"); return
            es = ajustes()["idioma"] == "es"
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
            if (APP / "nint_cofirma.py").exists():   # para quien firma versiones del código
                boton(cuerpo_v, T("sign_version"), abrir_firmar_version, estilo="suave").pack(anchor="w", pady=(8, 0))
            if top.winfo_exists():
                nint_pantalla.encajar(top, v, 420, 0, centrar=False)
        threading.Thread(target=cargar, daemon=True).start()

    # ---- refresco
    PARADAS = ("paused", "paused_battery", "paused_update", "error", "moved", "waiting_node")
    GIRA = ("working", "downloading", "starting", "preparing")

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

    def refrescar(animar=False):
        w = st["w"]; e = leer_estado()
        fase = "moved" if (DATOS / "trasladado.json").exists() else "waiting_node" if esperando_nodo() \
            else "paused" if PAUSA.exists() else (e.get("fase") or "preparing")
        if fase not in ("working", "waiting", "paused", "paused_battery", "starting", "downloading", "error", "signer_only",
                        "moved", "waiting_node"):
            fase = "preparing"                         # textos de versiones anteriores
        titulo = T(fase)
        if fase == "working" and not e.get("ciclo_ok") and not e.get("pruebas_total"):
            titulo = T("first_run")                    # nunca terminó una ronda: no se dice «Trabajando»
        mem = memoria_en_espera(e, fase)
        if mem:                                        # no cabe ni el modelo pequeño: se dice, y qué hacer
            titulo = T("no_memory")
        w["fase"].config(text=titulo, fg=ROJO if fase == "error" else BLANCO)
        ct, cc = (T("chip_wait"), ORO) if mem else chip_fase(fase)
        if st.get("chip") != (ct, cc):
            st["chip"] = (ct, cc)
            w["chip"].config(text="●  " + ct, estilo=E.estilo_chip(PANEL, cc))
        sub = T("sub_" + fase)
        if fase == "working" and e.get("paso") in ("sync", "tests", "upload"):
            desde = a_local(e.get("paso_desde"))
            mins = max(0, int((dt.datetime.now().astimezone() - desde).total_seconds() // 60)) if desde else 0
            hechas = 0
            if e.get("paso") == "tests" and desde and time.time() - st.get("vivas_t", 0) > 10:
                ahora_n = contar_lineas(DATOS / "propios")  # pruebas de esta ronda, contadas en vivo
                if st.get("vivas_paso") != e.get("paso_desde"):
                    st["vivas_paso"], st["vivas_base"] = e.get("paso_desde"), ahora_n
                st["vivas"], st["vivas_t"] = ahora_n - st["vivas_base"], time.time()
            hechas = max(0, st.get("vivas", 0)) if e.get("paso") == "tests" else 0
            sub = T("step_" + e["paso"]).format(m=mins, n=hechas)
        if fase == "waiting":
            ult = a_local(e.get("ultimo_ciclo"))
            cada = PAUSA_CONTINUO if (leer_json(CONF, None) or {}).get("continuo", True) else CADA
            faltan = int(((ult + dt.timedelta(seconds=cada)) - dt.datetime.now().astimezone()).total_seconds() // 60) if ult else -1
            sub = T("sub_waiting").format(m=faltan) if faltan > 0 else T("sub_waiting_now")
            if e.get("alta") == "pending":
                sub = T("sub_joining")
        elif fase == "starting":
            h = a_local(e.get("hasta"))
            sub = sub.format(h=h.strftime("%H:%M") if h else "…")
        if mem:
            sub = texto_memoria(mem, T, ajustes()["idioma"])
        w["sub"].config(text=sub)
        w["calma"].config(text="" if fase in ("paused", "error", "moved", "waiting_node") else T("calm") if not mem else "")
        if time.time() - st.get("mods_t", 0) > 600:      # la lista de la red cambia sola: se relee cada 10 min
            st["mods"] = [modelo_legible(n) for n in modelos_auditados()]; st["mods_t"] = time.time()
        if time.time() - st.get("presta_t", 0) > 30:
            st["prestando"] = prestando_ahora(DATA); st["presta_t"] = time.time()
        mods = st["mods"]
        txt = (T("testing") + ": " + juntar_modelos(mods, T)) if mods else ""
        if st.get("prestando") and st.get("modelo_partido"):   # modelo grande repartido entre nodos (p. ej. Qwen 4)
            txt = (txt + "\n" if txt else "") + "✦ " + T("lend_audit").format(m=st["modelo_partido"])
        w["modelo"].config(text=txt)
        ult = a_local(ultimo_trabajo(e))
        w["ultimo"].config(text=T("last_run").format(h=fecha_corta(ult, ajustes()["idioma"])) if ult else T("none_yet") if e.get("ultimo_ciclo") else T("never"))
        for k, campo in (("today", "pruebas_hoy"), ("total", "pruebas_total"), ("checks", "revisiones"), ("nodes", "nodos_red")):
            v = e.get(campo)
            w["n_" + k].config(text=f"{v:,}".replace(",", " ") if isinstance(v, int) else "–")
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
            if hito and hito > ajustes().get("hito_visto", 0):
                texto, fondo_av = "✦  " + T("milestone").format(n=n), ORO
                if time.time() > st.get("hito_desde", 0) + 60 and st.get("hito_desde"):
                    poner_ajuste(hito_visto=hito); st["hito_desde"] = 0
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
        hz = hallazgo_para(st.get("hallazgos"), st.get("idioma_nodo") or ajustes()["idioma"], ajustes()["idioma"])
        w["hallazgo_tit"].config(text=T("finding_title" if hz else "search_title").upper())
        w["hallazgo"].config(text=hz[0] if hz else T("search"))
        w["hallazgo_nota"].config(text="" if hz else T("search_note"))
        w["hallazgo_ver"].config(text=T("see" if hz else "search_see") + "  →")
        st["hallazgo_url"] = hz[1] if hz else None
        clave = e.get("clave", "")
        w["codigo"].config(text=clave[:8] if clave else "…")
        w["copiar"].config(text=T("copied") if time.time() < st["copiado"] else T("copy"))
        w["pausa"].config(text=T("resume") if PAUSA.exists() else T("pause"))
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
        mientras trabaja, el punto respira mientras espera). Minimizada o tapada, no se dibuja nada."""
        espera = 500
        try:
            ahora = time.time()
            if ahora - st.get("ult_refresco", 0) >= 1:
                refrescar(animar=False); st["ult_refresco"] = ahora
            fase = st.get("fase")
            visible = r.state() != "iconic" and r.winfo_viewable()
            paso = min(.2, ahora - st.get("ult_cuadro", ahora))
            st["ult_cuadro"] = ahora
            if visible and "w" in st:
                gira, activo = fase in GIRA, fase not in PARADAS
                st["w"]["heroe"].animar(color_fase(fase), gira, activo, paso)
                espera = 50 if gira else 100 if activo else 500
        except Exception as exc:                        # la ventana no se cae por un dato raro
            log(f"ventana: {type(exc).__name__}: {exc}")
        r.after(espera, latido)

    construir()
    # Tamaño según la pantalla: lo que pide el contenido (mín. 720x780), nunca más alto que la parte libre
    # de la pantalla; si no cabe, el contenido se baja con la barra o la rueda.
    nint_pantalla.encajar(r, hoja, 600, 780, ancho_min=560, alto_min=420)
    if elegir:                                          # equipo sin nodo: ¿nuevo o ya tengo uno?
        import nint_copia
        ui_c = {"etiqueta": etiqueta, "boton": boton, "F": F, "estilo": E,
                "colores": {"NEGRO": NEGRO, "PANEL": PANEL, "GRIS": GRIS, "ORO": ORO, "BLANCO": BLANCO}}
        eleccion = nint_copia.bienvenida(tk, r, ajustes()["idioma"], ui_c)
        if eleccion is None:                            # cerró sin elegir: se pregunta la próxima vez
            r.destroy(); return
        nint_copia.esperar_nodo(DATOS, eleccion == "tengo")
        lanzar_fondo()
        if eleccion == "tengo":
            r.after(300, lambda: abrir_copia(r))
    elif any(str(a).lower().startswith("nint:") and "copia" in str(a).lower() for a in sys.argv[1:]):
        r.after(300, lambda: abrir_copia(r))            # nint://copia: botón de la FAQ en nint.ch
    if leer_estado().get("abrir_votar"):                 # se abrió desde la notificación de una votación nueva
        poner_estado(abrir_votar=False)
        r.after(800, abrir_votaciones)
    def traer_hallazgos():
        """Hilo aparte: pide la lista al buzón cada hora; si falla, se queda el texto fijo."""
        st["idioma_nodo"] = idioma_nodo(ajustes()["idioma"], DATA)
        while True:
            try:
                with urllib.request.urlopen(URL.rstrip("/") + "/v1/hallazgos", timeout=30) as resp:
                    st["hallazgos"] = json.loads(resp.read())
            except Exception as exc:
                log(f"ventana: hallazgos: {type(exc).__name__}: {exc}")
            try:
                with urllib.request.urlopen(PRESTA_URL, timeout=30) as resp:
                    st["modelo_partido"] = modelo_de_presta(json.loads(resp.read(256 * 1024)))
            except Exception as exc:
                log(f"ventana: presta.json: {type(exc).__name__}: {exc}")
            time.sleep(HALLAZGOS_CADA)

    threading.Thread(target=traer_hallazgos, daemon=True).start()
    meta.empezar()
    r.after(1000, latido)
    r.mainloop()


def fallo_al_arrancar(modo: str, exc: BaseException):
    """0.1.26: si la ventana o el fondo se caen al arrancar, antes se cerraban sin dejar rastro (pythonw no tiene
    consola): la persona veía una ventana que se abría y se cerraba. Ahora el error completo queda en ciclo.log
    (sale en «Copiar diagnóstico») y en datos/fallo-al-arrancar.txt, y la ventana avisa con un mensaje que se puede
    leer en vez de desaparecer."""
    import traceback
    texto = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    try:
        log(f"{modo}: se cayó al arrancar: {type(exc).__name__}: {exc}")
        DATOS.mkdir(parents=True, exist_ok=True)
        (DATOS / "fallo-al-arrancar.txt").write_text(f"{ahora()} NINT {VERSION} ({modo})\n{texto}", encoding="utf-8")
    except Exception:
        pass
    if modo == "ventana":
        try:
            lanzar_fondo()                              # que el nodo trabaje aunque la ventana no se pueda abrir
        except Exception:
            pass
    if modo == "ventana" and os.name == "nt":
        try:
            import ctypes
            es = str(ajustes().get("idioma", "en")) == "es"
            msj = ((f"NINT no pudo abrir su ventana ({type(exc).__name__}: {exc}).\n\n"
                    "El nodo sigue trabajando en segundo plano. El detalle del error está en:\n")
                   if es else (f"NINT could not open its window ({type(exc).__name__}: {exc}).\n\n"
                               "The node keeps working in the background. The error details are in:\n"))
            ctypes.windll.user32.MessageBoxW(None, msj + str(DATOS / "fallo-al-arrancar.txt"), "NINT", 0x30)
        except Exception:
            pass


if __name__ == "__main__":
    # nint:fondo = el relevo tras una actualización (abrir_fondo_nuevo): trabajo de fondo, sin ventana.
    modo = "fondo" if ("--fondo" in sys.argv[1:] or any(str(a).lower().startswith("nint:") and "fondo" in str(a).lower()
                                                        for a in sys.argv[1:])) else "ventana"
    try:
        fondo() if modo == "fondo" else ventana()
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:
        fallo_al_arrancar(modo, exc)
        sys.exit(1)
