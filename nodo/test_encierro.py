import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import nint_encierro as en
import nint_presta as pr

PRUEBA = '''
import socket, sys
def p(f):
    try: f(); return "1"
    except OSError: return "0"
def abre(n):
    s = socket.socket(); s.bind(("127.0.0.1", n)); s.listen()
sec, cache, fuera, mio = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
print(p(lambda: open(sec).read()) + p(lambda: open(sec + "2", "w")) + p(lambda: open(cache + "/a", "w").write("x"))
      + p(lambda: open(cache + "/a").read()) + p(lambda: socket.create_connection(("127.0.0.1", fuera), 2)) + p(lambda: abre(mio)))
'''


class Encierro(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux") and en.landlock_version() >= 4, "hace falta Landlock con red")
    def test_linux(self):
        with tempfile.TemporaryDirectory() as t, socket.socket() as s, socket.socket() as libre:
            cache = Path(t) / "cache"; cache.mkdir()
            sec = Path(t) / "secreto"; sec.write_text("x")
            s.bind(("127.0.0.1", 0)); s.listen()
            libre.bind(("127.0.0.1", 0)); mio = libre.getsockname()[1]; libre.close()
            exe = os.path.realpath(sys.executable)
            cmd = [exe, "-c", PRUEBA, str(sec), str(cache), str(s.getsockname()[1]), str(mio)]
            corre = lambda c: subprocess.run(c, capture_output=True, text=True).stdout.strip()
            self.assertEqual(corre(cmd), "111111")
            self.assertEqual(corre(en.orden(cmd, cache, mio)), "001101")

    @unittest.skipUnless(sys.platform.startswith("linux"), "solo Linux")
    def test_si_no_se_puede_encerrar_no_corre_suelto(self):
        fuente = Path(en.__file__).read_text().replace("if v < 1:", "if True:")   # como si el núcleo no tuviera Landlock
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "encierro.py"; f.write_text(fuente)
            r = subprocess.run([sys.executable, "-I", str(f), t, "1", "/bin/echo", "suelto"], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("encierro no disponible: sin Landlock", r.stderr)

    def test_arranco(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); n = s.getsockname()[1]
        lanza = lambda c: subprocess.Popen([sys.executable, "-c", c])
        lento = lanza(f"import socket,time; time.sleep(3); s=socket.socket(); s.bind(('127.0.0.1',{n})); s.listen(); time.sleep(20)")
        self.assertTrue(pr.arranco(lento, n)); lento.kill(); lento.wait()
        muere = lanza("import time; time.sleep(3)")   # tarda en cerrarse: antes se daba por bueno
        self.assertFalse(pr.arranco(muere, n)); muere.wait()

    def test_mac(self):
        p = en.perfil_mac(Path('/A "b"/rpc'), Path("/Users/x/c"), Path("/Users/x"), 5)
        self.assertIn('(literal "/A \\"b\\"/rpc")', p)
        self.assertLess(p.index('(deny file-read-data'), p.index('(allow file-read-data'))   # manda la última regla

    def test_donde_no_se_puede_no_cambia_nada(self):
        with mock.patch.object(en.sys, "platform", "win32"):
            self.assertEqual(en.orden(["x", "-c"], Path("."), 1), ["x", "-c"])


if __name__ == "__main__":
    unittest.main()
