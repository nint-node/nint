"""El paquete de Windows lleva todas las DLL que piden sus programas (app-store/comprobar_dll.py)."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "app-store"))
import comprobar_dll as cd  # noqa: E402


def pe(*dlls) -> bytes:
    """Un PE de 64 bits mínimo con esa tabla de importación, en una sección en 0x1000 (fichero: 0x400)."""
    tabla, textos = b"", b""
    ini = 20 * (len(dlls) + 1)
    for n in dlls:
        tabla += struct.pack("<IIIII", 0, 0, 0, 0x1000 + ini + len(textos), 0)
        textos += n.encode() + b"\0"
    cuerpo = tabla + b"\0" * 20 + textos
    opc = bytearray(240)
    struct.pack_into("<H", opc, 0, 0x20B)
    struct.pack_into("<I", opc, 112 + 8, 0x1000 if dlls else 0)
    cab = b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, 240, 0) + bytes(opc) \
        + b".rdata\0\0" + struct.pack("<IIII", len(cuerpo), 0x1000, len(cuerpo), 0x400) + b"\0" * 16
    b = b"MZ" + b"\0" * 58 + struct.pack("<I", 0x80) + b"\0" * 64 + cab
    return b + b"\0" * (0x400 - len(b)) + cuerpo


class Paquete(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        for f, dlls in {"motor/ollama.exe": ["KERNEL32.dll"], "motor/lib/ollama/llama-server.exe": ["ggml.dll"],
                        "motor/lib/ollama/ggml.dll": ["api-ms-win-crt-heap-l1-1-0.dll"],
                        "motor/lib/ollama/vulkan/ggml-vulkan.dll": ["MSVCP140.dll", "vulkan-1.dll"],
                        "motor/lib/ollama/vulkan/msvcp140.dll": [], "trozo/llama-server.exe": [],
                        "python/python.exe": [], "python/Lib/site-packages/x/_x.pyd": ["y.dll"],
                        "python/Lib/site-packages/x.libs/y.dll": []}.items():
            self.pon(f, *dlls)

    def pon(self, f, *dlls):
        (self.d / f).parent.mkdir(parents=True, exist_ok=True)
        (self.d / f).write_bytes(pe(*dlls))

    def test_lee_la_tabla(self):
        self.assertEqual(cd.importa(pe("MSVCP140.dll", "a.dll")), ["msvcp140.dll", "a.dll"])
        self.assertEqual(cd.importa(pe()), [])

    def test_en_la_subcarpeta_no_vale(self):   # el caso del Windows nuevo del 23 dic
        self.assertEqual(cd.faltan(self.d), {"motor/lib/ollama/msvcp140.dll": {"motor/lib/ollama/vulkan/ggml-vulkan.dll"}})
        self.pon("motor/lib/ollama/msvcp140.dll")
        self.assertEqual(cd.faltan(self.d), {})

    def test_falta_una_carpeta(self):
        (self.d / "trozo/llama-server.exe").unlink(); (self.d / "trozo").rmdir()
        self.assertIn("trozo", cd.faltan(self.d))


if __name__ == "__main__":
    unittest.main()
