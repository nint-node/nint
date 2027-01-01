"""Tarea del nodo: entrenar el atacante IA entre todos (nint_rsi_federado). Nunca para la auditoría.

Cada ciclo del nodo llama una vez a `paso` (desde nint_enlace sincronizar o ciclo_nodo/ciclo.sh):
  - si hay una ronda abierta en el buzón (GET /v1/entrenar) que este nodo no ha hecho, lanza el trabajo en
    un proceso aparte, con prioridad baja, y vuelve en seguida;
  - el trabajo baja el modelo base (por sha256, de la biblioteca de Ollama, si no lo tiene ya), baja las
    lecciones en tokens (comprueba su sha256), entrena solo B con numpy (nint_rsi_numpy) y deja delta-*.npz;
  - en un ciclo siguiente, el delta se firma con la llave del nodo y se sube (POST /v1/entrenar/delta).
No hace nada si: no hay numpy, el equipo tiene menos de 8 GB, el nodo está trasladado o el dueño lo apagó
(Ajustes: nodo.json "entrenar": false; también "no_entrenar": true o un fichero no-entrenar). Viene
ENCENDIDO por defecto (decisión de Sebastian, 16 dic), con aviso en las novedades de la app. Sigue las reglas del nodo:
en pausa, con batería por debajo del 40 % (o con batería y «solo enchufado») o prestando memoria no empieza,
y si ya entrenaba lo para (lo retoma en el siguiente ciclo)."""
import argparse, base64, datetime as dt, hashlib, importlib.util, json, os, shutil, ssl, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
RAM_MIN_GB = 7.5               # «8 GB» que el sistema da como 7,7-7,9 (Windows reserva memoria)
DISCO_MIN_GB = 4
MAX_SEGUNDOS = 3 * 3600
ENCENDIDO_POR_DEFECTO = True


def _ctx(url: str, carpeta: Path):
    if not url.startswith("https://"):
        return None
    pem = carpeta / "buzon.pem"
    if ":8740" in url and pem.exists():
        return ssl.create_default_context(cafile=str(pem))
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def pedir(url, ctx, datos=None, timeout=60):
    req = urllib.request.Request(url, datos, {"Content-Type": "application/json"} if datos is not None else {})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return r.read()


def ram_total_gb():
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
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                    [(n, ctypes.c_ulonglong) for n in ("t", "a", "tp", "ap", "tv", "av", "ae")]
            m = M(); m.dwLength = ctypes.sizeof(M)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.t / 2 ** 30
    except Exception:
        return None
    return None


def vivo(pid) -> bool:
    if not pid:
        return False
    try:
        if sys.platform == "win32":
            out = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}"], capture_output=True, text=True,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return str(int(pid)) in out
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def prestando() -> bool:
    """¿Este equipo presta memoria a un modelo partido (rpc-server/llama-server en marcha)? Entonces no entrena."""
    try:
        if sys.platform == "win32":
            out = subprocess.run(["tasklist"], capture_output=True, text=True,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.lower()
        else:
            out = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, text=True).stdout.lower()
        return any(n in out for n in ("rpc-server", "llama-server"))
    except Exception:
        return False


def fuera_de_la_ronda(cmd: list, entorno=None, hay=shutil.which) -> list:
    """En Linux con systemd la ronda del nodo es un servicio «oneshot»: al acabar, systemd mata todo lo que quede en su
    grupo, también el entrenamiento que se lanzó aparte. Con «systemd-run --user --scope» va en su propio grupo y
    sigue hasta terminar. Con cron, Mac o Windows no hace falta y el mandato queda igual."""
    entorno = os.environ if entorno is None else entorno
    if sys.platform.startswith("linux") and entorno.get("INVOCATION_ID") and hay("systemd-run"):
        return ["systemd-run", "--user", "--scope", "--quiet", "--collect", *cmd]
    return cmd


def motivo_equipo(datos: Path, presta: bool = True) -> str | None:
    """Las mismas reglas que el trabajo del nodo: en pausa desde la app, batería por debajo del 40 % o «solo
    enchufado» con batería (nint_presta.motivo_bateria), y no mientras presta memoria."""
    if any((x / "pausa").exists() for x in (datos, datos.parent)):
        return "en pausa desde la app"
    try:
        import nint_presta
        m = nint_presta.motivo_bateria(datos)
        if m:
            return m
    except Exception:
        pass
    if presta and prestando():
        return "presta memoria a un modelo partido"
    return motivo_memoria(datos)


ENTRENA_GB = 2.5               # lo que ocupa entrenar con el 1,7B (nint_rsi_numpy: ~1,6 + 0,6 GB) y un poco más


def motivo_memoria(datos: Path, empezar: bool = False) -> str | None:
    """Laptops justas (nint_nodo.equipo_justo, menos de 12 GB en Windows/Linux): no empieza si hace poco se soltó
    algo por memoria o si no cabe dejando el margen del dueño; entrenando, para si al dueño le queda menos de la
    mitad de su margen (y marca la espera para no volver a empezar enseguida)."""
    try:
        import nint_nodo as nn
        if not nn.equipo_justo():
            return None
        libre = nn.libre_real_gb()
        if empezar:
            falta = nn.espera_memoria(datos)
            if falta:
                return f"hace poco el dueño necesitó la memoria (se retoma en {falta // 60 + 1} min)"
            if libre is not None and libre - nn.MARGEN_DUENO_GB < ENTRENA_GB:
                return f"poca memoria libre ({libre:.1f} GB): entrenar pide {ENTRENA_GB:g} GB + {nn.MARGEN_DUENO_GB:g} para el dueño"
        elif libre is not None and libre < nn.MARGEN_DUENO_GB / 2:
            nn.marcar_memoria_justa(datos, "entrenar")
            return f"el dueño necesita la memoria (quedan {libre:.1f} GB)"
    except Exception:
        pass
    return None


class Tarea:
    def __init__(self, config: Path, url: str):
        from nint_nodo import cargar_clave, publica, firmar
        config = Path(config).resolve()
        self.config, self.url = config, url.rstrip("/")
        self.cfg = json.loads(config.read_text(encoding="utf-8"))
        self.datos = (config.parent / self.cfg.get("dir", "datos")).resolve()
        self.clave = cargar_clave(self.datos / "clave.pem")
        self.mia = publica(self.clave)
        self.firmar = firmar
        self.ctx = _ctx(url, config.parent)
        self.d = self.datos / "entrena"
        self.est_f = self.d / "estado.json"
        try:
            self.est = json.loads(self.est_f.read_text())
        except (OSError, ValueError):
            self.est = {}

    def guardar(self):
        self.d.mkdir(parents=True, exist_ok=True)
        t = self.est_f.with_suffix(".tmp")
        t.write_text(json.dumps(self.est, indent=1))
        t.replace(self.est_f)

    def apagado(self) -> str | None:
        if self.cfg.get("entrenar", ENCENDIDO_POR_DEFECTO) is False or self.cfg.get("no_entrenar") or (self.datos / "no-entrenar").exists() or (self.datos / "trasladado.json").exists():
            return "apagado por el dueño o nodo trasladado"
        if importlib.util.find_spec("numpy") is None:
            return "sin numpy (llega con una versión nueva de la app)"
        r = ram_total_gb()
        if r is not None and r < float(self.cfg.get("entrenar_ram_gb", RAM_MIN_GB)):
            return f"equipo con {r:.1f} GB: entrena a partir de {RAM_MIN_GB}"
        return None

    def paso(self) -> dict:
        motivo = self.apagado()
        if motivo:
            return {"entrena": False, "motivo": motivo}
        # Con el tope común (nint_carga, 17 dic) el buzón dice si cabe entrenar junto a lo que ya presta: entonces
        # prestar no impide entrenar. Sin esa respuesta, la regla de siempre (quien presta no entrena).
        # Mientras entrena: si empezó a prestar DESPUÉS (el reparto aún no sabe que entrena), para.
        equipo = motivo_equipo(self.datos, presta=not (self.est.get("hueco") and self.est.get("prestaba")))
        if vivo(self.est.get("pid")):
            if equipo:
                self.matar()
                self.est["intentos"] = int(self.est.get("intentos", 1)) - 1      # no cuenta como intento fallido
                self.guardar()
                return {"entrena": True, "estado": f"parado: {equipo}"}
            if time.time() - float(self.est.get("desde", 0)) < MAX_SEGUNDOS:
                return {"entrena": True, "estado": "entrenando", "ronda": self.est.get("ronda")}
            self.matar()
        r = self.est.get("ronda")
        delta = self.d / str(r) / f"delta-{self.mia[:16]}.npz" if r is not None else None
        if delta and delta.exists() and not self.est.get("subido"):
            return self.subir(delta)
        try:
            ronda = json.loads(pedir(self.url + f"/v1/entrenar?nodo={self.mia}", self.ctx)).get("ronda")
        except Exception as e:
            return {"entrena": True, "estado": f"buzón sin ronda ({type(e).__name__})"}
        if not ronda:
            return {"entrena": True, "estado": "sin ronda"}
        if ronda.get("hueco") is False:
            return {"entrena": True, "estado": f"sin hueco en el tope común (libre {ronda.get('libre_gb')} GB)"}
        equipo = motivo_equipo(self.datos, presta=ronda.get("hueco") is not True) or motivo_memoria(self.datos, empezar=True)
        if equipo:
            return {"entrena": True, "estado": f"espera: {equipo}"}
        intentos = int(self.est.get("intentos", 1)) + 1 if ronda.get("ronda") == r else 1
        if ronda.get("ronda") == r and (self.est.get("subido") or intentos > 2):
            return {"entrena": True, "estado": "ronda ya hecha", "ronda": r}
        rdir = self.d / str(ronda["ronda"])
        rdir.mkdir(parents=True, exist_ok=True)
        (rdir / "ronda.json").write_text(json.dumps(ronda))
        log = open(rdir / "trabajo.log", "ab")
        kw = {"stdout": log, "stderr": log, "stdin": subprocess.DEVNULL, "cwd": str(AQUI)}
        if sys.platform == "win32":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
        else:
            kw["start_new_session"] = True
            kw["preexec_fn"] = lambda: os.nice(19)
        cmd = [sys.executable, str(Path(__file__).resolve()), "--config", str(self.config),
               "--url", self.url, "trabajar", "--ronda", str(rdir / "ronda.json")]
        p = subprocess.Popen(fuera_de_la_ronda(cmd), **kw)
        self.est = {"ronda": ronda["ronda"], "pid": p.pid, "desde": time.time(), "subido": False, "intentos": intentos,
                    "hueco": ronda.get("hueco") is True, "prestaba": prestando()}
        self.guardar()
        return {"entrena": True, "estado": "empieza", "ronda": ronda["ronda"]}

    def matar(self):
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/F", "/PID", str(int(self.est["pid"]))], capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                os.kill(int(self.est["pid"]), 9)
        except Exception:
            pass

    def subir(self, delta: Path) -> dict:
        crudo = delta.read_bytes()
        fila = self.firmar(self.clave, {"tipo": "delta_rsi", "clave_publica": self.mia, "ronda": self.est["ronda"],
                                        "hora": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT00:00:00Z"),   # solo el día
                                        "delta_sha256": hashlib.sha256(crudo).hexdigest(),
                                        "delta": base64.b64encode(crudo).decode()})
        try:
            pedir(self.url + "/v1/entrenar/delta", self.ctx, json.dumps(fila).encode(), timeout=300)
            res = "subido"
        except urllib.error.HTTPError as e:
            res = f"rechazado {e.code}"            # ronda cerrada o ya subido: no se reintenta
        except Exception as e:
            return {"entrena": True, "estado": f"sin subir aún ({type(e).__name__})"}
        self.est["subido"] = True
        self.est["resultado"] = res
        self.guardar()
        return {"entrena": True, "estado": res, "ronda": self.est["ronda"]}

    # ---- el trabajo, en su propio proceso
    def modelo(self, g: dict) -> Path:
        nombre = f"sha256-{g['sha256']}"
        for b in (self.datos.parent / "modelos" / "blobs", self.datos / "ollama-propio" / "modelos" / "blobs",   # Ollama propio (Linux)
                  Path.home() / ".ollama" / "models" / "blobs",
                  Path("/usr/share/ollama/.ollama/models/blobs"), self.d / "modelos"):
            if (b / nombre).exists():
                return b / nombre
        dest = self.d / "modelos" / nombre
        dest.parent.mkdir(parents=True, exist_ok=True)
        import shutil
        if shutil.disk_usage(str(dest.parent)).free < DISCO_MIN_GB * 2 ** 30:
            raise SystemExit("poco disco para bajar el modelo base")
        rep = g["ollama"].split(":")[0]
        rep = rep if "/" in rep else "library/" + rep
        url = f"https://registry.ollama.ai/v2/{rep}/blobs/sha256:{g['sha256']}"
        parcial, h = dest.with_name(nombre + ".parcial"), hashlib.sha256()
        with urllib.request.urlopen(url, timeout=600) as r, parcial.open("wb") as f:
            for t in iter(lambda: r.read(1 << 20), b""):
                h.update(t); f.write(t)
        if h.hexdigest() != g["sha256"]:
            parcial.unlink(missing_ok=True)
            raise SystemExit("huella distinta en el modelo base")
        parcial.replace(dest)
        return dest

    def trabajar(self, ronda_f: Path):
        import nint_rsi_numpy as N
        import nint_rsi_federado as F
        vigilar(self)
        rd = json.loads(ronda_f.read_text())
        gguf = self.modelo(rd["gguf"])
        crudo = pedir(self.url + f"/v1/entrenar/tokens/{rd['tokens_sha256']}", self.ctx, timeout=300)
        if hashlib.sha256(crudo).hexdigest() != rd["tokens_sha256"]:
            raise SystemExit("los tokens no son los de la ronda")
        filas = [json.loads(l) for l in crudo.decode().splitlines() if l.strip()]
        lora = dict(F.LORA_DEFECTO, **(rd.get("lora") or {}))
        nodo = self.mia[:16]
        rep = F.reparto_nodo(len(filas), rd["control"], nodo, rd["faro"], int(rd.get("trozos", 1)))
        datos = [(filas[i]["t"], filas[i]["i"]) for i in rep["orden"] if filas[i].get("t")]
        if not datos:
            raise SystemExit("sin lecciones para este nodo")
        P = N.PesosGGUF(gguf)
        fm = F.formas(P.cfg, lora)
        sem = F.semilla(rd["faro"], rd["base"], "lora-a")
        bs, info = N.entrenar(P, datos, lora, F.matrices_a(sem, fm, int(lora["rank"])))
        meta = dict(info, nodo=nodo, faro=rd["faro"], base=rd["base"], semilla_a=sem, ronda=rd["ronda"],
                    datos_sha256=rd["lecciones_sha256"], indices=rep["indices"], lora=lora, backend="numpy")
        out = ronda_f.parent / f"delta-{nodo}.npz"
        F.escribir_delta(out.with_suffix(".tmp"), meta, bs)
        out.with_suffix(".tmp").replace(out)


def motivo_parar(t: "Tarea", desde: float, ahora: float | None = None) -> tuple[str, bool] | None:
    """Lo que para el entrenamiento ya empezado, mirado cada 10 s desde el propio proceso que entrena: (motivo, cuenta)
    o None. Con «systemd-run --scope» (y ya con cron) el proceso sigue aunque la ronda del nodo se salte «paso» por
    pausa o batería, así que aquí van TODAS las reglas de paso: apagado por el dueño o nodo trasladado, pausa, batería,
    «solo enchufado», préstamo (con la misma excepción de «hueco»/«prestaba»), memoria y el tope de MAX_SEGUNDOS.
    cuenta=False: pausa, batería y préstamo no gastan intento (la ronda se retoma luego)."""
    ahora = time.time() if ahora is None else ahora
    try:
        t.cfg = json.loads(t.config.read_text(encoding="utf-8"))      # el dueño puede apagarlo mientras entrena
    except (OSError, ValueError):
        pass
    if t.cfg.get("entrenar", ENCENDIDO_POR_DEFECTO) is False or t.cfg.get("no_entrenar") \
            or (t.datos / "no-entrenar").exists() or (t.datos / "trasladado.json").exists():
        return "apagado por el dueño o nodo trasladado", True
    try:
        est = json.loads(t.est_f.read_text())
    except (OSError, ValueError):
        est = t.est
    m = motivo_equipo(t.datos, presta=not (est.get("hueco") and est.get("prestaba")))
    if m:
        return m, m == motivo_memoria(t.datos)          # la memoria del dueño cuenta como antes; lo demás, no
    if ahora - desde >= MAX_SEGUNDOS:
        return f"más de {MAX_SEGUNDOS // 3600} h entrenando", True
    return None


def no_cuenta_intento(t: "Tarea"):
    """Devuelve el intento gastado (como hace paso al parar por pausa, batería o préstamo)."""
    try:
        est = json.loads(t.est_f.read_text())
    except (OSError, ValueError):
        return
    est["intentos"] = max(0, int(est.get("intentos", 1)) - 1)
    t.est = est
    t.guardar()


def vigilar(t: "Tarea", cada: float = 10, salir=os._exit, dormir=time.sleep, reloj=time.time):
    """En el proceso que entrena: cada 10 s mira motivo_parar() y, si toca, sale enseguida (el ciclo del nodo solo
    pasa cada 20 min, demasiado tarde para una laptop que ya va lenta o un dueño que pulsó pausa)."""
    import threading
    desde = reloj()

    def vigia():
        while True:
            dormir(cada)
            r = motivo_parar(t, desde, reloj())
            if r:
                motivo, cuenta = r
                if not cuenta:
                    no_cuenta_intento(t)
                print(f"entrenamiento parado: {motivo}", flush=True)
                salir(3)
                return
    h = threading.Thread(target=vigia, daemon=True)
    h.start()
    return h


def paso(config: Path, url: str) -> dict:
    """Para llamarlo desde el ciclo del nodo; nunca lanza."""
    try:
        return Tarea(config, url).paso()
    except BaseException as e:
        return {"entrena": False, "error": f"{type(e).__name__}: {e}"[:200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path, required=True); ap.add_argument("--url", required=True)
    ap.add_argument("orden", choices=("paso", "trabajar")); ap.add_argument("--ronda", type=Path)
    a = ap.parse_args()
    if a.orden == "trabajar":
        Tarea(a.config, a.url).trabajar(a.ronda)
    else:
        print(json.dumps(paso(a.config, a.url), ensure_ascii=False))


if __name__ == "__main__":
    main()
