"""La app de Windows guarda el modelo que razona (solo para lotes) en equipos con la memoria de "solo_lotes"."""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent / "app-store"))
import nint_store as S

RAZONA = {"nombre": "qwen3:4b-thinking-2507-q4_K_M", "min_ram_gb": 1024, "solo_lotes": {"min_ram_gb": 8}}


def test_solo_lotes_cabe_con_su_memoria():
    with mock.patch.object(S, "ram_total_gb", return_value=15.7):
        assert S.cabe(RAZONA)
    with mock.patch.object(S, "ram_total_gb", return_value=4.0):
        assert not S.cabe(RAZONA)


def test_modelo_normal_sigue_igual():
    with mock.patch.object(S, "ram_total_gb", return_value=7.7):
        assert S.cabe({"nombre": "a", "min_ram_gb": 8})
        assert not S.cabe({"nombre": "b", "min_ram_gb": 16})
        assert S.cabe({"nombre": "c"})
