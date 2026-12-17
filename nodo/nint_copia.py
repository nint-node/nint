"""Copia y traspaso del nodo NINT: seguir siendo el mismo nodo en otro equipo, sin Keplr.

El nodo es su llave (datos/clave.pem): con ella van su saldo, sus invitados y su número de fundador.
Esa llave solo firma el trabajo del nodo; no es un monedero (los NINT se cobran en la cuenta que se
elige con el código de reclamo), así que la app sigue sin guardar llaves de dinero.

Dos maneras, las dos con el equipo viejo todavía funcionando:

  Copia del nodo     un archivo .nint cifrado con una contraseña que elige la persona (scrypt + AES-GCM).
                     Se puede guardar en iCloud, Drive o en el correo: sin la contraseña no sirve.
  Pasar a otro equipo el equipo viejo enseña un código de un solo uso (20 letras, 100 bits); la copia,
                     cifrada con ese código, espera en el buzón como mucho 1 hora y se borra al recogerla.
                     El buzón no puede abrirla: solo guarda la copia cifrada y un resumen del código.

Al recuperar, el equipo nuevo se presenta a la red con un «traslado» firmado por la llave (clave, equipo,
hora). Desde ahí el buzón solo acepta trabajo de ese equipo; el viejo lo ve en su siguiente ciclo, deja
una marca (datos/trasladado.json) y deja de trabajar. Así nunca hay dos equipos con la misma llave.

Uso (pruebas; las apps usan las funciones):
  nint_copia.py --config nodo.json guardar --archivo copia.nint          (contraseña por la entrada estándar)
  nint_copia.py --config nodo.json --url https://nint.ch recuperar --archivo copia.nint
  nint_copia.py --config nodo.json --url https://nint.ch enviar          imprime el código
  nint_copia.py --config nodo.json --url https://nint.ch recibir         (código por la entrada estándar)
  nint_copia.py --config nodo.json --url https://nint.ch anunciar | comprobar
  nint_copia.py --config nodo.json anteriores        nodos apartados en este equipo
  nint_copia.py --config nodo.json --url https://nint.ch volver --archivo datos/clave-anterior-….pem
"""
import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))

from cryptography.hazmat.primitives import serialization                     # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives.ciphers.aead import AESGCM                # noqa: E402
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt                  # noqa: E402

FORMATO = "nint-copia-nodo"
N_CONTRASENA = 2 ** 17          # ~128 MB y ~0,5 s: adivinar contraseñas sale muy caro
N_CODIGO = 2 ** 14              # el código ya tiene 100 bits al azar
MIN_CONTRASENA = 8
ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # sin I, O, 0 ni 1 (se confunden al copiarlo)
LARGO_CODIGO = 20
TRASPASO_MAX = 3600             # el código caduca en 1 h (TRASPASO_SEG del buzón)
VIGILAR_SEG = 5                 # mientras se ve el código, cada cuánto se pregunta si ya se usó
MARCA, EQUIPO = "trasladado.json", "equipo.id"
ESPERA = "esperando-nodo"       # «Ya tengo un nodo»: este equipo no crea llave propia hasta que llegue la suya
GUARDAR_ANTES = ("propios", "verificaciones", "estado.json", "enlace.json", "ciclos.jsonl", "pares.json")


class ErrorCopia(Exception):
    """Error con un código corto que la ventana traduce: contrasena, archivo, codigo, caducado, red."""
    def __init__(self, codigo: str, detalle: str = ""):
        super().__init__(f"{codigo}: {detalle}" if detalle else codigo)
        self.codigo = codigo


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def ahora() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def publica(clave: Ed25519PrivateKey) -> str:
    return clave.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _de64(s) -> bytes:
    return base64.b64decode(str(s), validate=True)


# ---------------------------------------------------------------- cifrado

def _llave(secreto: str, sal: bytes, n: int) -> bytes:
    return Scrypt(salt=sal, length=32, n=n, r=8, p=1).derive(secreto.encode("utf-8"))


def cifrar(pem: bytes, secreto: str, n: int = N_CONTRASENA, extra: dict | None = None) -> dict:
    clave = serialization.load_pem_private_key(pem, None)
    cab = {"formato": FORMATO, "v": 1, "clave_publica": publica(clave), "creada": ahora(),
           "kdf": {"tipo": "scrypt", "n": n, "r": 8, "p": 1, "sal": _b64(secrets.token_bytes(16))},
           "nonce": _b64(secrets.token_bytes(12)), **(extra or {})}
    k = _llave(secreto, _de64(cab["kdf"]["sal"]), n)
    return dict(cab, cifrado=_b64(AESGCM(k).encrypt(_de64(cab["nonce"]), pem, canon(cab))))


def descifrar(copia: dict, secreto: str) -> bytes:
    """Devuelve el PEM de la llave. La cabecera va autenticada: si alguien la toca, no abre."""
    try:
        if copia.get("formato") != FORMATO or copia.get("v") != 1:
            raise ErrorCopia("archivo", "no es una copia de un nodo NINT")
        kdf = copia["kdf"]
        n = int(kdf["n"])
        if kdf.get("tipo") != "scrypt" or n not in (N_CODIGO, N_CONTRASENA) or kdf.get("r") != 8 or kdf.get("p") != 1:
            raise ErrorCopia("archivo", "parámetros desconocidos")
        cab = {k: v for k, v in copia.items() if k != "cifrado"}
        k = _llave(secreto, _de64(kdf["sal"]), n)
    except (KeyError, TypeError, ValueError) as exc:
        raise ErrorCopia("archivo", str(exc))
    try:
        pem = AESGCM(k).decrypt(_de64(copia["nonce"]), _de64(copia["cifrado"]), canon(cab))
    except Exception:
        raise ErrorCopia("contrasena")
    if publica(serialization.load_pem_private_key(pem, None)) != copia.get("clave_publica"):
        raise ErrorCopia("archivo", "la llave no es la que dice la copia")
    return pem


# ---------------------------------------------------------------- equipo y marca de traslado

def carpeta(config: Path) -> Path:
    cfg = json.loads(Path(config).read_text(encoding="utf-8"))
    return (Path(config).parent / cfg.get("dir", "datos")).resolve()


def equipo(d: Path) -> str:
    """Identificador al azar de esta instalación (no dice nada del equipo). Se crea la primera vez."""
    f = Path(d) / EQUIPO
    try:
        e = f.read_text().strip()
        if len(e) == 32 and all(c in "0123456789abcdef" for c in e):
            return e
    except OSError:
        pass
    e = secrets.token_hex(16)
    Path(d).mkdir(parents=True, exist_ok=True)
    f.write_text(e)
    return e


def esperando(d: Path) -> bool:
    """True si en este equipo dijeron «Ya tengo un nodo» y su llave todavía no ha llegado (copia o código).
    Mientras tanto nadie crea una llave nueva ni pide el alta: así no queda un nodo provisional en la red."""
    d = Path(d)
    return (d / ESPERA).exists() and not (d / "clave.pem").exists()


def esperar_nodo(d: Path, si: bool = True):
    d = Path(d); d.mkdir(parents=True, exist_ok=True)
    if si:
        (d / ESPERA).write_text(ahora())
    else:
        (d / ESPERA).unlink(missing_ok=True)


def trasladado(d: Path) -> dict | None:
    """Si la red dice que este nodo ahora funciona en otro equipo: {"hora": …}. Si no, None."""
    try:
        return json.loads((Path(d) / MARCA).read_text())
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- red

def _ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def pedir(url: str, datos: dict | None = None, timeout=60) -> dict:
    cuerpo = json.dumps(datos).encode() if datos is not None else None
    req = urllib.request.Request(url, cuerpo, {"Content-Type": "application/json"} if cuerpo else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx() if url.startswith("https") else None) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise ErrorCopia("caducado", e.read().decode(errors="replace")[:200])
        raise ErrorCopia("red", f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")
    except (OSError, ValueError) as exc:
        raise ErrorCopia("red", str(exc))


def anunciar(config: Path, url: str) -> dict:
    """«Este nodo funciona ahora en este equipo», firmado por la llave del nodo."""
    d = carpeta(config)
    clave = serialization.load_pem_private_key((d / "clave.pem").read_bytes(), None)
    fila = {"tipo": "traslado", "clave_publica": publica(clave), "equipo": equipo(d), "hora": ahora()}
    fila["firma"] = clave.sign(canon(fila)).hex()
    return pedir(url.rstrip("/") + "/v1/traslado", fila)


def comprobar(config: Path, url: str) -> bool:
    """¿Se ha llevado alguien este nodo a otro equipo? Si sí, deja la marca y devuelve True."""
    d = carpeta(config)
    clave = serialization.load_pem_private_key((d / "clave.pem").read_bytes(), None)
    r = pedir(url.rstrip("/") + f"/v1/traslado/{publica(clave)}")
    if r.get("equipo") and r["equipo"] != equipo(d):
        (d / MARCA).write_text(json.dumps({"hora": r.get("hora"), "visto": ahora()}))
        return True
    return False


# ---------------------------------------------------------------- copia en archivo

def comprobar_contrasena(contrasena: str):
    if len(contrasena or "") < MIN_CONTRASENA:
        raise ErrorCopia("corta")


def guardar(config: Path, archivo: Path, contrasena: str) -> str:
    comprobar_contrasena(contrasena)
    d = carpeta(config)
    copia = cifrar((d / "clave.pem").read_bytes(), contrasena)
    archivo = Path(archivo)
    tmp = archivo.with_name(archivo.name + ".tmp")
    tmp.write_text(json.dumps(copia, indent=1))
    tmp.replace(archivo)
    return copia["clave_publica"]


def instalar(config: Path, pem: bytes) -> str:
    """Pone esta llave como la del nodo. La llave que hubiera y su trabajo local se apartan (no se borran)."""
    config = Path(config)
    d = carpeta(config)
    pub = publica(serialization.load_pem_private_key(pem, None))
    actual = d / "clave.pem"
    sello, n = time.strftime("%Y%m%d-%H%M%S"), 1
    while (d / f"clave-anterior-{sello}.pem").exists() or (d / f"antes-de-recuperar-{sello}").exists():
        n += 1                                    # dos cambios en el mismo segundo: no pisar nada
        sello = time.strftime("%Y%m%d-%H%M%S") + f"-{n}"
    if actual.exists():
        vieja = publica(serialization.load_pem_private_key(actual.read_bytes(), None))
        if vieja != pub:
            # Con qué instalación de este equipo trabajaba: así, antes de volver a ella, se sabe si sigue siendo
            # la última que la red conoce para ese nodo o si el nodo funciona ahora en otro equipo.
            (d / f"clave-anterior-{sello}.equipo").write_text(equipo(d))
            actual.replace(d / f"clave-anterior-{sello}.pem")
            aparte = d / f"antes-de-recuperar-{sello}"
            for nombre in GUARDAR_ANTES:          # trabajo firmado con la otra llave: que no se mezcle
                if (d / nombre).exists():
                    aparte.mkdir(exist_ok=True)
                    (d / nombre).replace(aparte / nombre)
    else:
        vieja = None
        d.mkdir(parents=True, exist_ok=True)
    if vieja != pub:
        tmp = d / "clave.pem.tmp"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(pem)
        tmp.replace(actual)
    (d / ESPERA).unlink(missing_ok=True)
    (d / EQUIPO).write_text(secrets.token_hex(16))   # instalación nueva para la red (también en el mismo equipo)
    (d / MARCA).unlink(missing_ok=True)
    cfg = json.loads(config.read_text(encoding="utf-8"))
    if cfg.get("nodo") in ("nuevo", (vieja or "")[:16]) or not cfg.get("nodo"):
        cfg["nodo"] = pub[:16]
        config.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    return pub


def _instalar_y_anunciar(config: Path, url: str | None, pem: bytes) -> dict:
    pub = instalar(config, pem)
    anuncio = None
    if url:
        try:
            anuncio = anunciar(config, url)
        except ErrorCopia as exc:          # sin red: se repite en el ciclo (nint_enlace lo anuncia si falta)
            anuncio = {"error": str(exc)}
            (carpeta(config) / "traslado-pendiente").write_text(ahora())
    return {"clave": pub, "anuncio": anuncio}


def recuperar(config: Path, archivo: Path, contrasena: str, url: str | None) -> dict:
    try:
        copia = json.loads(Path(archivo).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ErrorCopia("archivo", str(exc))
    return _instalar_y_anunciar(config, url, descifrar(copia, contrasena))


# ---------------------------------------------------------------- volver a un nodo apartado

def actual(config: Path) -> str | None:
    try:
        return publica(serialization.load_pem_private_key((carpeta(config) / "clave.pem").read_bytes(), None))
    except (OSError, ValueError, TypeError):
        return None


def anteriores(config: Path) -> list:
    """Nodos que estuvieron en este equipo y se apartaron al recuperar otro (clave-anterior-*.pem), del más
    reciente al más antiguo, sin repetir y sin el actual: [{"archivo", "clave", "fecha"}]."""
    d, ya, out = carpeta(config), {actual(config)}, []
    for f in sorted(d.glob("clave-anterior-*.pem"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            pub = publica(serialization.load_pem_private_key(f.read_bytes(), None))
        except (OSError, ValueError, TypeError):
            continue
        if pub in ya:
            continue
        ya.add(pub)
        out.append({"archivo": str(f), "clave": pub,
                    "fecha": dt.datetime.fromtimestamp(f.stat().st_mtime, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    return out


def donde(archivo: Path, pub: str, url: str | None) -> str | None:
    """¿Dónde funciona ahora el nodo de esa llave apartada? "aqui": la red no lo tiene en ningún otro equipo
    (nunca se trasladó, o su último traslado es el de esta instalación). "otro": funciona en otro equipo
    (p. ej. su dueño se lo llevó con un código): volver aquí lo apagaría allí. None: sin red, no se sabe."""
    if not url:
        return None
    try:
        r = pedir(url.rstrip("/") + f"/v1/traslado/{pub}", timeout=20)
    except Exception:
        return None
    eq = r.get("equipo") if isinstance(r, dict) else None
    if not eq:
        return "aqui"
    try:
        mio = Path(archivo).with_suffix(".equipo").read_text().strip()
    except OSError:
        mio = ""                                # apartada con una versión anterior: no se sabe → no es seguro
    return "aqui" if mio and mio == eq else "otro"


def volver(config: Path, archivo: Path, url: str | None) -> dict:
    """Vuelve a ser el nodo de esa llave apartada. El nodo actual se aparta igual (no se borra), así que se
    puede ir y volver las veces que haga falta. La red pasa a aceptar el trabajo de ese nodo desde aquí.
    Solo si ese nodo no funciona ahora en otro equipo (donde() == "aqui"): si no, se le quitaría a quien lo usa."""
    archivo = Path(archivo)
    if archivo.parent != carpeta(config) or not archivo.name.startswith("clave-anterior-"):
        raise ErrorCopia("archivo", "no es una llave apartada de este equipo")
    try:
        pem = archivo.read_bytes()
        pub = publica(serialization.load_pem_private_key(pem, None))
    except (OSError, ValueError, TypeError) as exc:
        raise ErrorCopia("archivo", str(exc))
    lugar = donde(archivo, pub, url)
    if lugar is None:
        raise ErrorCopia("red", "sin conexión: no se puede comprobar si ese nodo funciona en otro equipo")
    if lugar == "otro":
        raise ErrorCopia("en_otro")
    res = _instalar_y_anunciar(config, url, pem)
    archivo.unlink(missing_ok=True)       # ahora es clave.pem; la que había quedó como otra clave-anterior
    archivo.with_suffix(".equipo").unlink(missing_ok=True)
    return res


# ---------------------------------------------------------------- traspaso con código

def normalizar(codigo: str) -> str:
    c = "".join(ch for ch in (codigo or "").upper() if ch.isalnum())
    if len(c) != LARGO_CODIGO or any(ch not in ALFABETO for ch in c):
        raise ErrorCopia("codigo")
    return c


def bonito(codigo: str) -> str:
    return "-".join(codigo[i:i + 4] for i in range(0, len(codigo), 4))


def id_traspaso(codigo: str) -> str:
    return hashlib.sha256(b"nint-traspaso\0" + codigo.encode()).hexdigest()[:32]


def enviar(config: Path, url: str) -> dict:
    d = carpeta(config)
    codigo = "".join(secrets.choice(ALFABETO) for _ in range(LARGO_CODIGO))
    copia = cifrar((d / "clave.pem").read_bytes(), codigo, N_CODIGO)
    r = pedir(url.rstrip("/") + "/v1/traspaso", {"id": id_traspaso(codigo), "copia": copia})
    return {"codigo": bonito(codigo), "caduca": r.get("caduca")}


def recibir(config: Path, url: str, codigo: str) -> dict:
    c = normalizar(codigo)
    r = pedir(url.rstrip("/") + f"/v1/traspaso/{id_traspaso(c)}")
    copia = r.get("copia") if isinstance(r, dict) else None
    if not isinstance(copia, dict):
        raise ErrorCopia("caducado")
    try:
        pem = descifrar(copia, c)
    except ErrorCopia as exc:
        raise ErrorCopia("codigo" if exc.codigo == "contrasena" else exc.codigo)
    return _instalar_y_anunciar(config, url, pem)


# ---------------------------------------------------------------- ventana (común a Mac y Windows)

TEXTOS = {
    "es": {
        "title": "Copia y traspaso del nodo",
        "intro": "Tu nodo es su llave: con ella van tus NINT, tus invitados y tu número de fundador. "
                 "Guárdala ahora, mientras este equipo funciona.",
        "backup_h": "Copia del nodo",
        "backup_note": "Un archivo protegido con una contraseña que eliges tú. Puedes guardarlo en iCloud, "
                       "Google Drive o mandártelo por correo: sin la contraseña no sirve para nada. "
                       "Si pierdes la contraseña, nadie puede recuperarla. El archivo no se abre con doble clic: se usa desde aquí, con «Recuperar desde una copia».",
        "backup_save": "Guardar copia del nodo…", "backup_load": "Recuperar desde una copia…",
        "move_h": "Pasar a otro equipo",
        "move_note": "Instala NINT en el equipo nuevo y escribe allí el código que sale aquí. "
                     "El código vale una sola vez y caduca en 1 hora.",
        "move_send": "Mostrar código para el equipo nuevo", "move_recv": "Tengo un código",
        "moved_now": "Listo: tu nodo ya funciona en el otro equipo. Este equipo deja de trabajar para él ahora mismo.",
        "intro_bring": "Trae aquí tu nodo: seguirás siendo el mismo, con tus NINT, tus invitados y tu número de fundador.",
        "bring_file_h": "Con la copia del nodo",
        "bring_file_note": "El archivo .nint que guardaste (iCloud, Google Drive, correo…) y su contraseña.",
        "bring_code_h": "Con un código del otro equipo",
        "bring_code_note": "Si el otro equipo aún funciona: ábrelo, ve a Detalles → Copia y traspaso → «Mostrar código para el equipo nuevo» y escribe aquí el código. El otro equipo deja de trabajar para el nodo.",
        "welcome_h": "Bienvenido a NINT",
        "welcome_q": "¿Es tu primer nodo, o ya tienes uno en otro equipo?",
        "welcome_note": "Si ya tienes un nodo, tráelo con su copia o con un código: seguirás siendo el mismo nodo, con tus NINT y tus invitados.",
        "start_new": "Empezar un nodo nuevo", "have_node": "Ya tengo un nodo",
        "pw": "Contraseña (mínimo 8 caracteres)", "pw2": "Repite la contraseña", "pw_open": "Contraseña de la copia",
        "ok": "Aceptar", "cancel": "Cancelar", "working": "Un momento…",
        "saved": "Copia guardada. Guárdala junto con tu contraseña en un sitio seguro. Es un archivo cifrado: no se abre con doble clic, se usa desde NINT con «Recuperar desde una copia».",
        "code_title": "Código para el equipo nuevo",
        "code_note": "Escríbelo en la app NINT del equipo nuevo (Detalles → Copia y traspaso → Tengo un código). "
                     "Caduca a las {h}. Cuando el equipo nuevo lo use, este equipo dejará de trabajar para este nodo.",
        "code_ask": "Código que salió en el otro equipo",
        "confirm": "Este equipo pasará a ser el nodo {c}.\n\nEl nodo que tiene ahora ({a}) se aparta: no se borra, pero deja "
                   "de trabajar aquí hasta que vuelvas a él con «Volver al nodo anterior». Te recomendamos guardar antes su copia.\n\n"
                   "El otro equipo dejará de trabajar para el nodo {c}.",
        "go_on": "Seguir", "save_first": "Guardar antes su copia",
        "prev_h": "Nodos apartados en este equipo",
        "prev_note": "Al recuperar otro nodo aquí, el que había se apartó sin borrarse. Puedes volver a él cuando quieras.",
        "prev_btn": "Volver al nodo {c}",
        "back_confirm": "Este equipo volverá a ser el nodo {c}. El nodo de ahora ({a}) se aparta y podrás volver a él igual.",
        "done": "Listo: este equipo ya es el nodo {c}. Sigue con su saldo, sus invitados y su número de fundador.",
        "done_later": "Listo: este equipo ya es el nodo {c}. Avisará a la red en cuanto tenga conexión.",
        "e_corta": "La contraseña tiene que tener al menos 8 caracteres.",
        "e_distintas": "Las dos contraseñas no coinciden.",
        "e_contrasena": "Esa contraseña no abre esta copia.",
        "e_archivo": "Ese archivo no es una copia de un nodo NINT, o está dañado.",
        "e_codigo": "Ese código no es válido. Revisa las letras.",
        "e_caducado": "Ese código ya se usó o caducó. Pide uno nuevo en el otro equipo.",
        "e_en_otro": "Ese nodo funciona ahora en otro equipo, así que no se puede traer desde aquí. Si es tuyo, usa su copia o un código del otro equipo.",
        "e_red": "Ahora no se puede hablar con la red. Prueba en unos minutos.",
        "file_kind": "Copia de nodo NINT",
    },
    "en": {
        "title": "Node backup and transfer",
        "intro": "Your node is its key: your NINT, your invitations and your founder number go with it. "
                 "Save it now, while this computer works.",
        "backup_h": "Node backup",
        "backup_note": "A file protected with a password you choose. You can keep it in iCloud, Google Drive "
                       "or email it to yourself: without the password it is useless. "
                       "If you lose the password, nobody can recover it. The file doesn't open with a double click: you use it from here, with “Restore from a backup”.",
        "backup_save": "Save node backup…", "backup_load": "Restore from a backup…",
        "move_h": "Move to another computer",
        "move_note": "Install NINT on the new computer and type there the code shown here. "
                     "The code works once and expires in 1 hour.",
        "move_send": "Show code for the new computer", "move_recv": "I have a code",
        "moved_now": "Done: your node now runs on the other computer. This one stops working for it right now.",
        "intro_bring": "Bring your node here: you stay the same node, with your NINT, your invitees and your founder number.",
        "bring_file_h": "With the node backup",
        "bring_file_note": "The .nint file you saved (iCloud, Google Drive, email…) and its password.",
        "bring_code_h": "With a code from the other computer",
        "bring_code_note": "If the other computer still works: open it, go to Details → Backup and transfer → «Show code for the new computer» and type the code here. The other computer stops working for the node.",
        "welcome_h": "Welcome to NINT",
        "welcome_q": "Is this your first node, or do you already have one on another computer?",
        "welcome_note": "If you already have a node, bring it here with its backup or a code: you stay the same node, with your NINT and your invitees.",
        "start_new": "Start a new node", "have_node": "I already have a node",
        "pw": "Password (at least 8 characters)", "pw2": "Repeat the password", "pw_open": "Backup password",
        "ok": "OK", "cancel": "Cancel", "working": "One moment…",
        "saved": "Backup saved. Keep it, and your password, somewhere safe. It is an encrypted file: it doesn't open with a double click, you use it from NINT with “Restore from a backup”.",
        "code_title": "Code for the new computer",
        "code_note": "Type it in the NINT app on the new computer (Details → Backup and transfer → I have a code). "
                     "It expires at {h}. When the new computer uses it, this computer stops working for this node.",
        "code_ask": "Code shown on the other computer",
        "confirm": "This computer will become node {c}.\n\nIts current node ({a}) is set aside: it is not deleted, but it "
                   "stops working here until you go back to it with “Back to the previous node”. We recommend saving its backup first.\n\n"
                   "The other computer will stop working for node {c}.",
        "go_on": "Continue", "save_first": "Save its backup first",
        "prev_h": "Nodes set aside on this computer",
        "prev_note": "When another node was restored here, the one before was set aside, not deleted. You can go back to it whenever you like.",
        "prev_btn": "Back to node {c}",
        "back_confirm": "This computer will be node {c} again. The current node ({a}) is set aside and you can go back to it the same way.",
        "done": "Done: this computer is now node {c}, with its balance, invitations and founder number.",
        "done_later": "Done: this computer is now node {c}. It will tell the network as soon as it is online.",
        "e_corta": "The password needs at least 8 characters.",
        "e_distintas": "The two passwords don't match.",
        "e_contrasena": "That password doesn't open this backup.",
        "e_archivo": "That file isn't a NINT node backup, or it is damaged.",
        "e_codigo": "That code isn't valid. Check the letters.",
        "e_caducado": "That code was already used or has expired. Get a new one on the other computer.",
        "e_en_otro": "That node now runs on another computer, so it can't be brought back from here. If it's yours, use its backup or a code from the other computer.",
        "e_red": "Can't reach the network right now. Try again in a few minutes.",
        "file_kind": "NINT node backup",
    },
}

MOVIDO = {
    "es": ("Este nodo funciona ahora en otro equipo",
           "Este equipo ya no trabaja para él. Puedes desinstalar NINT aquí, o volver a traerlo con "
           "Detalles → Copia y traspaso."),
    "en": ("This node now runs on another computer",
           "This computer no longer works for it. You can uninstall NINT here, or bring it back with "
           "Details → Backup and transfer."),
}


def _oscura(q, ui):
    """Barra de título oscura si la ventana trae el estilo nuevo (nint_estilo)."""
    if ui.get("estilo"):
        ui["estilo"].ventana(q)


def _entrada(tk, q, ui, F, colores, ancho, show="", fuente=None, color=None, justify="left"):
    """(lo que se coloca, tk.Entry): caja redondeada con el estilo nuevo; si no, la entrada plana de antes."""
    E = ui.get("estilo")
    if E:
        return E.campo(q, ancho=ancho, show=show, fuente=fuente, color=color or colores["BLANCO"], justify=justify)
    e = tk.Entry(q, width=ancho, bg=colores["PANEL"], fg=color or colores["BLANCO"], insertbackground=colores["BLANCO"],
                 relief="flat", font=fuente or F(11), show=show, justify=justify, readonlybackground=colores["PANEL"])
    return e, e


def bienvenida(tk, padre, idioma: str, ui: dict):
    """Primera apertura en un equipo sin nodo: «Empezar un nodo nuevo» → "nuevo"; «Ya tengo un nodo» → "tengo"
    (quien llama deja la marca de espera y abre «Copia y traspaso…»). Si cierran la ventana: None."""
    c, etiqueta, boton = ui["colores"], ui["etiqueta"], ui["boton"]
    NEGRO, GRIS, ORO, BLANCO = c["NEGRO"], c["GRIS"], c["ORO"], c["BLANCO"]
    T = lambda k: TEXTOS.get(idioma, TEXTOS["en"]).get(k, TEXTOS["en"].get(k, k))   # noqa: E731
    q = tk.Toplevel(padre, bg=NEGRO, padx=26, pady=22); q.title("NINT"); q.resizable(False, False)
    _oscura(q, ui)
    try:
        q.transient(padre)
    except Exception:
        pass
    res = {"v": None}
    if ui.get("estilo"):
        ui["estilo"].cabecera(q, T("welcome_h"))
    else:
        etiqueta(q, T("welcome_h"), 14, ORO, "bold").pack(anchor="w")
    etiqueta(q, T("welcome_q"), 11, BLANCO, wraplength=480, justify="left").pack(anchor="w", pady=(10, 0))
    etiqueta(q, T("welcome_note"), 9, GRIS, wraplength=480, justify="left").pack(anchor="w", pady=(6, 0))
    fb = tk.Frame(q, bg=NEGRO); fb.pack(anchor="w", pady=(16, 0))

    def elegir(x):
        res["v"] = x; q.destroy()
    boton(fb, T("start_new"), lambda: elegir("nuevo"), primario=True).pack(side="left")
    boton(fb, T("have_node"), lambda: elegir("tengo")).pack(side="left", padx=(8, 0))
    q.update_idletasks()
    try:
        q.grab_set()
    except Exception:
        pass
    q.lift(); q.focus_force()
    q.wait_window()
    return res["v"]


def dialogo(tk, padre, idioma: str, config: Path, url: str, ui: dict, al_cambiar=None, log=None):
    """Ventana «Copia y traspaso». ui: {"etiqueta", "boton", "colores": {NEGRO, PANEL, GRIS, ORO, BLANCO, ROJO,
    VERDE}, "F": fuente(tam, peso)}. al_cambiar(pub) se llama (en el hilo de Tk) si este equipo pasa a ser otro nodo."""
    import threading
    from tkinter import filedialog, messagebox
    T = lambda k: TEXTOS.get(idioma, TEXTOS["en"]).get(k, TEXTOS["en"].get(k, k))   # noqa: E731
    c, etiqueta, boton, F = ui["colores"], ui["etiqueta"], ui["boton"], ui["F"]
    NEGRO, PANEL, GRIS, BLANCO = c["NEGRO"], c["PANEL"], c["GRIS"], c["BLANCO"]
    ORO, ROJO, VERDE = c["ORO"], c["ROJO"], c.get("VERDE", "#9fd3a5")
    E = ui.get("estilo")
    v = tk.Toplevel(padre, bg=NEGRO, padx=24, pady=20)
    v.title("NINT · " + T("title")); v.resizable(False, False)
    _oscura(v, ui)
    if E:
        E.cabecera(v, T("title"))
    etiqueta(v, T("intro" if actual(config) else "intro_bring"), 10, BLANCO, wraplength=540, justify="left").pack(anchor="w")
    aviso = etiqueta(v, "", 9, GRIS, wraplength=540, justify="left")

    def decir(texto, color=GRIS):
        v.after(0, lambda: aviso.config(text=texto, fg=color))

    def en_hilo(trabajo, despues):
        decir(T("working"))

        def correr():
            try:
                res = trabajo()
            except ErrorCopia as exc:
                decir(T("e_" + exc.codigo), ROJO); return
            except Exception as exc:                       # la ventana no se cae
                if log:
                    log(f"copia del nodo: {type(exc).__name__}: {exc}")
                decir(T("e_archivo"), ROJO); return
            v.after(0, lambda: despues(res))
        threading.Thread(target=correr, daemon=True).start()

    def pedir_texto(titulo_k, campos, oculto=True):
        """Pequeña ventana con 1-2 campos. Devuelve la lista de textos o None."""
        q = tk.Toplevel(v, bg=NEGRO, padx=22, pady=18); q.title("NINT"); q.resizable(False, False)
        _oscura(q, ui)
        q.transient(v); q.grab_set()
        entradas, res = [], {"v": None}
        etiqueta(q, T(titulo_k), 10, BLANCO).pack(anchor="w")
        for k in campos:
            if k != titulo_k:
                etiqueta(q, T(k), 9, GRIS).pack(anchor="w", pady=(8, 0))
            caja, e = _entrada(tk, q, ui, F, c, 36, show="•" if oculto else "")
            caja.pack(anchor="w", ipady=0 if E else 4, pady=(6, 0)); entradas.append(e)
        entradas[0].focus_set()
        fb = tk.Frame(q, bg=NEGRO); fb.pack(anchor="w", pady=(12, 0))

        def ok(*_):
            res["v"] = [e.get() for e in entradas]; q.destroy()
        boton(fb, T("ok"), ok, primario=True).pack(side="left")
        boton(fb, T("cancel"), q.destroy).pack(side="left", padx=(8, 0))
        q.bind("<Return>", ok); q.bind("<Escape>", lambda *_: q.destroy())
        q.wait_window()
        return res["v"]

    def terminado(res):
        pub = res.get("clave", "")
        tarde = isinstance(res.get("anuncio"), dict) and res["anuncio"].get("error")
        decir(T("done_later" if tarde else "done").format(c=pub[:8]), VERDE)
        pintar_anteriores()
        if al_cambiar:
            al_cambiar(pub)

    def guardar_copia():
        r = pedir_texto("pw", ["pw", "pw2"])
        if not r:
            return
        if len(r[0]) < MIN_CONTRASENA:
            return decir(T("e_corta"), ROJO)
        if r[0] != r[1]:
            return decir(T("e_distintas"), ROJO)
        try:
            pub = publica(serialization.load_pem_private_key((carpeta(config) / "clave.pem").read_bytes(), None))
        except Exception:
            pub = "nodo"
        f = filedialog.asksaveasfilename(parent=v, defaultextension=".nint", initialfile=f"NINT-nodo-{pub[:8]}.nint",
                                         filetypes=[(T("file_kind"), "*.nint")])
        if f:
            en_hilo(lambda: guardar(config, Path(f), r[0]), lambda _p: decir(T("saved"), VERDE))

    def confirmar(pub_nuevo=None, texto="confirm") -> bool:
        """Seguir / Guardar antes su copia / Cancelar. Si este equipo no tiene nodo todavía, no se pregunta."""
        a = actual(config)
        if pub_nuevo and a == pub_nuevo:
            return True                                   # ya es ese nodo: no se aparta nada
        if not a:
            return True                                   # equipo sin nodo: no se aparta nada, no hace falta preguntar
        q = tk.Toplevel(v, bg=NEGRO, padx=22, pady=18); q.title("NINT"); q.resizable(False, False)
        _oscura(q, ui)
        q.transient(v); q.grab_set()
        res = {"v": False}
        etiqueta(q, T(texto).format(c=(pub_nuevo or "")[:8] or "…", a=a[:8]), 10, BLANCO, wraplength=460,
                 justify="left").pack(anchor="w")
        fb = tk.Frame(q, bg=NEGRO); fb.pack(anchor="w", pady=(14, 0))

        def seguir():
            res["v"] = True; q.destroy()

        def copia_antes():
            q.destroy(); guardar_copia()
        boton(fb, T("go_on"), seguir, primario=True).pack(side="left")
        boton(fb, T("save_first"), copia_antes).pack(side="left", padx=(8, 0))
        boton(fb, T("cancel"), q.destroy).pack(side="left", padx=(8, 0))
        q.bind("<Escape>", lambda *_: q.destroy())
        q.wait_window()
        return res["v"]

    def recuperar_copia():
        f = filedialog.askopenfilename(parent=v, filetypes=[(T("file_kind"), "*.nint"), ("*", "*")])
        if not f:
            return
        try:
            pub_nuevo = json.loads(Path(f).read_text(encoding="utf-8")).get("clave_publica", "")
        except (OSError, ValueError):
            return decir(T("e_archivo"), ROJO)
        r = pedir_texto("pw_open", ["pw_open"])
        if r and confirmar(pub_nuevo):
            en_hilo(lambda: recuperar(config, Path(f), r[0], url), terminado)

    def mostrar_codigo(res):
        decir("")
        q = tk.Toplevel(v, bg=NEGRO, padx=24, pady=20); q.title("NINT · " + T("code_title")); q.resizable(False, False)
        _oscura(q, ui)
        if E:
            E.cabecera(q, T("code_title"))
        else:
            etiqueta(q, T("code_title"), 10, GRIS).pack(anchor="w")
        caja, cod = _entrada(tk, q, ui, F, c, len(res["codigo"]) + 2, fuente=E.Fm(20) if E else F(18, "bold"),
                             color=ORO, justify="center")
        cod.insert(0, res["codigo"]); cod.config(state="readonly"); caja.pack(anchor="w", ipady=0 if E else 6, pady=(6, 0))
        h = "…"
        try:
            h = dt.datetime.strptime(res.get("caduca") or "", "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=dt.timezone.utc).astimezone().strftime("%H:%M")
        except ValueError:
            pass
        nota = etiqueta(q, T("code_note").format(h=h), 9, GRIS, wraplength=480, justify="left")
        nota.pack(anchor="w", pady=(10, 0))
        boton(q, T("ok"), q.destroy, primario=True).pack(anchor="w", pady=(12, 0))
        fin = time.time() + TRASPASO_MAX

        def vigilar():
            """Mientras se ve el código, pregunta a la red cada pocos segundos si el otro equipo ya lo usó: así
            este equipo deja de trabajar al momento, sin esperar a su siguiente vuelta (hasta 20 minutos)."""
            if time.time() > fin:
                return

            def correr():
                try:
                    hecho = comprobar(config, url)
                except Exception:
                    hecho = False
                try:
                    v.after(0, lambda: listo() if hecho else v.after(VIGILAR_SEG * 1000, vigilar))
                except Exception:                          # la ventana ya se cerró
                    pass
            threading.Thread(target=correr, daemon=True).start()

        def listo():
            try:
                cod.config(fg=GRIS); nota.config(text=T("moved_now"), fg=BLANCO)
            except Exception:
                pass
            decir(T("moved_now"))
            if log:
                log("copia del nodo: el otro equipo ya usó el código; este deja de trabajar")
        v.after(VIGILAR_SEG * 1000, vigilar)

    def recibir_codigo():
        r = pedir_texto("code_ask", ["code_ask"], oculto=False)
        if not r:
            return
        try:
            normalizar(r[0])
        except ErrorCopia:
            return decir(T("e_codigo"), ROJO)
        if confirmar():
            en_hilo(lambda: recibir(config, url, r[0]), terminado)

    secciones = (("backup_h", "backup_note", (("backup_save", guardar_copia, True), ("backup_load", recuperar_copia, False))),
                 ("move_h", "move_note", (("move_send", lambda: en_hilo(lambda: enviar(config, url), mostrar_codigo), True),
                                          ("move_recv", recibir_codigo, False))))
    if actual(config) is None:                       # «Ya tengo un nodo»: aquí solo se trae, no hay nada que guardar
        secciones = (("bring_file_h", "bring_file_note", (("backup_load", recuperar_copia, True),)),
                     ("bring_code_h", "bring_code_note", (("move_recv", recibir_codigo, True),)))
    for h, nota, botones in secciones:
        if E:                                          # cada parte en su tarjeta redondeada
            sec = E.tarjeta(v, padx=18, pady=16); sec.pack(fill="x", pady=(14, 0))
            tk.Label(sec, text=T(h), bg=PANEL, fg=BLANCO, font=E.Ft(15)).pack(anchor="w")
        else:
            sec = v
            etiqueta(v, T(h), 11, ORO, "bold").pack(anchor="w", pady=(16, 0))
        etiqueta(sec, T(nota), 9, GRIS, wraplength=520, justify="left").pack(anchor="w", pady=(4, 0))
        fb = tk.Frame(sec, bg=sec["bg"]); fb.pack(anchor="w", pady=(12 if E else 8, 0))
        for i, (k, orden, prim) in enumerate(botones):
            boton(fb, T(k), orden, primario=prim).pack(side="left", padx=(0 if i == 0 else 8, 0))
    # Nodos apartados (solo si hay): volver a ellos con un botón.
    caja = tk.Frame(v, bg=NEGRO); caja.pack(anchor="w", fill="x")

    def volver_a(x):
        if confirmar(x["clave"], "back_confirm"):
            en_hilo(lambda: volver(config, Path(x["archivo"]), url), terminado)

    def pintar_anteriores():
        """Solo los nodos apartados que la red no tiene funcionando en otro equipo (se pregunta en un hilo)."""
        def correr():
            try:
                lista = [x for x in anteriores(config)
                         if donde(Path(x["archivo"]), x["clave"], url) == "aqui"][:3]
            except Exception:
                lista = []
            try:
                v.after(0, lambda: pintar_lista(lista))
            except Exception:
                pass
        threading.Thread(target=correr, daemon=True).start()

    def pintar_lista(lista):
        for hijo in caja.winfo_children():
            hijo.destroy()
        if not lista:
            return
        etiqueta(caja, T("prev_h"), 11, ORO, "bold").pack(anchor="w", pady=(16, 0))
        etiqueta(caja, T("prev_note"), 9, GRIS, wraplength=540, justify="left").pack(anchor="w", pady=(4, 0))
        fb = tk.Frame(caja, bg=NEGRO); fb.pack(anchor="w", pady=(8, 0))
        for i, x in enumerate(lista):
            boton(fb, T("prev_btn").format(c=x["clave"][:8]), lambda x=x: volver_a(x)).pack(side="left", padx=(0 if i == 0 else 8, 0))
    pintar_anteriores()
    aviso.pack(anchor="w", pady=(14, 0))
    return v


# ---------------------------------------------------------------- línea de órdenes (pruebas)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--url", default=None)
    ap.add_argument("orden", choices=("guardar", "recuperar", "enviar", "recibir", "anunciar", "comprobar", "anteriores", "volver"))
    ap.add_argument("--archivo", type=Path)
    a = ap.parse_args()
    leer = lambda: sys.stdin.readline().rstrip("\r\n")   # noqa: E731  (nunca en la línea de órdenes)
    try:
        if a.orden == "guardar":
            out = {"clave": guardar(a.config, a.archivo, leer())}
        elif a.orden == "recuperar":
            out = recuperar(a.config, a.archivo, leer(), a.url)
        elif a.orden == "enviar":
            out = enviar(a.config, a.url)
        elif a.orden == "recibir":
            out = recibir(a.config, a.url, leer())
        elif a.orden == "anteriores":
            out = anteriores(a.config)
        elif a.orden == "volver":
            out = volver(a.config, a.archivo, a.url)
        elif a.orden == "anunciar":
            out = anunciar(a.config, a.url)
        else:
            out = {"trasladado": comprobar(a.config, a.url)}
    except ErrorCopia as exc:
        print(json.dumps({"error": exc.codigo, "detalle": str(exc)}, ensure_ascii=False)); sys.exit(2)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
