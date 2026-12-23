import json, os, sys, tempfile, threading, time, urllib.request, ctypes
from pathlib import Path
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp()
A = Path(__file__).parent; sys.path[:0] = [str(A), str(A / "app-store")]
import nint_store as S
S.OLLAMA = Path(sys.argv[1]); S.DATOS.mkdir(parents=True, exist_ok=True)
real = S.nucleos_fisicos()
print("núcleos físicos", real, "lógicos", os.cpu_count(), flush=True)
assert real and real <= os.cpu_count()
def tiempos():
    a = [ctypes.c_uint64() for _ in range(3)]
    ctypes.windll.kernel32.GetSystemTimes(*[ctypes.byref(x) for x in a])
    return a[0].value, a[1].value + a[2].value
def pedir(**o):
    d = {"model": "qwen2.5:1.5b-instruct", "prompt": "Write a long story about a lighthouse.", "stream": False, "logprobs": True,
         "keep_alive": "5m", "options": dict(temperature=0, seed=0, top_k=1, num_predict=150, **o)}
    return json.loads(urllib.request.urlopen(urllib.request.Request(S.OL + "/api/generate", json.dumps(d).encode()), timeout=600).read())
base = None
def medir(nombre):
    global base
    pedir()
    i0, t0 = tiempos(); r = pedir(); i1, t1 = tiempos()
    cpu = 100 * (1 - (i1 - i0) / (t1 - t0))
    lp = [(x["token"], x["logprob"]) for x in r["logprobs"]]; base = base or lp
    print(f"{nombre}: cpu {cpu:.0f} %  ms/token {r['eval_duration'] / r['eval_count'] / 1e6:.0f}  iguales {lp == base}", flush=True)
    return cpu
S.lista_modelos = lambda: [{"nombre": "qwen2.5:1.5b-instruct"}]
S.poner_al_dia_modelos = lambda: None; S.random.randint = lambda a, b: 0
S.nucleos_fisicos = lambda: None
S.motor(); medir("sin tope, hilos por defecto")
S.limitar_cpu(50); S.parar_motor(); S.motor(); medir("como hoy: tope 50")
# el equipo de la foto en pequeño: hilos = un cuarto de los lógicos
S.hilos_motor = lambda n, todos: None if todos else 1
S.nucleos_fisicos = lambda: real
S.ajustar_procesador(arranque=True); S.motor(); c = medir("nuevo: 1 hilo, tope %d" % S.tope_cpu(1, os.cpu_count()))
print(S.LOG.read_text(encoding="utf-8"))
import re
print(re.findall(r"n_threads(?:_batch)? *= *\d+", S.MOTOR_LOG.read_text(encoding="utf-8", errors="replace")))
S.limitar_cpu(15); medir("mismo job, tope bajado a 15 en marcha")
S.parar_motor()
