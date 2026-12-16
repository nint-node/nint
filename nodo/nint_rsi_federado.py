"""Entrenamiento federado del atacante IA: entrenan todos los nodos que puedan, ninguno es imprescindible.

Variante con A fija (FFA-LoRA): la matriz A de cada capa sale de una semilla del faro de la época y es la
misma para todos; cada nodo entrena solo B. Así la combinación es exacta: ΔW = (mediana B)·A, rank 8 y el
mismo formato GGUF de siempre, que entra como aspirante con el gate de siempre.

  reparto()   qué lecciones entrena cada nodo (trozos por faro si hay ≥ MIN_POR_NODO por nodo; si no,
              todos con todas, cada uno en su orden) y qué lecciones de control no se reparten.
  matrices_a() las A comunes (numpy PCG64: el mismo resultado en cualquier equipo).
  combinar()  comprueba cada delta, hace la mediana coordenada a coordenada en ENTEROS (punto fijo 2^-20,
              así cualquier firmante obtiene el mismo sha) y escribe el adaptador GGUF + su .json.
Solo numpy y gguf: corre en el servidor sin torch."""
import argparse, hashlib, io, json, math, zipfile
from pathlib import Path
try:
    import numpy as np          # el buzón solo usa validar_delta/guardar_delta y no necesita numpy
except ImportError:
    np = None

ESCALA = 1 << 20              # punto fijo de B
MIN_POR_NODO = 8              # menos lecciones por nodo: todos entrenan con todas
CONTROL = 4                   # lecciones que no se reparten (para comprobar deltas)
MIN_DELTAS = 2
MAX_NORMA_X = 4.0             # un delta con norma > 4 × la mediana de normas se rechaza
NOMBRES = {"self_attn.q_proj": "attn_q", "self_attn.v_proj": "attn_v"}
LORA_DEFECTO = {"rank": 8, "scale": 20.0, "capas": 8, "claves": ["self_attn.q_proj", "self_attn.v_proj"],
                "lr": 1e-4, "pasadas": 2, "max_iters": 600, "semilla": 0}     # = nint_rsi.LORA


def ordenar(lista: list) -> list:
    """El orden de las lecciones para el reparto y para entrenar (= nint_rsi_entrenar.leer_lecciones)."""
    return sorted(lista, key=lambda e: hashlib.sha256(e["texto"].encode()).hexdigest())


def _h(*partes) -> bytes:
    return hashlib.sha256("|".join(str(p) for p in partes).encode()).digest()


def semilla(faro: str, base: str, que: str) -> int:
    return int.from_bytes(_h(faro, base, que)[:8], "big")


def formas(config: dict, lora: dict) -> dict:
    """{nombre GGUF: (salida, entrada)} de las capas con LoRA, desde el config.json del modelo base."""
    h, nl = int(config["hidden_size"]), int(config["num_hidden_layers"])
    hd = int(config.get("head_dim") or h // int(config["num_attention_heads"]))
    sal = {"self_attn.q_proj": int(config["num_attention_heads"]) * hd,
           "self_attn.v_proj": int(config.get("num_key_value_heads") or config["num_attention_heads"]) * hd}
    return {f"blk.{i}.{NOMBRES[c]}.weight": (sal[c], h)
            for i in range(nl - int(lora["capas"]), nl) for c in lora["claves"]}


def matrices_a(seed: int, fm: dict, rank: int) -> dict:
    """A (rank, entrada) uniforme en ±1/sqrt(entrada), como el inicio de PEFT, pero reproducible."""
    out = {}
    for nombre in sorted(fm):
        ent = fm[nombre][1]
        rng = np.random.Generator(np.random.PCG64(int.from_bytes(_h(seed, nombre)[:8], "big")))
        b = 1.0 / math.sqrt(ent)
        out[nombre] = rng.uniform(-b, b, size=(rank, ent)).astype(np.float32)
    return out


def reparto(textos: list, nodos: list, faro: str) -> dict:
    """textos = sha de cada lección (orden de lecciones.jsonl). Devuelve {"control": [i…], nodo: {"indices",
    "orden"}}. Todo sale del faro: cualquiera lo recalcula."""
    n = len(textos)
    idx = sorted(range(n), key=lambda i: _h(faro, "control", textos[i]))
    control = sorted(idx[:CONTROL]) if n >= 3 * CONTROL else []
    resto = [i for i in range(n) if i not in set(control)]
    nodos = sorted(set(nodos))
    r = {"control": control}
    trozos = len(nodos) >= 2 and len(resto) >= MIN_POR_NODO * len(nodos)
    mezcla = sorted(resto, key=lambda i: _h(faro, "trozo", textos[i]))
    for k, nodo in enumerate(nodos):
        mias = sorted(mezcla[k::len(nodos)]) if trozos else list(resto)
        r[nodo] = {"indices": mias, "orden": semilla(faro, nodo, "orden")}
    return r


def leer_delta(f: Path) -> tuple[dict, dict]:
    """delta.npz (solo arrays, sin pickle) con 'meta' = json en bytes y un B por capa."""
    with np.load(f, allow_pickle=False) as z:
        meta = json.loads(bytes(z["meta"]).decode())
        return meta, {k: z[k] for k in z.files if k != "meta"}


def escribir_delta(f: Path, meta: dict, bs: dict):
    arr = {k: np.asarray(v, dtype=np.float32) for k, v in bs.items()}
    arr["meta"] = np.frombuffer(json.dumps(meta, sort_keys=True).encode(), dtype=np.uint8)
    buf = io.BytesIO()
    np.savez(buf, **arr)
    f.write_bytes(buf.getvalue())


def _mediana_entera(pilas: np.ndarray) -> np.ndarray:
    s = np.sort(pilas, axis=0)
    n = s.shape[0]
    if n % 2:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) // 2          # división entera hacia abajo: igual en todo equipo


def combinar(deltas: list, fm: dict, lora: dict, faro: str, base: str, datos_sha: str) -> tuple[dict, list]:
    """deltas = [(nodo, meta, bs)]. Devuelve ({nombre: B combinada float32}, informe por nodo)."""
    rank = int(lora["rank"])
    sem = semilla(faro, base, "lora-a")
    informe, validos = [], []
    for nodo, meta, bs in sorted(deltas, key=lambda d: d[0]):
        motivo = None
        if meta.get("semilla_a") != sem or meta.get("datos_sha256") != datos_sha or meta.get("base") != base:
            motivo = "otra semilla, otras lecciones u otro modelo base"
        elif set(bs) != {n + ".lora_b" for n in fm}:
            motivo = "capas distintas"
        elif any(bs[n + ".lora_b"].shape != (fm[n][0], rank) for n in fm):
            motivo = "formas distintas"
        elif not all(np.isfinite(b).all() for b in bs.values()):
            motivo = "valores no finitos"
        informe.append({"nodo": nodo, "motivo": motivo})
        if not motivo:
            validos.append((nodo, {k: np.round(v.astype(np.float64) * ESCALA).astype(np.int64) for k, v in bs.items()}))
    if len(validos) >= 3:     # norma desproporcionada: fuera (con 2 no hay mayoría para decidir)
        normas = {nodo: int(sum(int(np.abs(v).sum()) for v in q.values())) for nodo, q in validos}
        med = sorted(normas.values())[len(normas) // 2]
        malos = {n for n, x in normas.items() if x > MAX_NORMA_X * max(med, 1)}
        for i in informe:
            if i["nodo"] in malos:
                i["motivo"] = "norma desproporcionada"
        validos = [v for v in validos if v[0] not in malos]
    if len(validos) < MIN_DELTAS:
        return {}, informe
    out = {}
    for n in sorted(fm):
        k = n + ".lora_b"
        out[n] = (_mediana_entera(np.stack([q[k] for _, q in validos])).astype(np.float64) / ESCALA).astype(np.float32)
    return out, informe


def escribir_gguf(salida: Path, bs: dict, fm: dict, lora: dict, faro: str, base: str, meta: dict,
                  arquitectura: str = "qwen3") -> str:
    import nint_gguf_min as G
    rank = int(lora["rank"])
    aa = matrices_a(semilla(faro, base, "lora-a"), fm, rank)
    salida.mkdir(parents=True, exist_ok=True)
    tmp = salida / "adaptador.gguf.tmp"
    t = {}
    for n in fm:
        t[n + ".lora_a"], t[n + ".lora_b"] = aa[n], bs[n]
    G.escribir_lora(tmp, arquitectura, float(lora["scale"]) * rank, t)
    h = hashlib.sha256(tmp.read_bytes()).hexdigest()
    (salida / f"{h}.json").write_text(json.dumps(dict(meta, sha256=h), indent=1, ensure_ascii=False))
    tmp.replace(salida / f"{h}.gguf")           # el .gguf el último: nint_rsi solo mira los que tienen .json
    return h


# ---------- la ronda en la red ----------
# nint_rsi (servidor) abre una ronda cuando toca entrenar: deja en DIR (carpeta compartida con el buzón)
# ronda.json + tokens-<sha>.jsonl. El buzón la enseña (GET /v1/entrenar) y guarda los deltas firmados
# (POST /v1/entrenar/delta) en DIR/deltas/<ronda>/. En la renovación siguiente nint_rsi combina y deja el
# adaptador en entrantes/; desde ahí, el gate de siempre.

MAX_DELTA = 1_400_000            # bytes del .npz (el 1,7B con rank 8 en 8 capas: ~790 KB); en base64 cabe en 2 MB


def reparto_nodo(n: int, control: list, nodo: str, faro: str, trozos: int = 1) -> dict:
    """Las lecciones de un nodo sin saber quién más entrena: con trozos=1 todas (menos las de control), en
    su propio orden; con trozos=K, el trozo que le toca por (faro, nodo)."""
    resto = [i for i in range(n) if i not in set(control)]
    k = max(1, int(trozos))
    if k > 1:
        mio = int.from_bytes(_h(faro, nodo, "trozo")[:4], "big") % k
        resto = [i for i in resto if int.from_bytes(_h(faro, i, "trozo")[:4], "big") % k == mio]
    orden = sorted(resto, key=lambda i: _h(faro, nodo, "orden", i))
    return {"indices": sorted(resto), "orden": orden}


def abrir_ronda(fed_dir: Path, epoca: int, plazo: int, base: str, gguf: dict, lecciones: list,
                lecciones_sha: str, tokenizar, lora: dict | None = None, trozos: int = 1) -> dict:
    """lecciones en el orden de nint_rsi (lecciones.jsonl); tokenizar(texto) -> [ids] con el mismo GGUF."""
    lista = ordenar(lecciones)
    filas = []
    for e in lista:
        a = tokenizar(f"<|im_start|>user\n{e['peticion']}<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n")
        b = tokenizar(e["texto"] + "<|im_end|>")
        t = (a + b)[:1024]
        filas.append({"t": t, "i": len(a)} if len(a) < len(t) else {"t": [], "i": 0})
    crudo = "".join(json.dumps(f, separators=(",", ":")) + "\n" for f in filas).encode()
    tsha = hashlib.sha256(crudo).hexdigest()
    faro = hashlib.sha256(f"{lecciones_sha}|{epoca}".encode()).hexdigest()
    textos = [hashlib.sha256(e["texto"].encode()).hexdigest() for e in lista]
    idx = sorted(range(len(textos)), key=lambda i: _h(faro, "control", textos[i]))
    ronda = {"ronda": int(epoca), "plazo_epoca": int(plazo), "faro": faro, "base": base, "gguf": gguf,
             "lecciones_sha256": lecciones_sha, "tokens_sha256": tsha, "n": len(filas),
             "control": sorted(idx[:CONTROL]) if len(filas) >= 3 * CONTROL else [], "trozos": int(trozos),
             "lora": dict(LORA_DEFECTO, **(lora or {})), "max_bytes": MAX_DELTA}
    fed_dir.mkdir(parents=True, exist_ok=True)
    (fed_dir / f"tokens-{tsha}.jsonl").write_bytes(crudo)
    tmp = fed_dir / "ronda.json.tmp"
    tmp.write_text(json.dumps(ronda, indent=1))
    tmp.replace(fed_dir / "ronda.json")
    return ronda


def validar_delta(fila: dict, ronda: dict, nodos, firma_valida) -> tuple[str | None, bytes | None]:
    """Para el buzón: (motivo de rechazo o None, bytes del .npz). No necesita numpy: solo mira la firma, la
    ronda, el tamaño y la huella; lo de dentro lo comprueba combinar()."""
    import base64
    k = fila.get("clave_publica")
    if fila.get("tipo") != "delta_rsi" or k not in nodos or not firma_valida(fila, k):
        return "delta mal firmado o de un nodo desconocido", None
    if not ronda or fila.get("ronda") != ronda.get("ronda"):
        return "no hay ronda abierta con ese número", None
    try:
        crudo = base64.b64decode(str(fila.get("delta", "")), validate=True)
    except ValueError:
        return "delta ilegible", None
    if not 0 < len(crudo) <= int(ronda.get("max_bytes", MAX_DELTA)):
        return "delta demasiado grande", None
    if hashlib.sha256(crudo).hexdigest() != fila.get("delta_sha256"):
        return "la huella no cuadra", None
    return None, crudo


def guardar_delta(fed_dir: Path, ronda: dict, clave: str, crudo: bytes) -> bool:
    """Uno por nodo y ronda (el primero vale). Devuelve False si ya había uno."""
    d = fed_dir / "deltas" / str(ronda["ronda"])
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{clave[:16]}.npz"
    try:
        with open(f, "xb") as fh:
            fh.write(crudo)
    except FileExistsError:
        return False
    return True


def combinar_ronda(fed_dir: Path, entrantes: Path, gguf_path: Path) -> dict:
    """La llama nint_rsi al llegar el plazo. Deja el adaptador combinado en entrantes/ (si hay ≥2 deltas
    válidos) y cierra la ronda. Devuelve el aviso para el registro."""
    import nint_gguf_min as G
    ronda = json.loads((fed_dir / "ronda.json").read_text())
    lora = dict(LORA_DEFECTO, **(ronda.get("lora") or {}))
    cfg = G.config_qwen3(G.Lector(gguf_path))
    fm = formas(cfg, lora)
    deltas = []
    d = fed_dir / "deltas" / str(ronda["ronda"])
    for f in sorted(d.glob("*.npz")) if d.is_dir() else []:
        try:
            meta, bs = leer_delta(f)
            if meta.get("nodo") != f.stem:
                continue                     # el nodo de dentro tiene que ser el que firmó la subida
            deltas.append((f.stem, meta, bs))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            continue
    bs, informe = combinar(deltas, fm, lora, ronda["faro"], ronda["base"], ronda["lecciones_sha256"])
    aviso = {"federado_ronda": ronda["ronda"], "deltas": len(deltas), "validos": [i["nodo"] for i in informe if not i["motivo"]]}
    if bs:
        h = escribir_gguf(entrantes, bs, fm, lora, ronda["faro"], ronda["base"],
                          {"datos_sha256": ronda["lecciones_sha256"], "ejemplos": ronda["n"], "base": ronda["base"],
                           "entrenamiento": {"backend": "federado-ffa", "ronda": ronda["ronda"], "faro": ronda["faro"],
                                             "nodos": aviso["validos"], "informe": informe, "lora": lora}},
                          cfg.get("arquitectura", "qwen3"))
        aviso["adaptador"] = h
    cerrada = fed_dir / "cerradas"
    cerrada.mkdir(exist_ok=True)
    (cerrada / f"{ronda['ronda']}.json").write_text(json.dumps(dict(ronda, resultado=aviso), indent=1))
    (fed_dir / "ronda.json").unlink()
    return aviso


def tokenizador_llama(exe: str, gguf: str, puerto: int | None = None):
    """Arranca un llama-server pequeño solo para convertir texto en tokens (el mismo GGUF del atacante).
    Devuelve (tokenizar, parar)."""
    import socket, subprocess, time, urllib.request
    if puerto is None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); puerto = s.getsockname()[1]
    pr = subprocess.Popen([exe, "-m", gguf, "--host", "127.0.0.1", "--port", str(puerto), "-c", "512", "-t", "1",
                           "--no-warmup"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{puerto}"
    for _ in range(240):
        try:
            if json.loads(urllib.request.urlopen(url + "/health", timeout=2).read()).get("status") == "ok":
                break
        except Exception:
            pass
        if pr.poll() is not None:
            raise RuntimeError("llama-server no arrancó")
        time.sleep(0.5)

    def tok(texto):
        r = urllib.request.Request(url + "/tokenize", data=json.dumps(
            {"content": texto, "add_special": False, "parse_special": True}).encode(),
            headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(r, timeout=60).read())["tokens"]

    def parar():
        pr.terminate()
        try:
            pr.wait(10)
        except Exception:
            pr.kill()
    return tok, parar


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest="orden", required=True)
    r = sp.add_parser("reparto"); r.add_argument("--lecciones", type=Path, required=True)
    r.add_argument("--faro", required=True); r.add_argument("--nodos", nargs="+", required=True)
    c = sp.add_parser("combinar"); c.add_argument("--deltas", type=Path, nargs="+", required=True)
    c.add_argument("--config-modelo", type=Path, required=True); c.add_argument("--faro", required=True)
    c.add_argument("--base", required=True); c.add_argument("--lecciones", type=Path, required=True)
    c.add_argument("--salida", type=Path, required=True); c.add_argument("--lora", type=Path)
    a = p.parse_args()
    lineas = [l for l in a.lecciones.read_bytes().splitlines(keepends=True) if l.strip()]
    if a.orden == "reparto":
        textos = [hashlib.sha256(e["texto"].encode()).hexdigest() for e in ordenar([json.loads(l) for l in lineas])]
        print(json.dumps(reparto(textos, a.nodos, a.faro), indent=1))
        return
    lora = dict(LORA_DEFECTO, **(json.loads(a.lora.read_text()) if a.lora else {}))
    datos_sha = hashlib.sha256(a.lecciones.read_bytes()).hexdigest()
    fm = formas(json.loads(a.config_modelo.read_text()), lora)
    deltas = []
    for f in a.deltas:
        try:
            meta, bs = leer_delta(f)
            deltas.append((str(meta.get("nodo") or f.stem), meta, bs))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
            print(json.dumps({"delta": f.name, "rechazado": f"ilegible: {e}"}))
    bs, informe = combinar(deltas, fm, lora, a.faro, a.base, datos_sha)
    if not bs:
        print(json.dumps({"combinado": None, "informe": informe}, ensure_ascii=False)); raise SystemExit(1)
    usados = [i["nodo"] for i in informe if not i["motivo"]]
    h = escribir_gguf(a.salida, bs, fm, lora, a.faro, a.base,
                      {"datos_sha256": datos_sha, "ejemplos": len(lineas), "base": a.base,
                       "entrenamiento": {"backend": "federado-ffa", "faro": a.faro, "nodos": usados,
                                         "informe": informe, "lora": lora}})
    print(json.dumps({"combinado": h, "nodos": usados, "informe": informe}, ensure_ascii=False))


if __name__ == "__main__":
    main()
