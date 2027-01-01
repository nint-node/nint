"""Compara el llama.cpp oficial con el que lleva el arreglo de la espera (ESPERA-INICIAL.md), en un modelo partido
entre dos ggml-rpc-server con retraso de internet simulado. Exige respuestas idénticas y menos espera.

  python3 probar_espera.py CARPETA_OFICIAL CARPETA_ARREGLADA MODELO.gguf
"""
import json, os, queue, socket, subprocess, sys, threading, time, urllib.request

RETRASO = 0.015        # segundos por sentido: 30 ms de ida y vuelta
EXE = ".exe" if os.name == "nt" else ""
PREGUNTAS = ["¿Por qué el cielo es azul?",
             "Write a polite email to my landlord about the broken heating.",
             "Tengo pollo, arroz, un pimiento y medio limón. Dame una receta sencilla con los pasos.",
             "Résume la Révolution française."]


def libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def tubo(a, b):
    """Pasa lo que llega de a a b, RETRASO segundos después."""
    cola = queue.Queue()

    def escribir():
        while True:
            t, datos = cola.get()
            time.sleep(max(0, t - time.perf_counter()))
            try:
                b.sendall(datos) if datos else b.shutdown(socket.SHUT_WR)
            except OSError:
                return
            if not datos:
                return
    threading.Thread(target=escribir, daemon=True).start()
    while True:
        try:
            datos = a.recv(1 << 18)
        except OSError:
            datos = b""
        cola.put((time.perf_counter() + RETRASO, datos))
        if not datos:
            return


def lejos(destino):
    """Puerto local que lleva a `destino` con retraso, como si el otro equipo estuviera al otro lado de internet."""
    s = socket.create_server(("127.0.0.1", 0))

    def aceptar():
        while True:
            x, _ = s.accept()
            y = socket.create_connection(("127.0.0.1", destino))
            for z in (x, y):
                z.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=tubo, args=(x, y), daemon=True).start()
            threading.Thread(target=tubo, args=(y, x), daemon=True).start()
    threading.Thread(target=aceptar, daemon=True).start()
    return s.getsockname()[1]


def esperar(comprobar, proceso, segundos, que):
    fin = time.time() + segundos
    while time.time() < fin:
        if proceso.poll() is not None:
            raise SystemExit(f"{que} se cerró con código {proceso.returncode}")
        try:
            if comprobar():
                return
        except OSError:
            pass
        time.sleep(0.3)
    raise SystemExit(f"{que} no arrancó en {segundos} s")


def ronda(nombre, carpeta, prestan, modelo):
    """[(segundos hasta la primera palabra, texto)] de cada pregunta. `prestan`: carpeta de ggml-rpc-server."""
    procs, registro = [], open(f"servidor-{nombre}.log", "wb")
    try:
        lejanos = []
        for _ in range(2):
            p = libre()
            procs.append(subprocess.Popen([os.path.join(prestan, "ggml-rpc-server" + EXE), "-H", "127.0.0.1", "-p", str(p), "-d", "CPU"],
                                          stdout=registro, stderr=registro))
            esperar(lambda: socket.create_connection(("127.0.0.1", p), 1).close() or True, procs[-1], 60, "ggml-rpc-server")
            lejanos.append(f"127.0.0.1:{lejos(p)}")
        web = libre()
        procs.append(subprocess.Popen([os.path.join(carpeta, "llama-server" + EXE), "-m", modelo, "--port", str(web), "-c", "2048", "-np", "1",
                                       "--cache-ram", "0", "--fit", "off", "--rpc", ",".join(lejanos), "-dev", "RPC0,RPC1", "-ngl", "999",
                                       "-ot", r"^output\.=CPU", "-ot", r"^output_norm\.=CPU"], stdout=registro, stderr=registro))
        url = f"http://127.0.0.1:{web}"
        esperar(lambda: urllib.request.urlopen(url + "/health", timeout=5).status == 200, procs[-1], 400, "llama-server")
        res = []
        for q in PREGUNTAS:
            cuerpo = {"prompt": f"<|im_start|>user\n{q}<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n", "n_predict": 24,
                      "temperature": 0, "cache_prompt": False, "stream": True}
            t = time.time()
            r = urllib.request.urlopen(urllib.request.Request(url + "/completion", json.dumps(cuerpo).encode(),
                                                              {"Content-Type": "application/json"}), timeout=300)
            primera, texto = None, ""
            for linea in r:
                if linea.startswith(b"data: "):
                    trozo = json.loads(linea[6:]).get("content", "")
                    if trozo and primera is None:
                        primera = time.time() - t
                    texto += trozo
            res.append((primera, texto))
        return res
    finally:
        for p in reversed(procs):
            p.kill()
            p.wait()
        registro.close()


def main():
    oficial, arreglada, modelo = map(os.path.abspath, sys.argv[1:4])
    a = ronda("oficial", oficial, oficial, modelo)
    b = ronda("arreglada", arreglada, oficial, modelo)      # quien presta sigue con el oficial
    for (ta, xa), (tb, xb) in zip(a, b):
        print(f"oficial {ta:6.2f} s | arreglada {tb:6.2f} s | {'IGUAL' if xa == xb else 'DISTINTA'} | {xa[:40]!r}")
    if any(xa != xb or not xa for (_, xa), (_, xb) in zip(a, b)):
        raise SystemExit("FALLO: las respuestas cambian")
    if sum(t for t, _ in b) > 0.6 * sum(t for t, _ in a):
        raise SystemExit("FALLO: la espera no baja")
    print("BIEN: mismas respuestas y menos espera")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
