"""La app de Windows ofrece la ficha cada 5 min también durante una ronda larga: python3 -m pytest test_ficha_vigia.py"""
import ast
from pathlib import Path

AQUI = Path(__file__).parent


def cargar():
    arbol = ast.parse((AQUI / "app-store" / "nint_store.py").read_text(encoding="utf-8"))
    trozos = [n for n in arbol.body if (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in ("FICHA_CADA", "_ficha"))
              or (isinstance(n, ast.FunctionDef) and n.name == "ficha_al_dia")]
    return trozos


def test_ofrece_la_ficha_cada_5_min(tmp_path):
    conf, c = tmp_path / "nodo.json", tmp_path / "c"
    c.mkdir(); conf.write_text("{}"); (c / "nint_enlace.py").write_text("")
    reloj, llamadas = [1000.0], []
    ns = {"time": type("T", (), {"time": staticmethod(lambda: reloj[0])}), "CONF": conf, "C": c, "URL": "https://x",
          "py": lambda *a, **k: llamadas.append(a)}
    exec(compile(ast.Module(cargar(), []), "nint_store.py", "exec"), ns)
    ns["ficha_al_dia"](); ns["ficha_al_dia"]()
    assert len(llamadas) == 1 and llamadas[0][-1] == "ficha"
    reloj[0] += 301; ns["ficha_al_dia"]()
    assert len(llamadas) == 2


def test_va_en_el_hilo_de_la_vigia():
    src = (AQUI / "app-store" / "nint_store.py").read_text(encoding="utf-8")
    cuerpo = src[src.index("def hilo_vigia():"):src.index("def parar_presta():")]
    assert "ficha_al_dia()" in cuerpo
