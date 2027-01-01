"""Encierra el trozo de llama.cpp que presta memoria: aunque alguien lo engañara por el túnel, ese programa no puede leer
la carpeta personal ni la llave del nodo, escribir fuera de su caché ni abrir conexiones hacia fuera.

Mac: sandbox-exec. Linux: Landlock (núcleo 5.13 o más nuevo; las conexiones, desde el 6.7). En Windows o sin Landlock no
hace nada y el préstamo sigue como hasta ahora: orden() devuelve la misma orden que recibe.

    orden([programa, ...], cache=carpeta, puerto=n) -> la orden que hay que lanzar
"""
import ctypes
import json
import os
from pathlib import Path
import struct
import sys

LINUX_LEER = ("/usr", "/lib", "/lib64", "/bin", "/opt", "/etc", "/proc", "/sys", "/nix/store", "/run/opengl-driver")
MAC_EXE = "/usr/bin/sandbox-exec"


def _txt(p) -> str:
    return json.dumps(str(p), ensure_ascii=False)   # el perfil de Mac usa las mismas comillas y barras que JSON


def perfil_mac(programa: Path, cache: Path, casa: Path, puerto: int) -> str:
    # carpeta del programa entera: sus bibliotecas van al lado (y en Mac, los programas de la GPU)
    return "\n".join((
        "(version 1)", "(allow default)",
        "(deny network*)", f'(allow network-bind network-inbound (local ip "localhost:{int(puerto)}"))',
        f"(deny file-read-data (subpath {_txt(casa)}) (subpath \"/Volumes\"))",
        "(deny file-write*)",
        f"(allow file-read-data (subpath {_txt(programa.parent)}) (subpath {_txt(cache)}))",
        f'(allow file-write* (subpath {_txt(cache)}) (subpath "/private/var/folders") (subpath "/dev"))',
        "(deny process-fork)", "(deny process-exec*)", f"(allow process-exec* (literal {_txt(programa)}))"))


def landlock_version() -> int:
    try:
        return max(0, ctypes.CDLL(None, use_errno=True).syscall(444, None, 0, 1))
    except (OSError, AttributeError):
        return 0


def encerrar_linux(leer, escribir, puerto: int):
    """Encierra ESTE proceso (y lo que ejecute después). Lanza OSError si el núcleo no deja."""
    libc = ctypes.CDLL(None, use_errno=True)

    def llama(*a):
        r = libc.syscall(*a)
        if r < 0:
            e = ctypes.get_errno()
            raise OSError(e, os.strerror(e))
        return r
    v = landlock_version()
    if v < 1:
        raise OSError("sin Landlock")
    todo = (1 << 13) - 1 | (1 << 13 if v >= 2 else 0) | (1 << 14 if v >= 3 else 0)
    solo_leer = 1 | 4 | 8                       # ejecutar, leer fichero, leer carpeta
    en_fichero = 1 | 2 | 4 | (1 << 14 if v >= 3 else 0)   # lo que se puede pedir para un fichero suelto
    red = 3 if v >= 4 else 0                    # abrir puerto, conectar
    attr = struct.pack("QQ", todo, red) if v >= 4 else struct.pack("Q", todo)
    fd = llama(444, attr, ctypes.c_size_t(len(attr)), 0)
    for ruta, permiso in [(p, solo_leer) for p in leer] + [(p, todo & ~1) for p in escribir]:
        try:
            pf = os.open(ruta, os.O_PATH | os.O_CLOEXEC)
        except OSError:
            continue
        llama(445, fd, 1, struct.pack("=Qi", permiso if os.path.isdir(ruta) else permiso & en_fichero, pf), 0)
        os.close(pf)
    if red:   # solo puede abrir su puerto; conectar hacia fuera, a ninguno
        llama(445, fd, 2, struct.pack("QQ", 1, int(puerto)), 0)
    if libc.prctl(38, 1, 0, 0, 0):              # no ganar permisos (obligatorio antes de encerrarse)
        raise OSError("no_new_privs")
    llama(446, fd, 0)
    os.close(fd)


def orden(cmd: list, cache: Path, puerto: int) -> list:
    programa, cache = Path(cmd[0]).resolve(), Path(cache).resolve()
    if sys.platform == "darwin" and os.path.exists(MAC_EXE):
        return [MAC_EXE, "-p", perfil_mac(programa, cache, Path.home().resolve(), puerto), str(programa), *cmd[1:]]
    if sys.platform.startswith("linux") and landlock_version() >= 1:
        return [sys.executable, "-I", str(Path(__file__).resolve()), str(cache), str(int(puerto)), str(programa), *cmd[1:]]
    return list(cmd)


if __name__ == "__main__":
    cache_, puerto_, programa_, *resto = sys.argv[1:]
    try:
        encerrar_linux([*LINUX_LEER, str(Path(programa_).parent)], [cache_, "/dev"], int(puerto_))
    except OSError as ex:
        sys.exit(f"encierro no disponible: {ex}")   # quien lo lanza lo ve cerrarse y, la primera vez, lo lanza como antes
    os.execv(programa_, [programa_, *resto])
