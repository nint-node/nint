"""Ollama propio del nodo Linux, en la versión de la red y sin root.

El Mac y Windows traen Ollama dentro de la app, en la versión fijada (0.40.21). En Linux, el instalador usaba el
install.sh de ollama.com, que pone la ÚLTIMA versión: un nodo acabó con la 0.40.24 y sus respuestas no se
podían comprobar igual que las de los demás. Pedirle al dueño que reinstale no vale.

Este módulo deja un Ollama propio en la carpeta del nodo:
- versión y sha256 del paquete oficial (ollama-linux-<arq>.tar.zst de las releases de GitHub) fijados aquí, en un
  fichero firmado (SHA256SUMS); modelos.json puede cambiarlos con "ollama_linux": {"version", "<arq>": {"sha256"}}.
- se prepara en segundo plano (un proceso aparte), así el ciclo sigue trabajando con el Ollama del sistema
  mientras baja (~1,7 GB una sola vez). Sin tarjeta NVIDIA no se extraen las librerías CUDA (~2,6 GB menos).
- corre como el usuario, en 127.0.0.1:11435, con OLLAMA_MODELS en la carpeta del nodo. Los modelos que ya tenga
  el Ollama del sistema se enlazan (sin copiar ni volver a bajar); los que falten los baja nint_nodo como siempre.
- al cambiar de versión se para el propio anterior. El Ollama del sistema no se toca (sin root no se puede); como
  el nodo pide keep_alive 0, no queda ningún modelo cargado en él.
- si algo falla, el nodo sigue con el Ollama del sistema.

Uso: nint_ollama_propio.py preparar <dir_del_nodo> (lo lanza nint_nodo solo).
"""
import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

VERSION = "0.40.21"   # la de app-store/construir.sh y app-mac/construir.sh: al cambiarla allí, cambiarla aquí
PAQUETES = {"amd64": "cd138f8e33433ad7d5c227859e7dc04f6333e69fb1ad1729da5d972602064d7b"}
URL = "https://github.com/ollama/ollama/releases/download/v{v}/ollama-linux-{a}.tar.zst"
PUERTO = 11435
DISCO_MIN_GB = 1.5      # extraído en flujo (~0,12 GB sin CUDA; +2,7 con NVIDIA) + margen para el dueño
REINTENTO_S = 6 * 3600  # un intento fallido no se repite antes de 6 h


def arquitectura():
    m = platform.machine().lower()
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(m)


def deseado(modelos_json: dict | None = None):
    """(versión, arq, sha256) que toca, o None si no hay paquete fijado para esta arquitectura."""
    a = arquitectura()
    v, paquetes = VERSION, dict(PAQUETES)
    ol = (modelos_json or {}).get("ollama_linux")
    if isinstance(ol, dict) and isinstance(ol.get("version"), str):
        v, paquetes = ol["version"], {k: x.get("sha256") for k, x in ol.items() if isinstance(x, dict)}
    sha = paquetes.get(a)
    return (v, a, sha) if a and isinstance(sha, str) and len(sha) == 64 else None


def carpeta(dir_nodo: Path) -> Path:
    return Path(dir_nodo) / "ollama-propio"


def url_propia(puerto: int = PUERTO) -> str:
    return f"http://127.0.0.1:{puerto}"


def version_en(url: str, timeout=3):
    try:
        with urllib.request.urlopen(url + "/api/version", timeout=timeout) as r:
            return json.load(r).get("version")
    except Exception:
        return None


def aplica(cfg: dict) -> bool:
    """Solo nodos Linux instalados con la línea (no las apps, no llama.cpp local) y si no se apagó a mano."""
    return (sys.platform.startswith("linux") and not cfg.get("sin_descargar_motores") and not cfg.get("motor_local")
            and cfg.get("ollama_propio", True) is not False)


def listo(dir_nodo: Path, modelos_json: dict | None = None, puerto: int = PUERTO):
    """URL del Ollama propio si ya está preparado, en la versión que toca y respondiendo; si no, None.
    Si está preparado pero parado (p. ej. tras reiniciar el equipo), lo arranca."""
    d = deseado(modelos_json)
    if not d:
        return None
    v = d[0]
    exe = carpeta(dir_nodo) / v / "bin" / "ollama"
    if not exe.is_file():
        return None
    url = url_propia(puerto)
    ahora = version_en(url)
    if ahora == v:
        return url
    if ahora is not None:   # otra versión propia en el puerto: se para y se arranca la buena
        parar(dir_nodo)
    arrancar(dir_nodo, v, puerto)
    for _ in range(20):
        if version_en(url) == v:
            return url
        time.sleep(0.5)
    return None


def preparar_en_segundo_plano(dir_nodo: Path, python=None):
    """Lanza la preparación en un proceso aparte (no bloquea el ciclo). Como mucho uno a la vez."""
    c = carpeta(dir_nodo)
    c.mkdir(parents=True, exist_ok=True)
    cerrojo = c / "preparando.pid"
    try:
        pid = int(cerrojo.read_text())
        os.kill(pid, 0)
        return False   # ya hay uno en marcha
    except (OSError, ValueError):
        pass
    try:
        if time.time() - float((c / "fallo.json").exists() and json.loads((c / "fallo.json").read_text())["hora"] or 0) < REINTENTO_S:
            return False
    except (OSError, ValueError, KeyError, TypeError):
        pass
    p = subprocess.Popen([python or sys.executable, str(Path(__file__).resolve()), "preparar", str(dir_nodo)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    cerrojo.write_text(str(p.pid))
    return True


# ---------- preparar (en el proceso aparte) ----------

class _Hasher:
    """Lee el paquete de la red y calcula su sha256 mientras se descomprime (sin guardarlo entero en el disco)."""
    def __init__(self, r):
        self.r, self.h = r, hashlib.sha256()

    def read(self, n=-1):
        b = self.r.read(n if n and n > 0 else 1 << 20)
        self.h.update(b)
        return b

    def readable(self):
        return True

    def resto(self):
        while True:
            b = self.read(1 << 20)
            if not b:
                return


def _descomprimido(fuente):
    """Flujo descomprimido (zstd) de un flujo comprimido: módulo de Python 3.14, «zstandard» o el programa zstd."""
    try:
        from compression import zstd   # Python 3.14+
        return zstd.ZstdFile(fuente), None
    except ImportError:
        pass
    try:
        import zstandard
    except ImportError:
        zstandard = None
        if shutil.which("zstd"):
            import threading
            p = subprocess.Popen(["zstd", "-dc"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

            def alimentar():
                try:
                    while True:
                        b = fuente.read(1 << 20)
                        if not b:
                            break
                        p.stdin.write(b)
                finally:
                    p.stdin.close()
            hilo = threading.Thread(target=alimentar, daemon=True)
            hilo.start()
            return p.stdout, (p, hilo)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check",
                        "--only-binary=:all:", "zstandard>=0.22,<1"], check=True, timeout=600)
        import zstandard
    return zstandard.ZstdDecompressor().stream_reader(fuente, read_across_frames=True), None


def _con_cuda() -> bool:
    return bool(shutil.which("nvidia-smi"))


def _quiere(nombre: str, cuda: bool) -> bool:
    n = nombre.lstrip("./")
    if not (n == "bin/ollama" or n.startswith("lib/ollama/")):
        return False
    return cuda or "/cuda_" not in n


def bajar_y_extraer(dir_nodo: Path, v: str, a: str, sha: str, url: str | None = None) -> Path:
    """Baja el paquete y lo extrae a la vez, en flujo: solo lo necesario (sin CUDA si no hay NVIDIA) y sin guardar los
    1,7 GB. Lo extraído se queda aparte y solo se usa si el sha256 del paquete entero es el fijado."""
    c = carpeta(dir_nodo)
    cuda = _con_cuda()
    libre = shutil.disk_usage(str(c)).free / 1e9
    minimo = DISCO_MIN_GB + (2.7 if cuda else 0)
    if libre < minimo:
        raise RuntimeError(f"solo quedan {libre:.1f} GB de disco (hacen falta {minimo:.1f})")
    destino = c / v
    tmp = c / (v + ".extrayendo")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        with urllib.request.urlopen(url or URL.format(v=v, a=a), timeout=60) as r:
            fuente = _Hasher(r)
            flujo, extra = _descomprimido(fuente)
            with tarfile.open(fileobj=flujo, mode="r|") as tf:
                for m in tf:
                    if not _quiere(m.name, cuda) or not (m.isfile() or m.issym() or m.isdir()):
                        continue
                    if m.issym() and (os.path.isabs(m.linkname) or ".." in Path(m.linkname).parts):
                        continue
                    tf.extract(m, tmp, filter="data") if hasattr(tarfile, "data_filter") else tf.extract(m, tmp)
            while flujo.read(1 << 20):   # lo que quede tras el fin del tar (si no, el zstd de fuera se quedaría esperando)
                pass
            if extra:
                extra[1].join(timeout=600)
                extra[0].wait(timeout=60)
            fuente.resto()   # lo que quede del paquete (fin del tar): también cuenta para el sha256
        if fuente.h.hexdigest() != sha:
            raise RuntimeError("sha256 del paquete de Ollama distinto al fijado")
        exe = tmp / "bin" / "ollama"
        if not exe.is_file():
            raise RuntimeError("el paquete no trae bin/ollama")
        exe.chmod(0o755)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    shutil.rmtree(destino, ignore_errors=True)
    tmp.replace(destino)
    return destino


def aviso_modelos(dir_nodo: Path):
    """Texto para el registro del nodo si no se pudo enlazar nada del Ollama del sistema (p. ej. /usr/share/ollama con
    permisos 750 y el dueño fuera del grupo ollama): entonces los modelos se bajan otra vez a la carpeta propia."""
    try:
        e = json.loads((carpeta(dir_nodo) / "estado.json").read_text())
    except (OSError, ValueError):
        return None
    if e.get("sin_acceso") and not any((carpeta(dir_nodo) / "modelos" / "blobs").glob("sha256-*")):
        return ("Ollama propio: no puedo leer los modelos del Ollama del sistema (" + ", ".join(e["sin_acceso"]) +
                "); los bajo otra vez a su carpeta")
    return None


def dirs_sistema() -> list:
    """Carpetas de modelos del Ollama del sistema que puede haber."""
    out = []
    if os.environ.get("OLLAMA_MODELS"):
        out.append(Path(os.environ["OLLAMA_MODELS"]))
    out += [Path.home() / ".ollama" / "models", Path("/usr/share/ollama/.ollama/models"), Path("/var/lib/ollama/models")]
    return out


def enlazar_modelos(propios: Path, fuentes=None) -> int:
    """Enlaza (sin copiar) los blobs del Ollama del sistema y copia sus manifiestos (pequeños). Devuelve cuántos
    blobs nuevos se enlazaron. Los blobs son ficheros por su sha256: el mismo contenido sirve a cualquier versión."""
    (propios / "blobs").mkdir(parents=True, exist_ok=True)
    n = 0
    for src in (fuentes if fuentes is not None else dirs_sistema()):
        try:
            if src.resolve() == propios.resolve() or not (src / "blobs").is_dir():
                continue
            for b in (src / "blobs").iterdir():
                dst = propios / "blobs" / b.name
                if dst.exists() or not b.name.startswith("sha256-") or not os.access(b, os.R_OK):
                    continue
                try:
                    os.link(b, dst)
                except OSError:
                    dst.symlink_to(b)
                n += 1
            for man in (src / "manifests").rglob("*"):
                if man.is_file() and os.access(man, os.R_OK):
                    dst = propios / "manifests" / man.relative_to(src / "manifests")
                    if not dst.exists():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(man, dst)
        except OSError:
            continue
    return n


def arrancar(dir_nodo: Path, v: str, puerto: int = PUERTO):
    c = carpeta(dir_nodo)
    raiz = c / v
    modelos = c / "modelos"
    enlazar_modelos(modelos)
    env = dict(os.environ, OLLAMA_HOST=f"127.0.0.1:{puerto}", OLLAMA_MODELS=str(modelos), OLLAMA_NOPRUNE="1",
               OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_NUM_PARALLEL="1",
               LD_LIBRARY_PATH=str(raiz / "lib" / "ollama") + (":" + os.environ["LD_LIBRARY_PATH"] if os.environ.get("LD_LIBRARY_PATH") else ""))
    log = open(c / "ollama.log", "ab")
    p = subprocess.Popen([str(raiz / "bin" / "ollama"), "serve"], env=env, stdin=subprocess.DEVNULL, stdout=log,
                         stderr=log, start_new_session=True)
    (c / "ollama.pid").write_text(json.dumps({"pid": p.pid, "version": v, "puerto": puerto}))
    return p.pid


def parar(dir_nodo: Path):
    """Para el Ollama propio que arrancó este módulo (nunca el del sistema)."""
    f = carpeta(dir_nodo) / "ollama.pid"
    try:
        pid = int(json.loads(f.read_text())["pid"])
        cmd = Path(f"/proc/{pid}/cmdline")
        if cmd.exists() and str(carpeta(dir_nodo)).encode() not in cmd.read_bytes():
            return False   # ese pid ya es otro programa
        os.kill(pid, signal.SIGTERM)
        for _ in range(20):
            os.kill(pid, 0)
            time.sleep(0.25)
        os.kill(pid, signal.SIGKILL)
    except (OSError, ValueError, KeyError):
        pass
    f.unlink(missing_ok=True)
    return True


def limpiar_viejas(dir_nodo: Path, v: str):
    c = carpeta(dir_nodo)
    for x in c.iterdir():
        if x.is_dir() and x.name not in (v, "modelos") and x.name[:1].isdigit():
            shutil.rmtree(x, ignore_errors=True)


def preparar(dir_nodo: Path) -> int:
    dir_nodo = Path(dir_nodo)
    c = carpeta(dir_nodo)
    c.mkdir(parents=True, exist_ok=True)
    try:
        mj = None
        for p in (dir_nodo / "modelos.json", Path(__file__).resolve().parent / "modelos.json"):
            if p.is_file():
                mj = json.loads(p.read_text())
                break
        d = deseado(mj)
        if not d:
            return 0
        v, a, sha = d
        if not (c / v / "bin" / "ollama").is_file():
            bajar_y_extraer(dir_nodo, v, a, sha)
        if version_en(url_propia()) not in (None, v):
            parar(dir_nodo)
        n = enlazar_modelos(c / "modelos")
        sin_acceso = [str(x) for x in dirs_sistema() if x.exists() and not os.access(x / "blobs", os.R_OK | os.X_OK)]
        (c / "estado.json").write_text(json.dumps({"version": v, "enlazados": n, "sin_acceso": sin_acceso}))
        limpiar_viejas(dir_nodo, v)
        (c / "fallo.json").unlink(missing_ok=True)
        return 0
    except Exception as exc:
        (c / "fallo.json").write_text(json.dumps({"hora": time.time(), "error": str(exc)[:300]}))
        return 1
    finally:
        (c / "preparando.pid").unlink(missing_ok=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "preparar":
        sys.exit(preparar(Path(sys.argv[2])))
    print(__doc__)
