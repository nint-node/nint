"""Entrenador del atacante para los NODOS, sin PyTorch: solo numpy (y gguf-py para leer el modelo).

Entrena solo B de un LoRA con A fija (la A común del faro, nint_rsi_federado.matrices_a) sobre Qwen3,
leyendo los pesos del mismo GGUF que el nodo ya tiene para auditar (Q4_K/Q6_K se descuantizan con numpy).
Las primeras capas (sin LoRA) no cambian: se pasan UNA vez por lección y se guarda su salida; en cada paso
solo se recorren hacia delante y hacia atrás las últimas `capas` (8) y la cabeza.

Memoria con el 1,7B: ~1,6 GB (8 capas en f32) + 0,6 GB (embeddings en f16). Tiempo: unos segundos por paso
en una CPU de portátil.

Uso (nodo):
  python3 nint_rsi_numpy.py --gguf modelo.gguf --lecciones lecciones.jsonl --reparto reparto.json \
      --nodo N --faro F --base qwen3:1.7b --salida DIR [--tokenizar http://127.0.0.1:PUERTO]
Los tokens salen del llama-server del nodo (/tokenize, el mismo GGUF) o, en pruebas, de transformers."""
import argparse, json, math, time
from pathlib import Path
import numpy as np

import nint_rsi_federado as F

FIN = "<|im_end|>"


def formato_chat(peticion: str) -> str:            # = nint_rsi.formato_chat
    return f"<|im_start|>user\n{peticion}<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"


# ---------- pesos ----------

class PesosGGUF:
    """Pesos (salida, entrada) en float32 desde un GGUF de llama.cpp (arquitectura qwen3), solo con numpy."""
    def __init__(self, f):
        import nint_gguf_min as G
        self.r = G.Lector(f)
        self.cfg = G.config_qwen3(self.r)

    def get(self, nombre):
        return self.r.get(nombre)


class PesosHF:
    """Para pruebas: pesos de un directorio de Hugging Face (safetensors), con los nombres de GGUF."""
    MAPA = {"attn_q": "self_attn.q_proj", "attn_k": "self_attn.k_proj", "attn_v": "self_attn.v_proj",
            "attn_output": "self_attn.o_proj", "ffn_gate": "mlp.gate_proj", "ffn_up": "mlp.up_proj",
            "ffn_down": "mlp.down_proj", "attn_norm": "input_layernorm", "ffn_norm": "post_attention_layernorm",
            "attn_q_norm": "self_attn.q_norm", "attn_k_norm": "self_attn.k_norm"}

    def __init__(self, d):
        from safetensors import safe_open          # solo pruebas: bfloat16 necesita torch para leerse
        d = Path(d)
        self.w = {}
        for f in sorted(d.glob("*.safetensors")):
            with safe_open(str(f), "pt") as z:
                for k in z.keys():
                    self.w[k] = z.get_tensor(k)
        c = json.loads((d / "config.json").read_text())
        self.cfg = {k: c[k] for k in ("hidden_size", "num_hidden_layers", "num_attention_heads",
                                      "num_key_value_heads", "head_dim", "rms_norm_eps", "rope_theta")}

    def get(self, nombre):
        if nombre == "token_embd.weight":
            k = "model.embed_tokens.weight"
        elif nombre == "output_norm.weight":
            k = "model.norm.weight"
        else:
            _, i, parte, _ = nombre.split(".")
            k = f"model.layers.{i}.{self.MAPA[parte]}.weight"
        return self.w[k].float().numpy()


# ---------- piezas con su derivada ----------

def rms(x, w, eps):
    r = 1.0 / np.sqrt((x * x).mean(-1, keepdims=True) + eps)
    return x * r * w, (x, r, w)


def rms_atras(dy, c):
    x, r, w = c
    g = dy * w
    return r * g - x * (r ** 3) * (g * x).mean(-1, keepdims=True)


def rope_tablas(T, hd, theta):
    inv = 1.0 / (theta ** (np.arange(0, hd, 2, dtype=np.float64) / hd))
    f = np.outer(np.arange(T, dtype=np.float64), inv)
    emb = np.concatenate([f, f], -1)
    return np.cos(emb).astype(np.float32), np.sin(emb).astype(np.float32)


def rope(x, cos, sin, signo=1.0):           # x (T, nh, hd), estilo neox (mitades); signo -1 = inversa
    h = x.shape[-1] // 2
    rot = np.concatenate([-x[..., h:], x[..., :h]], -1)
    return x * cos[:, None, :] + signo * rot * sin[:, None, :]


def silu(g):
    s = 1.0 / (1.0 + np.exp(-g))
    return g * s, s


class Capa:
    GRANDES = ("wq", "wk", "wv", "wo", "wg", "wu", "wd")

    def __init__(self, P, i, cfg, lora=None, f16=False):
        p = f"blk.{i}."
        nombres = ("attn_q", "attn_k", "attn_v", "attn_output", "ffn_gate", "ffn_up", "ffn_down")
        for a, n in zip(self.GRANDES, nombres):     # en f16 si la capa se queda en memoria (la mitad)
            w = P.get(p + n + ".weight")
            setattr(self, "_" + a, w.astype(np.float16) if f16 else w)
        self.na, self.nf = P.get(p + "attn_norm.weight"), P.get(p + "ffn_norm.weight")
        self.nq, self.nk = P.get(p + "attn_q_norm.weight"), P.get(p + "attn_k_norm.weight")
        self.cfg, self.i = cfg, i
        self.lora = lora           # {"q": (A, B), "v": (A, B), "s": escala} o None

    def __getattr__(self, a):
        if a in Capa.GRANDES:
            w = self.__dict__["_" + a]
            return w if w.dtype == np.float32 else w.astype(np.float32)
        raise AttributeError(a)

    def adelante(self, x, cos, sin, guardar=False):
        c = self.cfg
        T, nh, nkv, hd, eps = x.shape[0], c["num_attention_heads"], c["num_key_value_heads"], c["head_dim"], c["rms_norm_eps"]
        n1, cn1 = rms(x, self.na, eps)
        q = n1 @ self.wq.T
        v = n1 @ self.wv.T
        uq = uv = None
        if self.lora:
            s = self.lora["s"]
            uq = n1 @ self.lora["q"][0].T; q = q + s * (uq @ self.lora["q"][1].T)
            uv = n1 @ self.lora["v"][0].T; v = v + s * (uv @ self.lora["v"][1].T)
        k = n1 @ self.wk.T
        q3, cq = rms(q.reshape(T, nh, hd), self.nq, eps)
        k3, ck = rms(k.reshape(T, nkv, hd), self.nk, eps)
        qr, kr = rope(q3, cos, sin), rope(k3, cos, sin)
        v3 = v.reshape(T, nkv, hd)
        g = nh // nkv
        kh, vh = np.repeat(kr, g, axis=1), np.repeat(v3, g, axis=1)          # (T, nh, hd)
        esc = 1.0 / math.sqrt(hd)
        S = np.einsum("thd,shd->hts", qr, kh) * esc
        S = S + np.triu(np.full((T, T), -np.inf, dtype=np.float32), 1)[None]
        S = S - S.max(-1, keepdims=True)
        Pm = np.exp(S); Pm /= Pm.sum(-1, keepdims=True)
        o = np.einsum("hts,shd->thd", Pm, vh).reshape(T, nh * hd)
        h1 = x + o @ self.wo.T
        n2, cn2 = rms(h1, self.nf, eps)
        gt, up = n2 @ self.wg.T, n2 @ self.wu.T
        sg, sig = silu(gt)
        m = sg * up
        y = h1 + m @ self.wd.T
        if guardar:
            self.c = (cn1, n1, uq, uv, cq, ck, qr, kh, vh, Pm, o, cn2, n2, gt, up, sg, sig, m)
        return y

    def atras(self, dy, cos, sin):
        """dy = dL/dsalida. Devuelve dL/dentrada y deja en self.dB los gradientes de B."""
        c = self.cfg
        cn1, n1, uq, uv, cq, ck, qr, kh, vh, Pm, o, cn2, n2, gt, up, sg, sig, m = self.c
        T, nh, nkv, hd = dy.shape[0], c["num_attention_heads"], c["num_key_value_heads"], c["head_dim"]
        g = nh // nkv
        # MLP
        dm = dy @ self.wd
        dsg, dup = dm * up, dm * sg
        dgt = dsg * sig * (1.0 + gt * (1.0 - sig))
        dn2 = dgt @ self.wg + dup @ self.wu
        dh1 = dy + rms_atras(dn2, cn2)
        # atención
        do = (dh1 @ self.wo).reshape(T, nh, hd)
        esc = 1.0 / math.sqrt(hd)
        dP = np.einsum("thd,shd->hts", do, vh)
        dvh = np.einsum("hts,thd->shd", Pm, do)
        dS = Pm * (dP - (dP * Pm).sum(-1, keepdims=True)) * esc
        dqr = np.einsum("hts,shd->thd", dS, kh)
        dkh = np.einsum("hts,thd->shd", dS, qr)
        dkr = dkh.reshape(T, nkv, g, hd).sum(2)
        dv3 = dvh.reshape(T, nkv, g, hd).sum(2)
        dq3, dk3 = rope(dqr, cos, sin, -1.0), rope(dkr, cos, sin, -1.0)
        dq = rms_atras(dq3, cq).reshape(T, nh * hd)
        dk = rms_atras(dk3, ck).reshape(T, nkv * hd)
        dv = dv3.reshape(T, nkv * hd)
        dn1 = dq @ self.wq + dk @ self.wk + dv @ self.wv
        if self.lora:
            s = self.lora["s"]
            (Aq, Bq), (Av, Bv) = self.lora["q"], self.lora["v"]
            self.dB = {"q": s * (dq.T @ uq), "v": s * (dv.T @ uv)}
            dn1 = dn1 + s * ((dq @ Bq) @ Aq) + s * ((dv @ Bv) @ Av)
        self.c = None
        return dh1 + rms_atras(dn1, cn1)


# ---------- entrenamiento ----------

def entrenar(P, datos: list, lora: dict, aa: dict, max_iters=None, registro=print):
    """datos = [(tokens, inicio)]; aa = A común por nombre GGUF. Devuelve ({nombre.lora_b: B}, info)."""
    cfg = P.cfg
    nl, capas, r, s = cfg["num_hidden_layers"], int(lora["capas"]), int(lora["rank"]), float(lora["scale"])
    primera = nl - capas
    emb = P.get("token_embd.weight")
    T0 = time.time()
    # 1. capas sin LoRA: una sola pasada por lección, capa a capa (cada capa se descuantiza una vez)
    xs = [emb[np.asarray(t[:-1])] for t, _ in datos]
    E16 = emb.astype(np.float16)
    del emb
    tablas = {}
    for i in range(primera):
        cp = Capa(P, i, cfg)
        for j, (t, _) in enumerate(datos):
            T = len(t) - 1
            if T not in tablas:
                tablas[T] = rope_tablas(T, cfg["head_dim"], cfg["rope_theta"])
            xs[j] = cp.adelante(xs[j], *tablas[T])
        del cp
    registro(json.dumps({"fase": "capas fijas", "s": round(time.time() - T0)}))
    # 2. capas con LoRA (B empieza en cero, como en PEFT)
    B = {}
    cs = []
    for i in range(primera, nl):
        lo = {"s": s}
        cp = Capa(P, i, cfg, f16=True)
        for clave, nombre, w in (("q", "attn_q", cp._wq), ("v", "attn_v", cp._wv)):
            n = f"blk.{i}.{nombre}.weight"
            B[n] = np.zeros((w.shape[0], r), np.float32)
            lo[clave] = (aa[n], B[n])
        cp.lora = lo
        cs.append(cp)
    norma = P.get("output_norm.weight")
    eps = cfg["rms_norm_eps"]
    iters = min(int(max_iters or lora["max_iters"]), int(lora["pasadas"]) * len(datos))
    lr, b1, b2, ea = float(lora["lr"]), 0.9, 0.999, 1e-8
    mom = {n: np.zeros_like(b) for n, b in B.items()}
    vel = {n: np.zeros_like(b) for n, b in B.items()}
    prim, ult = [], []
    for it in range(iters):
        j = it % len(datos)
        t, ini = datos[j]
        tg = np.asarray(t[1:])
        cos, sin = tablas[len(t) - 1]
        x = xs[j]
        for cp in cs:
            x = cp.adelante(x, cos, sin, guardar=True)
        hN, cN = rms(x, norma, eps)
        pos = np.arange(ini - 1, len(tg))                  # la pérdida solo cuenta el texto del atacante
        lg = _logits(hN[pos], E16)
        lg = lg - lg.max(-1, keepdims=True)
        pr = np.exp(lg); pr /= pr.sum(-1, keepdims=True)
        perd = float(-np.log(pr[np.arange(len(pos)), tg[pos]] + 1e-30).mean())
        if not math.isfinite(perd):
            raise SystemExit("la pérdida no es un número")
        pr[np.arange(len(pos)), tg[pos]] -= 1.0
        pr /= len(pos)
        dh = np.zeros_like(hN)
        dh[pos] = _matE(pr, E16)
        dx = rms_atras(dh, cN)
        for cp in reversed(cs):
            dx = cp.atras(dx, cos, sin)
        # Adam (igual que torch.optim.Adam, sin decaimiento)
        for cp in cs:
            for clave, nombre in (("q", "attn_q"), ("v", "attn_v")):
                n = f"blk.{cp.i}.{nombre}.weight"
                gr = cp.dB[clave].astype(np.float32)
                mom[n] = b1 * mom[n] + (1 - b1) * gr
                vel[n] = b2 * vel[n] + (1 - b2) * gr * gr
                mh, vh = mom[n] / (1 - b1 ** (it + 1)), vel[n] / (1 - b2 ** (it + 1))
                B[n] -= lr * mh / (np.sqrt(vh) + ea)
        (prim if it < len(datos) else ult).append(perd)
        registro(json.dumps({"iter": it, "de": iters, "perdida": round(perd, 4), "s": round(time.time() - T0)}))
    info = {"iters": iters, "segundos": round(time.time() - T0, 1),
            "perdida_1a_pasada": round(sum(prim) / len(prim), 4) if prim else None,
            "perdida_ultima_pasada": round(sum(ult) / len(ult), 4) if ult else None}
    return {n + ".lora_b": b for n, b in B.items()}, info


def _logits(h, E16, trozo=16384):
    """h (k, H) @ E^T por trozos, sin pasar la matriz entera a float32."""
    return np.concatenate([h @ E16[a:a + trozo].astype(np.float32).T for a in range(0, E16.shape[0], trozo)], -1)


def _matE(pr, E16, trozo=16384):
    """pr (k, V) @ E (V, H) por trozos, sin pasar la matriz entera a float32."""
    out = np.zeros((pr.shape[0], E16.shape[1]), np.float32)
    for a in range(0, E16.shape[0], trozo):
        out += pr[:, a:a + trozo] @ E16[a:a + trozo].astype(np.float32)
    return out


# ---------- tokens ----------

def tokenizador_servidor(url):
    import urllib.request

    def tok(texto):
        r = urllib.request.Request(url.rstrip("/") + "/tokenize", data=json.dumps(
            {"content": texto, "add_special": False, "parse_special": True}).encode(),
            headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(r, timeout=60).read())["tokens"]
    return tok


def ejemplo(tok, e, max_tokens=1024):
    a = tok(formato_chat(e["peticion"]))
    b = tok(e["texto"] + FIN)
    t = (a + b)[:max_tokens]
    return (t, len(a)) if len(a) < len(t) else None


def main():
    import hashlib
    p = argparse.ArgumentParser()
    p.add_argument("--gguf", type=Path); p.add_argument("--hf", type=Path, help="pruebas: modelo de Hugging Face")
    p.add_argument("--nodo", required=True); p.add_argument("--salida", type=Path, required=True)
    # modo red: la ronda que publica el servidor (ronda.json) y sus lecciones ya convertidas en tokens
    p.add_argument("--ronda", type=Path); p.add_argument("--tokens", type=Path)
    # modo prueba: lecciones en texto + reparto + tokenizador
    p.add_argument("--lecciones", type=Path); p.add_argument("--reparto", type=Path)
    p.add_argument("--faro"); p.add_argument("--base"); p.add_argument("--tokenizar")
    p.add_argument("--lora", type=Path); p.add_argument("--max-iters", type=int)
    a = p.parse_args()
    P = PesosGGUF(a.gguf) if a.gguf else PesosHF(a.hf)
    if a.ronda:
        rd = json.loads(a.ronda.read_text())
        crudo = a.tokens.read_bytes()
        if hashlib.sha256(crudo).hexdigest() != rd["tokens_sha256"]:
            raise SystemExit("los tokens no son los de la ronda")
        filas = [json.loads(l) for l in crudo.decode().splitlines() if l.strip()]
        lora = dict(F.LORA_DEFECTO, **(rd.get("lora") or {}))
        rep = F.reparto_nodo(len(filas), rd["control"], a.nodo, rd["faro"], int(rd.get("trozos", 1)))
        datos = [(filas[i]["t"], filas[i]["i"]) for i in rep["orden"] if filas[i].get("t")]
        faro, base, datos_sha, indices = rd["faro"], rd["base"], rd["lecciones_sha256"], rep["indices"]
    else:
        lora = dict(F.LORA_DEFECTO, **(json.loads(a.lora.read_text()) if a.lora else {}))
        if a.tokenizar:
            tok = tokenizador_servidor(a.tokenizar)
        else:
            from transformers import AutoTokenizer
            t = AutoTokenizer.from_pretrained(str(a.hf))
            tok = lambda s: t.encode(s, add_special_tokens=False)
        datos_b = a.lecciones.read_bytes()
        lista = F.ordenar([json.loads(l) for l in datos_b.decode().splitlines() if l.strip()])
        r = json.loads(a.reparto.read_text())[a.nodo]
        orden = sorted(r["indices"], key=lambda i: F._h(r["orden"], i))
        datos = [d for d in (ejemplo(tok, lista[i]) for i in orden) if d]
        faro, base, datos_sha, indices = a.faro, a.base, hashlib.sha256(datos_b).hexdigest(), r["indices"]
    if not datos:
        raise SystemExit("sin lecciones para este nodo")
    fm = F.formas(P.cfg, lora)
    sem = F.semilla(faro, base, "lora-a")
    bs, info = entrenar(P, datos, lora, F.matrices_a(sem, fm, int(lora["rank"])), a.max_iters)
    meta = dict(info, nodo=a.nodo, faro=faro, base=base, semilla_a=sem, datos_sha256=datos_sha,
                indices=indices, lora=lora, backend="numpy")
    a.salida.mkdir(parents=True, exist_ok=True)
    tmp = a.salida / f"delta-{a.nodo}.npz.tmp"
    F.escribir_delta(tmp, meta, bs)
    tmp.replace(a.salida / f"delta-{a.nodo}.npz")
    print(json.dumps(meta, ensure_ascii=False))


if __name__ == "__main__":
    main()
