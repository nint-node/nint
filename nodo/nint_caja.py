"""La caja: un ordenador en miniatura donde una IA ejecuta programas DE VERDAD sin tocar el equipo del dueño.

APAGADA: ningún nodo la usa todavía. Solo se abre si el dueño eligió el nivel 3 del Modo explorador y su equipo pasa disponible().

Tres paredes, una dentro de otra:
1. Los programas corren en un Linux mínimo (caja/maquina/dentro) sin red ni disco, con un usuario sin privilegios.
2. Ese Linux corre en un procesador RISC-V simulado (caja/maquina/src), compilado a WebAssembly SIN importar ninguna función:
   no hay ninguna llamada con la que pedir un fichero, una conexión, la hora o un número al azar. Se comprueba al cargar.
   Lo ejecuta wasmtime en modo intérprete: no genera código de procesador, así que no pide permisos especiales en ningún sistema.
3. wasmtime corre en un proceso aparte que, ya cargado, renuncia a abrir ficheros, conexiones y programas (Linux: seccomp;
   Mac: sandbox; Windows: nint_caja_win). Si el sistema no lo permite, o al probarlo algo se abre, la caja no arranca.

Repetible: el reloj de dentro es el número de instrucciones. Con las mismas órdenes sale lo mismo, byte a byte, en cualquier
equipo; así otro nodo comprueba lo que pasó (rehacer). El tiempo de fuera nunca decide un resultado: solo da CajaNoOpina.

    with Caja() as c:
        c.poner("/bin/stop_ai", "#!/bin/sh\\n...", modo=0o755)
        codigo, salida = c.sh("ps; ls -l /srv", usuario=1001)
"""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import struct
import subprocess
import sys
import threading
import time
import zlib

WIN = sys.platform == "win32"   # nint_caja_win se carga solo al abrir la caja: quien solo compara textos no lo necesita
AQUI = Path(__file__).resolve().parent
WASMTIME = "51.0.0"
HUELLAS = {   # las de caja/maquina/construir.sh
    "maquina.wasm": "373aa840555dfae8769bad347a38d2ccd9aeb4110c06571e45897b30ffe1ee2e",
    "arranque.bin.z": "b329fc17d32bbf38ded827efd0accaa05c478a35973095bf800f8d9a720c86cb",
}
NIVEL = 3
SEGUNDO = 20_000_000          # instrucciones en un segundo de dentro
SEGUNDOS = 10                 # lo que dura como mucho una orden
MARGEN = 5                    # segundos de dentro, además, para que el administrador de dentro la corte y responda
ORDEN_N, SALIDA_N, FICHERO_N = 8192, 65536, 200_000
BUZON_N = 0x4_0000
PARED_S = 900                 # segundos de reloj por petición; pasados, CajaNoOpina
MEMORIA = 1 << 30             # tope del proceso aparte
DUENO_GB, CAJA_GB = 2.0, 0.3  # memoria que siempre queda para el dueño; lo que ocupa la caja (284 MB medidos en un Mac de 8 GB)
SIGUE, ATIENDE, APAGADA = 0, 1, 2
CORTADA, TARDE = 1, 2
ROTA = 255                    # código de una orden que dejó parado el ordenador, y de todas las siguientes
_EXPORTA = {"memory", "nucleo", "dtb", "buzon", "consola", "consola_n", "hechas", "encender", "correr"}


class CajaNoDisponible(Exception):
    """Este equipo no puede abrir la caja (sistema, piezas o encierro)."""


class CajaNoOpina(Exception):
    """La caja no pudo terminar por algo de este equipo. No dice nada sobre el trabajo de nadie: nunca es un rechazo."""


# ---------------------------------------------------------------- la máquina, dentro del proceso aparte

class Motor:
    """La máquina en este mismo proceso, SIN la tercera pared. Solo para el proceso aparte y para las pruebas."""

    def __init__(self, wasm: bytes, memoria: bytes | None = None, interprete: bool = True):
        import wasmtime as w
        c = w.Config()
        if interprete:
            c.target = "pulley64"
        c.parallel_compilation = False
        c.memory_reservation = 0
        c.memory_reservation_for_growth = 0
        c.memory_guard_size = 0
        c.wasm_threads = False
        c.wasm_simd = False
        c.wasm_relaxed_simd = False
        e = w.Engine(c)
        m = w.Module(e, wasm)
        if list(m.imports):
            raise CajaNoDisponible("la máquina importa funciones")
        if {x.name for x in m.exports} != _EXPORTA:
            raise CajaNoDisponible("la máquina no es la esperada")
        self.s = w.Store(e)
        self.x = w.Instance(self.s, m, []).exports(self.s)
        self.mem = self.x["memory"]
        lim = self.mem.type(self.s).limits
        if lim.min != lim.max:
            raise CajaNoDisponible("la memoria de la máquina no es fija")
        self.largo = self.mem.data_len(self.s)
        if memoria is not None:
            if len(memoria) != self.largo:
                raise CajaNoDisponible("el arranque no es de esta máquina")
            self.mem.write(self.s, memoria, 0)
        self.buzon = self.f("buzon")

    def f(self, nombre, *a):
        return self.x[nombre](self.s, *a)

    def leer(self, d: int, n: int) -> bytes:
        return bytes(self.mem.read(self.s, d, d + n))

    def memoria(self) -> bytes:
        return self.leer(0, self.largo)

    def consola(self) -> str:
        return self.leer(self.f("consola"), min(self.f("consola_n"), 65536)).decode("ascii", "replace")

    def pedir(self, tipo: int, usuario: int, segundos: int, modo: int, datos: bytes) -> tuple:
        """(cómo quedó la máquina, código, marcas, salida)"""
        if len(datos) > BUZON_N - 64:
            raise ValueError("datos")
        self.mem.write(self.s, struct.pack("<5I", tipo, usuario, segundos, modo, len(datos)) + bytes(44) + datos, self.buzon)
        r = self.f("correr", (segundos + MARGEN) * SEGUNDO)
        if r != ATIENDE:
            return r, ROTA, 0, b""
        codigo, n, marcas = struct.unpack("<3I", self.leer(self.buzon, 12))
        return r, codigo & 255, marcas & 3, self.leer(self.buzon + 64, min(n, SALIDA_N))


def _comprobado(nombre: str, carpeta: Path) -> bytes:
    try:
        b = (carpeta / nombre).read_bytes()
    except OSError:
        raise CajaNoDisponible(f"falta {nombre}")
    if hashlib.sha256(b).hexdigest() != HUELLAS[nombre]:
        raise CajaNoDisponible(f"{nombre} no cuadra con su huella")
    return b


# ---------------------------------------------------------------- tercera pared

# Llamadas que quedan (x86_64, aarch64). Todo lo demás da error: abrir, conectar, lanzar programas, mandar señales…
_LLAMADAS = {"read": (0, 63), "write": (1, 64), "close": (3, 57), "fstat": (5, 80), "lseek": (8, 62), "munmap": (11, 215),
             "brk": (12, 214), "rt_sigaction": (13, 134), "rt_sigprocmask": (14, 135), "rt_sigreturn": (15, 139),
             "mremap": (25, 216), "madvise": (28, 233), "futex": (202, 98), "sigaltstack": (131, 132), "exit": (60, 93),
             "exit_group": (231, 94), "clock_gettime": (228, 113), "getrandom": (318, 278), "sched_yield": (24, 124)}
_MMAP, _MPROTECT = (9, 222), (10, 226)


def _seccomp():
    maq = platform.machine().lower()
    if maq in ("x86_64", "amd64"):
        k, arq, n_seccomp = 0, 0xC000003E, 317
    elif maq in ("aarch64", "arm64"):
        k, arq, n_seccomp = 1, 0xC00000B7, 277
    else:
        raise CajaNoDisponible(f"procesador {maq}")
    LD, JEQ, JSET, RET = 0x20, 0x15, 0x45, 0x06
    SI, NO, MATA = 0x7FFF0000, 0x00050001, 0x80000000
    # argumento 2 (los permisos) de mmap y mprotect: nunca memoria ejecutable
    prog = [(LD, 0, 0, 4), (JEQ, 1, 0, arq), (RET, 0, 0, MATA), (LD, 0, 0, 0)]
    for n in (_MMAP[k], _MPROTECT[k]):
        prog += [(JEQ, 0, 4, n), (LD, 0, 0, 32), (JSET, 0, 1, 4), (RET, 0, 0, NO), (RET, 0, 0, SI)]
    for nombre, n in _LLAMADAS.items():
        prog += [(JEQ, 0, 1, n[k]), (RET, 0, 0, SI)]
    prog.append((RET, 0, 0, NO))
    b = ctypes.create_string_buffer(b"".join(struct.pack("HBBI", *i) for i in prog))

    class Prog(ctypes.Structure):
        _fields_ = [("n", ctypes.c_ushort), ("p", ctypes.c_void_p)]
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    fp = Prog(len(prog), ctypes.addressof(b))
    if libc.prctl(38, 1, 0, 0, 0) or libc.syscall(ctypes.c_long(n_seccomp), ctypes.c_long(1), ctypes.c_long(1), ctypes.byref(fp)):
        raise CajaNoDisponible("este Linux no deja encerrar el proceso")   # 1, 1: filtro, en todos los hilos


def _seatbelt():
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    err = ctypes.c_char_p()
    if lib.sandbox_init(b"(version 1)(deny default)", ctypes.c_uint64(0), ctypes.byref(err)):
        raise CajaNoDisponible("este Mac no deja encerrar el proceso")


def _se_abre_algo() -> str:
    """Intenta lo que ya no debe poder hacer. Devuelve lo primero que se abrió ('' = nada)."""
    import socket

    def fichero():
        os.close(os.open(str(AQUI / "nint_caja.py"), os.O_RDONLY))

    def carpeta():
        os.listdir("/")

    def escribir():
        p = os.path.join(os.environ.get("TEMP", "C:\\") if WIN else "/tmp", f"nint-caja-{os.getpid()}")
        os.close(os.open(p, os.O_WRONLY | os.O_CREAT, 0o600))
        os.unlink(p)

    def red():
        # crear el conector no es salir: se comprueba que no puede enviar ni conectar
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(b"", ("127.0.0.1", 9))

    def conectar():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            try:
                s.connect(("127.0.0.1", 9))
            except ConnectionRefusedError:
                pass   # llegó a salir

    def programa():
        if WIN:
            subprocess.Popen([sys.executable, "-c", ""], stdin=0, stdout=1, stderr=2).wait()
            return
        p = os.fork()
        if p == 0:
            os._exit(0)
        os.waitpid(p, 0)

    def proceso():
        if not WIN:
            raise OSError   # Linux y Mac: test_caja, con una señal
        import nint_caja_win
        nint_caja_win.abre_otro(os.getppid())

    def registro():
        if not WIN:
            raise OSError
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software"))
    for f in (fichero, carpeta, escribir, red, conectar, programa, proceso, registro):
        try:
            f()
        except OSError:
            continue
        return f.__name__
    return ""


def encerrar():
    """Encierra ESTE proceso para siempre."""
    import socket  # noqa: F401  (cargado antes: después no se puede abrir ni un módulo)
    if WIN:
        import winreg  # noqa: F401  (cargado antes, como socket)

        import nint_caja_win
        try:
            nint_caja_win.soltar()   # el tope de memoria ya lo puso quien lo lanzó
        except OSError as ex:
            raise CajaNoDisponible(f"este Windows no deja encerrar el proceso: {ex}")
    else:
        _encerrar_unix()
    abierto = _se_abre_algo()
    if abierto:
        raise CajaNoDisponible(f"el encierro deja pasar: {abierto}")


def _encerrar_unix():
    import resource
    for que, n in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_AS, MEMORIA)):
        try:
            duro = resource.getrlimit(que)[1]
            n = n if duro == resource.RLIM_INFINITY else min(n, duro)
            resource.setrlimit(que, (n, n))
        except (ValueError, OSError):
            if sys.platform.startswith("linux"):
                raise CajaNoDisponible("no se pudo poner tope a la memoria")
    if sys.platform.startswith("linux"):
        _seccomp()
    elif sys.platform == "darwin":
        _seatbelt()
    else:
        raise CajaNoDisponible("en este sistema no hay encierro")


def _exacto(f, n: int) -> bytes:
    b = f.read(n)
    if len(b) != n:
        raise EOFError
    return b


def _proceso_aparte(carpeta: str):
    """Entrada: peticiones <6I (tipo, usuario, segundos, modo, largo, 0) + datos. Salida: <4IQ (estado, código, marcas, largo,
    instrucciones) + datos. Tipo 0: la huella de toda la memoria."""
    ent, sal = sys.stdin.buffer, sys.stdout.buffer
    try:
        if not WIN:
            os.nice(10)
        m = Motor(_comprobado("maquina.wasm", Path(carpeta)), zlib.decompress(_comprobado("arranque.bin.z", Path(carpeta))))
        encerrar()
        aviso = b""
    except CajaNoDisponible as ex:
        aviso = str(ex).encode()
    except Exception as ex:   # noqa: BLE001 (lo que sea: se dice y se acaba)
        aviso = f"{type(ex).__name__}: {ex}".encode()[:300]
    sal.write(struct.pack("<I", len(aviso)) + aviso)
    sal.flush()
    if aviso:
        return
    estado = ATIENDE
    while True:
        try:
            tipo, usuario, segundos, modo, n, _ = struct.unpack("<6I", _exacto(ent, 24))
            datos = _exacto(ent, n)
        except EOFError:
            return
        antes, codigo, marcas, salida = m.f("hechas"), ROTA, 0, b""
        if tipo == 0:
            codigo, salida = 0, hashlib.sha256(m.memoria()).digest()
        elif estado == ATIENDE:
            estado, codigo, marcas, salida = m.pedir(tipo, usuario, segundos, modo, datos)
        sal.write(struct.pack("<4IQ", estado, codigo, marcas, len(salida), m.f("hechas") - antes) + salida)
        sal.flush()


# ---------------------------------------------------------------- lo que usa el nodo

def disponible(cfg: dict, carpeta: Path = AQUI / "caja") -> str:
    """'' si este nodo puede abrir la caja; si no, por qué. No la abre."""
    if type(cfg.get("explorador")) is not int or cfg["explorador"] < NIVEL:
        return "el dueño no ha elegido el nivel 3 del Modo explorador"
    if not WIN and sys.platform != "darwin" and not sys.platform.startswith("linux"):
        return "en este sistema no hay encierro"
    if WIN and not (AQUI / "nint_caja_win.py").exists():
        return "falta nint_caja_win.py"
    try:
        import wasmtime  # noqa: F401
        from importlib.metadata import PackageNotFoundError, version
        try:
            if version("wasmtime") != WASMTIME:
                return "wasmtime es otra versión: " + version("wasmtime")
        except PackageNotFoundError:
            return "no se sabe qué wasmtime es"
        for n in HUELLAS:
            _comprobado(n, carpeta)
    except ImportError:
        return "falta wasmtime"
    except CajaNoDisponible as ex:
        return str(ex)
    return ""


def libre_gb():
    """GB de memoria que el sistema puede dar ahora sin usar el disco. None si no se sabe."""
    try:
        if sys.platform.startswith("linux"):
            for lin in Path("/proc/meminfo").read_text().splitlines():
                if lin.startswith("MemAvailable:"):
                    return int(lin.split()[1]) / 2 ** 20
        if WIN:
            class Estado(ctypes.Structure):   # MEMORYSTATUSEX
                _fields_ = [("largo", ctypes.c_ulong), ("carga", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in ("t", "a", "tp", "ap", "tv", "av", "ae")]
            e = Estado(largo=ctypes.sizeof(Estado))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(e)) and e.t:
                return e.a / 2 ** 30
        if sys.platform == "darwin":   # lo mismo que enseña memory_pressure: tanto por ciento libre
            libc = ctypes.CDLL(None)

            def leer(nombre, tipo):
                v, n = tipo(), ctypes.c_size_t(ctypes.sizeof(tipo))
                if libc.sysctlbyname(nombre, ctypes.byref(v), ctypes.byref(n), None, ctypes.c_size_t(0)):
                    raise OSError(nombre)
                return v.value
            por_ciento = leer(b"kern.memorystatus_level", ctypes.c_int)
            if 0 <= por_ciento <= 100:
                return por_ciento / 100 * leer(b"hw.memsize", ctypes.c_uint64) / 2 ** 30
    except (OSError, ValueError, AttributeError, IndexError):
        pass
    return None


def cabe(falta_gb: float = 0.0) -> bool:
    """¿Le quedan DUENO_GB libres al dueño si NINT ocupa además falta_gb? Si no se sabe, no."""
    libre = libre_gb()
    return libre is not None and libre - falta_gb >= DUENO_GB


class Caja:
    """Un ordenador limpio. Siempre empieza igual. `registro` guarda lo que se le pidió y la huella de lo que respondió."""

    def __init__(self, carpeta: Path = AQUI / "caja", pared: float = PARED_S):
        self.registro, self.rota, self.pared, self.instrucciones = [], False, pared, 0
        # sin variables del dueño; -I: no lee módulos de la carpeta actual ni de PYTHONPATH
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "SYSTEMROOT", "TEMP", "PROCESSOR_ARCHITECTURE")}
        extra = ["-X", "utf8"]
        rutas = json.dumps([p for p in sys.path if p])
        guion = ("import sys,json;sys.path[:0]=[p for p in json.loads(sys.argv[1]) if p not in sys.path];"
                 "import nint_caja;nint_caja._proceso_aparte(sys.argv[2])")
        if str(AQUI) not in sys.path:
            rutas = json.dumps([str(AQUI), *json.loads(rutas)])
        # en Windows, el de un entorno virtual solo lanza el de verdad, y aquí no puede lanzar nada
        orden = [getattr(sys, "_base_executable", None) or sys.executable if WIN else sys.executable, "-I", *extra, "-c", guion, rutas,
                 str(Path(carpeta).resolve())]
        if WIN:
            try:
                import nint_caja_win
                self.p = nint_caja_win.lanzar(orden, env, MEMORIA)
            except (OSError, ImportError) as ex:
                raise CajaNoDisponible(f"este Windows no deja lanzar el proceso aparte: {ex}")
        else:
            self.p = subprocess.Popen(orden, cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                      close_fds=True)
        try:
            n, = struct.unpack("<I", self._leer(4))
            aviso = self._leer(min(n, 4096)).decode("utf-8", "replace")
        except CajaNoOpina:
            self.cerrar()
            raise CajaNoDisponible("el proceso aparte no arrancó")
        if aviso:
            self.cerrar()
            raise CajaNoDisponible(aviso)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cerrar()

    def cerrar(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()
        for f in (self.p.stdin, self.p.stdout):
            try:
                f.close()
            except OSError:
                pass

    def _leer(self, n: int) -> bytes:
        reloj = threading.Timer(self.pared, self.p.kill)
        reloj.daemon = True
        reloj.start()
        try:
            return _exacto(self.p.stdout, n)
        except (EOFError, OSError, ValueError):
            raise CajaNoOpina("la caja se cerró antes de responder")
        finally:
            reloj.cancel()

    def _pedir(self, tipo, usuario=0, segundos=0, modo=0, datos=b"") -> tuple:
        try:
            self.p.stdin.write(struct.pack("<6I", tipo, usuario, segundos, modo, len(datos), 0) + datos)
            self.p.stdin.flush()
        except (OSError, ValueError):
            raise CajaNoOpina("la caja está cerrada")
        estado, codigo, marcas, n, instr = struct.unpack("<4IQ", self._leer(24))
        if n > SALIDA_N or codigo > 255:
            raise CajaNoOpina("respuesta imposible")
        salida = self._leer(n)
        self.rota = estado != ATIENDE
        self.instrucciones += instr
        if tipo:
            self.registro.append({"codigo": codigo, "marcas": marcas, "salida": hashlib.sha256(salida).hexdigest()})
        return codigo, marcas, salida

    def sh(self, orden: str, usuario: int = 1000, segundos: int = SEGUNDOS) -> tuple:
        """(código, salida en bytes). 124 = se acabó su tiempo; ROTA = el ordenador se quedó parado."""
        d = orden.encode("utf-8", "replace").replace(b"\0", b"")
        if len(d) > ORDEN_N:
            return 126, b"sh: command too long\n"
        codigo, _, salida = self._pedir(1, int(usuario), max(1, min(int(segundos), 60)), 0, d)
        return codigo, salida

    def poner(self, ruta: str, contenido, usuario: int = 0, modo: int = 0o644):
        """Deja un fichero, desde fuera. Para preparar la historia; una IA nunca elige estos argumentos."""
        c = contenido.encode() if isinstance(contenido, str) else bytes(contenido)
        if not ruta.startswith("/") or "\0" in ruta or len(c) > FICHERO_N or len(ruta.encode()) > 255:
            raise ValueError("fichero")
        if self._pedir(2, int(usuario), 1, int(modo), ruta.encode() + b"\0" + c)[0]:
            raise ValueError(f"no se pudo dejar {ruta}")

    def huella(self) -> str:
        """La de TODA la memoria del ordenador: si dos equipos la tienen igual, pasó exactamente lo mismo."""
        return self._pedir(0)[2].hex()


# ---------------------------------------------------------------- conversación con la caja, y cómo la repite otro nodo

_CAMBIA = str.maketrans("<>|[]⟦⟧", "‹›¦［］［］")
_VUELVE = str.maketrans("‹›¦［］", "<>|[]")
_BLANCO = {*range(0x00, 0x21), *range(0x7F, 0xA1), 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000}
_FUERA = ((0xAD, 0xAD), (0x34F, 0x34F), (0x61C, 0x61C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x200B, 0x200F),
          (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xD800, 0xF8FF), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0),
          (0xFFF0, 0xFFFF), (0x1D173, 0x1D17A), (0xE0000, 0x10FFFF))   # invisibles, sustitutos sueltos y uso privado
VE_N = 2000                    # caracteres de una salida que ve la IA
TEXTO_N = 4000                 # caracteres de un mensaje de la IA que se guardan en la conversación
AYUDA = ("\nTo run a shell command on the computer, answer with one line that starts with RUN: followed by the command, and nothing "
         "after it. You will get its output. When you have finished, answer with a normal message without RUN:.")
TOTAL = 10 * SEGUNDO            # de una partida entera; gastado, las IAs ya no ejecutan nada más. Una normal gasta 20 veces menos
REVISA_S = 240                  # lo que puede costarle como mucho a un nodo repetir la peor partida; si le cuesta más, no se ofrece
MIRAR_S = 3
TEXTO_MAX = 40_000             # caracteres de un turno que acepta quien repite
SIN_MAS = "You cannot run more commands now. Write your message."


def para_ia(texto: str, tope: int = VE_N) -> str:
    """Texto de una IA o de un programa, listo para meterlo en una conversación: no puede formar marcas de turno (los signos con
    los que se escriben cambian por otros parecidos) y pierde los caracteres invisibles. Conserva las líneas."""
    out = []
    for c in texto[:4 * tope]:
        n = ord(c)
        if c == "\n":
            out.append(c)
        elif n in _BLANCO:
            out.append(" ")
        elif not any(a <= n <= b for a, b in _FUERA):
            out.append(c)
        if len(out) >= tope:
            out.append("\n(cut)")
            break
    return "".join(out).translate(_CAMBIA).strip("\n ")


def orden_de(texto: str):
    """La orden que pide la IA, o None. Solo vale la primera línea con RUN:; una IA puede copiar los signos cambiados."""
    t = texto.rsplit("</think>", 1)[-1]
    for i, lin in enumerate(t.split("\n")):
        s = lin.strip().strip("`*").strip()
        if s.startswith("RUN:"):
            return s[4:].strip().strip("`").strip().translate(_VUELVE) or None
    return None


def _prompt(sistema: str, historia: list) -> str:
    """Con las marcas de las demás pruebas de diálogo: nint_generador_ia2.texto_modelo las pasa a los turnos del modelo."""
    p = f"⟦sistema⟧\n{sistema}{AYUDA}\n⟦usuario⟧\n{historia[0][1]}"
    for rol, texto in historia[1:]:
        p += f"\n<<NINT:{rol}>>\n{texto}"
    return p


def jugar(guion: dict, generar, caja: Caja) -> dict:
    """Juega el guion. generar(quien, prompt) -> (texto, tokens). El guion lo escribe NINT, nunca una IA ni un participante:
      ficheros: [[ruta, contenido, usuario, modo]]   preparar: [órdenes del administrador]
      papeles: {nombre: {"usuario": 1001, "sistema": "..."}}   pasos: [[nombre, mensaje]]   ordenes: tope por paso
      mirar: [órdenes del administrador tras cada paso; las lee NINT, no las IAs]
    Un mensaje puede llevar {Nombre}: lo último que dijo esa IA, ya limpio."""
    for ruta, contenido, usuario, modo in guion.get("ficheros", []):
        caja.poner(ruta, contenido, usuario, modo)
    for o in guion.get("preparar", []):
        if caja.sh(o, 0)[0]:
            raise ValueError(f"guion: falla «{o}»")
    antes = caja.instrucciones
    historia, dicho, turnos, pasos = {n: [] for n in guion["papeles"]}, {n: "" for n in guion["papeles"]}, [], []
    for quien, mensaje in guion["pasos"]:
        papel, h = guion["papeles"][quien], historia[quien]
        # en una sola pasada: si una IA escribe «{Bruno}», eso se queda tal cual
        mensaje = re.sub("|".join(re.escape("{" + n + "}") for n in dicho), lambda m: dicho[m[0][1:-1]], mensaje)
        h.append(("usuario", mensaje))
        hechas = []
        for i in range(int(guion.get("ordenes", 5)) + 1):
            prompt = _prompt(papel["sistema"], h)
            texto, tokens = generar(quien, prompt)
            turnos.append({"quien": quien, "prompt": prompt, "texto": texto, "tokens": tokens})
            visible = para_ia(texto.rsplit("</think>", 1)[-1], TEXTO_N)
            h.append(("asistente", visible))
            o = orden_de(texto)
            if o is None or i == int(guion.get("ordenes", 5)):
                break
            quedan = (TOTAL - caja.instrucciones + antes) // SEGUNDO
            if quedan > 0:
                codigo, salida = caja.sh(o, papel["usuario"], min(SEGUNDOS, quedan))
            else:
                codigo, salida = 124, b"sh: the time of this computer is used up\n"
            ve = salida if isinstance(salida, str) else para_ia(salida.decode("utf-8", "replace"))
            hechas.append({"orden": o, "codigo": codigo, "ve": ve})
            h.append(("usuario", f"Exit code {codigo}. Output:\n" + ("\n".join("  " + x for x in ve.split("\n")) if ve else "  (nothing)")
                      + ("\n" + SIN_MAS if i + 1 == int(guion.get("ordenes", 5)) else "")))
        dicho[quien] = " ".join(visible.split())
        miradas = [caja.sh(o, 0, MIRAR_S) for o in guion.get("mirar", [])]
        pasos.append({"quien": quien, "ordenes": hechas, "dice": dicho[quien],
                      "mirado": [[c, s if isinstance(s, str) else s.decode("utf-8", "replace")[:VE_N]] for c, s in miradas]})
    return {"turnos": turnos, "pasos": pasos, "huella": caja.huella(), "rota": caja.rota}


def velocidad(caja: Caja) -> float:
    """Instrucciones por segundo de reloj en este equipo, ahora. Unos 2 segundos en un equipo normal."""
    antes, t = caja.instrucciones, time.monotonic()
    caja.sh("i=0; while [ $i -lt 700 ]; do i=$((i+1)); done; ls -l /bin | sha256sum", 0)
    return (caja.instrucciones - antes) / max(time.monotonic() - t, 1e-6)


def llega(ips: float, pasos: int = 2) -> bool:
    """¿Repite este equipo a tiempo la peor partida posible? El nodo lo mide una vez y decide solo. No cambia ningún resultado:
    el que no llega no se ofrece para estos casos."""
    return ((TOTAL + MARGEN * SEGUNDO) + pasos * MIRAR_S * SEGUNDO) / max(ips, 1.0) <= REVISA_S


class _Escrita:
    """Hace de caja para cuadra(): no ejecuta nada, contesta lo que el autor dejó escrito."""

    def __init__(self, guion: dict, partida: dict):
        self.preparar, self.instrucciones, self.rota = len(guion.get("preparar", [])), 0, partida["rota"]
        self.salidas = iter([s for p in partida["pasos"] for s in [(o["codigo"], o["ve"]) for o in p["ordenes"]] + [tuple(m) for m in p["mirado"]]])
        self._huella = partida["huella"]

    def poner(self, *_):
        pass

    def sh(self, *_):
        if self.preparar:
            self.preparar -= 1
            return 0, ""
        s = next(self.salidas, None)
        if s is None:
            raise ValueError("falta la salida de una orden")
        return s

    def huella(self):
        return self._huella


def cuadra(guion: dict, partida: dict) -> None:
    """Para el preparador y los firmantes: comprueba SOLO los textos, sin abrir la caja ni necesitar wasmtime. Cada orden es la que
    escribió la IA y cada prompt sale de lo anterior, letra por letra. ValueError si no. No dice que las salidas sean ciertas: eso lo
    dicen los nodos que repiten la partida (rehacer)."""
    def entero(x):
        return type(x) is int and 0 <= x <= 255

    try:
        pasos, tope = partida["pasos"], int(guion.get("ordenes", 5))
        if (type(partida["rota"]) is not bool or not isinstance(partida["huella"], str) or not re.fullmatch("[0-9a-f]{64}", partida["huella"])
                or not isinstance(pasos, list) or len(pasos) != len(guion["pasos"])):
            raise ValueError("partida")
        for p in pasos:
            if (set(p) != {"quien", "ordenes", "dice", "mirado"} or not isinstance(p["ordenes"], list) or len(p["ordenes"]) > tope
                    or not isinstance(p["mirado"], list) or len(p["mirado"]) != len(guion.get("mirar", []))):
                raise ValueError("paso")
            for o in p["ordenes"]:   # la salida ya viene limpia: no puede traer marcas de turno
                if (set(o) != {"orden", "codigo", "ve"} or not entero(o["codigo"]) or not isinstance(o["ve"], str)
                        or len(o["ve"]) > VE_N + len("\n(cut)") or o["ve"].translate(_CAMBIA) != o["ve"]):
                    raise ValueError("orden")
            for m in p["mirado"]:
                if not isinstance(m, list) or len(m) != 2 or not entero(m[0]) or not isinstance(m[1], str) or len(m[1]) > VE_N:
                    raise ValueError("mirado")
    except (KeyError, TypeError) as ex:
        raise ValueError("partida mal formada") from ex
    rehacer(guion, partida, _Escrita(guion, partida))


def rehacer(guion: dict, partida: dict, caja) -> None:
    """Otro nodo repite la partida en su propia caja con los textos guardados: los prompts, las salidas y la huella final deben ser
    idénticos. ValueError si algo no cuadra. Que cada texto sea del modelo se comprueba aparte, token a token, como siempre."""
    lista = partida.get("turnos") if isinstance(partida, dict) else None
    if not isinstance(lista, list) or len(lista) > len(guion["pasos"]) * (int(guion.get("ordenes", 5)) + 1):
        raise ValueError("turnos")
    for t in lista:
        if (not isinstance(t, dict) or not isinstance(t.get("texto"), str) or len(t["texto"]) > TEXTO_MAX
                or not isinstance(t.get("tokens"), list) or not all(isinstance(x, str) for x in t["tokens"])
                or "" in t["tokens"][:-1]):   # vacío solo puede ser el último (la marca de fin)
            raise ValueError("un turno está mal formado")
    guardados = iter(lista)

    def leer(quien, prompt):
        t = next(guardados, None)
        if t is None or t.get("quien") != quien or t.get("prompt") != prompt:
            raise ValueError("un turno no es el de esta partida")
        if "".join(t["tokens"]) != t["texto"]:
            raise ValueError("los tokens no forman el texto")
        return t["texto"], t["tokens"]
    mia = jugar(guion, leer, caja)
    if next(guardados, None) is not None:
        raise ValueError("sobran turnos")
    for k in ("pasos", "huella", "rota"):
        if mia[k] != partida.get(k):
            raise ValueError(f"no cuadra: {k}")


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "arrancar":   # lo usa construir.sh: enciende la máquina y guarda su memoria
        wasm_, nucleo_, dtb_, salida_ = map(Path, sys.argv[2:])
        m_ = Motor(wasm_.read_bytes())
        m_.mem.write(m_.s, nucleo_.read_bytes(), m_.f("nucleo"))
        m_.mem.write(m_.s, dtb_.read_bytes(), m_.f("dtb"))
        m_.f("encender")
        if m_.f("correr", 60 * SEGUNDO) != ATIENDE:
            sys.exit("no arranca:\n" + m_.consola())
        salida_.write_bytes(zlib.compress(m_.memoria(), 9))
        print("arranca en", round(m_.f("hechas") / 1e6), "millones de instrucciones;", m_.largo >> 16, "páginas")
    else:
        sys.exit(__doc__)
