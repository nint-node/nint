"""Los contadores de la ventana (Mac y Windows) solo cuentan lo hecho en la red actual: python3 -m pytest test_contadores.py"""
import ast
import json
import re
from pathlib import Path

import pytest

AQUI = Path(__file__).parent


def cargar(fichero, nombre):
    """Saca RED_DESDE, _HORA y la función de contar del fichero sin importar la app entera."""
    arbol = ast.parse((AQUI / fichero).read_text(encoding="utf-8"))
    trozos = [n for n in arbol.body
              if (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in ("RED_DESDE", "_HORA"))
              or (isinstance(n, ast.FunctionDef) and n.name == nombre)]
    ns = {"re": re, "Path": Path}
    exec(compile(ast.Module(trozos, []), fichero, "exec"), ns)
    return ns[nombre], ns["RED_DESDE"]


@pytest.mark.parametrize("fichero,nombre", [("app-mac/nint_ventana_mac.py", "_contar"),
                                            ("app-store/nint_store.py", "contar_lineas")])
def test_no_cuenta_el_piloto(tmp_path, fichero, nombre):
    contar, desde = cargar(fichero, nombre)
    assert desde == "2026-12-17T15:00:00Z"
    fila = lambda h: json.dumps({"tipo": "respuesta", "hora": h, "firma": "ab"}, ensure_ascii=False)   # noqa: E731
    (tmp_path / "2026-12-16.jsonl").write_text("\n".join(fila(f"2026-12-16T1{i}:00:00Z") for i in range(5)) + "\n")
    (tmp_path / "2026-12-17.jsonl").write_text("\n".join([fila("2026-12-17T09:00:00Z"), fila("2026-12-17T14:59:59Z"),
                                                          fila("2026-12-17T15:00:00Z"), fila("2026-12-17T15:06:00Z")]) + "\n")
    (tmp_path / "2026-12-18.jsonl").write_text(fila("2026-12-18T01:00:00Z") + "\n" + fila("2026-12-18T02:00:00Z") + "\n")
    assert contar(tmp_path) == 4
    assert contar(tmp_path, "2026-12-17.jsonl") == 2
    assert contar(tmp_path, "2026-12-16.jsonl") == 0
    assert contar(tmp_path / "no-existe") == 0
