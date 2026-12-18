"""Genera NINT.icns e icono-mac.png (icono de macOS: cuadrado redondeado con margen y el anillo de NINT).
Necesita Pillow; se ejecuta una vez desde esta carpeta y se guardan los resultados."""
"""Genera assets/NINT.icns e icono-mac.png (icono de macOS: cuadrado redondeado con margen y el anillo de NINT). Necesita Pillow; se ejecuta una vez y se guardan los resultados."""
import sys, base64, io
sys.path.insert(0, __import__("os").path.join(__import__("os").path.dirname(__file__), "..", ".."))  # nodo/
import nint_estilo as NE
from PIL import Image, ImageDraw, ImageFilter
S = 1024
def cuerpo_mask(s, m, r):
    big = Image.new("L", (s*4, s*4), 0)
    ImageDraw.Draw(big).rounded_rectangle((m*4, m*4, (s-m)*4-1, (s-m)*4-1), radius=r*4, fill=255)
    return big.resize((s, s), Image.LANCZOS)
M, R = 100, 185
mask = cuerpo_mask(S, M, R)
# fondo con degradado oscuro (arriba un poco más claro)
grad = Image.new("RGBA", (S, S))
px = grad.load()
for y in range(S):
    t = y / S
    c = tuple(int(a + (b - a) * t) for a, b in zip((28, 26, 33), (6, 6, 9)))
    for x in range(S):
        px[x, y] = c + (255,)
icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
# sombra
sh = Image.new("RGBA", (S, S), (0, 0, 0, 0)); shm = cuerpo_mask(S, M, R).point(lambda v: int(v * .45))
sh.putalpha(shm); sh = sh.transform((S, S), Image.AFFINE, (1, 0, 0, 0, 1, -12)).filter(ImageFilter.GaussianBlur(18))
icon.alpha_composite(sh)
body = grad.copy(); body.putalpha(mask); icon.alpha_composite(body)
# borde fino dorado suave
borde = Image.new("L", (S*4, S*4), 0)
ImageDraw.Draw(borde).rounded_rectangle((M*4, M*4, (S-M)*4-1, (S-M)*4-1), radius=R*4, outline=255, width=8)
borde = borde.resize((S, S), Image.LANCZOS).point(lambda v: int(v * .28))
b = Image.new("RGBA", (S, S), (233, 215, 166, 0)); b.putalpha(borde); icon.alpha_composite(b)
# anillo del logo
lado = 520
ring = Image.open(io.BytesIO(base64.b64decode(NE.anillo_png(lado, NE.ORO, lado / 120, brillo=.30, grueso=9 * lado / 120)))).convert("RGBA")
icon.alpha_composite(ring, ((S - lado) // 2, (S - lado) // 2 + 4))
icon.resize((512, 512), Image.LANCZOS).save("icono-mac.png", optimize=True)
sizes = [(16,16),(32,32),(64,64),(128,128),(256,256),(512,512),(1024,1024)]
icon.save("NINT.icns", sizes=sizes)
print("ok")
