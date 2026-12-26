import os, sys, tempfile, threading, time
from pathlib import Path
idioma, alto = sys.argv[1], int(sys.argv[2])
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp()
R = Path("nodo").resolve(); sys.path[:0] = [str(R / "app-store"), str(R)]
import tkinter as tk
import nint_store as S
S.URL = "https://127.0.0.1:9"
S.DATOS.mkdir(parents=True, exist_ok=True)
S.escribir_json(S.CONF, {"nodo": "x"})
S.poner_ajuste(idioma=idioma, idioma_elegido=True)
S.poner_estado(clave="ab" * 32, alta="approved", fase="working", paso="tests")
S.lanzar_fondo = lambda: None; S.preparar_codigo = lambda: None
from PIL import ImageGrab
def foto():
    time.sleep(8)
    ImageGrab.grab().save(f"ventana-{idioma}.png")
    def baja(w):
        for c in w.winfo_children():
            if isinstance(c, tk.Canvas) and c.cget("scrollregion"):
                c.yview_moveto(1.0)
            baja(c)
    r = tk._default_root; r.after(0, lambda: baja(r)); time.sleep(3)
    ImageGrab.grab().save(f"ventana-{idioma}-abajo.png"); os._exit(0)
threading.Thread(target=foto, daemon=True).start()
S.ventana()
