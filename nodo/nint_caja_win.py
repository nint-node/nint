"""La tercera pared de la caja en Windows (nint_caja). Como los navegadores con las páginas que abren:

El proceso aparte nace con un permiso que no abre nada: ni ficheros, ni conexiones, ni otros programas. Para poder cargarse, su
primer hilo lleva prestado otro permiso, que solo sirve para leer. Ya cargado lo suelta (soltar) y no puede recuperarlo.
Además va dentro de un trabajo de Windows: un solo proceso, 1 GB como mucho, y muere si muere el nodo.

    lanzar(orden, entorno, memoria) -> Proceso    lo usa nint_caja.Caja
    soltar()                                       lo usa el proceso aparte, desde nint_caja.encerrar
"""
import ctypes
from ctypes import wintypes as W
import msvcrt
import os
import subprocess
import threading
import time

_k = ctypes.WinDLL("kernel32", use_last_error=True)
_a = ctypes.WinDLL("advapi32", use_last_error=True)
P = ctypes.c_void_p


class _Sid(ctypes.Structure):
    _fields_ = [("sid", P), ("atributos", W.DWORD)]


class _Arranque(ctypes.Structure):   # STARTUPINFOEXW
    _fields_ = [("cb", W.DWORD), ("r1", W.LPWSTR), ("escritorio", W.LPWSTR), ("titulo", W.LPWSTR)] + \
               [(n, W.DWORD) for n in ("x", "y", "xs", "ys", "xc", "yc", "fa", "banderas")] + \
               [("ver", W.WORD), ("cb2", W.WORD), ("r2", P), ("ent", W.HANDLE), ("sal", W.HANDLE), ("err", W.HANDLE), ("lista", P)]


class _Info(ctypes.Structure):
    _fields_ = [("proceso", W.HANDLE), ("hilo", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


class _Limites(ctypes.Structure):   # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("t1", ctypes.c_int64), ("t2", ctypes.c_int64), ("banderas", W.DWORD), ("min", ctypes.c_size_t), ("max", ctypes.c_size_t),
                ("procesos", W.DWORD), ("afinidad", ctypes.c_size_t), ("prioridad", W.DWORD), ("clase", W.DWORD), ("io", ctypes.c_uint64 * 6),
                ("mem_proceso", ctypes.c_size_t), ("mem_trabajo", ctypes.c_size_t), ("pico1", ctypes.c_size_t), ("pico2", ctypes.c_size_t)]


for _f, _args in ((_k.GetCurrentProcess, []), (_k.CloseHandle, [W.HANDLE]), (_k.LocalFree, [P]), (_k.ResumeThread, [W.HANDLE]),
                  (_k.TerminateProcess, [W.HANDLE, W.UINT]), (_k.WaitForSingleObject, [W.HANDLE, W.DWORD]),
                  (_k.CreateJobObjectW, [P, W.LPCWSTR]), (_k.SetInformationJobObject, [W.HANDLE, ctypes.c_int, P, W.DWORD]),
                  (_k.AssignProcessToJobObject, [W.HANDLE, W.HANDLE]), (_k.SetProcessMitigationPolicy, [ctypes.c_int, P, ctypes.c_size_t]),
                  (_k.InitializeProcThreadAttributeList, [P, W.DWORD, W.DWORD, P]),
                  (_k.UpdateProcThreadAttribute, [P, W.DWORD, ctypes.c_size_t, P, ctypes.c_size_t, P, P]),
                  (_k.DeleteProcThreadAttributeList, [P]), (_k.OpenProcess, [W.DWORD, W.BOOL, W.DWORD]),
                  (_a.OpenProcessToken, [W.HANDLE, W.DWORD, P]), (_a.GetTokenInformation, [W.HANDLE, ctypes.c_int, P, W.DWORD, P]),
                  (_a.SetTokenInformation, [W.HANDLE, ctypes.c_int, P, W.DWORD]), (_a.ConvertStringSidToSidW, [W.LPCWSTR, P]),
                  (_a.GetLengthSid, [P]), (_a.CreateRestrictedToken, [W.HANDLE, W.DWORD, W.DWORD, P, W.DWORD, P, W.DWORD, P, P]),
                  (_a.DuplicateTokenEx, [W.HANDLE, W.DWORD, P, ctypes.c_int, ctypes.c_int, P]), (_a.SetThreadToken, [P, W.HANDLE]),
                  (_a.RevertToSelf, []), (_a.CreateProcessAsUserW, [W.HANDLE, W.LPCWSTR, W.LPWSTR, P, P, W.BOOL, W.DWORD, P, W.LPCWSTR, P, P])):
    _f.argtypes = _args
_k.GetCurrentProcess.restype = _k.CreateJobObjectW.restype = _k.OpenProcess.restype = W.HANDLE
_k.LocalFree.restype = P
_k.WaitForSingleObject.restype = _k.ResumeThread.restype = _a.GetLengthSid.restype = W.DWORD

SOLO_NEGAR, INTEGRIDAD = 0x10, 0x20   # atributos de un grupo


def _si(ok, que: str):
    if not ok:
        n = ctypes.get_last_error()
        raise OSError(n, f"{que}: {ctypes.FormatError(n).strip()}")
    return ok


def _permiso(para: int = 0x8B):   # asignar, duplicar, consultar, ajustar
    t = W.HANDLE()
    _si(_a.OpenProcessToken(_k.GetCurrentProcess(), para, ctypes.byref(t)), "OpenProcessToken")
    return t


def _dato(t, clase: int):
    n = W.DWORD()
    _a.GetTokenInformation(t, clase, None, 0, ctypes.byref(n))
    b = ctypes.create_string_buffer(n.value)
    _si(_a.GetTokenInformation(t, clase, b, n, ctypes.byref(n)), "GetTokenInformation")
    return b


def _identidades(t):
    """(usuario, [(grupo, atributos)], lo que hay que mantener vivo)"""
    u, g = _dato(t, 1), _dato(t, 2)
    n = W.DWORD.from_buffer(g).value
    lista = (_Sid * n).from_buffer(g, ctypes.sizeof(P))
    return _Sid.from_buffer(u).sid, [(x.sid, x.atributos) for x in lista], (u, g)


def _sids(xs):
    return (_Sid * max(1, len(xs)))(*[_Sid(x, 0) for x in xs])


def _nivel(t, sid: str):
    """Nivel de integridad: S-1-16-4096 bajo, S-1-16-0 el último."""
    p = P()
    _si(_a.ConvertStringSidToSidW(sid, ctypes.byref(p)), "ConvertStringSidToSidW")
    try:
        x = _Sid(p, INTEGRIDAD)
        _si(_a.SetTokenInformation(t, 25, ctypes.byref(x), ctypes.sizeof(x) + _a.GetLengthSid(p)), "nivel de integridad")
    finally:
        _k.LocalFree(p)


def _permisos():
    """(el que no abre nada, para el proceso; el de cargarse, para su primer hilo)"""
    mio, nada, leer, hilo, nulo = _permiso(), W.HANDLE(), W.HANDLE(), W.HANDLE(), P()
    try:
        usuario, grupos, _vivo = _identidades(mio)
        todos = [usuario] + [s for s, a in grupos if not a & INTEGRIDAD]
        _si(_a.ConvertStringSidToSidW("S-1-0-0", ctypes.byref(nulo)), "ConvertStringSidToSidW")
        # ningún grupo ni usuario sirve para abrir, sin privilegios, y todo acceso lo tendría que permitir además «nadie»
        _si(_a.CreateRestrictedToken(mio, 1, len(todos), _sids(todos), 0, None, 1, _sids([nulo.value]), ctypes.byref(nada)), "CreateRestrictedToken")
        # Windows solo presta un permiso a un proceso limitado si el prestado también está limitado: aquí, a los mismos grupos
        validos = [usuario] + [s for s, a in grupos if not a & (INTEGRIDAD | SOLO_NEGAR)]
        _si(_a.CreateRestrictedToken(mio, 1, 0, None, 0, None, len(validos), _sids(validos), ctypes.byref(leer)), "CreateRestrictedToken")
        for t in (nada, leer):
            _nivel(t, "S-1-16-4096")
        _si(_a.DuplicateTokenEx(leer, 0xF01FF, None, 2, 2, ctypes.byref(hilo)), "DuplicateTokenEx")
        return nada, hilo
    except OSError:
        for t in (nada, hilo):
            _k.CloseHandle(t)
        raise
    finally:
        _k.LocalFree(nulo)
        _k.CloseHandle(leer)
        _k.CloseHandle(mio)


class Proceso:
    """Lo que Caja usa de subprocess.Popen."""

    def __init__(self, proceso, trabajo, stdin, stdout):
        self._p, self._t, self.stdin, self.stdout = proceso, trabajo, stdin, stdout
        self._cerrojo = threading.Lock()   # el reloj de Caja llama a kill desde otro hilo: nunca sobre un asa ya cerrada

    def poll(self):
        with self._cerrojo:
            return None if self._p and _k.WaitForSingleObject(self._p, 0) == 258 else 0

    def kill(self):
        with self._cerrojo:
            if self._p:
                _k.TerminateProcess(self._p, 1)

    def wait(self):
        while self.poll() is None:   # sin retener el cerrojo, para que kill pueda entrar
            time.sleep(0.01)
        with self._cerrojo:
            for h in (self._p, self._t):
                if h:
                    _k.CloseHandle(h)
            self._p = self._t = None


def lanzar(orden: list, entorno: dict, memoria: int) -> Proceso:
    nada, hilo = _permisos()
    trabajo, info, cierra, fuera, listo = None, _Info(), [], [], False
    try:
        trabajo = _si(_k.CreateJobObjectW(None, None), "CreateJobObject")
        # un proceso, tope de memoria, sin avisos si falla, y muere con el nodo
        x = _Limites(banderas=0x8 | 0x100 | 0x400 | 0x2000, procesos=1, mem_proceso=memoria)
        _si(_k.SetInformationJobObject(trabajo, 9, ctypes.byref(x), ctypes.sizeof(x)), "tope de memoria")
        ui = W.DWORD(0xFF)   # ni portapapeles, ni otras ventanas, ni apagar el equipo
        _si(_k.SetInformationJobObject(trabajo, 4, ctypes.byref(ui), 4), "ventanas")
        (l1, e1), (l2, e2) = os.pipe(), os.pipe()
        cierra, fuera = [l1, e2, os.open(os.devnull, os.O_RDWR)], [e1, l2]
        asas = (W.HANDLE * 3)(*[msvcrt.get_osfhandle(f) for f in cierra])
        for f in cierra:
            os.set_inheritable(f, True)
        n = ctypes.c_size_t()
        _k.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(n))
        lista = ctypes.create_string_buffer(n.value)
        _si(_k.InitializeProcThreadAttributeList(lista, 2, 0, ctypes.byref(n)), "lista de atributos")
        hijos = W.DWORD(1)
        try:   # solo hereda esas tres asas, y no puede lanzar programas
            _si(_k.UpdateProcThreadAttribute(lista, 0, 0x20002, asas, ctypes.sizeof(asas), None, None), "asas")
            _si(_k.UpdateProcThreadAttribute(lista, 0, 0x2000E, ctypes.byref(hijos), 4, None, None), "sin hijos")
            a = _Arranque(cb=ctypes.sizeof(_Arranque), banderas=0x100, ent=asas[0], sal=asas[1], err=asas[2], lista=ctypes.addressof(lista))
            bloque = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(entorno.items(), key=lambda kv: kv[0].upper())) + "\0")
            # parado, sin consola, prioridad baja, entorno Unicode, con lista de atributos
            _si(_a.CreateProcessAsUserW(nada, orden[0], ctypes.create_unicode_buffer(subprocess.list2cmdline(orden)), None, None, True,
                                        0x4 | 0x8 | 0x4000 | 0x400 | 0x80000, bloque, os.environ.get("SYSTEMROOT", "C:\\Windows"),
                                        ctypes.byref(a), ctypes.byref(info)), "CreateProcessAsUser")
        finally:
            _k.DeleteProcThreadAttributeList(lista)
        _si(_k.AssignProcessToJobObject(trabajo, info.proceso), "AssignProcessToJobObject")
        h = W.HANDLE(info.hilo)
        _si(_a.SetThreadToken(ctypes.byref(h), hilo), "SetThreadToken")
        _si(_k.ResumeThread(info.hilo) != 0xFFFFFFFF, "ResumeThread")
        p = Proceso(info.proceso, trabajo, os.fdopen(e1, "wb"), os.fdopen(l2, "rb"))
        listo = True
        return p
    finally:
        for f in cierra + ([] if listo else fuera):
            os.close(f)
        for t in (nada, hilo, info.hilo):
            if t:
                _k.CloseHandle(t)
        if not listo:
            if info.proceso:
                _k.TerminateProcess(info.proceso, 1)
                _k.CloseHandle(info.proceso)
            if trabajo:
                _k.CloseHandle(trabajo)


def soltar():
    """El proceso aparte, ya cargado: deja el permiso prestado y cierra lo que Windows permite cerrarse a uno mismo."""
    t = _permiso(0x80)   # solo ajustar
    try:
        _nivel(t, "S-1-16-0")
    finally:
        _k.CloseHandle(t)
    # Sin memoria ejecutable nueva; ninguna biblioteca que no sea de Microsoft. Cerrar también las llamadas de ventanas (política 4) no
    # se puede: ctypes carga user32. De eso protegen el trabajo (sin tocar lo de otros procesos) y el último nivel de integridad.
    for politica, valor in ((2, 1), (8, 1)):
        v = W.DWORD(valor)
        _si(_k.SetProcessMitigationPolicy(politica, ctypes.byref(v), 4), f"política {politica}")
    _si(_a.RevertToSelf(), "RevertToSelf")


def abre_otro(pid: int):
    """Para la prueba: ¿puede leer o mandar sobre otro proceso?"""
    h = _si(_k.OpenProcess(0x1000, False, pid), "OpenProcess")   # solo consultar: lo mínimo
    _k.CloseHandle(h)
