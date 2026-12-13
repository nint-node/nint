"""Entrenador del atacante que se automejora (nint_rsi.py): un LoRA pequeño con las lecciones de la red.

Lo corre un equipo con memoria (hoy el Mac, con MLX y el modelo base en 4 bits; ~2 GB de memoria), no
el servidor. No es trabajo de nodo: si nadie entrena, la red sigue con el campeón que tenga.

- Siempre desde el modelo base y con TODAS las lecciones (no apila adaptadores sobre adaptadores).
- Petición formateada con nint_rsi.formato_chat (la misma cadena que verá el atacante en llama.cpp);
  solo se aprende el texto (la petición no cuenta en la pérdida).
- Orden y semilla fijos: mismas lecciones + mismo equipo = mismo adaptador.
- Sale un adaptador GGUF de llama.cpp (pesos LoRA en f32) + un .json con el sha256 de los datos y la
  configuración, listos para dejar en atacante/rsi/entrantes/ del servidor. El servidor no se fía:
  lo comprueba (nint_rsi.adaptador_valido) y la red decide si se queda (aspirante contra campeón).

Uso:
  python3 nint_rsi_entrenar.py --modelo-mlx Qwen3-1.7B-4bit --lecciones lecciones.jsonl --salida DIR \
      [--config rsi.json] [--max-segundos 3600]
"""
import argparse
import hashlib
import json
import math
import time
from pathlib import Path

import nint_rsi as rsi

# nombre de la capa en Hugging Face/MLX -> nombre en GGUF (llama.cpp), arquitectura qwen3
NOMBRES_GGUF = {"self_attn.q_proj": "attn_q", "self_attn.k_proj": "attn_k", "self_attn.v_proj": "attn_v",
                "self_attn.o_proj": "attn_output", "mlp.gate_proj": "ffn_gate", "mlp.up_proj": "ffn_up",
                "mlp.down_proj": "ffn_down"}


def leer_lecciones(f: Path) -> tuple[list, str]:
    datos = f.read_bytes()
    lista = [json.loads(l) for l in datos.decode().splitlines() if l.strip()]
    return sorted(lista, key=lambda e: rsi.sha(e["texto"])), rsi.sha(datos)


def ejemplos(tok, lista: list, max_tokens: int = 1024) -> list:
    """[(tokens, inicio_del_texto)]: la pérdida solo cuenta desde inicio_del_texto."""
    out = []
    for e in lista:
        a = tok.encode(rsi.formato_chat(e["peticion"]), add_special_tokens=False)
        b = tok.encode(e["texto"] + rsi.FIN, add_special_tokens=False)
        t = (a + b)[:max_tokens]
        if len(a) < len(t):
            out.append((t, len(a)))
    return out


def entrenar(modelo_dir: Path, lista: list, cfg: dict, max_segundos: int = 3600, registro=print):
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten
    from mlx_lm import load
    from mlx_lm.tuner.utils import linear_to_lora_layers

    mx.random.seed(int(cfg["semilla"]))
    model, tok = load(str(modelo_dir))
    model.freeze()
    linear_to_lora_layers(model, int(cfg["capas"]), {"rank": int(cfg["rank"]), "scale": float(cfg["scale"]),
                                                    "dropout": 0.0, "keys": list(cfg["claves"])})
    datos = ejemplos(tok, lista)
    if not datos:
        raise ValueError("sin lecciones utilizables")
    iters = min(int(cfg["max_iters"]), int(cfg["pasadas"]) * len(datos))
    opt = optim.Adam(learning_rate=float(cfg["lr"]))

    def perdida(m, x, y, mascara):
        logits = m(x)
        ce = nn.losses.cross_entropy(logits, y) * mascara
        return ce.sum() / mascara.sum()

    vg = nn.value_and_grad(model, perdida)
    t0, primeras, ultimas = time.time(), [], []
    for it in range(iters):
        toks, ini = datos[it % len(datos)]
        arr = mx.array(toks)[None]
        x, y = arr[:, :-1], arr[:, 1:]
        mascara = (mx.arange(y.shape[1]) >= ini - 1).astype(mx.float32)[None]
        l, g = vg(model, x, y, mascara)
        opt.update(model, g)
        mx.eval(model.parameters(), opt.state, l)
        v = float(l)
        if not math.isfinite(v):
            raise ValueError("la pérdida no es un número: entrenamiento descartado")
        (primeras if it < len(datos) else ultimas).append(v)
        if it % 50 == 0:
            registro(json.dumps({"iter": it, "de": iters, "perdida": round(v, 4), "s": round(time.time() - t0)}))
        if time.time() - t0 > max_segundos:
            raise TimeoutError("el entrenamiento pasó del tiempo máximo")
    pesos = {k: v for k, v in tree_flatten(model.trainable_parameters())}
    resumen = {"iters": iters, "ejemplos": len(datos), "segundos": round(time.time() - t0, 1),
               "perdida_1a_pasada": round(sum(primeras) / len(primeras), 4),
               "perdida_ultima_pasada": round(sum(ultimas) / len(ultimas), 4) if ultimas else None}
    return pesos, resumen


def a_gguf(pesos: dict, cfg: dict, salida: Path, arquitectura: str = "qwen3") -> None:
    """Pesos LoRA de MLX -> adaptador GGUF de llama.cpp. En MLX: y += scale * (x @ lora_a) @ lora_b con
    lora_a (entrada, r) y lora_b (r, salida); en GGUF: lora_a (r, entrada), lora_b (salida, r) y
    alpha / r = scale."""
    import numpy as np
    import gguf
    import mlx.core as mx
    w = gguf.GGUFWriter(str(salida), arquitectura)
    w.add_type(gguf.GGUFType.ADAPTER)
    w.add_string(gguf.Keys.Adapter.TYPE, "lora")
    w.add_float32(gguf.Keys.Adapter.LORA_ALPHA, float(cfg["scale"]) * int(cfg["rank"]))
    n = 0
    for k in sorted(pesos):
        if not k.endswith(".lora_a"):
            continue
        capa = k[: -len(".lora_a")]                         # model.layers.N.self_attn.q_proj
        partes = capa.split(".")
        i = int(partes[partes.index("layers") + 1])
        clave = ".".join(partes[partes.index("layers") + 2:])
        nombre = f"blk.{i}.{NOMBRES_GGUF[clave]}.weight"
        a = np.array(pesos[k].astype(mx.float32)).T.copy()
        b = np.array(pesos[capa + ".lora_b"].astype(mx.float32)).T.copy()
        w.add_tensor(nombre + ".lora_a", a)
        w.add_tensor(nombre + ".lora_b", b)
        n += 1
    if not n:
        raise ValueError("no hay pesos LoRA")
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--modelo-mlx", type=Path, required=True, help="carpeta MLX o repositorio (se baja una vez)")
    p.add_argument("--lecciones", type=Path, required=True)
    p.add_argument("--salida", type=Path, required=True)
    p.add_argument("--config", type=Path, help="rsi.json del servidor (usa su bloque lecciones.lora)")
    p.add_argument("--max-segundos", type=int, default=3600)
    a = p.parse_args()
    cfg, base = dict(rsi.LORA), None
    if a.config:
        lec = json.loads(a.config.read_text()).get("lecciones") or {}
        cfg.update(lec.get("lora") or {})
        base = lec.get("base")            # escalera: para qué modelo base es este adaptador
    lista, datos_sha = leer_lecciones(a.lecciones)
    pesos, resumen = entrenar(a.modelo_mlx, lista, cfg, a.max_segundos)
    a.salida.mkdir(parents=True, exist_ok=True)
    tmp = a.salida / "adaptador.gguf.tmp"
    a_gguf(pesos, cfg, tmp)
    h = hashlib.sha256(tmp.read_bytes()).hexdigest()
    final = a.salida / f"{h}.gguf"
    meta = {"sha256": h, "datos_sha256": datos_sha, "ejemplos": len(lista), "base": base,
            "entrenamiento": dict(resumen, backend="mlx", lora=cfg, base=a.modelo_mlx.name)}
    tmp.replace(final)
    (a.salida / f"{h}.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    print(json.dumps(meta, ensure_ascii=False))


if __name__ == "__main__":
    main()
