"""python3 test_tareas_mac.py: abrir NINT.app no corta las tareas que ya están puestas, y si una tarda en cerrarse
se reintenta hasta que queda cargada. Con un launchctl de mentira (no toca las tareas de verdad)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

AQUI = Path(__file__).resolve().parent
# Estado: un fichero por tarea cargada en $EST. Con LENTA=n, tras bootout la tarea aún «se ve» n consultas y
# bootstrap falla mientras tanto, como hace launchd.
LAUNCHCTL = r"""#!/bin/bash
echo "$*" >> "$EST/log"
case "$1" in
 print) l="${2##*/}"
   if [ -f "$EST/cerrando-$l" ]; then n=$(cat "$EST/cerrando-$l"); [ "$n" -le 0 ] && { rm "$EST/cerrando-$l"; exit 113; }; echo $((n-1)) > "$EST/cerrando-$l"; exit 0; fi
   [ -f "$EST/$l" ] || exit 113; [ -f "$EST/trabaja-$l" ] && printf '\tstate = running\n\tpid = 4321\n'; exit 0 ;;
 bootout) l="${2##*/}"; [ -f "$EST/$l" ] || exit 3; rm "$EST/$l"; [ "${LENTA:-0}" = 0 ] || echo "$LENTA" > "$EST/cerrando-$l" ;;
 bootstrap) l="$(basename "$3" .plist)"; [ -f "$EST/$l" ] || [ -f "$EST/cerrando-$l" ] && exit 5; touch "$EST/$l" ;;
 kickstart) [ -f "$EST/${@: -1}" ] || [ -f "$EST/$(basename "${@: -1}")" ] ;;
esac
"""
TAREAS = ("org.nint.motor", "org.nint.nodo", "org.nint.presta-vigia", "org.nint.firmante")


class Tareas(unittest.TestCase):
    def setUp(self):
        t = self.t = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, t, True)
        R = t / "NINT.app/Contents/Resources"
        (t / "NINT.app/Contents/MacOS").mkdir(parents=True); (R / "nodo").mkdir(parents=True)
        self.nint = t / "NINT.app/Contents/MacOS/NINT"; shutil.copy(AQUI / "app-mac/NINT", self.nint)
        for a in ("arm64", "x86_64"):
            (R / f"python-{a}/bin").mkdir(parents=True)
            p = R / f"python-{a}/bin/python3"; p.write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n'); p.chmod(0o755)
        for f in (AQUI / "app-mac/ficheros").read_text().split():
            shutil.copy(AQUI / f, R / "nodo")
        (R / "url").write_text("http://127.0.0.1:9\n")
        self.est = t / "est"; self.est.mkdir(); (t / "bin").mkdir(); (t / "casa").mkdir()
        for n, s in (("launchctl", LAUNCHCTL), ("pkill", "#!/bin/bash\necho \"pkill $*\" >> \"$EST/log\"\n"),
                     ("osascript", "#!/bin/bash\nexit 1\n"), ("curl", "#!/bin/bash\nexit 7\n")):
            (t / "bin" / n).write_text(s); (t / "bin" / n).chmod(0o755)

    def abrir(self, **extra):
        env = {**os.environ, "PATH": f"{self.t}/bin:{os.environ['PATH']}", "HOME": str(self.t / "casa"), "EST": str(self.est),
               "NINT_DATOS": str(self.t / "datos"), "NINT_SIN_ALTA": "1", "NINT_SIN_VENTANAS": "1", "NINT_FUERA_DE_APLICACIONES": "1", **extra}
        (self.est / "log").write_text("")
        subprocess.run(["bash", str(self.nint)], env=env, capture_output=True, text=True, timeout=60)
        return (self.est / "log").read_text().splitlines()

    def cargadas(self):
        return {x for x in TAREAS if (self.est / x).exists()}

    def test_primera_vez_las_carga_todas(self):
        self.abrir(); self.assertEqual(self.cargadas(), set(TAREAS))

    def test_abrir_otra_vez_no_corta_ninguna(self):
        self.abrir(); log = self.abrir()
        self.assertFalse([x for x in log if x.startswith(("bootout", "bootstrap", "pkill"))], log)
        self.assertTrue([x for x in log if x.startswith("kickstart") and " -k" not in x and x.endswith("org.nint.nodo")])

    def test_tarea_que_tarda_en_cerrarse_queda_cargada(self):
        self.abrir(); (self.t / "casa/Library/LaunchAgents/org.nint.motor.plist").write_text("vieja")
        self.abrir(LENTA="3"); self.assertEqual(self.cargadas(), set(TAREAS))

    def test_falta_la_del_motor(self):
        """actualizar.sh para el motor antes de cambiar la app: el fichero es igual, pero hay que volver a cargarla."""
        self.abrir(); (self.est / "org.nint.motor").unlink()
        log = self.abrir(NINT_DESDE_CICLO="1")
        self.assertEqual(self.cargadas(), set(TAREAS))
        self.assertFalse([x for x in log if "org.nint.nodo" in x], log)      # el ciclo en marcha, ni tocarlo

    def test_python_no_escribe_dentro_de_la_app(self):
        """Un .pyc nuevo dentro de NINT.app rompe el sello de su firma: van ya hechos en el paquete, también para el ciclo
        de una versión anterior, que usa el Python de la app nueva nada más cambiarla."""
        app, R = self.t / "NINT.app", self.t / "NINT.app/Contents/Resources"
        shutil.copy(AQUI / "nint_estilo.py", R); shutil.copy(AQUI / "nint_novedades.py", R)
        g = (AQUI / "app-mac/construir.sh").read_text(encoding="utf-8")
        g = g[g.index("PYTHONHASHSEED=0"):]; g = g[:g.index("exit 1; }") + 9]
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        subprocess.run(["bash", "-euc", f'APP="{app}"; R="{R}"\n' + g], env=env, check=True, timeout=60)
        huellas = lambda: {str(p): p.read_bytes() for p in app.rglob("*") if p.is_file()}
        antes = huellas(); self.assertTrue([p for p in antes if p.endswith(".pyc")])
        for f in R.glob("*.py"):
            os.utime(f)                                        # la copia puede cambiar la fecha
        subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import nint_estilo, nint_novedades", str(R)],
                       env=env, check=True, timeout=60)
        self.abrir()
        self.assertEqual(huellas(), antes)

    def test_ciclo_cambiado_se_recarga_al_abrir(self):
        self.abrir(); p = self.t / "casa/Library/LaunchAgents/org.nint.nodo.plist"; p.write_text("vieja")
        self.assertFalse([x for x in self.abrir(NINT_DESDE_CICLO="1") if "org.nint.nodo" in x])
        self.assertTrue([x for x in self.abrir() if x.startswith("bootout") and x.endswith("org.nint.nodo")])
        self.assertFalse([x for x in self.abrir() if x.startswith("bootout")])

    def test_ciclo_cambiado_pero_trabajando_no_se_corta(self):
        """La ventana abierta se cambia sola por la de la app nueva con el ciclo aún en marcha."""
        self.abrir(); p = self.t / "casa/Library/LaunchAgents/org.nint.nodo.plist"; p.write_text("vieja")
        (self.est / "trabaja-org.nint.nodo").touch()
        for extra in ({"NINT_DESDE_CICLO": "1"}, {}):
            self.assertFalse([x for x in self.abrir(**extra) if x.startswith(("bootout", "bootstrap"))])
            self.assertTrue((self.t / "datos/recargar-nodo").exists())
        (self.est / "trabaja-org.nint.nodo").unlink()
        self.assertTrue([x for x in self.abrir() if x.startswith("bootout") and x.endswith("org.nint.nodo")])
        self.assertFalse((self.t / "datos/recargar-nodo").exists())

    def test_la_tarea_pregunta_cada_minuto_y_abrir_pide_el_turno(self):
        self.abrir()
        self.assertIn("<integer>60</integer>", (self.t / "casa/Library/LaunchAgents/org.nint.nodo.plist").read_text())
        self.assertTrue((self.t / "datos/ciclo-ya").exists())

    def test_tras_actualizarse_sola_el_ciclo_recarga_su_tarea_al_acabar(self):
        self.abrir(); p = self.t / "casa/Library/LaunchAgents/org.nint.nodo.plist"; p.write_text("vieja")
        self.abrir(NINT_DESDE_CICLO="1")
        marca = self.t / "datos/recargar-nodo"; self.assertTrue(marca.exists())
        g = (AQUI / "app-mac/ciclo.sh").read_text(encoding="utf-8"); g = g[g.index("# 8. La app"):]
        env = {**os.environ, "PATH": f"{self.t}/bin:{os.environ['PATH']}", "HOME": str(self.t / "casa"), "EST": str(self.est), "LENTA": "2"}
        (self.est / "log").write_text("")
        subprocess.run(["bash", "-c", f'DATA="{self.t}/datos"; PY="{sys.executable}"\n' + g], env=env, timeout=30, check=True)
        for _ in range(100):
            if not marca.exists():
                break
            time.sleep(0.1)
        self.assertFalse(marca.exists())
        self.assertEqual(self.cargadas(), set(TAREAS))
        log = (self.est / "log").read_text().splitlines()
        self.assertEqual(sum(x.startswith("bootout") for x in log), 1, log)
        self.assertFalse([x for x in log if "org.nint.motor" in x], log)


class Turno(unittest.TestCase):
    """Un ciclo cada 30 minutos (38 con batería) contados de principio a principio, con launchd preguntando cada minuto."""
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True)
        g = (AQUI / "app-mac/ciclo.sh").read_text(encoding="utf-8")
        self.guion = f'DATA="{self.d}"\n' + g[g.index("# 0. Turno"):g.index("# 0a. ")] + "\necho TRABAJA\n"

        (self.d / "pmset").write_text("#!/bin/bash\ncat \"${0%/*}/corriente\"\n"); (self.d / "pmset").chmod(0o755)
        (self.d / "corriente").write_text("Now drawing from 'AC Power'\n")

    def toca(self, hace=None):
        if hace is not None:
            (self.d / "ciclo-inicio").write_text(f"{int(time.time()) - hace}\n")
        return "TRABAJA" in subprocess.run(["bash", "-uc", self.guion], capture_output=True, text=True, timeout=10, check=True,
                                          env={**os.environ, "PATH": f"{self.d}:{os.environ['PATH']}"}).stdout

    def test_con_bateria_va_al_ritmo_de_antes(self):
        (self.d / "corriente").write_text("Now drawing from 'Battery Power'\n")
        self.assertFalse(self.toca(hace=1900)); self.assertTrue(self.toca(hace=2281))

    def test_cada_30_minutos(self):
        self.assertTrue(self.toca())                           # la primera vez
        self.assertFalse(self.toca())
        self.assertFalse(self.toca(hace=1100))                 # el ciclo acabó a los 18 minutos: descansa 12, no 20
        self.assertFalse(self.toca(hace=1700)); self.assertTrue(self.toca(hace=1801))
        self.assertFalse(self.toca())                          # el turno se cuenta otra vez desde aquí

    def test_enchufado_no_se_duerme_entre_dos_ciclos(self):
        g = (AQUI / "app-mac/ciclo.sh").read_text(encoding="utf-8")
        despierto = int(re.search(r'caffeinate", "-s", "-t", "(\d+)"', g).group(1))
        self.assertGreaterEqual(despierto, int(re.search(r"CADA=(\d+)", g).group(1)) + 300)

    def test_pedido_desde_la_ventana(self):
        self.assertTrue(self.toca())
        (self.d / "ciclo-ya").touch()
        self.assertTrue(self.toca()); self.assertFalse((self.d / "ciclo-ya").exists())
        self.assertFalse(self.toca())

    def test_reloj_atrasado_o_fichero_roto(self):
        self.assertTrue(self.toca(hace=-5000))
        for x in ("", "abc", "-5", "12 34"):
            (self.d / "ciclo-inicio").write_text(x); self.assertTrue(self.toca(), x)


if __name__ == "__main__":
    unittest.main()
