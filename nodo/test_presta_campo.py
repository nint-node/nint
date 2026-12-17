"""python test_presta_campo.py: un registro sin «presta» no borra lo que el nodo dijo antes; uno con presta apagado sí cuenta."""
import json, sys, tempfile, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent)); import nint_reparto as R
def k(p): return (p + "0" * 64)[:64]
class T(unittest.TestCase):
    def buzon(s, filas):
        b = Path(tempfile.mkdtemp()); d = b / "df0a5c1900000000"; d.mkdir()
        orig = R.declarados.__globals__.get("verificar_linea")
        (d / "2026-12-17.jsonl").write_text("\n".join(json.dumps(f) for f in filas) + "\n")
        return b
    def fila(s, h, **x):
        return {"tipo": "respuesta", "clave_publica": k("df0a5c19"), "hora": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(h)), "ram_gb": 16, **x}
    def test_sin_campo_no_borra(s):
        t = time.time(); b = s.buzon([s.fila(t - 60, presta={"rpc": True, "llama": True}), s.fila(t - 10)])
        d = R.declarados(buzon=b, ahora=t); s.assertTrue(d[k("df0a5c19")]["presta"]["rpc"])
    def test_apagado_si_cuenta(s):
        t = time.time(); b = s.buzon([s.fila(t - 60, presta={"rpc": True, "llama": True}), s.fila(t - 10, presta={"rpc": False, "llama": False})])
        d = R.declarados(buzon=b, ahora=t); s.assertFalse(d[k("df0a5c19")]["presta"]["rpc"])
if __name__ == "__main__":
    unittest.main()
