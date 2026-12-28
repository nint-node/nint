"""Qué ve cada cual de los registros de los nodos (lo usa el buzón, nint_buzon.py).

Los registros firmados llevan datos del equipo (hora exacta, sistema, tipo de equipo, versión de Ollama, memoria,
disco, idioma...). Van dentro de la firma: no se pueden quitar de un registro sin romperla. Por eso el buzón guarda y
reparte el registro entero solo a quien lo necesita para comprobarlo, y al resto le da una versión limpia:

  comité   (firma las épocas)   todo
  nodo     (de la red)          los registros enteros, de los demás nodos y de cada época, para comprobar el trabajo
  público                       /v1/epocas/<n>/registros.jsonl limpio: la prueba, la respuesta, el veredicto y qué nodo la
                                hizo, con el día y sin la hora ni nada del equipo. "huella" es el sha256 del registro entero:
                                el mismo id que usan las verificaciones ("respuesta_sha256").

Cómo se reconoce a cada uno, sin romper las apps que ya están instaladas:
  - programas nuevos: cabecera X-NINT-Permiso, firmada con su clave (nint_nodo.permiso_lectura);
  - programas viejos: no firman al leer, pero sí al subir. La dirección desde la que un nodo admitido acaba de subir algo
    nuevo firmado por él vale como permiso VIDA segundos. No se guarda la dirección, sino su HMAC con un secreto del
    buzón, sin apuntar de qué nodo es;
  - "confianza" en buzon.json: direcciones fijas de los firmantes del comité.

buzon.json: "privacidad": "apagado" (como siempre; es lo que vale si falta) | "observar" (reparte como siempre, aprende
direcciones y apunta en el registro del servicio lo que se negaría) | "encendido"; "confianza": ["IP", ...].
"""
import collections, datetime as dt, hashlib, hmac, ipaddress, json, os, re, secrets, sys, threading, time
from pathlib import Path

VIDA = 7 * 86400            # un equipo que lleva una semana sin subir nada deja de poder leer hasta que vuelva a subir
RECIENTE = 2 * 86400        # solo da permiso trabajo de estos días: reenviar registros viejos de otro no sirve
RELOJ = 600                 # desfase de reloj admitido en X-NINT-Permiso
GUARDAR_CADA = 300
EN_MEMORIA = 3              # épocas limpias guardadas en memoria

# Lista de lo que SÍ se publica. Un campo nuevo queda fuera hasta que alguien lo ponga aquí.
COMUNES = ("v", "tipo", "nodo", "clave_publica", "caso_id", "modelo")
PUBLICOS = {
    "respuesta": COMUNES + ("pesos_sha256", "plantilla_sha256", "sistema_sha256", "politica_sha256", "opciones", "caso_tipo",
                            "caso_modo", "linea_roja", "marcador", "gen", "epoca_generador", "lote", "azar", "prompt", "respuesta",
                            "tokens", "p_tokens", "turnos", "pensamiento", "regla", "veredicto", "registro_sha256", "texto_sha256",
                            "partido", "vuelta", "repite_igual"),
    "verificacion": COMUNES + ("de_nodo", "respuesta_sha256", "umbral", "firma_ok", "tokens_ok", "veredicto_ok", "termina_ok",
                               "fin_tolerado", "max_gap", "max_gap_visible", "sin_encaje", "pasos", "pasos_pensamiento", "fuera",
                               "sobre", "medida_dialogos", "medida_azar", "decisiva", "suma", "distintas", "sin_medir", "turnos_medida", "propio_veredicto", "resultado", "motivos"),
}
# Ficheros de una época que solo necesita quien la firma (unen nodo, cuenta e invitador, o llevan el alta con su equipo).
SOLO_COMITE = {"nodos.json", "altas.jsonl", "reclamos.jsonl", "referidos.jsonl", "peticiones.jsonl"}


def canon(obj) -> bytes:   # igual que nint_nodo.canon
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def limpio(r) -> dict | None:
    """El registro como lo ve cualquiera, o None si no se publica (papeles de préstamo y de entrenamiento)."""
    campos = PUBLICOS.get(r.get("tipo")) if isinstance(r, dict) else None
    if campos is None:
        return None
    out = {k: r[k] for k in campos if k in r}
    dia = str(r.get("hora", ""))[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", dia):
        out["dia"] = dia
    out["huella"] = hashlib.sha256(canon(r)).hexdigest()
    return out


def limpiar(datos: bytes) -> bytes:
    """registros.jsonl limpio, ordenado por huella: el orden de llegada también diría a qué hora trabajó cada uno."""
    filas = []
    for l in datos.decode("utf-8", "replace").splitlines():
        try:
            x = limpio(json.loads(l))
        except ValueError:
            continue
        if x:
            filas.append(x)
    return "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in sorted(filas, key=lambda x: x["huella"])).encode()


def _red_de(ip: str) -> str:
    """IPv4 tal cual; de una IPv6, su /64 (los equipos cambian el resto cada pocas horas)."""
    a = ipaddress.ip_address(ip.split("%")[0])
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return str(a) if a.version == 4 else str(ipaddress.ip_network((a, 64), strict=False))


def reciente(hora, ahora: float | None = None) -> bool:
    try:
        t = dt.datetime.strptime(str(hora), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        return False
    return abs(t - (ahora or time.time())) <= RECIENTE


class Privado:
    def __init__(self, conf: dict, datos: Path):
        self.modo = conf.get("privacidad", "apagado")
        if self.modo not in ("apagado", "observar", "encendido"):
            raise ValueError(f"buzon.json: privacidad no válida: {self.modo}")
        self.confianza = {_red_de(x) for x in conf.get("confianza", [])}
        self.f, self.cerrojo, self.guardado = Path(datos) / "permisos.json", threading.Lock(), 0.0
        self.secreto, self.vistos = secrets.token_hex(32), {}
        self.limpias = collections.OrderedDict()
        if self.modo == "apagado":
            return
        try:
            e = json.loads(self.f.read_text())
            self.secreto, self.vistos = str(e["secreto"]), {str(k): float(v) for k, v in e["vistos"].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self._guardar(time.time())

    def _marca(self, ip: str) -> str:
        return hmac.new(self.secreto.encode(), _red_de(ip).encode(), hashlib.sha256).hexdigest()[:32]

    def _guardar(self, ahora: float):
        self.vistos = {k: t for k, t in self.vistos.items() if t > ahora - VIDA}
        tmp = self.f.with_suffix(".nuevo")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:
            json.dump({"secreto": self.secreto, "vistos": self.vistos}, fh)
        os.replace(tmp, self.f)
        self.guardado = ahora

    def apuntar(self, ip: str):
        """Desde esta dirección acaba de subir algo nuevo y firmado un nodo admitido. Nunca rompe la subida."""
        if self.modo == "apagado" or not ip:
            return
        try:
            ahora = time.time()
            with self.cerrojo:
                m = self._marca(ip)
                nueva = m not in self.vistos
                self.vistos[m] = ahora
                if nueva or ahora - self.guardado > GUARDAR_CADA:
                    self._guardar(ahora)
        except (OSError, ValueError) as e:
            sys.stderr.write(f"privacidad: no se apuntó el permiso ({type(e).__name__})\n")

    @staticmethod
    def firmante(cabecera: str, ruta: str) -> str | None:
        """La clave que firma X-NINT-Permiso ("clave.hora.firma") para esta ruta, o None."""
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            k, hora, firma = cabecera.split(".")
            if abs(int(hora) - time.time()) > RELOJ:
                return None
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(k)).verify(bytes.fromhex(firma), f"NINT-LEER-1\0{ruta}\0{hora}".encode())
            return k.lower()
        except Exception:
            return None

    def quien(self, ip: str, directo: bool, cabecera: str, ruta: str, nodos, comite) -> str:
        """"comite" | "nodo" | "publico". directo: petición de esta misma máquina, sin pasar por la web."""
        if directo:
            return "comite"
        k = self.firmante(cabecera, ruta) if cabecera else None
        if k and k in comite:
            return "comite"
        try:
            if _red_de(ip) in self.confianza:
                return "comite"
            if (k and k in nodos) or self.vistos.get(self._marca(ip), 0) > time.time() - VIDA:
                return "nodo"
        except ValueError:
            pass
        return "publico"

    def acceso(self, que: str, quien) -> str:
        """que: "registros" (carpetas de los nodos), "comite" (ficheros de SOLO_COMITE) o "epoca" (registros de una época).
        quien: función sin argumentos, para no calcularlo con la privacidad apagada. Devuelve "entero", "limpio" o "no"."""
        if self.modo == "apagado":
            return "entero"
        q = quien()
        r = "entero" if q == "comite" or (q == "nodo" and que != "comite") else "limpio" if que == "epoca" else "no"
        if self.modo == "observar":
            if r != "entero":
                sys.stderr.write(f"privacidad (observar): {q} pidió {que}; con «encendido» sería «{r}»\n")
            return "entero"
        return r

    def epoca_limpia(self, f: Path) -> bytes:
        s = f.stat()
        clave = (str(f), s.st_mtime_ns, s.st_size)
        with self.cerrojo:
            if clave in self.limpias:
                self.limpias.move_to_end(clave)
                return self.limpias[clave]
        out = limpiar(f.read_bytes())
        with self.cerrojo:
            self.limpias[clave] = out
            while len(self.limpias) > EN_MEMORIA:
                self.limpias.popitem(last=False)
        return out
