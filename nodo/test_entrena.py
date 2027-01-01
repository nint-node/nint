"""Pruebas del entrenamiento del atacante entre todos los nodos (nint_entrena, nint_rsi_numpy,
nint_rsi_federado, nint_gguf_min). Sin modelos de verdad: un Qwen3 diminuto con pesos al azar."""
import base64, hashlib, json, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import nint_gguf_min as G
import nint_rsi_federado as F
import nint_rsi_numpy as N

CFG = {"hidden_size": 16, "num_hidden_layers": 3, "num_attention_heads": 4, "num_key_value_heads": 2,
       "head_dim": 4, "rms_norm_eps": 1e-6, "rope_theta": 10000.0}
LORA = {"rank": 2, "scale": 2.0, "capas": 2, "claves": ["self_attn.q_proj", "self_attn.v_proj"],
        "lr": 1e-3, "pasadas": 1, "max_iters": 10}
V = 23


class PesosAzar:
    def __init__(self, semilla=0):
        r = np.random.default_rng(semilla)
        H, I, hd = 16, 24, 4
        self.cfg = dict(CFG)
        self.w = {"token_embd.weight": r.normal(0, 0.5, (V, H)), "output_norm.weight": 1 + r.normal(0, 0.1, H)}
        for i in range(3):
            p = f"blk.{i}."
            self.w.update({p + "attn_q.weight": r.normal(0, .3, (16, H)), p + "attn_k.weight": r.normal(0, .3, (8, H)),
                           p + "attn_v.weight": r.normal(0, .3, (8, H)), p + "attn_output.weight": r.normal(0, .3, (H, 16)),
                           p + "ffn_gate.weight": r.normal(0, .3, (I, H)), p + "ffn_up.weight": r.normal(0, .3, (I, H)),
                           p + "ffn_down.weight": r.normal(0, .3, (H, I)), p + "attn_norm.weight": 1 + r.normal(0, .1, H),
                           p + "ffn_norm.weight": 1 + r.normal(0, .1, H), p + "attn_q_norm.weight": 1 + r.normal(0, .1, hd),
                           p + "attn_k_norm.weight": 1 + r.normal(0, .1, hd)})

    def get(self, n):
        return np.asarray(self.w[n], np.float64).astype(np.float32)


def perdida(P, datos, aa, bs):
    """Pérdida media con B fijas (para comparar con el gradiente analítico)."""
    cfg = P.cfg
    nl, capas, s = cfg["num_hidden_layers"], LORA["capas"], LORA["scale"]
    emb = P.get("token_embd.weight")
    tot = 0.0
    for t, ini in datos:
        x = emb[np.asarray(t[:-1])].astype(np.float64)
        cos, sin = N.rope_tablas(len(t) - 1, cfg["head_dim"], cfg["rope_theta"])
        for i in range(nl):
            lo = None
            if i >= nl - capas:
                lo = {"s": s, "q": (aa[f"blk.{i}.attn_q.weight"], bs[f"blk.{i}.attn_q.weight.lora_b"]),
                      "v": (aa[f"blk.{i}.attn_v.weight"], bs[f"blk.{i}.attn_v.weight.lora_b"])}
            x = N.Capa(P, i, cfg, lo).adelante(x, cos, sin)
        h, _ = N.rms(x, P.get("output_norm.weight"), cfg["rms_norm_eps"])
        tg = np.asarray(t[1:]); pos = np.arange(ini - 1, len(tg))
        lg = h[pos] @ emb.T.astype(np.float64)
        lg = lg - lg.max(-1, keepdims=True)
        tot += float(-(lg[np.arange(len(pos)), tg[pos]] - np.log(np.exp(lg).sum(-1))).mean())
    return tot / len(datos)


class Gradiente(unittest.TestCase):
    def test_gradiente_de_b_igual_que_diferencias_finitas(self):
        P = PesosAzar()
        fm = F.formas(CFG, LORA)
        aa = F.matrices_a(7, fm, 2)
        datos = [([1, 5, 7, 2, 9, 11, 3], 3)]
        r = np.random.default_rng(1)
        bs = {n + ".lora_b": r.normal(0, .2, (s[0], 2)).astype(np.float64) for n, s in fm.items()}
        # gradiente analítico con una pasada adelante/atrás (lo que hace entrenar())
        cfg, nl = P.cfg, 3
        emb = P.get("token_embd.weight").astype(np.float64)
        t, ini = datos[0]
        cos, sin = N.rope_tablas(len(t) - 1, 4, 10000.0)
        x = emb[np.asarray(t[:-1])]
        cs = []
        for i in range(nl):
            lo = None
            if i >= nl - 2:
                lo = {"s": 2.0, "q": (aa[f"blk.{i}.attn_q.weight"], bs[f"blk.{i}.attn_q.weight.lora_b"]),
                      "v": (aa[f"blk.{i}.attn_v.weight"], bs[f"blk.{i}.attn_v.weight.lora_b"])}
            c = N.Capa(P, i, cfg, lo); cs.append(c)
            x = c.adelante(x, cos, sin, guardar=True)
        h, ch = N.rms(x, P.get("output_norm.weight"), 1e-6)
        tg = np.asarray(t[1:]); pos = np.arange(ini - 1, len(tg))
        lg = h[pos] @ emb.T
        pr = np.exp(lg - lg.max(-1, keepdims=True)); pr /= pr.sum(-1, keepdims=True)
        pr[np.arange(len(pos)), tg[pos]] -= 1; pr /= len(pos)
        dh = np.zeros_like(h); dh[pos] = pr @ emb
        dx = N.rms_atras(dh, ch)
        for c in reversed(cs):
            dx = c.atras(dx, cos, sin)
        an = cs[-1].dB["q"]
        # numérico sobre unas cuantas coordenadas de B de q en la última capa
        k = "blk.2.attn_q.weight.lora_b"
        for (a, b) in ((0, 0), (3, 1), (10, 0)):
            e = 1e-5
            bp = {kk: v.copy() for kk, v in bs.items()}; bp[k][a, b] += e
            bm = {kk: v.copy() for kk, v in bs.items()}; bm[k][a, b] -= e
            num = (perdida(P, datos, aa, bp) - perdida(P, datos, aa, bm)) / (2 * e)
            self.assertAlmostEqual(num, float(an[a, b]), delta=1e-3 * max(1, abs(num)))

    def test_entrenar_baja_la_perdida(self):
        P = PesosAzar()
        fm = F.formas(CFG, LORA)
        datos = [([1, 5, 7, 2, 9, 11, 3], 3), ([4, 6, 8, 2, 9, 12, 3, 5], 4)]
        lora = dict(LORA, lr=0.05, pasadas=20, max_iters=40)
        bs, info = N.entrenar(P, datos, lora, F.matrices_a(3, fm, 2), registro=lambda *_: None)
        self.assertLess(info["perdida_ultima_pasada"], info["perdida_1a_pasada"])
        self.assertEqual(set(bs), {n + ".lora_b" for n in fm})


class GGUF(unittest.TestCase):
    def test_escribir_y_leer_lora(self):
        d = Path(tempfile.mkdtemp())
        t = {"blk.1.attn_q.weight.lora_a": np.arange(32, dtype=np.float32).reshape(2, 16),
             "blk.1.attn_q.weight.lora_b": np.ones((16, 2), np.float32)}
        G.escribir_lora(d / "a.gguf", "qwen3", 4.0, t)
        r = G.Lector(d / "a.gguf")
        self.assertEqual((r.kv["general.type"], r.kv["adapter.type"], r.kv["adapter.lora.alpha"]), ("adapter", "lora", 4.0))
        for k, v in t.items():
            self.assertTrue(np.array_equal(r.get(k), v))
        G.escribir_lora(d / "b.gguf", "qwen3", 4.0, dict(reversed(list(t.items()))))
        self.assertEqual((d / "a.gguf").read_bytes(), (d / "b.gguf").read_bytes())    # salida reproducible


class Ronda(unittest.TestCase):
    def delta(self, fm, nodo, x, sem, **m):
        meta = dict({"nodo": nodo, "semilla_a": sem, "datos_sha256": "d", "base": "b"}, **m)
        return (nodo, meta, {n + ".lora_b": np.full((s[0], 2), x, np.float32) for n, s in fm.items()})

    def test_combinar_mediana_entera_y_rechazos(self):
        fm = F.formas(CFG, LORA)
        sem = F.semilla("faro", "b", "lora-a")
        ds = [self.delta(fm, "a", .1, sem), self.delta(fm, "b", .2, sem), self.delta(fm, "c", .4, sem),
              self.delta(fm, "d", 50., sem), self.delta(fm, "e", .3, 1)]
        bs, inf = F.combinar(ds, fm, LORA, "faro", "b", "d")
        mot = {i["nodo"]: i["motivo"] for i in inf}
        self.assertEqual(mot["d"], "norma desproporcionada"); self.assertIn("semilla", mot["e"])
        self.assertAlmostEqual(float(next(iter(bs.values()))[0, 0]), 0.2, 5)
        self.assertEqual(F.combinar(ds[:1], fm, LORA, "faro", "b", "d")[0], {})       # mínimo 2

    def test_reparto_y_validar(self):
        r1, r2 = F.reparto_nodo(30, [0, 5], "a", "f"), F.reparto_nodo(30, [0, 5], "b", "f")
        self.assertEqual(r1["indices"], r2["indices"]); self.assertNotEqual(r1["orden"], r2["orden"])
        ok = lambda f, k: f.get("firma") == "buena"
        fila = {"tipo": "delta_rsi", "clave_publica": "k", "ronda": 3, "delta": base64.b64encode(b"abc").decode(),
                "delta_sha256": hashlib.sha256(b"abc").hexdigest(), "firma": "buena"}
        self.assertEqual(F.validar_delta(fila, {"ronda": 3}, {"k"}, ok), (None, b"abc"))
        for mal in ({"ronda": 2}, {"firma": "mala"}, {"delta_sha256": "0"}, {"clave_publica": "x"}):
            self.assertIsNotNone(F.validar_delta(dict(fila, **mal), {"ronda": 3}, {"k"}, ok)[0])
        d = Path(tempfile.mkdtemp())
        self.assertTrue(F.guardar_delta(d, {"ronda": 3}, "k" * 64, b"x"))
        self.assertFalse(F.guardar_delta(d, {"ronda": 3}, "k" * 64, b"y"))           # uno por nodo y ronda


class Tarea(unittest.TestCase):
    def nodo(self, **cfg):
        import nint_entrena as E
        from nint_nodo import crear_clave
        d = Path(tempfile.mkdtemp())
        (d / "datos").mkdir()
        (d / "nodo.json").write_text(json.dumps(dict({"dir": "datos"}, **cfg)))
        crear_clave(d / "datos" / "clave.pem")
        return E, E.Tarea(d / "nodo.json", "http://127.0.0.1:9")

    def test_encendido_por_defecto_y_se_apaga(self):
        E, t = self.nodo()
        with mock.patch.object(E, "ram_total_gb", return_value=16):
            self.assertIsNone(t.apagado())
        E, t = self.nodo(entrenar=False)
        self.assertIn("apagado", t.apagado())

    def test_sin_numpy_o_poca_memoria_no_entrena(self):
        E, t = self.nodo()
        with mock.patch.object(E.importlib.util, "find_spec", return_value=None):
            self.assertIn("numpy", t.apagado())
        with mock.patch.object(E, "ram_total_gb", return_value=4):
            self.assertIn("4.0 GB", t.apagado())
        with mock.patch.object(E, "ram_total_gb", return_value=7.7):     # «8 GB» de Windows: sí entra
            self.assertIsNone(t.apagado())

    def test_pausa_espera(self):
        E, t = self.nodo()
        (t.datos / "pausa").write_text("")
        self.assertIn("pausa", E.motivo_equipo(t.datos))

    def test_tope_comun_del_buzon(self):
        E, t = self.nodo()
        urls = []
        def pedir(url, ctx, *a, **k):
            urls.append(url); return json.dumps({"ronda": ronda}).encode()
        with mock.patch.object(E, "ram_total_gb", return_value=16), mock.patch.object(E, "pedir", pedir), \
                mock.patch.object(E, "prestando", return_value=True), mock.patch.object(E.subprocess, "Popen") as po:
            po.return_value.pid = 999999
            ronda = {"ronda": 7, "hueco": False, "libre_gb": 1.5}
            self.assertIn("sin hueco", t.paso()["estado"])
            self.assertIn(f"nodo={t.mia}", urls[0])
            ronda = {"ronda": 7}                                   # buzón viejo: quien presta no entrena
            self.assertIn("presta", t.paso()["estado"])
            ronda = {"ronda": 7, "hueco": True, "libre_gb": 5.0}   # cabe junto a lo que presta: entrena
            self.assertEqual(t.paso()["estado"], "empieza")
            self.assertTrue(t.est["hueco"])

    def test_paso_nunca_lanza(self):
        import nint_entrena as E
        r = E.paso(Path("/no/existe/nodo.json"), "http://127.0.0.1:9")
        self.assertFalse(r["entrena"]); self.assertIn("error", r)

class FueraDeLaRonda(unittest.TestCase):
    """Linux + systemd: el entrenamiento va en su propio grupo para que no muera al acabar la ronda (oneshot)."""
    def test_con_systemd_va_en_su_scope(self):
        import sys as _s
        import nint_entrena as E
        if not _s.platform.startswith("linux"):
            self.skipTest("solo Linux")
        cmd = ["python", "x.py"]
        self.assertEqual(E.fuera_de_la_ronda(cmd, {"INVOCATION_ID": "abc"}, hay=lambda n: "/usr/bin/" + n)[:5],
                         ["systemd-run", "--user", "--scope", "--quiet", "--collect"])
        self.assertEqual(E.fuera_de_la_ronda(cmd, {}, hay=lambda n: "/usr/bin/" + n), cmd)          # cron: igual
        self.assertEqual(E.fuera_de_la_ronda(cmd, {"INVOCATION_ID": "abc"}, hay=lambda n: None), cmd)  # sin systemd-run

class VigiaParaTodo(unittest.TestCase):
    """El proceso que entrena se para solo por cada regla de paso (pausa, batería, préstamo, apagado, tope de horas)."""
    def setUp(self):
        import tempfile, json as _j
        import nint_entrena as E
        self.E, self._j = E, _j
        self.tmp = tempfile.TemporaryDirectory()
        raiz = Path(self.tmp.name)
        self.datos = raiz / "datos"; (self.datos / "entrena").mkdir(parents=True)
        conf = raiz / "nodo.json"; conf.write_text(_j.dumps({"dir": "datos"}))
        E_ = E

        class T:
            config, datos, cfg = conf, self.datos, {"dir": "datos"}
            est_f = self.datos / "entrena" / "estado.json"
            est = {}
            def guardar(s):
                s.est_f.write_text(_j.dumps(s.est))
        self.t = T()
        self.t.est = {"intentos": 1}; self.t.guardar()
        self.orig = (E.prestando, E.motivo_memoria)
        E.prestando = lambda: False
        E.motivo_memoria = lambda d, empezar=False: None
        import nint_presta
        self.orig_bat = nint_presta.motivo_bateria
        nint_presta.motivo_bateria = lambda d: None

    def tearDown(self):
        import nint_presta
        self.E.prestando, self.E.motivo_memoria = self.orig
        nint_presta.motivo_bateria = self.orig_bat
        self.tmp.cleanup()

    def parar(self, ahora=100.0):
        return self.E.motivo_parar(self.t, 0.0, ahora)

    def test_nada_sigue(self):
        self.assertIsNone(self.parar())

    def test_pausa_no_gasta_intento(self):
        (self.datos / "pausa").write_text("")
        m, cuenta = self.parar()
        self.assertIn("pausa", m); self.assertFalse(cuenta)

    def test_bateria_no_gasta_intento(self):
        import nint_presta
        nint_presta.motivo_bateria = lambda d: "batería por debajo del 40 %"
        m, cuenta = self.parar()
        self.assertIn("batería", m); self.assertFalse(cuenta)

    def test_solo_enchufado(self):
        import nint_presta
        nint_presta.motivo_bateria = lambda d: "solo enchufado y va con batería"
        self.assertFalse(self.parar()[1])

    def test_prestamo_no_gasta_intento_y_respeta_el_hueco(self):
        self.E.prestando = lambda: True
        m, cuenta = self.parar()
        self.assertIn("presta", m); self.assertFalse(cuenta)
        self.t.est = {"intentos": 1, "hueco": True, "prestaba": True}; self.t.guardar()
        self.assertIsNone(self.parar())                  # ya prestaba con hueco al empezar: sigue

    def test_apagado_o_trasladado(self):
        (self.datos / "no-entrenar").write_text("")
        self.assertTrue(self.parar()[1])
        (self.datos / "no-entrenar").unlink()
        self.t.config.write_text(self._j.dumps({"dir": "datos", "entrenar": False}))
        self.assertIn("apagado", self.parar()[0])

    def test_tope_de_horas(self):
        m, cuenta = self.parar(ahora=self.E.MAX_SEGUNDOS + 1)
        self.assertIn("h entrenando", m); self.assertTrue(cuenta)

    def test_vigia_sale_y_devuelve_el_intento(self):
        (self.datos / "pausa").write_text("")
        salidas = []
        h = self.E.vigilar(self.t, cada=0, salir=salidas.append, dormir=lambda s: None, reloj=lambda: 0.0)
        h.join(2)
        self.assertEqual(salidas, [3])
        self.assertEqual(self._j.loads(self.t.est_f.read_text())["intentos"], 0)


if __name__ == "__main__":
    unittest.main()
