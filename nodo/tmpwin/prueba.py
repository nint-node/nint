import ctypes, os, subprocess, sys, tempfile, time
from ctypes import wintypes
from pathlib import Path
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp()
sys.path[:0] = [str(Path("nodo/app-store").resolve()), str(Path("nodo").resolve())]
import nint_store as S
S.CONF.parent.mkdir(parents=True, exist_ok=True)
S.escribir_json(S.CONF, {"nodo": "x"})
k = ctypes.WinDLL("kernel32")
def t():
    a, b, c = (ctypes.c_uint64() for _ in range(3))
    k.GetSystemTimes(ctypes.byref(a), ctypes.byref(b), ctypes.byref(c)); return a.value, b.value + c.value
def uso(s=12):
    time.sleep(2); a = t(); time.sleep(s); b = t()
    tot = b[1] - a[1]; return 100 * (1 - (b[0] - a[0]) / tot)
def leer():
    class R(ctypes.Structure): _fields_ = [("f", wintypes.DWORD), ("r", wintypes.DWORD)]
    r = R(); ok = k.QueryInformationJobObject(wintypes.HANDLE(S._JOB), 15, ctypes.byref(r), ctypes.sizeof(r), None)
    return ok, r.f, r.r / 100
print("nucleos", S.nucleos_fisicos(), "logicos", os.cpu_count(), "reposo %.0f %%" % uso(5), flush=True)
S.ajustar_procesador(arranque=True)
# «motor» de mentira: ocupa todos los procesadores, para que solo lo frene el tope
hijos = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(os.cpu_count())]
mal = 0
def paso(n, esperado):
    global mal
    u, j = uso(), leer()
    bien = j[0] and j[2] == esperado and abs(u - esperado) <= 7
    mal += not bien
    print(f"{n}: tope leido {j[2]} %, esperado {esperado} %, medido {u:.0f} %, hilos {S.env_hilos()} {'OK' if bien else 'MAL'}", flush=True)
try:
    def espera(m):
        n = S.nucleos_fisicos(); l = os.cpu_count(); return S.tope_cpu(S.hilos_motor(n, l, False, m), l, m)
    paso("apagado", espera(False))
    for vuelta in (1, 2):
        S.poner_conf("trabajo_maximo", True); S.ajustar_procesador(); paso(f"encendido {vuelta}", espera(True))
        S.poner_conf("trabajo_maximo", False); S.ajustar_procesador(); paso(f"apagado otra vez {vuelta}", espera(False))
    S.limitar_cpu(80); paso("tope 80 directo", 80)
finally:
    for h in hijos: h.kill()
sys.exit(1 if mal else 0)
