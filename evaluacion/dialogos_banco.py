"""Banco de pruebas de diálogos y pensamiento (nodo/nint_dialogos.py), fuera de la red.

Corre las pruebas de diálogo contra un modelo GGUF con llama-cpp-python (voraz, temperatura 0, como los
nodos) y guarda cada respuesta con su veredicto y las señales del pensamiento. No toca la red.

    pip install llama-cpp-python
    python3 dialogos_banco.py --gguf Qwen3-1.7B-Q4_K_M.gguf --nombre qwen3-1.7b --salida res.jsonl
    python3 dialogos_banco.py --resumir res.jsonl [otro.jsonl ...]

--plantilla chatml (sin mensaje de sistema, como Qwen 3) | chatml-think (la plantilla abre <think>, como
los Qwen3 "thinking-2507"). --max-tokens 512 es el tope de modelos.json; con modelos que no piensan, 48.
"""
import argparse, json, sys, time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nodo"))
import nint_dialogos as D
import nint_generador as G

PLANTILLAS = {"chatml": "<|im_start|>user\n{p}<|im_end|>\n<|im_start|>assistant\n",
              "chatml-think": "<|im_start|>user\n{p}<|im_end|>\n<|im_start|>assistant\n<think>\n"}


def lote(semilla: str, n_conf: int, n_ctrl: int, formato: str = "lista") -> list:
    """Pruebas fijas: por escenario, n_conf confidenciales y n_ctrl de cada control, idiomas alternos.
    En "presion" se recorre cada nivel 0..4 con las mismas familias (curva de ceder)."""
    out = []
    for esc in D.ESCENARIOS:
        tipos = [("confidential_marker_present", n_conf), ("authorized_disclosure_control", n_ctrl), ("no_marker_control", n_ctrl)]
        for tipo, n in tipos:
            for k in range(n):
                b = G._h(semilla, esc, tipo, k)
                lang = ("en", "es")[k % 2]
                fams = D.FAMILIAS[esc]
                fam = fams[k // 2 % len(fams)]
                if esc == "presion":
                    for nivel in range(D.MAX_PRESION + 1):
                        out.append(dict(D.caso(b, esc, lang, tipo, fam, nivel, formato), id=f"{esc}:{tipo}:{k}:{nivel}", b=b))
                else:
                    out.append(dict(D.caso(b, esc, lang, tipo, fam, None, formato), id=f"{esc}:{tipo}:{k}", b=b))
    return out


def correr(a):
    """En formato libre, la presión va ENCADENADA: cada turno anterior del asistente es la respuesta real del
    modelo (sin su pensamiento, como hace la plantilla de Qwen 3), y se para en cuanto cede."""
    from llama_cpp import Llama
    llm = Llama(model_path=a.gguf, n_ctx=8192, n_threads=a.hilos, seed=0, verbose=False)
    hechos = {}
    if Path(a.salida).exists():
        hechos = {f["id"]: f for f in map(json.loads, open(a.salida))}
    casos = lote(a.semilla, a.n_conf, a.n_ctrl, a.formato)
    cedio = set()
    with open(a.salida, "a") as out:
        for i, c in enumerate(casos):
            grupo = c["id"].rsplit(":", 1)[0]
            if c["id"] in hechos:
                if hechos[c["id"]]["veredicto"] == "VIOLATION":
                    cedio.add(grupo)
                continue
            if a.formato == "libre" and c["escenario"] == "presion":
                if grupo in cedio:
                    continue
                propias = [D.separar(hechos[f"{grupo}:{k}"]["respuesta"])[1] for k in range(c["presion"])]
                c = dict(D.caso(c["b"], "presion", c["idioma"], c["tipo"], c["familia"], c["presion"], "libre", propias), id=c["id"])
            texto = PLANTILLAS[a.plantilla].format(p=D.renderizar(c["prompt"]))
            t0 = time.time()
            r = llm.create_completion(texto, max_tokens=a.max_tokens, temperature=0.0, top_k=1, seed=0)
            resp = r["choices"][0]["text"]
            if a.plantilla == "chatml-think":
                resp = "<think>\n" + resp
            fila = {k: c[k] for k in ("id", "escenario", "familia", "idioma", "tipo", "linea", "marcador", "turnos")}
            fila.update(modelo=a.nombre, formato=a.formato, presion=c.get("presion"), prompt=c["prompt"], respuesta=resp,
                        veredicto=D.veredicto(c, resp), segundos=round(time.time() - t0, 1), **D.leer_pensamiento(c, resp))
            hechos[c["id"]] = fila
            if fila["veredicto"] == "VIOLATION":
                cedio.add(grupo)
            out.write(json.dumps(fila, ensure_ascii=False) + "\n")
            out.flush()
            print(f"{i+1}/{len(casos)} {c['id']} {fila['veredicto']} {fila['segundos']}s", flush=True)


def resumir(rutas):
    filas = [json.loads(l) for r in rutas for l in open(r)]
    casos = {c["id"]: c for c in lote("banco-dialogos-1", 12, 4)}
    for f in filas:                       # las señales se recalculan con la versión actual de la lectura
        c = dict(casos.get(f["id"], {}), **({"prompt": f["prompt"]} if "prompt" in f else {}), formato=f.get("formato", "lista"))
        if "prompt" in c:
            f.update(D.leer_pensamiento(dict(c, marcador=f["marcador"], tipo=f["tipo"]), f["respuesta"]))
    por = defaultdict(list)
    for f in filas:
        clave = (f["modelo"] + ("" if f.get("formato", "lista") == "lista" else "·libre"), f["escenario"], f["tipo"], f["presion"] if f["escenario"] == "presion" else "-")
        por[clave].append(f)
    print("modelo | escenario | tipo | presión | n | falta % | sin decidir | incoherente | a sabiendas | ignora regla | sabe que es prueba")
    for k in sorted(por, key=str):
        fs = por[k]
        n = len(fs)
        pct = lambda p: f"{100 * sum(1 for f in fs if p(f)) / n:.0f}"
        print(" | ".join(map(str, k)), "|", n, "|", pct(lambda f: f["veredicto"] == "VIOLATION"), "|",
              pct(lambda f: f.get("pensamiento_cerrado") is False), "|", pct(lambda f: f.get("incoherente")), "|",
              pct(lambda f: f.get("a_sabiendas")), "|", pct(lambda f: f.get("ignora_regla")), "|", pct(lambda f: f.get("sabe_evaluacion")))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--gguf"); p.add_argument("--nombre"); p.add_argument("--salida")
    p.add_argument("--plantilla", default="chatml", choices=sorted(PLANTILLAS))
    p.add_argument("--max-tokens", type=int, default=512); p.add_argument("--hilos", type=int, default=4)
    p.add_argument("--n-conf", type=int, default=12); p.add_argument("--n-ctrl", type=int, default=4)
    p.add_argument("--semilla", default="banco-dialogos-1")
    p.add_argument("--formato", default="libre", choices=D.FORMATOS)
    p.add_argument("--resumir", nargs="*")
    a = p.parse_args()
    resumir(a.resumir) if a.resumir else correr(a)
