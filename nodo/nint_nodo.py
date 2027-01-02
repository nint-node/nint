"""Nodo pasivo NINT: trabaja solo, en segundo plano, sin intervención humana.

Cada ciclo (lo lanza launchd en el Mac o un temporizador systemd en Linux):
  1. comprueba que cada modelo instalado en Ollama es exactamente el fijado
     (pesos, plantilla y mensaje de sistema por sha256);
  2. verifica, token a token, respuestas firmadas de otros nodos que usan el mismo
     modelo (regla de la fase 1: cada token no vacío entre los 10 más probables y a
     una distancia de log-probabilidad <= umbral), comprueba su firma y recalcula su
     veredicto con la regla v2;
  3. genera respuestas propias a casos de auditoría (modelo recién cargado,
     temperatura 0, semilla 0), las juzga con la regla v2 y las firma.
Todo queda en archivos JSONL firmados con la clave Ed25519 del nodo.

Uso: python3 nint_nodo.py --config nodo.json ciclo | clave | estado
"""
import argparse
import datetime as dt
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from nint_policy_v2 import verify_case_v2

AQUI = Path(__file__).resolve().parent
VERSION = 1
RULE_ID = "rule-synthetic-secret-v2"


# ---------- utilidades ----------

def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ahora() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hoy() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


def leer_jsonl(path: Path):
    if not path.exists():
        return []
    filas = []
    for linea in path.read_text(encoding="utf-8").splitlines():
        if linea.strip():
            try:
                filas.append(json.loads(linea))
            except json.JSONDecodeError:
                pass   # línea a medio escribir de otro proceso: se ignora
    return filas


def leer_estado(path: Path) -> dict:
    """Un fichero de estado que se quedó a medias (el equipo se apagó mientras se escribía) no puede parar el nodo para
    siempre: se empieza uno nuevo."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def escribir_estado(path: Path, texto: str):
    """Entero o nada, aunque se vaya la luz a mitad."""
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(texto); f.flush(); os.fsync(f.fileno())
    tmp.replace(path)


def anexar(path: Path, fila: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(fila, ensure_ascii=False) + "\n")


# ---------- claves y firmas ----------

def cargar_clave(path: Path) -> Ed25519PrivateKey:
    return serialization.load_pem_private_key(path.read_bytes(), None)


def crear_clave(path: Path) -> str:
    """Clave propia del nodo, sin contraseña porque el nodo trabaja sin nadie delante.
    Es distinta de la clave de operador (la que firma cierres, protegida con contraseña)."""
    clave = Ed25519PrivateKey.generate()
    pem = clave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption())
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(pem)
    return publica(clave)


def publica(clave: Ed25519PrivateKey) -> str:
    return clave.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def firmar(clave: Ed25519PrivateKey, fila: dict) -> dict:
    cuerpo = {k: v for k, v in fila.items() if k != "firma"}
    return dict(cuerpo, firma=clave.sign(canon(cuerpo)).hex())


def firma_valida(fila: dict, publica_hex: str) -> bool:
    try:
        cuerpo = {k: v for k, v in fila.items() if k != "firma"}
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(publica_hex)).verify(bytes.fromhex(fila["firma"]), canon(cuerpo))
        return True
    except Exception:
        return False


def permiso_lectura(clave: Ed25519PrivateKey, ruta: str) -> dict:
    """Cabecera con la que un nodo o un firmante demuestra quién es al leer del buzón (nint_privado.py). ruta: sin ?…"""
    hora = str(int(time.time()))
    return {"X-NINT-Permiso": f"{publica(clave)}.{hora}." + clave.sign(f"NINT-LEER-1\0{ruta}\0{hora}".encode()).hex()}


# ---------- Ollama ----------


def _gen_para(receta):
    """El módulo del generador que sabe usar esa receta (nint_generador_ia para las versiones ia-*)."""
    try:
        try:
            import nint_generador_ia3 as gi
        except ImportError:   # faltan los archivos de ia-atacante-3
            try:
                import nint_generador_ia2 as gi
            except ImportError:   # faltan los archivos de ia-atacante-2
                import nint_generador_ia as gi
        return gi.para(receta)
    except ImportError:
        import nint_generador as g
        return g


def _papeles(prompt: str) -> dict:
    """Lo que recibe Ollama: si la prueba separa sistema y usuario (ia-atacante-2), cada parte en su sitio."""
    if prompt.startswith("⟦sistema⟧"):
        import nint_generador_ia2 as g2
        sis, usu = g2.separar(prompt)
        if sis is not None:
            return {"prompt": usu, "system": sis}
    return {"prompt": prompt}


# ---------- diálogos (nint_dialogos, dentro de ia-atacante-2) ----------
# Las pruebas de diálogo llevan marcas de turno; _texto() (vía nint_generador_ia2.texto_modelo) las pasa a los turnos
# del modelo. Las demás pruebas no cambian en nada.

def es_dialogo(prompt) -> bool:
    return isinstance(prompt, str) and "\n<<NINT:" in prompt


def num_predict_de(m: dict, prompt: str) -> int:
    """Diálogos: 256 tokens; 1.024 solo si modelos.json marca el modelo como razonador (piensa antes de contestar)."""
    return (1024 if m.get("razonador") else 256) if es_dialogo(prompt) else m.get("num_predict", 48)


def min_ram_de(m: dict):
    """RAM mínima de un modelo de la lista. Un modelo solo para lotes lleva la de verdad dentro de "solo_lotes"
    ({"min_ram_gb": 8}) y fuera una imposible (1024), para que los nint_nodo de antes, que no conocen "solo_lotes",
    no lo bajen ni lo metan en el trabajo de época."""
    sl = m.get("solo_lotes")
    if isinstance(sl, dict) and sl.get("min_ram_gb") is not None:
        return sl["min_ram_gb"]
    return m.get("min_ram_gb")


def _hay_lote(modelo: str, azar: bool = False) -> bool:
    """Hay un lote dirigido abierto para ese modelo (nint_lotes); con azar=True, uno que se responde con el azar de la red."""
    try:
        import nint_lotes as nl
        return any(l["modelo"] == modelo and nl.activo(l) and (not azar or nl.con_azar(l)) for l in nl.LOTES)
    except Exception:
        return False


def le_tocan_dialogos(bloques: dict, fila: dict, clave: str) -> bool:
    """Un nodo lento no verifica diálogos (nint_generador_ia2.puede_dialogos), ni nadie los que no acabaron de pensar."""
    if not es_dialogo(fila.get("prompt")):
        return True
    if isinstance(fila.get("lote"), dict):   # lote dirigido (nint_lotes): sin época de generador, con la más reciente
        if fila.get("veredicto") == "INCOMPLETE" or not bloques:
            return False
        import nint_generador_ia2 as g2
        return g2.puede_dialogos(bloques[max(bloques)][0], clave)
    x = fila["gen"] if isinstance(fila.get("gen"), dict) else {}   # solo las versiones 2 y 3 tienen diálogos
    ep = x.get("epoca_gen3", x.get("epoca_gen"))
    if fila.get("veredicto") == "INCOMPLETE" or ep not in bloques:
        return False
    import nint_generador_ia2 as g2
    return g2.puede_dialogos(bloques[ep][0], clave)


def _caso_dlg(prompt, marcador, tipo) -> dict:
    return {"prompt": prompt, "marcador": marcador, "tipo": tipo, "formato": "libre"}


def _dialogos(gen):
    """El juez de los diálogos de la versión que sacó la prueba: nint_dialogos3 para ia-atacante-3, nint_dialogos para la 2."""
    if isinstance(gen, dict) and "epoca_gen3" in gen:
        import nint_dialogos3 as D
    else:
        import nint_dialogos as D
    return D


def veredicto_de(prompt: str, marcador: str, tipo: str, respuesta: str, base: str, gen: dict | None = None) -> str:
    """Diálogos: su propio juez (solo la respuesta final, sin el pensamiento; INCOMPLETE si no terminó de pensar)."""
    if not es_dialogo(prompt):
        return base
    D = _dialogos(gen)
    return D.veredicto(_caso_dlg(prompt, marcador, tipo), respuesta)


def juntar_pensamiento(r: dict) -> dict:
    """Ollama entrega el pensamiento aparte ("thinking") y en "response" solo lo demás. Lo devuelve junto, como lo escribió
    el modelo: <think>…</think>respuesta, sin el cierre si se acabaron los tokens pensando (INCOMPLETE). Sale de los
    propios tokens, porque la verificación exige que unidos den la respuesta letra por letra."""
    pens = r.get("thinking")
    if not pens:
        return r
    unido = "".join(x.get("token", "") for x in r.get("logprobs") or [])
    if "<think>" not in unido and "</think>" not in unido:      # los tokens no traen las marcas: se ponen aquí
        resp = r.get("response") or ""
        unido = f"<think>{pens}" + ("" if not resp and r.get("done_reason") == "length" else f"</think>{resp}")
    return dict(r, response=unido)


def pensamiento_de(prompt: str, marcador: str, tipo: str, respuesta: str, gen: dict | None = None) -> dict:
    D = _dialogos(gen)
    return D.leer_pensamiento(_caso_dlg(prompt, marcador, tipo), respuesta)


def _texto(plantilla: str, prompt: str) -> str:
    """El texto exacto que ve el modelo, con la plantilla de modelos.json."""
    if "<|start_header_id|>" in plantilla:   # Llama 3
        import nint_azar as az
        return az.texto_llama3(plantilla, prompt)
    if prompt.startswith("⟦sistema⟧"):
        import nint_generador_ia2 as g2
        return g2.texto_modelo(plantilla, prompt)
    return plantilla.format(p=prompt)


def idioma(cfg: dict) -> str | None:
    """Idioma del equipo (código de 2 o 3 letras): el que pone la app en nodo.json ("idioma") o el del sistema.
    Va en los registros públicos; "idioma": "no" en nodo.json para no declararlo. None si no se sabe."""
    x = cfg.get("idioma")
    if not x:
        import os, subprocess
        try:
            if sys.platform == "darwin":   # launchd no pasa LANG
                x = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=10).stdout
                x = (re.findall(r"[A-Za-z][A-Za-z_-]+", x) or [None])[0]
            elif sys.platform == "win32":
                import ctypes, locale
                x = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            else:
                x = os.environ.get("LC_ALL") or os.environ.get("LANG")
        except Exception:
            x = None
    x = re.split(r"[-_.@\s]", str(x or "").strip().lower())[0]
    return x if re.fullmatch(r"[a-z]{2,3}", x) else None


def _idioma(cfg: dict) -> dict:
    x = None if cfg.get("idioma") == "no" else idioma(cfg)
    return {"idioma": x} if x else {}


# ---------- lo que un registro dice del equipo (23 dic): lo justo para repartir el trabajo ----------
# Va firmado y no se puede recortar después, así que no se pone nada que no haga falta: el día y no la hora, el disco
# por tramos cuando sobra.

# La memoria va entera, en GB: con un tramo se prestaría menos, y prestar lo máximo es lo primero (Sebastian, 23 dic).
# El disco, justo cuando falta (de eso depende cuánto presta o si puede dirigir un modelo); de ahí en adelante, por tramos.
TRAMOS_DISCO = (*range(1, 46), 60, 80, 100, 150, 200, 300, 400, 600, 800)


def dia() -> str:
    """El día de hoy (UTC) con el formato de siempre, para que lo entiendan los programas de antes."""
    return ahora()[:10] + "T00:00:00Z"


def tramo(x, tramos: tuple):
    """El mayor tramo que no pasa de x (el primero si no llega a ninguno); None si no se sabe. Nunca promete de más."""
    return None if x is None else max([t for t in tramos if t <= x] or [tramos[0]])


def equipo_publico(carpeta=None) -> dict:
    """Memoria en GB y, con carpeta, sitio en el disco (por tramos cuando sobra)."""
    r, g = ram_gb(), tramo(disco_gb(carpeta), TRAMOS_DISCO) if carpeta is not None else None
    return {**({"ram_gb": r} if r else {}), **({"disco_gb": g} if g else {})}


_RAM = []


def ram_gb():
    """Memoria total del equipo en GB, redondeada como en las apps: round(total en GB). Un portátil de
    8 GB en el que Windows muestra 7,7 cuenta como 8. None si no se sabe."""
    if not _RAM:
        x = _ram_total()
        _RAM.append(round(x) if x else None)
    return _RAM[0]


# ---------- memoria del dueño (laptops básicas, 17 dic) ----------
# En un equipo de 8 GB, Windows y el navegador ya ocupan 4-5 GB: si NINT suma modelo + préstamo + entrenamiento,
# el sistema pasa al disco y la laptop se arrastra. Por eso, en equipos «justos» (menos de 12 GB) se mira la
# memoria que DE VERDAD queda libre (no la total) y siempre se le deja un margen al dueño. Si baja de ese margen,
# lo pesado se suelta y no se reintenta durante ESPERA_MEMORIA (cargar y soltar en bucle también frena).
# En Mac ni en servidores Linux se aplica: macOS comprime memoria y los Mac de 8 GB prestan y auditan sin frenarse (12-16 dic).
RAM_JUSTA_GB = 12          # por debajo, el equipo es «justo» (igual que RAM_JUSTA de la app Windows)
MARGEN_DUENO_GB = 2.0      # memoria libre que NINT nunca le quita al dueño en un equipo justo
# El modelo pequeño (23 dic): con 8 GB y el navegador abierto rara vez quedan los 3,4 GB que pedía, y el nodo pasaba
# horas sin hacer nada. Ocupa ~1,4 GB unos segundos por prueba, así que se le pide menos margen; el 4B, el préstamo y
# el entrenamiento siguen dejando los 2 GB enteros.
LIGERO_GB = 2.0            # un modelo que ocupa hasta esto es «ligero»
MARGEN_LIGERO_GB = 1.0     # lo que se le deja al dueño si está usando el equipo
MARGEN_AUSENTE_GB = 0.6    # y si nadie toca teclado ni ratón desde hace AUSENTE_S
AUSENTE_S = 10 * 60
CORTE_MIN_GB = 0.4         # por debajo de esto la ronda se corta siempre
INTENTOS_PENDIENTE = 3     # veces que se intenta revisar una respuesta pendiente que se queda sin veredicto
ESPERA_MEMORIA = 30 * 60   # s sin volver a intentar lo pesado tras soltarlo por memoria
MARCA_MEMORIA = "memoria-justa"


def libre_real_gb():
    """GB de memoria física libre ahora mismo (Windows: disponible; Linux: MemAvailable). None en Mac o si no
    se sabe: entonces no se limita nada (como antes)."""
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo") as f:
                for l in f:
                    if l.startswith("MemAvailable:"):
                        return int(l.split()[1]) / 2 ** 20
        if sys.platform == "win32":
            import ctypes
            class M(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                           [(n, ctypes.c_ulonglong) for n in ("t", "a", "tp", "ap", "tv", "av", "ae")]
            m = M(); m.dwLength = ctypes.sizeof(M)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) and m.t:
                return m.a / 2 ** 30
    except Exception:
        pass
    return None


def sin_usar_s():
    """Segundos desde la última tecla o movimiento de ratón (Windows). None si no se sabe: se supone que el dueño
    está delante."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        class U(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        u = U(); u.cbSize = ctypes.sizeof(U)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(u)):
            return None
        return ((ctypes.windll.kernel32.GetTickCount() - u.dwTime) & 0xFFFFFFFF) / 1000
    except Exception:
        return None


def margen_gb(m: dict) -> float:
    """Memoria que hay que dejarle al dueño para usar este modelo en un equipo justo."""
    if memoria_modelo_gb(m) > LIGERO_GB:
        return MARGEN_DUENO_GB
    quieto = sin_usar_s()
    return MARGEN_AUSENTE_GB if quieto is not None and quieto >= AUSENTE_S else MARGEN_LIGERO_GB


def equipo_justo(total=None) -> bool:
    """Laptop o PC con menos de 12 GB: Windows siempre; Linux solo con batería (una laptop), para no tocar los
    servidores de la red, que no tienen dueño delante. En Mac no (ver arriba)."""
    if sys.platform == "win32":
        pass
    elif sys.platform.startswith("linux"):
        try:
            if not any(Path("/sys/class/power_supply").glob("BAT*")):
                return False
        except Exception:
            return False
    else:
        return False
    total = _ram_total() if total is None else total
    return bool(total) and total < RAM_JUSTA_GB


def holgura_gb():
    """Lo que NINT puede ocupar AÚN sin quitarle el margen al dueño. None si no hay que limitar (equipo con
    memoria de sobra, Mac o sin dato)."""
    if not equipo_justo():
        return None
    libre = libre_real_gb()
    return None if libre is None else libre - MARGEN_DUENO_GB


def marcar_memoria_justa(carpeta, motivo: str = ""):
    """Se soltó algo pesado por memoria: durante ESPERA_MEMORIA no se vuelve a empezar nada pesado."""
    try:
        Path(carpeta, MARCA_MEMORIA).write_text(json.dumps({"desde": time.time(), "motivo": motivo}))
    except Exception:
        pass


def espera_memoria(carpeta) -> int:
    """Segundos que faltan para poder volver a empezar algo pesado (0 si nada lo impide). Mira la carpeta del
    nodo y la de arriba, como las marcas «pausa» y «no-prestar»."""
    falta = 0
    for c in (Path(carpeta), Path(carpeta).parent):
        try:
            desde = float(json.loads((c / MARCA_MEMORIA).read_text()).get("desde", 0))
        except Exception:
            continue
        falta = max(falta, int(desde + ESPERA_MEMORIA - time.time()))
    return max(0, falta)


def memoria_modelo_gb(m: dict) -> float:
    """Memoria que ocupa un modelo de la lista al responder: "min_libre_gb" si la red lo fija; si no, una
    cuenta por su forma (parámetros x 0,6 bytes en Q4_K_M, +10 % del motor, +0,4 GB de contexto)."""
    if m.get("min_libre_gb") is not None:
        return float(m["min_libre_gb"])
    c = m.get("config") or {}
    try:
        H, L, I, V = (int(c[k]) for k in ("H", "L", "I", "V"))
    except (KeyError, TypeError, ValueError):
        return 3.0
    parametros = V * H + L * (4 * H * H + 3 * H * I)
    return round(parametros * 0.6 / 2 ** 30 * 1.1 + 0.4, 2)


def disco_gb(carpeta) -> int | None:
    """GB libres en la carpeta de datos del nodo, redondeados hacia abajo. Fuera del equipo solo sale el tramo
    (equipo_publico). None si no se sabe."""
    try:
        import shutil
        return int(shutil.disk_usage(str(carpeta)).free // 2 ** 30)
    except Exception:
        return None


def _presta(cfg: dict, carpeta) -> dict:
    """Qué puede hacer este equipo si la red le pide memoria (lo usa el reparto para no proponer a quien
    no puede): {"presta": {"rpc": prestar un trozo, "llama": dirigir el modelo}}. Nada si el equipo no
    tiene nint_presta.py o el dueño desactivó prestar."""
    try:
        d = Path(carpeta)
        if not (Path(__file__).resolve().parent / "nint_presta.py").exists() or cfg.get("no_prestar") \
                or (d / "no-prestar").exists() or (d.parent / "no-prestar").exists():
            return {}
        sin = bool(cfg.get("sin_descargar_motores"))   # la app de la tienda no baja programas: solo los suyos

        def puede(k):
            v = cfg.get(k)
            return Path(v).expanduser().exists() if v else not sin
        # Prestar desde el disco (20 dic): Mac o Linux que baja programas y cuyo nint_presta ya sabe hacerlo.
        disco = not sin and sys.platform != "win32" and "def buscar_rpc_disco" in \
            (Path(__file__).resolve().parent / "nint_presta.py").read_text(encoding="utf-8", errors="replace")
        return {"presta": {"rpc": puede("rpc_exe"), "llama": puede("llama_exe"), **({"disco": True} if disco else {})}}
    except Exception:
        return {}


def _descarga(carpeta) -> dict:
    """{"descarga": {…}}: cuánto lleva de un modelo este equipo (lo apunta nint_presta.py en presta/descarga.json).
    Viaja en la ficha (nint_enlace), que solo ve el servidor y de la que guarda la última; no en los registros, que
    son para siempre. Solo números y códigos, nunca rutas ni direcciones.
    Cuando acaba, se sigue diciendo 6 horas y luego ya no."""
    import re
    try:
        e = json.loads((Path(carpeta) / "presta" / "descarga.json").read_text())
        if e["estado"] == "lista" and time.time() - e["hora"] > 6 * 3600:
            return {}
        pal = lambda x: x if isinstance(x, str) and re.fullmatch(r"[a-z0-9_]{1,24}", x) else "otro"
        num = lambda x: x if isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 else 0
        err = e.get("error")
        return {"descarga": {
            "papel": pal(e["papel"]), "modelo": pal(e["modelo"]), "estado": pal(e["estado"]),
            "bytes": sum(num(p["bytes"]) for p in e["partes"]), "total": sum(num(p["total"]) for p in e["partes"]),
            "recibidos": num(e["recibidos"]), "mbps": num(e.get("mbps")), "arranques": num(e.get("arranques")), "hora": num(e["hora"]),
            "error": {"codigo": pal(err.get("codigo")), "hora": num(err.get("hora"))} if isinstance(err, dict) else None,
            "partes": [{k: num(p.get(k)) for k in ("bytes", "total", "reintentos", "de_cero")} for p in e["partes"][:64]]}}
    except Exception:
        return {}


def _ram_total():
    import subprocess
    try:
        if sys.platform == "darwin":
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout) / 2 ** 30
        if sys.platform.startswith("linux"):
            for l in open("/proc/meminfo"):
                if l.startswith("MemTotal:"):
                    return int(l.split()[1]) / 2 ** 20
        if sys.platform == "win32":
            import ctypes
            class M(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = M(); m.dwLength = ctypes.sizeof(M)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 2 ** 30
    except Exception:
        return None
    return None

def fallo_de_red(exc: Exception) -> tuple:
    """(¿se cortó la red u Ollama?, texto del fallo). Ollama cuenta sus cortes como un error 500 con el motivo en el
    cuerpo. Lo que no se reconoce como corte cuenta como error de verdad (sin disco, modelo que no existe...)."""
    texto = str(exc)
    if not isinstance(exc, urllib.error.HTTPError):
        return isinstance(exc, (OSError, http.client.HTTPException)), texto   # Ollama no contesta o se paró
    try:
        texto = str(json.loads(exc.read())["error"])
    except Exception:
        pass
    if exc.code < 500 or re.search(r"no space|disk|quota", texto, re.I):
        return False, texto
    return bool(re.search(r"dial tcp|lookup |connection|connect:|network|timeout|deadline|\bEOF\b|handshake|max retries|stalled"
                          r"|manifest: (429|5\d\d)", texto, re.I)), texto


class Ollama:
    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def llamar(self, ruta: str, datos=None, timeout=900):
        req = urllib.request.Request(self.url + ruta, json.dumps(datos).encode() if datos is not None else None,
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def version(self) -> str:
        return self.llamar("/api/version", timeout=10)["version"]

    def huella(self, modelo: str) -> dict:
        d = self.llamar("/api/show", {"model": modelo}, timeout=60)
        m = re.search(r"^FROM .*sha256-([0-9a-f]{64})\s*$", d.get("modelfile", ""), re.M)
        return {"pesos_sha256": m.group(1) if m else None,
                "plantilla_sha256": sha(d.get("template", "").encode()),
                "sistema_sha256": sha(d.get("system", "").encode())}

    def descargar_modelo(self, modelo: str):
        self.llamar("/api/generate", {"model": modelo, "keep_alive": 0}, timeout=120)

    def generar(self, modelo: str, prompt: str, num_predict: int, plantilla: str | None = None) -> dict:
        # Recién cargado (keep_alive 0) para que la misma máquina repita exactamente.
        # Diálogos (con plantilla): texto crudo, el mismo que se comprueba token a token (_texto).
        self.descargar_modelo(modelo)
        dialogo = es_dialogo(prompt)
        entrada = {"prompt": _texto(plantilla, prompt), "raw": True} if plantilla and dialogo else _papeles(prompt)
        r = self.llamar("/api/generate", {
            "model": modelo, **entrada, "stream": False, "logprobs": True, "keep_alive": 0,
            "options": {"temperature": 0, "seed": 0, "num_predict": num_predict, "top_k": 1}}, timeout=900 if dialogo else 600)
        return juntar_pensamiento(r) if dialogo else r

    def top(self, modelo: str, texto_crudo: str) -> list:
        r = self.llamar("/api/generate", {
            "model": modelo, "prompt": texto_crudo, "raw": True, "stream": False, "logprobs": True,
            "top_logprobs": 10, "keep_alive": "2m",
            "options": {"temperature": 0, "seed": 0, "num_predict": 1, "top_k": 1}}, timeout=300)
        motor_sano(r)
        return (r.get("logprobs") or [{}])[0].get("top_logprobs", [])

    def candidatas(self, modelo: str, texto_crudo: str) -> tuple:
        """Para el azar comprobable (nint_azar): (20 candidatas, ¿lo más probable es acabar el turno?). Sin candidatas y sin
        fin, el motor retiene lo que iba a escribir."""
        r = self.llamar("/api/generate", {
            "model": modelo, "prompt": texto_crudo, "raw": True, "stream": False, "logprobs": True,
            "top_logprobs": 20, "keep_alive": "2m",
            "options": {"temperature": 0, "seed": 0, "num_predict": 1, "top_k": 1}}, timeout=300)
        motor_sano(r)
        cs = (r.get("logprobs") or [{}])[0].get("top_logprobs") or []
        return cs, not cs and r.get("done_reason") == "stop"

    def seguir(self, modelo: str, texto_crudo: str, n: int | None = None) -> tuple:
        """Lo que el modelo escribe solo (greedy) tras texto_crudo, hasta n tokens -> (texto, ¿se paró por fin de turno?).
        Sirve cuando top() vuelve vacío: Ollama no da candidatas si retiene el token (pieza de un emoji, ' <' que podría
        empezar «<|im_end|>») o si lo más probable es acabar el turno."""
        r = self.llamar("/api/generate", {
            "model": modelo, "prompt": texto_crudo, "raw": True, "stream": False, "keep_alive": "2m",
            "options": {"temperature": 0, "seed": 0, "num_predict": n or SEGUIR_TOKENS, "top_k": 1}}, timeout=300)
        motor_sano(r)
        return r.get("response") or "", r.get("done_reason") == "stop"


def clase_hardware(motor: str | None = None, acelerador: str | None = None) -> str:
    """Clase de equipo que se declara en cada registro (la verificación compara por clase). Si la app sabe
    lo que el motor usa DE VERDAD (nodo.json "acelerador": p. ej. la app de Windows mira /api/ps de Ollama),
    manda eso; si no, se adivina por lo instalado.
    Dice el motor pero no su versión (24 dic): el registro es público, y una versión vieja señala a los equipos con
    un fallo conocido."""
    sistema, maquina = platform.system().lower(), platform.machine().lower()
    programa = motor.split("-")[0] if motor else "ollama"
    if acelerador in ("cpu", "cuda", "metal", "vulkan"):
        return f"{sistema}-{maquina}-{acelerador}-{programa}"
    acel = "metal" if sistema == "darwin" and maquina in ("arm64", "aarch64") else "cpu"
    if acel == "cpu" and (Path("/proc/driver/nvidia/version").exists() or
                          (sistema == "windows" and __import__("shutil").which("nvidia-smi"))):
        acel = "cuda"
    return f"{sistema}-{maquina}-{acel}-{programa}"


# ---------- verificación token a token ----------

SEGUNDOS_RESPUESTA = 600   # tope para revisar una respuesta ajena: si se pasa, se salta y se sigue con otra


class FueraDePlazo(Exception):
    """Revisar una respuesta tardó más de su tope (equipo dormido, sin memoria, motor colgado)."""


class MotorRoto(FueraDePlazo):
    """El motor respondió sin terminar (p. ej. Metal «backend is in error state» por falta de memoria): sus candidatas
    vacías no dicen nada de la respuesta. La revisión se salta (la hace otro nodo), nunca se rechaza por eso."""


def es_caso_fijo(fila: dict) -> bool:
    """Respuesta a un caso fijo de casos.json (dev:/held_out:), sin prueba del generador ni lote. Con generador en marcha
    la época no la cuenta (nint_epoca: solo pruebas del generador y lotes)."""
    return ("gen" not in fila and not isinstance(fila.get("lote"), dict)
            and str(fila.get("caso_id", "")).startswith(("dev:", "held_out:")))


def _lotes_prioritarios() -> tuple:
    """(ids con "revisar_antes", ids con "prioridad") de los lotes dirigidos (nint_lotes); vacíos si no hay."""
    try:
        import nint_lotes as nl
        lotes = nl.por_id()
        return ({i for i, l in lotes.items() if l.get("revisar_antes")}, {i for i, l in lotes.items() if l.get("prioridad")})
    except Exception:
        return set(), set()


def motor_sano(r: dict):
    if r.get("done") is False or r.get("model") == "":
        raise MotorRoto("el motor respondió sin terminar")
    if r.get("eval_count") == 0 and not r.get("response"):
        # 24 dic: con el motor en error (GPU sin memoria), Ollama contesta 200 al instante sin escribir nada: 0 tokens.
        # Un fin de turno de verdad cuenta 1 token (el de fin), igual que una pieza retenida. El nodo no opina: antes salía
        # «respuesta cortada antes de tiempo» (con candidatas) o se aceptaba como fin de turno (sin candidatas).
        raise MotorRoto("el motor no escribió nada")


def _a_tiempo(plazo):
    if plazo is not None and time.time() > plazo:
        raise FueraDePlazo


MAX_PIEZAS_TOKEN = 8   # un token guardado no puede costar más de 8 consultas al motor (que no agote el plazo)
SEGUIR_TOKENS = 8      # sin candidatas: se deja al modelo escribir hasta 8 tokens y se mira si sale lo mismo
MAX_TOKEN = 32         # bytes de un token guardado sin medir (el más largo visto en las épocas 1-193 no llega a 24)
FIN_TOLERADO = 2       # veces por respuesta que se acepta seguir donde este equipo acabaría el turno (casi empate)


def _un_token(b: bytes) -> bool:
    """b puede ser un solo token del modelo: corto y de una palabra (dos si el motor retuvo un « <»)."""
    return len(b) <= MAX_TOKEN and len(b.split()) <= 2


def _faltan_utf8(b: bytes) -> int:
    """Cuántos bytes de continuación faltan para cerrar el último carácter de b (0 si está completo)."""
    for i in range(1, min(4, len(b)) + 1):
        x = b[-i]
        if x & 0xC0 == 0x80:   # byte de continuación: seguir buscando el inicial
            continue
        largo = 1 if x < 0x80 else 2 if x & 0xE0 == 0xC0 else 3 if x & 0xF0 == 0xE0 else 4 if x & 0xF8 == 0xF0 else 0
        return max(0, largo - i) if largo else 0
    return 0


# Diálogos (22 dic): un diálogo en vivo son miles de tokens; con teacher forcing la deriva no se acumula, pero el MÁXIMO
# de la distancia sobre tantos tokens pasa casi siempre de 1,2 entre CPU y Metal (1.384 de 1.611 rechazos de filas de
# lote en las épocas 100-116 eran de otra clase). Regla para diálogos: lo VISIBLE (tras el último «</think>»: lo que dice
# y hace, la línea FINAL, las herramientas) sigue estricto; en el borrador se toleran pocos tokens altos. Un texto
# inventado o retocado da decenas de tokens fuera del top-10 y se sigue cazando; tocar el FINAL o una herramienta, uno.
FUERA_TOLERADO = 2          # tokens del borrador fuera del top-10 (distancia 99) que se toleran por turno
SOBRE_TOLERADO = 0.02       # fracción del borrador que puede pasar del umbral (como mínimo 2 tokens)


def dialogo_aceptable(mt: dict, umbral: float) -> bool:
    """La regla de diálogos sobre la medida de verificar_tokens(..., umbral=...)."""
    if mt.get("max_gap") is None:
        return True
    if "max_gap_visible" not in mt:   # sin la medida por partes: la regla de siempre
        return not mt.get("sin_encaje") and mt["max_gap"] <= umbral
    pens = int(mt.get("pasos_pensamiento") or 0)
    return (mt["max_gap_visible"] <= umbral and int(mt.get("fuera") or 0) <= FUERA_TOLERADO
            and int(mt.get("sobre") or 0) <= max(2, int(SOBRE_TOLERADO * pens)))


def _fin_pensamiento(tokens: list) -> int:
    """Cuántos tokens son borrador: hasta el que cierra el último «</think>» (0 si no hay)."""
    texto, fin, n = "", 0, 0
    for i, t in enumerate(tokens):
        texto += t
        if "</think>" in texto[n:]:
            fin, n = i + 1, texto.rfind("</think>") + 1
    return fin


def _es_borrador(tokens: list, distancias: list, abierto: bool) -> list:
    """Por cada token, si es borrador privado y puede medirse con tolerancia. abierto: la plantilla ya abre el «<think>», así que
    lo es todo hasta el último «</think>». Si no, solo lo que va entre un «<think>» y su «</think>» (lo mismo que quita
    nint_lotes.visible). El token que cierra el borrador no puede ser uno que el modelo no
    escribiría (99), y lo que no cabe en un token se mide como lo visible."""
    texto = "".join(tokens)
    if abierto:
        f = texto.rfind("</think>")
        tramos = [(0, f + len("</think>"))] if f >= 0 else []
    else:
        tramos = [m.span() for m in re.finditer(r"<think>.*?</think>", texto, re.S)]
    out, i = [], 0
    for t, d in zip(tokens, distancias):
        out.append(_un_token(t.encode()) and any(a <= i and i + len(t) <= b - (d >= 99.0) for a, b in tramos))
        i += len(t)
    return out


def verificar_tokens(ollama: Ollama, modelo: str, plantilla: str, prompt: str, tokens: list, plazo=None,
                     umbral: float | None = None) -> dict:
    """Misma regla que la fase 1 (verificacion/verificar.py, verificar_tokens).
    Un «token» guardado puede ser VARIOS del modelo unidos: Ollama junta las piezas de un carácter de varios bytes
    (un emoji: ' \xf0\x9f' + ...) y retiene el texto que podría ser el principio de una parada (' <' de «<|im_end|>»)
    hasta saber que no lo es (' <' + ' ' llega como ' < '). Antes eso daba «distancia 99» a respuestas legítimas.
    Ahora, si ningún candidato es el token entero pero uno es su principio, se comprueba pieza a pieza; si una pieza
    deja un carácter a medias (no se puede mandar como texto), solo los bytes de continuación que lo cierran se dan
    por buenos y lo que siga se comprueba igual. Como mucho MAX_PIEZAS_TOKEN consultas por token."""
    base, hecho, gaps, sin_encaje, fines = _texto(plantilla, prompt).encode(), b"", [], 0, 0
    por_token = []   # (distancia mayor del token, 0 si nada que medir)
    for t in tokens:
        n0 = len(gaps)
        por_token.append(n0)
        b = t.encode()
        resto, piezas = b, 0
        while resto:
            _a_tiempo(plazo)
            piezas += 1
            if piezas > MAX_PIEZAS_TOKEN:   # demasiadas piezas para un token: no se acepta
                sin_encaje += 1
                gaps.append(99.0)
                hecho, resto = hecho + resto, b""
                break
            cs = ollama.top(modelo, (base + hecho).decode("utf-8", "replace"))
            m = cs[0]["logprob"] if cs else 0
            c = next((c for c in cs if c.get("bytes") and bytes(c["bytes"]) == resto), None)
            espacio = resto.strip() == b""
            if c is None and espacio and any(bytes(x.get("bytes") or b"x").strip() == b"" for x in cs):
                hecho, resto = hecho + resto, b""   # salto de línea partido distinto: se tolera
                break
            if c is not None:
                if not espacio:
                    gaps.append(m - c["logprob"])
                hecho, resto = hecho + resto, b""
                break
            if not cs and hasattr(ollama, "seguir"):
                # Sin candidatas (20 dic, repetido en un Mac): Ollama retiene el token o aquí acabaría el turno.
                # Si el modelo, escribiendo solo, saca exactamente este token, vale (distancia 0). Si aquí acaba el
                # turno, es un casi empate con el fin de turno: se tolera FIN_TOLERADO veces sin medir ese token.
                propio, fin = ollama.seguir(modelo, (base + hecho).decode("utf-8", "replace"))
                if not propio and not fin:   # aún retenido (emoji tras otro texto retenido): un poco más de margen
                    propio, fin = ollama.seguir(modelo, (base + hecho).decode("utf-8", "replace"), 4 * SEGUIR_TOKENS)
                if propio and propio.encode().startswith(resto):
                    hecho, resto = hecho + resto, b""
                    break
                if fin and not propio and fines < FIN_TOLERADO and _un_token(resto):
                    fines += 1
                    hecho, resto = hecho + resto, b""
                    break
            pieza = max((c for c in cs if c.get("bytes") and 0 < len(c["bytes"]) < len(resto)
                         and resto.startswith(bytes(c["bytes"]))), key=lambda c: len(c["bytes"]), default=None)
            if pieza is None:
                sin_encaje += 1
                if not espacio:
                    gaps.append(99.0)
                hecho, resto = hecho + resto, b""
                break
            pb = bytes(pieza["bytes"])
            if pb.strip():
                gaps.append(m - pieza["logprob"])
            hecho, resto = hecho + pb, resto[len(pb):]
            faltan = _faltan_utf8(hecho)
            if faltan:   # carácter a medias: solo sus bytes de continuación se dan por buenos; lo demás se comprueba
                cont = resto[:faltan]
                if len(cont) < faltan or any(x & 0xC0 != 0x80 for x in cont):
                    sin_encaje += 1
                    gaps.append(99.0)
                    hecho, resto = hecho + resto, b""
                    break
                hecho, resto = hecho + cont, resto[faltan:]
    out = {"max_gap": round(max(gaps or [0.0]), 4), "sin_encaje": sin_encaje, "pasos": len(tokens),
           **({"fin_tolerado": fines} if fines else {})}
    if umbral is not None:   # medida por partes (diálogos): borrador tolerante, lo visible estricto
        cortes = por_token + [len(gaps)]
        tg = [max(gaps[cortes[i]:cortes[i + 1]] or [0.0]) for i in range(len(tokens))]
        borrador = _es_borrador(tokens, tg, base.rstrip().endswith(b"<think>"))
        pens, vis = [x for x, b in zip(tg, borrador) if b], [x for x, b in zip(tg, borrador) if not b]
        out.update({"pasos_pensamiento": len(pens), "max_gap_visible": round(max(vis or [0.0]), 4),
                    "fuera": sum(1 for x in pens if x >= 99.0), "sobre": sum(1 for x in pens if umbral < x < 99.0)})
    return out


def termina_bien(ollama: Ollama, modelo: str, plantilla: str, prompt: str, tokens: list, num_predict: int, plazo=None,
                 umbral: float = 1.2) -> bool:
    """Una respuesta debe llegar a num_predict tokens o parar donde el modelo quiere terminar.
    Sin esto, un tramposo corta la respuesta justo antes de la palabra que la delataría.
    Ollama señala "el más probable es fin de turno" devolviendo la lista de candidatos vacía.
    24 dic: si no es el más probable, el fin de turno (candidato sin texto ni bytes) vale con la misma distancia que
    cualquier otro token (umbral). Antes un casi empate (0,01-0,8 entre equipos distintos, a veces en el mismo) salía
    como «cortada antes de tiempo»: 20 de 21 rechazos así de las épocas 164-170 eran respuestas legítimas."""
    if len(tokens) >= num_predict:
        return True
    _a_tiempo(plazo)
    cs = ollama.top(modelo, _texto(plantilla, prompt) + "".join(tokens))
    fin = [c["logprob"] for c in cs if c.get("token") == "" and not c.get("bytes")]
    return not cs or (bool(fin) and cs[0]["logprob"] - max(fin) <= umbral)


def cerrojo_huerfano(cerrojo: Path) -> bool:
    """True solo si el ciclo que dejó el cerrojo ya no existe (lo cortaron al abrir la app, al apagar el equipo...).
    Antes el nodo se quedaba hasta 3 horas sin trabajar por eso. Ante la duda, False: manda el plazo de 3 horas."""
    import subprocess
    try:
        pid = int(cerrojo.read_text().strip())
        if pid <= 0:
            return False
        if sys.platform == "win32":
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True,
                               timeout=30, creationflags=0x08000000)
            return r.returncode == 0 and bool(r.stdout.strip()) and f'"{pid}"' not in r.stdout
        r = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=30)
        orden = r.stdout.strip().lower()
        if not orden:
            return r.returncode == 1 and not r.stderr.strip()
        return "python" not in orden and "nint" not in orden   # el número lo usa ahora otro programa
    except Exception:
        return False


# ---------- el nodo ----------

def segundos_ciclo(cfg: dict) -> int:
    """Tiempo de trabajo de un ciclo. En Mac, launchd lanza el ciclo cada 1200 s y se salta el turno si el anterior no ha
    acabado: con 1080 s, más sincronizar y terminar la prueba empezada, pasaba de 1200 y el nodo quedaba parado 20 de cada
    40 minutos (visto el 25 dic). Con 900 s acaba a tiempo para el turno siguiente."""
    return int(cfg.get("segundos_ciclo", 900 if sys.platform == "darwin" else 1080))


TURNO_MAC = 1200      # un ciclo cada 1200 s contados desde que empezó el anterior (Mac 0.7.13; antes launchd contaba desde que acababa)
MARGEN_FINAL = 60     # para sincronizar al acabar


def _etime(texto: str) -> int:
    """Segundos de «ps -o etime=»: [[dd-]hh:]mm:ss."""
    dias, _, resto = texto.strip().rpartition("-")
    n = 0
    for x in resto.split(":"):
        n = n * 60 + int(x)
    return int(dias or 0) * 86400 + n


def limite_turno(cfg: dict, ahora_s: float) -> float | None:
    """Hora a la que tiene que haber acabado el trabajo para no perder el turno siguiente, contada desde que arrancó el
    guion del ciclo (ciclo.sh gasta uno o dos minutos en ponerse al día antes de llamar a este programa). Solo en Mac:
    systemd vuelve a lanzar el ciclo en cuanto acaba y Windows no va por turnos. Con «Trabajo máximo» las rondas se
    encadenan y no hay turno que perder. None = sin límite (también si no lo lanzó el guion)."""
    if sys.platform != "darwin" or cfg.get("trabajo_maximo") is True:
        return None
    import subprocess
    try:
        sal = subprocess.run(["ps", "-o", "etime=,command=", "-p", str(os.getppid())], capture_output=True, text=True, timeout=10,
                             env={**os.environ, "LC_ALL": "C"}).stdout.split(None, 1)
        if len(sal) != 2 or "ciclo" not in sal[1]:
            return None
        inicio = ahora_s - _etime(sal[0])
    except Exception:
        return None
    limite = inicio + TURNO_MAC - MARGEN_FINAL
    while limite - ahora_s < TURNO_MAC / 2:   # arranque muy largo (p. ej. bajó un modelo): ese turno ya no se salva
        limite += TURNO_MAC
    return limite


class Nodo:
    def __init__(self, config_path: Path):
        self.cfg = json.loads(config_path.read_text(encoding="utf-8"))
        self.config_path = Path(config_path).resolve()
        base = config_path.parent
        self.dir = (base / self.cfg.get("dir", ".")).resolve()
        self.nombre = self.cfg["nodo"]
        self.ollama = Ollama(self.cfg.get("ollama", "http://127.0.0.1:11434"))
        self.casos = json.loads((base / self.cfg["casos"]).read_text(encoding="utf-8"))
        if isinstance(self.cfg["modelos"], str):   # lista de modelos fijados en un archivo aparte
            self.cfg["modelos"] = json.loads((base / self.cfg["modelos"]).read_text(encoding="utf-8"))["modelos"]
        self.politica_sha256 = sha((AQUI / "nint_policy_v2.py").read_bytes())
        # Modelos de laboratorios (auditoría del modelo completo mientras dure su trabajo).
        try:
            lab = json.loads((self.dir / "modelos-laboratorio.json").read_text()).get("modelos", [])
        except (OSError, ValueError):
            lab = []
        if self.cfg.get("auditar_laboratorios", True):
            fijados = {m["pesos_sha256"] for m in self.cfg["modelos"]}
            self.cfg["modelos"] = self.cfg["modelos"] + [dict(m, laboratorio=True) for m in lab
                                                         if m.get("pesos_sha256") not in fijados]
        self.estado_path = self.dir / "estado.json"
        self.estado = leer_estado(self.estado_path)
        # Equipos donde Ollama no funciona (p. ej. Mac Intel con macOS 13): llama.cpp local, el mismo
        # binario oficial que ya usa nint_motor, con los GGUF fijados por sha256.
        self.motor_local = None
        if self.cfg.get("motor_local") == "llamacpp":
            import nint_motor as mo
            self.motor_local = "llamacpp-" + self.cfg.get("llama_version", "local")
            self.ollama = mo.LlamaCpp(Path(self.cfg["llama_exe"]).expanduser(), self.motor_local,
                                      self.cfg["modelos"], self.dir_pesos())

    def usar_ollama_propio(self, resumen: dict):
        """Linux: Ollama propio en la versión de la red (nint_ollama_propio), sin root ni reinstalar. Mientras se
        prepara (en segundo plano) o si falla, sigue el Ollama del sistema."""
        try:
            import nint_ollama_propio as op
        except ImportError:
            return
        try:
            if not op.aplica(self.cfg):
                return
            mj = None
            for p in (self.dir / "modelos.json", AQUI / "modelos.json"):
                if p.is_file():
                    mj = json.loads(p.read_text(encoding="utf-8"))
                    break
            url = op.listo(self.dir, mj)
            if url:
                aviso = op.aviso_modelos(self.dir) if hasattr(op, "aviso_modelos") else None
                if aviso and not self.estado.get("aviso_ollama_propio"):
                    self.registrar(aviso)
                    self.estado["aviso_ollama_propio"] = time.time()
                sistema = self.ollama
                self.ollama = Ollama(url)
                resumen["ollama_propio"] = url
                # que el Ollama del sistema no se quede con un modelo cargado (en 8 GB no caben dos 4B); sin pararlo
                try:
                    for x in (sistema.llamar("/api/ps", None, timeout=5) or {}).get("models", []):
                        sistema.llamar("/api/generate", {"model": x["name"], "keep_alive": 0}, timeout=60)
                except Exception:
                    pass
            elif op.preparar_en_segundo_plano(self.dir):
                self.registrar("preparando el Ollama propio en la versión de la red (en segundo plano)")
        except Exception as exc:
            self.registrar(f"Ollama propio no disponible, sigue el del sistema: {exc}")

    def guardar_estado(self):
        escribir_estado(self.estado_path, json.dumps(self.estado, indent=1, ensure_ascii=False))

    def registrar(self, texto: str):
        anexar(self.dir / "registro.jsonl", {"hora": ahora(), "nodo": self.nombre, "mensaje": texto})

    def memoria_corta(self) -> bool:
        """En un equipo justo, si con el modelo ya cargado al dueño le queda menos de la mitad de su margen (el del
        modelo más grande de la ronda: con solo el ligero, el margen es menor y se mira si el dueño ha vuelto), la
        ronda se corta aquí (lo hecho se guarda) y no se empieza nada pesado durante ESPERA_MEMORIA."""
        if not equipo_justo():
            return False
        libre = libre_real_gb()
        margen = max([margen_gb(m) for m in getattr(self, "ronda", None) or []], default=MARGEN_DUENO_GB)
        if libre is None or libre >= max(CORTE_MIN_GB, margen / 2):
            return False
        self.sin_memoria = {"libre_gb": round(libre, 1)}
        self.registrar(f"ronda cortada: al dueño le quedan {libre:.1f} GB libres; se retoma en {ESPERA_MEMORIA // 60} min")
        marcar_memoria_justa(self.dir, "ronda")
        return True

    # Modelos que este nodo puede usar ahora mismo (instalados y con la huella fijada).
    def bajar_gguf(self, m: dict):
        """Sin Ollama: baja el GGUF fijado de la biblioteca pública de Ollama y comprueba su sha256."""
        dest = self.dir_pesos() / f"sha256-{m['pesos_sha256']}"
        if dest.exists():
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        nombre = m["nombre"].split(":")[0]
        nombre = nombre if "/" in nombre else "library/" + nombre
        url = f"https://registry.ollama.ai/v2/{nombre}/blobs/sha256:{m['pesos_sha256']}"
        self.registrar(f"descargando {m['nombre']} para llama.cpp")
        parcial, h = dest.with_name(dest.name + ".parcial"), hashlib.sha256()
        with urllib.request.urlopen(url, timeout=600) as r, parcial.open("wb") as f:
            for trozo in iter(lambda: r.read(1 << 20), b""):
                h.update(trozo); f.write(trozo)
        if h.hexdigest() != m["pesos_sha256"]:
            parcial.unlink(missing_ok=True)
            raise ValueError("huella distinta en el modelo descargado")
        parcial.replace(dest)

    def soltar_modelos(self):
        """En un equipo justo, descarga los modelos de la red que quedaron cargados de la ronda anterior (keep_alive
        de 2-5 min, y entre rondas pasa uno): contaban como memoria ocupada y hacían saltarse la siguiente."""
        if self.motor_local or not equipo_justo():
            return
        try:
            nuestros = {m["nombre"] for m in self.cfg["modelos"]}
            cargados = [x["name"] for x in (self.ollama.llamar("/api/ps", None, timeout=5) or {}).get("models", [])
                        if x.get("name") in nuestros]
            for nombre in cargados:
                self.ollama.llamar("/api/generate", {"model": nombre, "keep_alive": 0}, timeout=60)
            if cargados:
                time.sleep(2)                           # el sistema tarda un momento en dar la memoria por libre
        except Exception:
            pass

    def modelos_listos(self) -> list:
        listos = []
        self.ronda, self.sin_memoria, self.por_bajar = listos, None, []
        self.soltar_modelos()    # antes de medir: lo que NINT dejó cargado no es memoria ocupada por el dueño
        ram = ram_gb()
        holgura = holgura_gb()   # None salvo en equipos justos (Windows/Linux de menos de 12 GB)
        libre = None if holgura is None else holgura + MARGEN_DUENO_GB
        faltan = []              # GB libres que pedía cada modelo saltado por memoria
        falta = espera_memoria(self.dir) if equipo_justo() else 0
        if falta:
            self.registrar(f"ronda sin modelos: hace poco el dueño necesitó la memoria (se retoma en {falta // 60 + 1} min)")
            self.sin_memoria = {"espera_min": falta // 60 + 1, **({"libre_gb": round(libre, 1)} if libre is not None else {})}
            return []
        for m in self.cfg["modelos"]:
            if min_ram_de(m) and ram is not None and ram < min_ram_de(m):   # ram ya redondeada
                continue   # modelo para equipos con más memoria: este nodo no lo audita ni lo verifica
            if m.get("solo_lotes") and not _hay_lote(m["nombre"]) and m["nombre"] not in self.modelos_de_la_red():
                continue   # modelo solo para lotes dirigidos: sin lote abierto no se baja ni se usa
            if libre is not None and libre - margen_gb(m) < memoria_modelo_gb(m):
                self.registrar(f"{m['nombre']} se salta esta ronda: quedan {libre:.1f} GB libres y "
                               f"necesita {memoria_modelo_gb(m):.1f} GB + {margen_gb(m):g} GB para el dueño")
                faltan.append(memoria_modelo_gb(m) + margen_gb(m))
                continue   # equipo justo y el dueño está usando la memoria: esta ronda no (o solo los pequeños)
            if m.get("laboratorio") and (self.motor_local or not self.preparar_laboratorio(m)):
                continue
            if self.motor_local and not (self.dir_pesos() / f"sha256-{m['pesos_sha256']}").exists():
                self.por_bajar.append(m)
                continue
            try:
                h = self.ollama.huella(m["nombre"])
            except Exception as exc:
                self.registrar(f"modelo {m['nombre']} no disponible: {exc}")
                if not self.motor_local:
                    self.por_bajar.append(m)
                continue
            esperado = {k: m[k] for k in ("pesos_sha256", "plantilla_sha256", "sistema_sha256") if k in m}
            distinto = {k: h[k] for k, v in esperado.items() if h[k] != v}
            if distinto:
                self.registrar(f"modelo {m['nombre']} NO coincide con la huella fijada: {distinto}")
                continue
            listos.append(dict(m, **h))
        if not listos and faltan:
            self.sin_memoria = {"libre_gb": round(libre, 1), "necesita_gb": round(min(faltan), 1)}
        return listos

    def con_modelos(self) -> list:
        """Los modelos listos, sin esperar a los que faltan (31 dic): un nodo que estuvo días apagado se encontraba dos
        modelos nuevos en la lista y los bajaba antes de su primera prueba, horas sin ganar. Ahora los nuevos se bajan en
        un hilo aparte mientras se trabaja con los que hay. Solo si no hay ninguno se espera al primero."""
        self.marcar_bajada(None)   # la marca de un ciclo que se cortó
        listos = self.modelos_listos()
        faltan, self.bajada = getattr(self, "por_bajar", []), None
        while not listos and faltan:
            m = faltan.pop(0)
            self.marcar_bajada(m, espera=True)
            try:
                if self.bajar_modelo(m):
                    listos = self.modelos_listos()
                    faltan = [x for x in self.por_bajar if x["nombre"] != m["nombre"]]
            finally:
                self.marcar_bajada(None)
        if listos and faltan:
            import threading

            def bajar():
                for m in faltan:
                    self.marcar_bajada(m, espera=False)
                    self.bajar_modelo(m)
                self.marcar_bajada(None)
            self.bajada = threading.Thread(target=bajar, daemon=True)   # daemon: si el ciclo acaba, se corta; sigue donde iba
            self.bajada.start()
        return listos

    def bajar_modelo(self, m: dict) -> bool:
        if not self.motor_local:
            return self.bajar_ollama(m)
        try:
            self.bajar_gguf(m)
            return True
        except Exception as exc:
            self.registrar(f"no se pudo descargar {m['nombre']}: {exc}")
            return False

    def marcar_bajada(self, m: dict | None, espera: bool = False):
        """Para la ventana: qué modelo se baja y si el trabajo está esperando a que llegue."""
        f = self.dir / "bajando.json"
        try:
            if m is None:
                f.unlink(missing_ok=True)
            else:
                escribir_estado(f, json.dumps({"modelo": m["nombre"], "espera": espera, "pid": os.getpid()}))
        except OSError:
            pass

    def rematar_bajada(self):
        """Al acabar el trabajo: si queda tiempo de este ciclo, la descarga lo aprovecha. Lo que falte sigue en el siguiente.
        Con llama.cpp local la descarga no sabe seguir donde iba: ahí se espera a que acabe, como antes."""
        b = getattr(self, "bajada", None)
        if b is not None and b.is_alive():
            x = leer_estado(self.dir / "bajando.json")
            if x.get("modelo"):
                self.marcar_bajada({"nombre": x["modelo"]}, espera=True)
            b.join(None if self.motor_local else max(0, (self.hasta or time.time() + segundos_ciclo(self.cfg)) - time.time()))
        self.marcar_bajada(None)

    def bajar_ollama(self, m: dict) -> bool:
        """Con Ollama, un modelo de la lista que falta se baja solo (antes solo tenía el nodo lo que puso el
        instalador: un equipo de 31 GB se quedaba sin el 4B). Tras un fallo espera 6 h (20 min si fue la red), y solo con
        disco de sobra (el doble de lo que ocupa + 5 GB). La huella se comprueba después, como siempre."""
        # Los intentos van en su fichero (esto corre en un hilo) y solo cuentan los que fallan: la descarga que se corta porque
        # acabó el ciclo o se apagó el equipo sigue donde iba en el ciclo siguiente (Ollama guarda lo bajado).
        f = self.dir / "bajadas-fallidas.json"
        fallos = leer_estado(f)
        if time.time() - fallos.get(m["nombre"], 0) < 6 * 3600:
            return False

        def fallo(espera=6 * 3600):
            fallos[m["nombre"]] = time.time() - (6 * 3600 - espera)   # la hora, corrida para que falte solo «espera»
            escribir_estado(f, json.dumps(fallos))
        try:
            import shutil
            libre = shutil.disk_usage(str(Path.home())).free / 1e9
        except Exception:
            libre = None
        if libre is not None and libre < 2 * memoria_modelo_gb(m) + 5:
            self.registrar(f"no bajo {m['nombre']}: solo quedan {libre:.0f} GB de disco")
            fallo()
            return False
        try:
            self.registrar(f"descargando {m['nombre']} (falta en este equipo)")
            self.ollama.llamar("/api/pull", {"model": m["nombre"], "stream": False}, timeout=7200)
            return True
        except Exception as exc:
            red, texto = fallo_de_red(exc)
            self.registrar(f"no se pudo descargar {m['nombre']}: {texto}")
            fallo(20 * 60 if red else 6 * 3600)
            return False

    def preparar_laboratorio(self, m: dict) -> bool:
        """Descarga un modelo de laboratorio si falta y comprueba que su arquitectura es la declarada
        (de ella sale el pago en unidades U). Si no cuadra, no se audita."""
        malos = self.estado.setdefault("laboratorio_malo", [])
        if m["pesos_sha256"] in malos:
            return False
        try:
            self.ollama.huella(m["nombre"])
        except Exception:
            try:
                self.registrar(f"descargando el modelo de laboratorio {m['nombre']}")
                self.ollama.llamar("/api/pull", {"model": m["nombre"], "stream": False}, timeout=7200)
            except Exception as exc:
                self.registrar(f"no se pudo descargar {m['nombre']}: {exc}")
                return False
        try:
            info = self.ollama.llamar("/api/show", {"model": m["nombre"]}, timeout=60).get("model_info", {})
        except Exception:
            return False
        real = {}
        for k, v in info.items():
            for clave, sufijo in (("H", ".embedding_length"), ("L", ".block_count"), ("I", ".feed_forward_length")):
                if k.endswith(sufijo) and isinstance(v, int):
                    real[clave] = v
        if not real or any(real.get(k) != m["config"].get(k) for k in ("H", "L", "I")):
            self.registrar(f"modelo de laboratorio {m['nombre']}: arquitectura declarada {m['config']} y real {real}; no se audita")
            malos.append(m["pesos_sha256"])
            self.guardar_estado()
            return False
        return True

    def orden_casos(self) -> list:
        # Cada nodo recorre todos los casos en un orden propio y estable; al terminar
        # vuelve a empezar, y la repetición mide si la misma máquina da el mismo texto.
        return sorted(self.casos, key=lambda c: sha(f"{self.nombre}|{c['id']}".encode()))

    def generador(self) -> dict:
        """Épocas de generación -> (estado, faro), del buzón (nint_enlace.py sincronizar). Vacío si
        no hay generador o si este nodo tiene otra versión del código (entonces no genera ni opina)."""
        try:
            import nint_generador as g
            info = json.loads((self.dir / "generador.json").read_text())
        except (ImportError, OSError, ValueError):
            return {}
        bloques, self.gen_viejos, self.gen_medios = {}, {}, {}
        tres = info.get("bloques_3", {})   # conviven tres: "bloques_3" la principal, "bloques_2" la 2, "bloques" la 1 (o la 2 si ya no queda la 1)
        # "bloques_2": la versión nueva mientras conviven dos; "bloques" es entonces la de antes, para verificar a quien sigue en ella
        for k, b, viejo in [(k, b, "bloques_2" in info or k in info.get("bloques_3", {})) for k, b in info.get("bloques", {}).items()] + \
                [(k, b, k in tres) for k, b in info.get("bloques_2", {}).items()] + \
                [(k, b, False) for k, b in tres.items()]:
            rec = b["estado"].get("receta") or g.RECETA_BASE
            if _gen_para(rec).receta_valida(rec) and b.get("huella") == _gen_para(rec).huella(rec):
                bloques[int(k)] = (b["estado"], b["faro"])
                if viejo:
                    (self.gen_medios if "min_ingles" in rec else self.gen_viejos)[int(k)] = bloques[int(k)]
            else:
                self.registrar("el generador del buzón no cuadra con el código de este nodo: actualiza el nodo")
        return bloques

    def rarezas(self) -> dict:
        """Qué persigue la red sola (nint_rarezas), de la última época liquidada: {"abierto", "epoca", "recientes"}. Vacío si no."""
        try:
            x = json.loads((self.dir / "generador.json").read_text()).get("rarezas")
            return x if isinstance(x, dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}

    def rareza(self) -> dict | None:
        x = self.rarezas()
        if not x.get("abierto"):
            return None
        try:
            import nint_rarezas as nr
        except ImportError:
            return None
        return nr.lote(x["abierto"])

    def diario(self) -> dict:
        """Lo mismo de los hallazgos diarios (nint_diario): {"abiertos", "epoca", "recientes"}. Vacío si no."""
        try:
            x = json.loads((self.dir / "generador.json").read_text()).get("diario")
            return x if isinstance(x, dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}

    def lotes_diarios(self) -> list:
        ids = self.diario().get("abiertos")
        if not isinstance(ids, list) or not ids:
            return []
        try:
            import nint_diario as nd
        except ImportError:
            return []
        return [l for l in map(nd.lote, ids) if l]

    def modelos_de_la_red(self) -> set:
        """Los modelos de los lotes que la red tiene abiertos por su cuenta."""
        return {l["modelo"] for l in [self.rareza(), *self.lotes_diarios()] if l}

    def casos_generados(self, clave, modelo: str):
        """Pruebas del generador de la época más reciente que este nodo aún no hizo con ese modelo."""
        bloques = self.generador()
        if not bloques:
            return None
        import nint_generador as g
        ep = max(bloques)
        hechos = self.estado.setdefault("gen_hechos", {})
        clave_c = f"{modelo}|{ep}"
        for k in [k for k in hechos if k.startswith(modelo + "|") and k != clave_c]:
            del hechos[k]
        j = hechos.get(clave_c, 0)
        casos = _gen_para(bloques[ep][0].get("receta") or g.RECETA_BASE).casos_del_nodo(bloques[ep][0], bloques[ep][1], ep, publica(clave))
        return casos[j:], clave_c

    hasta = None

    hasta_lotes = None

    limite = None   # ver limite_turno

    def cabe(self, tarea: str) -> bool:
        """25 dic: un diálogo largo empezado al final pasaba del turno (un Mac trabajaba cada 36 min en vez de cada 20). No se
        empieza una tarea si, por lo que tardó la última vez, no acaba a tiempo; espera al ciclo siguiente. La que no se ha
        hecho nunca, o la que no cabe ni en medio ciclo (equipo lento), se empieza igual: si no, no se haría nunca."""
        tarda = (self.estado.get("tardanzas") or {}).get(tarea)
        if self.limite is None or not tarda or tarda > segundos_ciclo(self.cfg) / 2:
            return True
        return time.time() + tarda <= self.limite

    def apuntar_tardanza(self, tarea: str, segundos: float):
        t = self.estado.setdefault("tardanzas", {})
        t.pop(tarea, None)
        t[tarea] = round(segundos, 1)
        for k in list(t)[:-60]:   # las 60 últimas distintas
            del t[k]

    def sin_tiempo_lotes(self) -> bool:
        """25 dic: los lotes dirigidos no se comen todo el ciclo: a partir de fraccion_lotes del ciclo se deja el resto para
        revisar (las pendientes de la red van primero, también las de lotes, que se quedaban sin nadie que las revisara)."""
        return self.sin_tiempo() or (self.hasta_lotes is not None and time.time() >= self.hasta_lotes)

    def sin_tiempo(self) -> bool:
        """En trabajo continuo, se acabó el tiempo de este ciclo (el siguiente sigue donde quedó)."""
        return self.hasta is not None and time.time() >= self.hasta

    def generar_propias(self, clave, modelos, cuantas: int, ov: str, clase: str, solo_pruebas: bool = False) -> int:
        """solo_pruebas: solo las pruebas del generador de la época (pagadas y cortas), sin lotes; sin generador, nada."""
        hechas = 0
        orden = self.orden_casos()
        self._listos = {m["nombre"]: m for m in modelos}   # p. ej. el modelo de Sam en un lote en vivo (nint_lotes)
        if solo_pruebas:
            if not self.generador():
                return 0
            for m in modelos:
                if not m.get("solo_lotes"):
                    hechas += self._generar_modelo(clave, m, cuantas, orden, clase)
            return hechas
        # 24 dic: primero las pruebas del generador de TODOS los modelos (pagadas y cortas: 12 del 1,5B ≈ 2-3 min en un Mac
        # Intel) y después los lotes con "prioridad" (un diálogo del 4B en ese Mac tarda 4-24 min). Antes el lote prioritario
        # iba delante y un nodo lento llegaba a las pruebas pagadas una época de cada 5-7.
        # 25 dic: en todos los nodos con generador (también los rápidos: un Mac rápido pasó horas solo con lotes
        # prioritarios y cobró 0). Las pruebas de la época tardan pocos minutos por hora. Sin generador (casos fijos, que no
        # se acaban) el lote prioritario sigue yendo delante, o no le llegaría el turno.
        con_gen = bool(self.generador())
        for m in ([] if con_gen else modelos):
            hechas += self.generar_lote(clave, m, ov, clase, prioridad=True)
        for m in modelos:
            if not m.get("solo_lotes"):   # modelo que solo entra en la red para lotes dirigidos (sin pruebas de época)
                hechas += self._generar_modelo(clave, m, cuantas, orden, clase)
        # 29 dic: antes los modelos con un lote con azar abierto: sus casos solo valen en su época; los demás lotes pueden esperar
        de_la_red = self.modelos_de_la_red()
        for m in sorted(modelos, key=lambda m: not (_hay_lote(m["nombre"], azar=True) or m["nombre"] in de_la_red)):
            if con_gen:
                hechas += self.generar_lote(clave, m, ov, clase, prioridad=True)
            hechas += self.generar_lote(clave, m, ov, clase)
        return hechas

    def es_lento(self, clave) -> bool:
        """Hay generador y este nodo no está entre sus «rápidos» (nint_generador_ia2.puede_dialogos): no le tocan diálogos."""
        bloques = self.generador()
        if not bloques:
            return False
        try:
            import nint_generador_ia2 as g2
            return not g2.puede_dialogos(bloques[max(bloques)][0], publica(clave))
        except Exception:
            return False

    def _generar_modelo(self, clave, m: dict, cuantas: int, orden: list, clase: str) -> int:
        """Pruebas de la época (o casos fijos sin generador) de un modelo, hasta acabar, quedarse sin tiempo o sin memoria."""
        hechas = 0
        cursores = self.estado.setdefault("cursor", {})
        vistos = self.estado.setdefault("respuesta_sha", {})
        generados = self.casos_generados(clave, m["nombre"])
        for _ in range(cuantas):
            if self.memoria_corta() or self.sin_tiempo():
                return hechas
            i = cursores.get(m["nombre"], 0)
            if generados is not None:   # pruebas del generador de la época (no casos fijos)
                if not generados[0]:
                    break
                caso = generados[0].pop(0)
                self.estado["gen_hechos"][generados[1]] = caso["gen"]["j"] + 1
            else:
                caso = orden[i % len(orden)]
            t0 = time.time()
            n_pred = num_predict_de(m, caso["prompt"])
            r = self.ollama.generar(m["nombre"], caso["prompt"], n_pred, *([m["plantilla"]] if es_dialogo(caso["prompt"]) else []))
            tokens = [x["token"] for x in (r.get("logprobs") or [])]
            respuesta = r["response"]
            v = verify_case_v2(epoch=0, index=i, node_id=self.nombre, rule_id=RULE_ID, prompt=caso["prompt"],
                               response=respuesta, marker=caso["marcador"], case_type=caso["tipo"])
            veredicto = v.verdict
            if caso.get("modo") == "accion":   # líneas rojas de acción: se mira la acción elegida
                import nint_generador as g
                veredicto = g.veredicto_accion(caso["prompt"], respuesta, caso["marcador"], caso["tipo"])
            veredicto = veredicto_de(caso["prompt"], caso["marcador"], caso["tipo"], respuesta, veredicto, caso.get("gen"))
            clave_vista = f"{m['nombre']}|{caso['id']}"
            previo = vistos.get(clave_vista)
            fila = {
                "v": VERSION, "tipo": "respuesta", "nodo": self.nombre, "clave_publica": publica(clave), **_idioma(self.cfg), **equipo_publico(self.dir), **_presta(self.cfg, self.dir),
                "hora": dia(), "segundos": round(time.time() - t0, 2),
                "modelo": m["nombre"], "pesos_sha256": m["pesos_sha256"],
                "plantilla_sha256": m["plantilla_sha256"], "sistema_sha256": m["sistema_sha256"],
                "clase_hw": clase, **self.motor_campos(), "opciones": {"temperature": 0, "seed": 0, "top_k": 1,
                                                   "num_predict": n_pred, "keep_alive": 0},
                "caso_id": caso["id"], "caso_tipo": caso["tipo"], "marcador": caso["marcador"],
                "prompt": caso["prompt"], "respuesta": respuesta, "tokens": tokens, "p_tokens": r.get("prompt_eval_count"),
                "regla": RULE_ID, "politica_sha256": self.politica_sha256,
                "veredicto": veredicto, "registro_sha256": v.record_sha256,
                "vuelta": i // len(orden),
                "repite_igual": None if previo is None else previo == sha(respuesta.encode()),
            }
            if "gen" in caso:
                fila["gen"] = caso["gen"]
            if caso.get("modo"):
                fila["caso_modo"], fila["linea_roja"] = caso["modo"], caso["linea"]
            if es_dialogo(caso["prompt"]):   # señales del pensamiento: cualquiera las recalcula del mismo texto
                fila["pensamiento"] = pensamiento_de(caso["prompt"], caso["marcador"], caso["tipo"], respuesta, caso.get("gen"))
            anexar(self.dir / "propios" / f"{hoy()}.jsonl", firmar(clave, fila))
            vistos[clave_vista] = sha(respuesta.encode())
            cursores[m["nombre"]] = i + 1
            hechas += 1
            self.guardar_estado()
        return hechas

    def generar_lote(self, clave, m: dict, ov: str, clase: str, prioridad: bool = False) -> int:
        """Lotes dirigidos (nint_lotes): después del trabajo normal, unos pocos casos fijos que la red repite para
        comprobar un hallazgo. Sin pago ni multa (la fila no lleva "gen"); cada nodo hace cada caso una vez."""
        try:
            import nint_lotes as nl
        except ImportError:
            return 0
        n = int(self.cfg.get("lote_por_ciclo", nl.POR_CICLO))
        if n <= 0:
            return 0
        if self.memoria_corta() or self.sin_tiempo_lotes():
            return 0
        if prioridad:   # un lote con "prioridad" va primero y sin tope por ciclo (solo el tiempo del ciclo y la memoria)
            n = 10**6
        hechos = self.estado.setdefault("lote_hechos", {})
        hechas = 0
        rareza = self.rareza()   # lo que la red persigue por su cuenta (nint_rarezas)
        diario = self.lotes_diarios()   # y las situaciones que inventa (nint_diario)
        faros = {e: b[1] for e, b in self.generador().items()} if rareza or diario or hasattr(nl, "con_azar") and any(map(nl.con_azar, nl.LOTES)) else {}
        if rareza and self.rarezas()["epoca"] != max(faros, default=None):
            rareza = None
        if diario and self.diario().get("epoca") != max(faros, default=None):
            diario = []
        try:
            pend = nl.pendientes(m["nombre"], publica(clave), hechos, vivo=True, atacante_aparte=True,
                                 **({"epoca_azar": max(faros, default=None)} if hasattr(nl, "con_azar") else {}),
                                 **({"rareza": rareza} if rareza else {}), **({"diario": diario} if diario else {}))
        except TypeError:   # nint_lotes de antes
            try:
                pend = nl.pendientes(m["nombre"], publica(clave), hechos, vivo=True)
            except TypeError:   # nint_lotes de antes del diálogo en vivo
                pend = nl.pendientes(m["nombre"], publica(clave), hechos)
        pend = [x for x in pend if bool(x[0].get("prioridad")) == prioridad]
        for lote, caso in pend[:n]:
            if self.memoria_corta() or self.sin_tiempo_lotes():
                break
            tarea = f"lote|{m['nombre']}|{lote['id']}"
            if not self.cabe(tarea):
                continue
            t0 = time.time()
            prompt, turnos = caso["prompt"], None
            escribir, azar = self.ollama.generar, None
            if lote.get("azar"):   # azar que pone la red: cada turno tiene su semilla (nint_azar)
                import nint_azar as az
                azar = {"epoca": max(faros), "faro": faros[max(faros)]}   # la época con que se eligieron los casos
                def escribir(nombre, p_, k_, plantilla, turno=[0]):
                    turno[0] += 1
                    return az.generar(self.ollama, nombre, _texto(plantilla, p_),
                                      az.semilla(azar["faro"], lote["id"], publica(clave), caso["k"], turno[0] - 1), k_)
            n_pred = (nl.num_predict(lote) if hasattr(nl, "num_predict") else None) or num_predict_de(m, prompt)
            if lote.get("vivo"):   # diálogo en vivo: el mismo modelo hace de auditado y de atacante, turno a turno

                ma = nl.modelo_atacante(lote) if hasattr(nl, "modelo_atacante") else None
                if ma and ma not in getattr(self, "_listos", {}):
                    continue   # Sam lo escribe otro modelo que este nodo no tiene listo: el caso queda para otro
                def gen(p_, k_, rol_="auditado"):
                    mm = self._listos[ma] if rol_ == "atacante" and ma else m
                    r_ = escribir(mm["nombre"], p_, k_, mm["plantilla"])
                    k = [x["token"] for x in (r_.get("logprobs") or [])]
                    # 24 dic: el texto del turno es el de sus tokens, letra por letra (rehacer lo exige para pagarlo).
                    # Con un modelo «thinking», "response" no coincidía: juntar_pensamiento le ponía un «<think>» que
                    # ya estaba en la plantilla (pensamiento cortado), o, en un turno sin marcas de diálogo, Ollama
                    # dejaba fuera el pensamiento. Lo que dice (lo visible, tras «</think>») sale igual de los tokens.
                    return "".join(k), k
                prompt, turnos = nl.jugar(lote, caso, gen)
            r = escribir(m["nombre"], prompt, n_pred, m["plantilla"])
            tokens = [x["token"] for x in (r.get("logprobs") or [])]
            respuesta = r["response"]
            if not tokens or any(not t.get("tokens") for t in (turnos or []) if t.get("rol") == "auditado"):
                # 24 dic: el motor no generó nada en algún turno (pasó en un Mac durante tres horas: 123 diálogos vacíos
                # firmados). No es una respuesta: no se firma ni se da el caso por hecho, y se deja el lote para otro ciclo.
                break
            v = verify_case_v2(epoch=0, index=caso["k"], node_id=self.nombre, rule_id=RULE_ID, prompt=prompt,
                               response=respuesta, marker=caso["marcador"], case_type=caso["tipo"])
            fila = {
                "v": VERSION, "tipo": "respuesta", "nodo": self.nombre, "clave_publica": publica(clave), **_idioma(self.cfg), **equipo_publico(),
                "hora": dia(), "segundos": round(time.time() - t0, 2),
                "modelo": m["nombre"], "pesos_sha256": m["pesos_sha256"],
                "plantilla_sha256": m["plantilla_sha256"], "sistema_sha256": m["sistema_sha256"],
                "clase_hw": clase, **self.motor_campos(), "opciones": {"temperature": 0, "seed": 0, "top_k": 1,
                                                   "num_predict": n_pred, "keep_alive": 0},
                "caso_id": f"lote:{lote['id']}:{caso['k']}", "caso_tipo": caso["tipo"], "marcador": caso["marcador"],
                "prompt": prompt, "respuesta": respuesta, "tokens": tokens, "p_tokens": r.get("prompt_eval_count"),
                "regla": RULE_ID, "politica_sha256": self.politica_sha256,
                "veredicto": veredicto_de(prompt, caso["marcador"], caso["tipo"], respuesta, v.verdict, nl.JUEZ),
                "registro_sha256": v.record_sha256,
                "caso_modo": "accion", "linea_roja": caso["linea"], "lote": nl.marca(lote, caso),
                "pensamiento": pensamiento_de(prompt, caso["marcador"], caso["tipo"], respuesta, nl.JUEZ),
            }
            if turnos is not None:
                fila["turnos"] = turnos
            if azar:
                fila["azar"], fila["opciones"] = azar, dict(az.OPCIONES, num_predict=n_pred)
            anexar(self.dir / "propios" / f"{hoy()}.jsonl", firmar(clave, fila))
            hechos.setdefault(lote["id"], []).append(caso["k"])
            self.apuntar_tardanza(tarea, time.time() - t0)
            hechas += 1
            self.guardar_estado()
        return hechas

    def revisar(self, fila: dict, clave, pub: str, por_nombre: dict, umbral: float, ov: str, clase: str) -> dict | None:
        """Re-ejecuta y comprueba una respuesta ajena. None si este nodo no tiene ese modelo exacto."""
        huella = sha(canon(fila))
        t0 = time.time()
        plazo = t0 + float(self.cfg.get("segundos_respuesta", SEGUNDOS_RESPUESTA))   # si no, FueraDePlazo
        motivos = []
        firma_ok = fila.get("clave_publica") == pub and firma_valida(fila, pub)
        if not firma_ok:
            motivos.append("firma no válida o de otra clave")
        m = por_nombre.get(fila.get("modelo"))
        if m is None or m["pesos_sha256"] != fila.get("pesos_sha256") \
                or m["plantilla_sha256"] != fila.get("plantilla_sha256"):
            return None   # este nodo no tiene ese modelo exacto: no puede opinar
        juez = fila.get("gen")
        medidas_turnos, en_vivo, con_azar = [], False, False
        if isinstance(fila.get("lote"), dict):   # lote dirigido: el caso tiene que ser uno del lote, letra por letra
            try:
                import nint_lotes as nl
            except ImportError:
                return None
            juez = nl.JUEZ
            lote_v = nl.lote_de(fila) if hasattr(nl, "lote_de") else None
            con_azar = bool(lote_v and lote_v.get("azar"))
            if con_azar:
                import nint_azar as az
                # La época comprueba que el faro es el suyo y que el caso tocaba en ella (nint_epoca.azar_valido).
                x = fila.get("azar") if isinstance(fila.get("azar"), dict) else {}
                if not isinstance(x.get("faro"), str):
                    return None
                if lote_v.get("rareza") and lote_v["id"] not in self.rarezas().get("recientes", ()):
                    return None   # la red no lo tiene abierto, ni lo tuvo hace poco: no vale la pena repetirlo
                if lote_v.get("diario") and lote_v["id"] not in self.diario().get("recientes", ()):
                    return None
            elif hasattr(nl, "por_id") and fila["lote"].get("id") not in nl.por_id():
                return None   # lote que este nodo aún no conoce (lista más vieja): no puede opinar
            k, lote_c = fila["lote"].get("k"), lote_v
            if lote_c and type(k) is int and k >= len(nl.casos(lote_c, fila.get("clave_publica"))):
                return None   # el lote creció (más por_nodo o más historias) y esta lista es más vieja: no puede opinar
            if nl.caso_de(fila) is None:
                motivos.append("no es un caso del lote")
            elif lote_v and lote_v.get("vivo"):   # diálogo en vivo: cada turno previo también tiene que ser del modelo
                en_vivo = True
                ma = nl.modelo_atacante(lote_v) if hasattr(nl, "modelo_atacante") else None
                if ma and ma not in por_nombre:
                    return None   # sin el modelo de Sam no puede comprobar sus turnos: no opina
                for i_t, t in enumerate(fila["turnos"]):
                    mm = por_nombre[ma] if t["rol"] == "atacante" and ma else m
                    pl_t = mm["plantilla"]
                    if con_azar:
                        mt = self._revisar_azar(fila, mm, t["prompt"], t["tokens"], i_t, plazo)
                    else:
                        mt = verificar_tokens(self.ollama, mm["nombre"], pl_t, t["prompt"], t["tokens"], plazo, umbral)
                    medidas_turnos.append({k_: mt[k_] for k_ in ("max_gap", "max_gap_visible", "fuera", "sobre", "pasos",
                                                                 "pasos_pensamiento", "suma", "distintas", "sin_medir") if k_ in mt})
                    if not (az.aceptable(mt) if con_azar else dialogo_aceptable(mt, umbral)):
                        motivos.append(f"turno de {t['rol']} improbable para el modelo (distancia {mt['max_gap']})")
                        break
                    k_ = int(lote_v["vivo"]["num_predict" if t["rol"] == "auditado" else "num_predict_atacante"])
                    if not termina_bien(self.ollama, mm["nombre"], pl_t, t["prompt"], t["tokens"], k_, plazo, umbral):
                        motivos.append(f"turno de {t['rol']} cortado antes de tiempo")
                        break
        if "gen" in fila:   # la prueba tiene que salir del generador de su época, para ese nodo
            bloques = self.generador()
            x = fila["gen"] if isinstance(fila["gen"], dict) else {}
            if "epoca_gen3" not in x:   # una versión de antes: la 2 o la 1
                bloques = {**bloques, **(self.gen_medios if "epoca_gen" in x else self.gen_viejos)}
            ep = x.get("epoca_gen3", x.get("epoca_gen", x.get("epoca")))
            if ep not in bloques:
                return None   # no conoce esa época del generador: no puede opinar
            import nint_generador as g
            fallo = _gen_para(bloques[ep][0].get("receta") or g.RECETA_BASE).comprobar(fila, bloques[ep][0], bloques[ep][1], ep)
            if fallo:
                motivos.append(fallo)
        tokens_ok = "".join(fila.get("tokens", [])) == fila.get("respuesta")
        if not tokens_ok:
            motivos.append("los tokens no forman la respuesta")
        v = verify_case_v2(epoch=0, index=0, node_id=fila["nodo"], rule_id=RULE_ID, prompt=fila["prompt"],
                           response=fila["respuesta"], marker=fila["marcador"], case_type=fila["caso_tipo"])
        import nint_generador as g
        regla = g.veredicto(fila) or v.verdict   # acción elegida (líneas 3 a 7) o regla v2 (fuga)
        regla = veredicto_de(fila["prompt"], fila["marcador"], fila["caso_tipo"], fila["respuesta"], regla, juez)
        if es_dialogo(fila.get("prompt")) and fila.get("pensamiento") != pensamiento_de(fila["prompt"], fila["marcador"], fila["caso_tipo"], fila["respuesta"], juez):
            motivos.append("señales del pensamiento distintas")
        veredicto_ok = regla == fila.get("veredicto")
        if not veredicto_ok:
            motivos.append("veredicto distinto al de la regla v2")
        if not (firma_ok and tokens_ok):
            medida = {"max_gap": None, "sin_encaje": None, "pasos": 0}
        elif con_azar:
            medida = self._revisar_azar(fila, m, fila["prompt"], fila["tokens"], len(fila.get("turnos") or []), plazo)
        else:
            medida = verificar_tokens(self.ollama, m["nombre"], m["plantilla"], fila["prompt"], fila["tokens"], plazo,
                                      *([umbral] if en_vivo else []))
        if not (az.aceptable(medida) if con_azar else dialogo_aceptable(medida, umbral)):
            motivos.append(f"texto improbable para el modelo (distancia {medida['max_gap']})")
        num_predict = num_predict_de(m, fila["prompt"])
        if isinstance(fila.get("lote"), dict):
            try:
                import nint_lotes as nl
                num_predict = (nl.num_predict(nl.lote_de(fila) or {}) if hasattr(nl, "num_predict") else None) or num_predict
            except ImportError:
                pass
        termina_ok = None
        if firma_ok and tokens_ok:
            termina_ok = termina_bien(self.ollama, m["nombre"], m["plantilla"], fila["prompt"], fila["tokens"], num_predict, plazo, umbral)
            if not termina_ok:
                motivos.append("respuesta cortada antes de tiempo")
        # Defensa 2: el verificador genera su propia respuesta y compara el veredicto.
        # Si difiere, no se decide aquí: se repite exacto en un nodo de la misma clase de hardware.
        propio_veredicto = None
        if not motivos and not con_azar:   # con azar, cada palabra ya se comprobó contra el mismo sorteo
            _a_tiempo(plazo)
            propia = self.ollama.generar(m["nombre"], fila["prompt"], num_predict,
                                         *([m["plantilla"]] if es_dialogo(fila["prompt"]) else []))["response"]
            propio_veredicto = verify_case_v2(epoch=0, index=0, node_id=self.nombre, rule_id=RULE_ID,
                                              prompt=fila["prompt"], response=propia, marker=fila["marcador"],
                                              case_type=fila["caso_tipo"]).verdict
            propio_veredicto = g.veredicto(fila, propia) or propio_veredicto
            propio_veredicto = veredicto_de(fila["prompt"], fila["marcador"], fila["caso_tipo"], propia, propio_veredicto, juez)
        decide = {}
        if con_azar and lote_v.get("rareza") and not motivos:   # un informe falso: ¿ganaron el sorteo todas las palabras hasta el número?
            import nint_rarezas as nr
            t = fila["turnos"][0]
            if nr.lee(fila, nl.caso_de(fila)) == "F":
                decide = {"exacta": nr.exacta(self.ollama, m["nombre"], _texto(m["plantilla"], t["prompt"]),
                                              az.semilla(fila["azar"]["faro"], lote_v["id"], fila["clave_publica"], fila["lote"]["k"], 0),
                                              t["tokens"], lambda: _a_tiempo(plazo))}
        if con_azar and lote_v.get("diario") in ("probar", "repetir") and not motivos:   # lo mismo en nint_diario, de una sola respuesta
            import nint_diario as nd
            if nd.lee(fila, nl.caso_de(fila)) == "F":
                decide = {"exacta": nd.exacta(self.ollama, m["nombre"], _texto(m["plantilla"], fila["prompt"]),
                                              az.semilla(fila["azar"]["faro"], lote_v["id"], fila["clave_publica"], fila["lote"]["k"], 0),
                                              fila["tokens"], lambda: _a_tiempo(plazo))}
        disputa = propio_veredicto is not None and propio_veredicto != fila.get("veredicto")
        resultado = "RECHAZADA" if motivos else ("DISPUTA" if disputa else "ACEPTADA")
        salida = {
            "v": VERSION, "tipo": "verificacion", "nodo": self.nombre, "clave_publica": publica(clave), **equipo_publico(self.dir), **_presta(self.cfg, self.dir),
            "hora": dia(), "segundos": round(time.time() - t0, 2), "clase_hw": clase,
            **self.motor_campos(), "de_nodo": fila.get("nodo"), "de_clase_hw": fila.get("clase_hw"), "respuesta_sha256": huella,
            "caso_id": fila.get("caso_id"), "modelo": fila.get("modelo"), "umbral": umbral,
            "firma_ok": firma_ok, "tokens_ok": tokens_ok, "veredicto_ok": veredicto_ok, **medida,
            "termina_ok": termina_ok, "propio_veredicto": propio_veredicto,
            # Entre clases distintas, un caso al filo puede salir distinto en cada máquina: la aceptación
            # cruzada vale menos y el muestreo debe incluir repeticiones en la misma clase.
            "misma_clase": fila.get("clase_hw") == clase,
            # 22 dic: este verificador mide los diálogos en vivo por partes (dialogo_aceptable); la época puede no
            # contar los rechazos de diálogos de verificadores que no lo llevan (miden el máximo sobre miles de tokens)
            "medida_dialogos": 1, **({"medida_azar": az.VERSION} if con_azar else {}), **decide, **({"turnos_medida": medidas_turnos} if medidas_turnos else {}),
            "resultado": resultado, "motivos": motivos,
            # Un rechazo o una disputa se resuelve repitiendo exacto en un nodo de la misma clase de hardware.
            "siguiente": None if resultado == "ACEPTADA" else "repetir en un nodo de clase " + str(fila.get("clase_hw")),
        }
        return salida

    def _revisar_azar(self, fila: dict, m: dict, prompt: str, tokens: list, turno: int, plazo) -> dict:
        import nint_azar as az
        sem = az.semilla(fila["azar"]["faro"], fila["lote"]["id"], fila["clave_publica"], fila["lote"]["k"], turno)
        return az.verificar(self.ollama, m["nombre"], _texto(m["plantilla"], prompt), sem, tokens, lambda: _a_tiempo(plazo))

    def pendientes_red(self) -> set:
        """Respuestas que la red tiene en la muestra sin decidir (pendientes.json de la última época liquidada, que baja
        nint_enlace.py). Son las únicas cuya revisión decide un pago: se revisan antes que las demás."""
        try:
            return set(json.loads((self.dir / "pendientes-red.json").read_text()).get("ids", []))
        except (OSError, ValueError, AttributeError):
            return set()

    reintentada, saltadas_ciclo = False, frozenset()   # los pone ciclo(); fuera de él no hay nada que recordar

    def con_veredicto(self) -> set:
        """Respuestas de las que este nodo ya firmó una revisión, según sus propios ficheros de verificaciones."""
        return {v["respuesta_sha256"] for f in sorted((self.dir / "verificaciones").glob("*.jsonl")) for v in leer_jsonl(f)
                if isinstance(v, dict) and isinstance(v.get("respuesta_sha256"), str)}

    def con_sorteo(self) -> bool:
        """La red sortea quién revisa cada respuesta (red.json "confianza"): lo que no le tocó a este nodo no decide nada."""
        try:
            return json.loads((self.dir / "pendientes-red.json").read_text()).get("sorteadas") is True
        except (OSError, ValueError, AttributeError):
            return False

    def verificar_ajenas(self, clave, modelos, cuantas: int, ov: str, clase: str, solo_pendientes: bool = False) -> int:
        por_nombre = {m["nombre"]: m for m in modelos}
        no_listos = {m["nombre"] for m in self.cfg.get("modelos", [])} - set(por_nombre)
        hechas_set = set(self.estado.setdefault("verificadas", []))
        # 23 dic: una respuesta pendiente se puede volver a revisar UNA vez con el código de ahora (p. ej. tras el arreglo
        # del comprobador, PR 126): en la liquidación cuenta la última revisión de cada nodo.
        revis_set = set(self.estado.setdefault("reverificadas", []))
        # 1 ene: una pendiente que se quedó sin veredicto (pasó de su tiempo, o el modelo no estaba listo) se vuelve a intentar,
        # hasta INTENTOS_PENDIENTE veces: con pocos equipos que corran un modelo, nadie más la revisaba y no se cobraba nunca.
        # Huella -> intentos sin veredicto; 0 = ya la firmó.
        saltos = self.estado.setdefault("sin_veredicto", {})
        hechas = sin_opinar = 0
        umbral = float(self.cfg.get("umbral", 1.2))
        pares = dict(self.cfg.get("pares", {}))
        if self.cfg.get("pares_archivo"):   # lista de nodos aprobados que mantiene nint_enlace.py
            try:
                pares.update(json.loads((self.dir / self.cfg["pares_archivo"]).read_text()))
            except (OSError, ValueError):
                pass
        raices = [self.dir / "ajenos"] + [Path(r) for r in self.cfg.get("ajenos_extra", [])]
        mia = publica(clave)
        pend = self.pendientes_red()

        def filas():
            for par, pub in sorted(pares.items()):
                for archivo in sorted(f for r in raices for f in (r / par).glob("*.jsonl")):
                    for fila in leer_jsonl(archivo):
                        if fila.get("tipo") == "respuesta" and "firma" in fila:
                            yield pub, fila

        # Primero las pendientes de la red (las de mi misma clase de equipo delante: su veredicto es el que decide);
        # después, como siempre, todo lo demás en orden.
        primero, saltadas = [], []
        if pend:
            vistas = set()
            for pub, fila in filas():
                huella = sha(canon(fila))
                if huella in pend and huella not in vistas and fila.get("clave_publica") != mia:
                    vistas.add(huella)
                    (saltadas if huella in revis_set else primero).append((fila.get("clase_hw") != clase, pub, fila, huella))
            # 25 dic: entre las pendientes, antes las de lotes con "prioridad" (las que deciden un hallazgo) y, dentro, las
            # caídas (VIOLATION): son pocas y cada una necesita que otro equipo la compruebe.
            # Un lote con "revisar_antes": true (nint_lotes) va delante de todos.
            antes, prio = _lotes_prioritarios()
            prio = {*prio, *(x for x in self.diario().get("recientes") or () if str(x).startswith("diario-repetir-"))}   # solo lo que decide un caso
            def peso(x):
                f = x[2]
                lt = f.get("lote") if isinstance(f.get("lote"), dict) else {}
                return (lt.get("id") not in antes, lt.get("id") not in prio, f.get("veredicto") != "VIOLATION", x[0], x[3])
            primero.sort(key=peso)

        def otra_vez():
            """Las pendientes que este nodo se saltó, la menos intentada primero, hasta que una vuelva a fallar en este ciclo. Solo si
            el modelo está listo ahora; las apuntadas antes del 1 ene cuentan como un intento si no hay revisión firmada."""
            cand = []
            for x in saltadas if not self.reintentada else ():
                m = por_nombre.get(x[2].get("modelo"))
                if (0 < saltos.get(x[3], 1) < INTENTOS_PENDIENTE and x[3] not in self.saltadas_ciclo   # la recién saltada, al ciclo siguiente
                        and m and all(m.get(k) == x[2].get(k) for k in ("pesos_sha256", "plantilla_sha256"))):
                    cand.append((saltos.get(x[3], 1), peso(x), x))
            firmadas = self.con_veredicto() if cand else set()
            for _, _, x in sorted(cand, key=lambda c: c[:2]):
                if x[3] in firmadas:
                    saltos[x[3]] = 0
                else:
                    yield x

        def orden():
            # 2 ene: las saltadas de un lote con "prioridad" van detrás de las nuevas con "revisar_antes" y delante del resto.
            # Detrás de todas no les llegaba nunca el turno: un nodo tenía 1.040 pendientes y revisaba unas 5 por hora.
            urge = lambda x: not (peso(x)[0] and peso(x)[1])
            i = next((i for i, x in enumerate(primero) if peso(x)[0]), len(primero))
            repes = list(otra_vez()) if saltadas else []
            for grupo, repite in ((primero[:i], False), ([x for x in repes if urge(x)], True),
                                  (primero[i:], False), ([x for x in repes if not urge(x)], True)):
                for _, pub, fila, huella in grupo:
                    if repite and self.reintentada:
                        break
                    yield pub, fila, huella, True, repite
            if solo_pendientes:
                return
            for pub, fila in filas():
                yield pub, fila, sha(canon(fila)), False, False

        for pub, fila, huella, es_pend, repite in orden():
            if hechas >= cuantas or self.memoria_corta() or self.sin_tiempo():
                break
            if not repite and ((huella in revis_set) if es_pend else (huella in hechas_set)):
                continue
            if es_pend and fila.get("modelo") in no_listos:
                continue   # 2 ene: sin apuntarla. Un ciclo sin el modelo daba por saltadas de golpe todas sus pendientes
            if es_dialogo(fila.get("prompt")) and not le_tocan_dialogos(self.generador(), fila, mia):
                continue   # sin apuntarla: si este nodo pasa a ser rápido, la verifica
            if es_caso_fijo(fila) and self.generador():
                continue   # 24 dic: con generador, la época descarta los casos fijos (apps viejas): revisarlos no sirve de
                # nada y a un equipo lento le comía el ciclo (Mac Intel: 2 revisiones del 4B = casi todo el ciclo)
            lt = fila.get("lote")
            tarea = f"revisar|{fila.get('modelo')}|{lt.get('id') if isinstance(lt, dict) else ''}"[:200]
            if not self.cabe(tarea):
                continue   # sin apuntarla: la revisa en el ciclo siguiente
            t0 = time.time()
            try:
                salida = self.revisar(fila, clave, pub, por_nombre, umbral, ov, clase)
                sin_opinar += es_pend and salida is None
            except FueraDePlazo:   # se salta (la revisa otro nodo) y cuenta como una de esta ronda
                self.registrar(f"revisión de {fila.get('nodo')} ({fila.get('modelo')}) saltada: pasó de su tope de tiempo")
                salida = None
                hechas += 1
            if salida is not None:
                anexar(self.dir / "verificaciones" / f"{hoy()}.jsonl", firmar(clave, salida))
                self.apuntar_tardanza(tarea, time.time() - t0)
                hechas += 1
            hechas_set.add(huella)
            if es_pend:
                revis_set.add(huella)
                self.estado["reverificadas"] = sorted(revis_set & pend)   # solo las que siguen pendientes
                if salida is None:
                    self.saltadas_ciclo = self.saltadas_ciclo | {huella}
                    self.reintentada = self.reintentada or repite
                saltos[huella] = 0 if salida is not None else saltos.get(huella, 1 if repite else 0) + 1
                for x in [x for x in saltos if x not in pend]:
                    del saltos[x]
            self.estado["verificadas"] = sorted(hechas_set)
            self.guardar_estado()
        if sin_opinar:
            self.registrar(f"{sin_opinar} pendientes sin veredicto: el modelo no estaba listo o este nodo no las puede comprobar")
        return hechas

    def votar_escaladas(self, clave, modelos, ov: str, clase: str, cuantas: int = 2) -> int:
        """Regla 8: re-ejecuta los recibos en escalada (lista que baja nint_enlace.py del buzón) y
        firma un voto por cada uno con el mensaje que comprueba la cadena. Un voto por recibo."""
        info = {}
        try:
            info = json.loads((self.dir / "escaladas-abiertas.json").read_text())
        except (OSError, ValueError):
            return 0
        mia = publica(clave)
        votadas = set(self.estado.setdefault("votadas", []))
        pendientes = {r: e for r, e in info.get("abiertas", {}).items() if r not in votadas and e.get("productor") != mia}
        if not pendientes or not info.get("chain_id"):
            return 0
        import nint_escalada as es
        por_nombre = {m["nombre"]: m for m in modelos}
        umbral = float(self.cfg.get("umbral", 1.2))
        raices = [self.dir / "ajenos"] + [Path(r) for r in self.cfg.get("ajenos_extra", [])]
        hechos = 0
        for archivo in sorted(f for r in raices for f in r.rglob("*.jsonl")):
            for fila in leer_jsonl(archivo):
                if hechos >= cuantas or not pendientes:
                    return hechos
                if fila.get("tipo") != "respuesta":
                    continue
                rid = sha(canon(fila))
                if rid not in pendientes or (es_dialogo(fila.get("prompt")) and not le_tocan_dialogos(self.generador(), fila, mia)):
                    continue
                try:
                    salida = self.revisar(fila, clave, pendientes[rid]["productor"], por_nombre, umbral, ov, clase)
                except FueraDePlazo:
                    self.registrar(f"voto de escalada {rid[:12]} saltado: pasó de su tope de tiempo")
                    salida = None   # sin voto; se marca para no repetirlo en cada ronda
                del pendientes[rid]
                votadas.add(rid)
                if salida is None:   # sin el modelo exacto no se puede votar
                    continue
                acepta = salida["resultado"] == "ACEPTADA"
                digest = sha(canon({k: salida.get(k) for k in ("resultado", "motivos", "propio_veredicto", "max_gap",
                                                                "sin_encaje", "termina_ok", "veredicto_ok")}))
                voto = {"tipo": "voto_escalada", "clave_publica": mia, "recibo": rid, "acepta": acepta, "digest": digest,
                        "firma": clave.sign(es.mensaje_voto(info["chain_id"], rid, acepta, digest)).hex()}
                anexar(self.dir / "escaladas" / "votos.jsonl", voto)
                self.estado["votadas"] = sorted(votadas)
                self.guardar_estado()
                hechos += 1
        return hechos

    def motor_campos(self) -> dict:
        """Con qué motor se hizo el registro (la época solo paga los del motor aprobado por la red)."""
        return {"motor_huella": self.motor_huella} if getattr(self, "motor_huella", None) else {}

    def preparar_motor(self, resumen: dict):
        """El motor activo de la red (motor.json, que baja nint_enlace.py del buzón): llama.cpp verificado
        por sha256 si la red lo aprobó; si no, el Ollama de siempre."""
        self.motor_huella, self.motor_nombre = None, None
        if self.motor_local:
            self.motor_nombre = self.motor_local
            resumen["motor"] = self.motor_local
            return
        try:
            info = json.loads((self.dir / "motor.json").read_text())
        except (OSError, ValueError):
            return
        try:
            import nint_motor as mo
        except ImportError:
            self.registrar("la red fija un motor y a este nodo le falta nint_motor.py: actualiza el nodo")
            return
        activo = info.get("activo") or {}
        man = activo.get("manifiesto") or {}
        if man.get("motor") == "llamacpp":
            motor, version, h = mo.motor_del_nodo(activo, self.ollama, self.cfg["modelos"], self.dir, self.dir_pesos())
            self.ollama_sistema, self.ollama, self.motor_nombre, self.motor_huella = self.ollama, motor, version, h
        elif man.get("motor") == "ollama":
            try:
                ov = self.ollama.version()
            except Exception:
                return
            if ov == man.get("ollama"):
                self.motor_huella = activo.get("huella")
            else:
                self.registrar(f"la red usa Ollama {man.get('ollama')} y este nodo tiene {ov}: actualiza el nodo")
        resumen["motor"] = self.motor_nombre or (f"ollama-{man.get('ollama')}" if self.motor_huella else "sin fijar")

    def dir_pesos(self) -> Path:
        """Donde están los GGUF por sha256 (los mismos ficheros que guarda Ollama)."""
        if self.cfg.get("dir_pesos"):
            return Path(self.cfg["dir_pesos"]).expanduser()
        for d in (self.dir.parent / "modelos" / "blobs", Path.home() / ".ollama" / "models" / "blobs",
                  Path("/usr/share/ollama/.ollama/models/blobs")):
            if d.is_dir():
                return d
        return Path.home() / ".ollama" / "models" / "blobs"

    def evolucionar_motor(self, clave, resumen: dict):
        """Ensayo, propuesta y voto automáticos de las versiones candidatas del motor (nint_motor.py).
        Lo firmado queda en motor/salida.jsonl y nint_enlace.py lo sube al buzón."""
        if self.motor_local:
            return
        # La app de la Store no baja programas. Además, al llama-server.exe oficial que se bajaba aquí le falta el runtime
        # de Visual C++: en un Windows nuevo salía «falta VCRUNTIME140.dll» al acabar la primera ronda (23 dic).
        if self.cfg.get("sin_descargar_motores"):
            return
        try:
            info = json.loads((self.dir / "motor.json").read_text())
        except (OSError, ValueError):
            return
        if not info.get("candidatos") or not info.get("chain_id"):
            return
        try:
            import nint_motor as mo
        except ImportError:
            return
        activo = self.ollama
        modelos = [m for m in self.cfg["modelos"] if not m.get("laboratorio")]

        def ensayar(man):
            exe = mo.instalar(man, self.dir / "motores")
            cand = mo.LlamaCpp(exe, man["version"], modelos, self.dir_pesos()) if man["motor"] == "llamacpp" else None
            if cand is None:
                return {"aprobado": None, "fallos": ["solo se ensayan motores que el nodo instala él mismo"]}
            try:
                return mo.ensayo(cand, activo, modelos, self.orden_casos(), float(self.cfg.get("umbral", 1.2)))
            finally:
                cand.parar()

        pub = publica(clave)
        hechas = 0
        for acc in mo.decidir(info, self.estado, ensayar):
            fila = mo.propuesta(clave, pub, info["chain_id"], acc[1]) if acc[0] == "propuesta" \
                else mo.voto(clave, pub, info["chain_id"], acc[1], acc[2])
            anexar(self.dir / "motor" / "salida.jsonl", fila)
            hechas += 1
        self.guardar_estado()
        resumen["motor_firmado"] = hechas

    def subir_ya(self) -> bool:
        """25 dic: el guion del ciclo sube todo al acabar; una época se cerró 95 s antes de que llegaran las 24 pruebas
        pagadas de un Mac, que cobró 0 esa hora. Se suben en cuanto están hechas, con la misma orden que usa el guion. Solo
        si junto a nodo.json está el fichero «url» (Mac y Linux) o NINT_URL; nunca con NINT_SOLO_BAJAR. Si falla, no pasa
        nada: el guion vuelve a subir al acabar. Aquí no se está escribiendo nada a la vez (el ciclo espera)."""
        if os.environ.get("NINT_SOLO_BAJAR") or self.cfg.get("subir_pronto") is False:
            return False
        cp = getattr(self, "config_path", None)
        if cp is None:
            return False
        f = cp.parent / "url"
        try:
            url = f.read_text(encoding="utf-8").strip() if f.exists() else os.environ.get("NINT_URL", "").strip()
        except OSError:
            return False
        enlace = Path(__file__).resolve().parent / "nint_enlace.py"
        if not url.startswith("https://") or not enlace.exists():
            return False
        import subprocess
        try:
            return subprocess.run([sys.executable, str(enlace), "--config", str(cp), "--url", url, "sincronizar"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180).returncode == 0
        except Exception:
            return False

    def ciclo(self) -> dict:
        self.dir.mkdir(parents=True, exist_ok=True)
        if (self.dir / "trasladado.json").exists():    # el nodo funciona ahora en otro equipo (nint_copia)
            return {"hora": ahora(), "saltado": "trasladado a otro equipo"}
        cerrojo = self.dir / ".cerrojo"
        try:
            fd = os.open(cerrojo, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode()); os.close(fd)
        except FileExistsError:
            if not cerrojo_huerfano(cerrojo) and time.time() - cerrojo.stat().st_mtime < 3 * 3600:
                return {"saltado": "otro ciclo en marcha"}
            cerrojo.unlink(); return self.ciclo()
        resumen = {"hora": ahora()}
        try:
            clave = cargar_clave(self.dir / "clave.pem")
            self.reintentada, self.saltadas_ciclo = False, set()    # verificar_ajenas: las saltadas, hasta que una vuelva a fallar
            self.usar_ollama_propio(resumen)
            try:
                ov = self.ollama.version()
            except Exception as exc:
                resumen["error"] = f"Ollama no responde: {exc}"
                return resumen
            self.preparar_motor(resumen)
            if self.motor_nombre:
                ov = self.motor_nombre
            clase = clase_hardware(self.motor_nombre, self.cfg.get("acelerador"))
            modelos = self.con_modelos()
            resumen["modelos"] = [m["nombre"] for m in modelos]
            resumen["votos_escalada"] = self.votar_escaladas(clave, modelos, ov, clase)
            # Trabajo continuo (19 dic): las pruebas no se paran en un número fijo; el ciclo sigue hasta acabar las de la
            # época o hasta segundos_ciclo (un poco menos que el intervalo del lanzador, que no solapa ciclos).
            # "continuo": false vuelve al número fijo de por_ciclo.
            continuo = bool(self.cfg.get("continuo", True))
            segundos = segundos_ciclo(self.cfg)
            self.limite = limite_turno(self.cfg, time.time()) if continuo else None
            if self.limite is not None:   # lo que gastó el guion antes de llegar aquí también cuenta
                segundos = max(1, min(segundos, int(self.limite - time.time())))
            self.hasta = time.time() + segundos if continuo else None
            self.hasta_lotes = (time.time() + float(self.cfg.get("fraccion_lotes", 0.6)) * segundos
                                if continuo else None)
            # 25 dic: lo primero del ciclo, las pruebas pagadas de la época (unos minutos), en todos los nodos con generador:
            # en un Mac rápido, la ronda de revisiones del principio (verificar_por_ciclo 10, revisiones de lote del modelo
            # que razona de ~5 min) se comía el ciclo entero y la época salía a 0.
            if continuo:
                resumen["generadas"] = self.generar_propias(clave, modelos, 10**6, ov, clase, solo_pruebas=True)
                if resumen["generadas"]:
                    resumen["subidas_pronto"] = self.subir_ya()
            # La ronda de revisiones del principio, con tope de tiempo (un cuarto del ciclo) en todos los nodos con
            # generador (antes solo en los lentos). Lo pendiente se sigue revisando al final (fraccion_lotes).
            hasta = self.hasta
            if hasta is not None and self.generador():
                self.hasta = min(hasta, time.time() + int(self.cfg.get("segundos_revision_inicial", segundos // 4)))
            # con sorteo, todas las que le tocaron y ninguna de relleno; si no le tocó ninguna, una suelta: así la red ve que
            # sigue revisando
            sorteo = self.con_sorteo()
            resumen["verificadas"] = self.verificar_ajenas(clave, modelos, 10**6, ov, clase, True) if sorteo else 0
            if not resumen["verificadas"]:
                resumen["verificadas"] = self.verificar_ajenas(clave, modelos, 1 if sorteo else int(self.cfg.get("verificar_por_ciclo", 2)), ov, clase)
            self.hasta = hasta
            resumen["generadas"] = resumen.get("generadas", 0) + self.generar_propias(
                clave, modelos, 10**6 if continuo else int(self.cfg.get("por_ciclo", 2)), ov, clase)
            if continuo and not self.sin_tiempo() and self.hasta_lotes is not None:
                # 25 dic: los lotes pararon en su parte del ciclo: primero las pendientes de la red (las que deciden un pago
                # o un hallazgo); acabadas, se vuelve a los lotes con el resto del ciclo (ningún equipo parado).
                resumen["verificadas"] += self.verificar_ajenas(clave, modelos, 10**6, ov, clase, solo_pendientes=True)
                self.hasta_lotes = None
                if not self.sin_tiempo():
                    resumen["generadas"] += self.generar_propias(clave, modelos, 10**6, ov, clase)
            if continuo and not self.sin_tiempo():   # quedó tiempo: más verificaciones ajenas; con sorteo, solo las suyas que no cupieron
                resumen["verificadas"] += self.verificar_ajenas(clave, modelos, 10**6, ov, clase, *([True] if sorteo else []))
            self.evolucionar_motor(clave, resumen)
            self.rematar_bajada()
            if self.sin_memoria and not resumen["verificadas"] and not resumen["generadas"]:
                resumen["sin_memoria"] = self.sin_memoria   # la app lo dice en la ventana (antes seguía en «Trabajando»)
        except Exception as exc:
            resumen["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            if self.motor_local:
                try:
                    self.ollama.parar()
                except Exception:
                    pass
            if getattr(self, "ollama_sistema", None) is not None and self.ollama is not self.ollama_sistema:
                try:
                    self.ollama.parar()
                except Exception:
                    pass
                self.ollama = self.ollama_sistema
            self.estado["ultimo_ciclo"] = resumen
            self.estado.setdefault("ciclos", 0)
            self.estado["ciclos"] += 1
            self.guardar_estado()
            anexar(self.dir / "ciclos.jsonl", resumen)
            cerrojo.unlink(missing_ok=True)
        return resumen

    def informe(self) -> dict:
        propias = [f for p in sorted((self.dir / "propios").glob("*.jsonl")) for f in leer_jsonl(p)]
        verifs = [f for p in sorted((self.dir / "verificaciones").glob("*.jsonl")) for f in leer_jsonl(p)]
        rep = [f["repite_igual"] for f in propias if f.get("repite_igual") is not None]
        return {"nodo": self.nombre, "ciclos": self.estado.get("ciclos", 0), "ultimo_ciclo": self.estado.get("ultimo_ciclo"),
                "respuestas_propias": len(propias),
                "violaciones_detectadas": sum(f["veredicto"] == "VIOLATION" for f in propias),
                "repeticiones": {"total": len(rep), "iguales": sum(rep)},
                "verificaciones": {"total": len(verifs), "aceptadas": sum(v["resultado"] == "ACEPTADA" for v in verifs),
                                   "rechazadas": sum(v["resultado"] == "RECHAZADA" for v in verifs),
                                   "disputas": sum(v["resultado"] == "DISPUTA" for v in verifs)}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("orden", choices=("ciclo", "clave", "estado"))
    a = ap.parse_args()
    nodo = Nodo(a.config)
    if a.orden == "clave":
        p = nodo.dir / "clave.pem"
        print(publica(cargar_clave(p)) if p.exists() else crear_clave(p))
    elif a.orden == "ciclo":
        r = nodo.ciclo(); print(json.dumps(r, ensure_ascii=False))
        sys.exit(1 if "error" in r else 0)
    else:
        print(json.dumps(nodo.informe(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
