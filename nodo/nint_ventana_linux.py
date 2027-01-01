"""Capa Linux de la ventana de NINT (nint_ventana.py): la misma ventana que en Mac, para el nodo de Linux.

El trabajo lo sigue haciendo ciclo-nodo.sh cada 20 minutos (systemd de usuario o cron, lo deja instalar-nodo.sh);
esta ventana solo lee lo que deja (datos/) y escribe ficheros que ciclo-nodo.sh, nint_presta.py y nint_entrena.py
ya entienden: «pausa», «solo-enchufado» y «no-prestar» en la carpeta del nodo. Cerrar la ventana no para el nodo.

Vive en la misma carpeta que el resto del nodo (~/.local/share/nint-nodo) y llega con la lista firmada de NINT,
igual que nint_nodo.py: se actualiza sola con el ciclo y, si cambia mientras está abierta, se vuelve a abrir.

Uso:
  venv/bin/python nint_ventana_linux.py              abre la ventana
  venv/bin/python nint_ventana_linux.py instalar     pone «NINT» en el menú de aplicaciones (y su icono)
  venv/bin/python nint_ventana_linux.py quitar       lo quita del menú
  NINT_DATOS=carpeta  para probar con otra carpeta (no toca systemd ni el menú)
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

R = Path(__file__).resolve().parent                     # carpeta del nodo: código, nodo.json y datos/
sys.path.insert(0, str(R))

PLATAFORMA = "linux"
MOSTRAR_NINT = True
DATA = Path(os.environ.get("NINT_DATOS") or R)
C, CONF = DATA, DATA / "nodo.json"
DATOS = DATA / "datos"
DIR_NODO = DATA                                         # nodo.json: su "idioma" elige el idioma de los hallazgos
ESTADO, AJUSTES = DATA / "estado-app.json", DATA / "ajustes.json"
PAUSA, SOLO_ENCHUFADO, NO_PRESTAR = DATA / "pausa", DATA / "solo-enchufado", DATA / "no-prestar"
PUEDE_PRESTAR = True
LOG = DATOS / "ciclo.log"
PY = str(DATA / "venv" / "bin" / "python") if (DATA / "venv" / "bin" / "python").exists() else sys.executable
URL = next((p.read_text().strip() for p in (DATA / "url",) if p.exists()), "https://nint.ch")
BATERIA_MIN = 40                                        # como ciclo-nodo.sh y nint_presta.py
CADA = 20 * 60
PRUEBA = bool(os.environ.get("NINT_DATOS"))
PLAZO_DIAS = 14
XDG_DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
ICONO = DATOS / "icono-nint.png"
ESCRITORIO = XDG_DATA / "applications" / "nint.desktop"
UNIDAD = "nint-nodo-red"                                # systemd de usuario (instalar-nodo.sh)

# Textos que en Linux no son los del Mac (allí la app va a la Papelera).
TEXTOS = {
    "en": {"uninstall_q": "Uninstall the NINT node? The background work stops and NINT leaves the applications menu. "
                          "The node key and its data can be kept (to reinstall and keep what is pending) or deleted too. "
                          "Ollama stays installed (it is a separate program)."},
    "es": {"uninstall_q": "¿Desinstalar el nodo NINT? Se para el trabajo en segundo plano y NINT sale del menú de aplicaciones. "
                          "La clave del nodo y sus datos se pueden conservar (para reinstalar y seguir cobrando lo pendiente) o borrar también. "
                          "Ollama sigue instalado (es un programa aparte)."},
}


def _serie() -> str:
    try:
        return (DATOS / "codigo-serie").read_text().strip()[:12] or "dev"
    except OSError:
        return "dev"


VERSION = f"Linux {_serie()}"


def log(t: str):
    try:
        DATOS.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {t}\n")
    except OSError:
        pass


def leer_json(p: Path, defecto):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def escribir_json(p: Path, d):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(d, indent=1), encoding="utf-8"); tmp.replace(p)


# ---------------------------------------------------------------- ajustes e idioma

def idioma_sistema() -> str:
    """«es» si el idioma del escritorio (LANGUAGE, LC_ALL, LC_MESSAGES, LANG) es español; si no, «en»."""
    pistas = []
    for v in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        pistas += [x.lower() for x in (os.environ.get(v) or "").split(":") if x]
    return "es" if any(p[:2] == "es" and (len(p) == 2 or p[2] in "-_.@") for p in pistas) else "en"


def ajustes() -> dict:
    a = {"idioma": None, "hito_visto": 0}
    a.update(leer_json(AJUSTES, {}))
    if a.get("idioma") not in ("es", "en"):
        a["idioma"] = idioma_sistema()
    a["solo_enchufado"] = SOLO_ENCHUFADO.exists()
    a["prestar"] = not NO_PRESTAR.exists()
    try:
        import nint_novedades as NOV
        a["revisar"] = (DATOS / NOV.REVISAR).exists()
    except Exception:
        pass
    return a


def poner_ajuste(**k):
    if "solo_enchufado" in k:
        if k.pop("solo_enchufado"):
            SOLO_ENCHUFADO.touch()
        else:
            SOLO_ENCHUFADO.unlink(missing_ok=True)
    if "prestar" in k:
        if k.pop("prestar"):
            NO_PRESTAR.unlink(missing_ok=True)
        else:
            NO_PRESTAR.touch()
            try:                                        # si estaba prestando, se para ya
                _py("nint_presta.py", "parar", timeout=60, sin_url=True)
            except Exception:
                pass
    if "revisar" in k:
        si = bool(k.pop("revisar"))
        try:
            import nint_novedades as NOV
            NOV.poner_revisar(DATOS, si)
            log(f"revisar los cambios antes de actualizar: {'sí' if si else 'no'}")
        except Exception as exc:
            log(f"ventana: revisar: {exc}")
    if k:
        a = leer_json(AJUSTES, {}); a.update(k); escribir_json(AJUSTES, a)


def actualizacion() -> dict:
    import nint_novedades as NOV
    return NOV.estado(DATOS, C, ajustes()["idioma"])


def aceptar_actualizacion():
    import nint_novedades as NOV
    log(f"actualización aceptada desde la ventana: {NOV.aceptar(DATOS)}")
    ciclo_ya()


# ---------------------------------------------------------------- pausa y ciclo

def _systemd() -> bool:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user" / f"{UNIDAD}.timer"
    return cfg.exists() and shutil.which("systemctl") is not None


def ciclo_ya():
    """Que el ciclo corra ahora, sin esperar a los 20 minutos (en segundo plano y a baja prioridad)."""
    if PRUEBA or _ciclo_en_marcha():
        return
    if _systemd() and subprocess.run(["systemctl", "--user", "start", "--no-block", f"{UNIDAD}.service"],
                                     capture_output=True, timeout=15).returncode == 0:
        return
    subprocess.Popen(["nice", "-n", "10", "/bin/bash", str(DATA / "ciclo-nodo.sh")], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def pausado() -> bool:
    return PAUSA.exists()


def alternar_pausa():
    if PAUSA.exists():
        PAUSA.unlink(missing_ok=True)
        log("ventana: nodo reanudado")
        ciclo_ya()
    else:
        PAUSA.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        log("ventana: nodo en pausa")
        try:                                            # si estaba prestando memoria, se para ya
            _py("nint_presta.py", "parar", timeout=60, sin_url=True)
        except Exception:
            pass


# ---------------------------------------------------------------- programas del nodo

def _py(programa: str, *args, timeout=120, sin_url=False) -> subprocess.CompletedProcess:
    base = [PY, str(C / programa), "--config", str(CONF)] + ([] if sin_url else ["--url", URL])
    return subprocess.run(base + list(map(str, args)), cwd=str(DATA), capture_output=True, text=True, timeout=timeout)


def enlace(*args, timeout=120):
    return _py("nint_enlace.py", *args, timeout=timeout)


def app(*args, timeout=120):
    return _py("nint_app.py", *args, timeout=timeout)


def ram_gb() -> int:
    try:
        kb = int(re.search(r"MemTotal:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1))
        return round(kb / 1024 ** 2)
    except Exception:
        return 0


def modelos() -> list:
    """Modelos que este equipo prueba: los de la red que caben en su memoria."""
    ms = leer_json(C / "modelos.json", {}).get("modelos") or []
    gb = ram_gb()
    return [m["nombre"] for m in ms if gb >= float(m.get("min_ram_gb") or 0)]


# ---------------------------------------------------------------- estado

RED_DESDE = "2026-12-17T15:00:00Z"                      # arranque de la red definitiva: los contadores empiezan aquí
_HORA = re.compile(rb'"hora": ?"([0-9T:Z-]+)"')


def _contar(carpeta: Path, patron: str = "*.jsonl", desde: str = RED_DESDE) -> int:
    """Filas de los *.jsonl por día hechas en la red actual (como la ventana del Mac)."""
    n, dia = 0, desde[:10]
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


def _bateria() -> tuple[bool, int | None]:
    """(con batería, %), como lo mira ciclo-nodo.sh en /sys/class/power_supply."""
    for p in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        try:
            return (p / "status").read_text().strip() == "Discharging", int((p / "capacity").read_text())
        except (OSError, ValueError):
            continue
    return False, None


def _ciclo_en_marcha() -> bool:
    try:
        return subprocess.run(["pgrep", "-f", str(DATA / "ciclo-nodo.sh")], capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


def _cola(p: Path, n: int = 40) -> list[str]:
    try:
        with p.open("rb") as f:
            f.seek(0, 2); f.seek(max(0, f.tell() - 16384))
            return f.read().decode("utf-8", "replace").splitlines()[-n:]
    except OSError:
        return []


_cache = {"t": 0.0, "d": {}}


def leer_estado() -> dict:
    if time.time() - _cache["t"] < 3:
        return _cache["d"]
    e = leer_json(ESTADO, {})
    hoy = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    cola = _cola(LOG, 40)
    ultimo = None
    for l in reversed(cola):                            # la última línea con hora del registro del ciclo
        m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) ", l)
        if m and " ventana:" not in l:
            ultimo = m.group(1); break
    en_bat, pct = _bateria()
    if not (DATOS / "clave.pem").exists() and (DATOS / "esperando-nodo").exists():
        fase = "waiting_node"
    elif not CONF.exists() or not e.get("clave"):
        fase = "preparing"
    elif (DATOS / "pausa-actualizacion").exists():
        fase = "paused_update"
    elif en_bat and (SOLO_ENCHUFADO.exists() or (pct is not None and pct < BATERIA_MIN)):
        fase = "paused_battery"
    elif _ciclo_en_marcha():
        # «Descargando» solo si no puede trabajar hasta que llegue (nint_nodo.marcar_bajada); si trabaja a la vez, «Trabajando»
        fase = "downloading" if leer_json(DATOS / "bajando.json", {}).get("espera") is True else "working"
    elif any("sin conexión con el buzón" in l for l in cola[-6:]) and e.get("alta") == "offline":
        fase, e["error"] = "error", "network"
    else:
        fase = "waiting"
    pares = leer_json(DATOS / "pares.json", {})
    red = e.get("red_nodos")
    if not isinstance(red, int):
        red = (len(pares) + (1 if e.get("alta") == "approved" else 0)) if pares or e.get("alta") == "approved" else None
    d = dict(e, fase=fase, ultimo_ciclo=ultimo,
             pruebas_hoy=_contar(DATOS / "propios", f"{hoy}.jsonl"), pruebas_total=_contar(DATOS / "propios"),
             revisiones=_contar(DATOS / "verificaciones"), nodos_red=red,
             fundador=leer_json(DATA / "fundador.json", {}) or e.get("fundador"))
    _cache.update(t=time.time(), d=d)
    return d


def poner_estado(**k):
    e = leer_json(ESTADO, {}); e.update(k); escribir_json(ESTADO, e); _cache["t"] = 0


# ---------------------------------------------------------------- lo que se pide a la red (en un hilo)

def preguntar_red():
    import nint_ventana as V
    while True:
        try:
            e = leer_json(ESTADO, {})
            cambios = {}
            if not e.get("clave") and CONF.exists() and (DATOS / "clave.pem").exists():   # nunca la crea la ventana
                r = _py("nint_nodo.py", "clave", timeout=60, sin_url=True)
                if r.returncode == 0 and len(r.stdout.strip()) == 64:
                    cambios["clave"] = r.stdout.strip()
            if CONF.exists():
                try:
                    est = V.json_ultima(enlace("estado", timeout=60).stdout).get("estado")
                    cambios["alta"] = {"aprobada": "approved", "pendiente": "pending"}.get(est, "unknown")
                except Exception:
                    cambios["alta"] = "offline"
                if (e.get("invitacion") or {}).get("estado") not in ("hecho", "pendiente", "nadie"):
                    try:
                        r = enlace("invitado", timeout=60)
                        if r.returncode == 0:
                            cambios["invitacion"] = V.json_ultima(r.stdout)
                    except Exception:
                        pass
            clave = cambios.get("clave") or e.get("clave")
            if clave:
                try:
                    with urllib.request.urlopen(f"{URL}/v1/saldo/{clave}", timeout=30) as resp:
                        sal = json.loads(resp.read())
                    if isinstance(sal, dict) and isinstance(sal.get("recibido_unint"), int):
                        cambios["saldo"] = sal
                except Exception:
                    pass
            try:
                with urllib.request.urlopen(URL + "/v1/red", timeout=30) as resp:
                    red = json.loads(resp.read())
                n = len(red.get("nodos") or {})
                if n:
                    cambios["red_nodos"] = n
                    if isinstance(red.get("nuevos_7d"), int):
                        cambios["nodos_semana"] = red["nuevos_7d"]
            except Exception:
                pass
            if cambios:
                poner_estado(**cambios)
        except Exception as exc:
            log(f"ventana: red: {exc}")
        time.sleep(600 if leer_json(ESTADO, {}).get("clave") else 30)


def al_abrir():
    threading.Thread(target=preguntar_red, daemon=True).start()


# ---------------------------------------------------------------- detalles y ajustes

def _distro() -> str:
    try:
        return re.search(r'^PRETTY_NAME="?([^"\n]+)', Path("/etc/os-release").read_text(), re.M).group(1)
    except Exception:
        return "Linux"


def diagnostico() -> str:
    e = leer_estado()
    lineas = [f"NINT {VERSION} ({_distro()}, {os.uname().machine}, {ram_gb()} GB, motor Ollama)",
              f"fase: {e.get('fase')}  alta: {e.get('alta')}  clave: {(e.get('clave') or '')[:16]}",
              f"último ciclo: {e.get('ultimo_ciclo')}  pausa: {pausado()}  solo enchufado: {SOLO_ENCHUFADO.exists()}  "
              f"systemd: {_systemd()}",
              "--- ciclo.log"] + _cola(LOG, 40)
    return "\n".join(lineas)


def abrir_registro():
    DATOS.mkdir(parents=True, exist_ok=True); LOG.touch()
    subprocess.Popen(["xdg-open", str(LOG)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def ajustes_extra(v, ui):
    """«Desinstalar…»: para el trabajo con desinstalar.sh, conservando la llave o borrándolo todo."""
    T, boton, etiqueta, tk = ui["T"], ui["boton"], ui["etiqueta"], ui["tk"]
    f = tk.Frame(v, bg=v["bg"]); f.pack(anchor="w", pady=(16, 0))

    def preguntar():
        q = tk.Toplevel(v, bg=v["bg"], padx=20, pady=16); q.title("NINT"); q.resizable(False, False)
        etiqueta(q, T("uninstall_q"), 10, ui["colores"]["BLANCO"], wraplength=460, justify="left").pack(anchor="w")
        fb = tk.Frame(q, bg=q["bg"]); fb.pack(anchor="w", pady=(12, 0))

        def hacer(*extra):
            if PRUEBA:
                salida = "(prueba: no se desinstala nada)"
            else:
                quitar_menu()
                salida = subprocess.run(["bash", str(DATA / "desinstalar.sh"), *extra], capture_output=True, text=True,
                                        stdin=subprocess.DEVNULL).stdout.strip()
            ui["messagebox"].showinfo("NINT", salida, parent=q)
            if not PRUEBA:
                ui["raiz"].destroy()
        boton(fb, T("uninstall_keep"), lambda: hacer(), primario=True).pack(side="left")
        boton(fb, T("uninstall_all"), lambda: hacer("--all")).pack(side="left", padx=(8, 0))
        boton(fb, T("cancel"), q.destroy).pack(side="left", padx=(8, 0))
    boton(f, T("uninstall"), preguntar).pack(side="left")


# ---------------------------------------------------------------- se vuelve a abrir si el código cambió

_VIGILADOS = ("nint_ventana.py", "nint_ventana_linux.py", "nint_estilo.py", "nint_pantalla.py", "nint_meta.py")


def _huella() -> tuple:
    return tuple((R / f).stat().st_mtime if (R / f).exists() else 0 for f in _VIGILADOS)


def vigilar_codigo(cada: int = 120):
    """ciclo-nodo.sh cambia el código con mv al actualizarse; la ventana abierta seguiría con el viejo. Si cambió,
    se vuelve a abrir con el nuevo (misma orden, mismo proceso)."""
    antes = _huella()
    while True:
        time.sleep(cada)
        ahora = _huella()
        if ahora != antes and not PRUEBA:
            time.sleep(15)                              # que termine de mover todos los ficheros
            log("ventana: código nuevo, se vuelve a abrir")
            try:
                os.execv(sys.executable, [sys.executable, str(R / "nint_ventana_linux.py")])
            except OSError as exc:
                log(f"ventana: no se pudo volver a abrir: {exc}")
                antes = ahora


# ---------------------------------------------------------------- menú de aplicaciones

def hacer_icono(destino: Path = ICONO) -> Path:
    """El anillo dorado del logo con su halo, 256 px, fondo transparente."""
    import base64
    import nint_estilo as NE
    lado = 256
    png = NE.anillo_png(lado, NE.ORO, lado / 120, brillo=.18, grueso=8)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(base64.b64decode(png))
    return destino


def tk_disponible() -> bool:
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        return False


def instalar_menu() -> str:
    """Pone «NINT» en el menú de aplicaciones del escritorio (GNOME, KDE, XFCE, Cinnamon…), sin sudo."""
    if not tk_disponible():
        return "sin tkinter (python3-tk): la ventana no se puede abrir; el nodo sigue trabajando igual"
    icono = hacer_icono()
    ESCRITORIO.parent.mkdir(parents=True, exist_ok=True)
    ESCRITORIO.write_text(
        "[Desktop Entry]\nType=Application\nName=NINT\nGenericName=NINT node\nGenericName[es]=Nodo NINT\n"
        "Comment=See and control your NINT node\nComment[es]=Ver y controlar tu nodo NINT\n"
        f"Exec=\"{PY}\" \"{R / 'nint_ventana_linux.py'}\"\nIcon={icono}\nTerminal=false\n"
        "Categories=Utility;Network;\nStartupNotify=true\nStartupWMClass=Nint_ventana_linux\n", encoding="utf-8")
    ESCRITORIO.chmod(0o755)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(ESCRITORIO.parent)], capture_output=True, timeout=30)
    return f"menú: {ESCRITORIO}"


def quitar_menu():
    ESCRITORIO.unlink(missing_ok=True)


def abrir():
    import nint_ventana as V
    if not ICONO.exists():
        try:
            hacer_icono()
        except Exception:
            pass
    threading.Thread(target=vigilar_codigo, daemon=True).start()
    V.ventana(sys.modules[__name__])


if __name__ == "__main__":
    orden = sys.argv[1] if len(sys.argv) > 1 else "abrir"
    if orden == "instalar":
        print(instalar_menu())
    elif orden == "quitar":
        quitar_menu()
    else:
        sys.modules.setdefault("nint_ventana_linux", sys.modules[__name__])
        abrir()
