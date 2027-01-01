"""La app de Windows dice al nodo a dónde subir (NINT_URL): sin eso, las pruebas pagadas solo suben al acabar el ciclo.
python3 -m pytest test_url_windows.py"""
import sys

from test_procesador import S  # noqa: F401


def test_el_nodo_recibe_la_url(S, monkeypatch):  # noqa: F811
    monkeypatch.setattr(S, "PY", sys.executable)
    S.DATA.mkdir(parents=True, exist_ok=True)
    r = S.py("-c", "import os; print(os.environ.get('NINT_URL'))")
    assert r.stdout.strip() == S.URL and S.URL.startswith("https://")
