"""Dibuja los logotipos del paquete de Windows con el estilo de las apps de Windows 11:
cuadrado oscuro con las esquinas redondeadas, un poco de margen y fondo transparente,
con el anillo dorado de NINT (el mismo que la ventana y el icono de Mac).
Necesita Pillow; se ejecuta una vez desde nodo/app-store y los PNG se guardan en assets/.
(Sustituye a dibujar_iconos.py, que hacía cuadrados negros con las esquinas en punta.)"""
import base64
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # nodo/
import nint_estilo as NE  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

SS = 4                                   # sobremuestreo de la forma del cuadrado


def mascara(lado, m, r):
    big = Image.new("L", (lado * SS, lado * SS), 0)
    ImageDraw.Draw(big).rounded_rectangle((m * SS, m * SS, (lado - m) * SS - 1, (lado - m) * SS - 1),
                                          radius=r * SS, fill=255)
    return big.resize((lado, lado), Image.LANCZOS)


def baldosa(lado):
    """Cuadrado redondeado de `lado` px con el anillo dentro, sobre transparente."""
    m = max(1, round(lado * .06))
    r = round(lado * .21)
    im = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    if lado >= 96:                                       # sombra suave solo donde se nota
        sh = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
        sh.putalpha(mascara(lado, m, r).point(lambda v: int(v * .40)))
        sh = sh.transform((lado, lado), Image.AFFINE, (1, 0, 0, 0, 1, -lado / 90))
        im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(lado / 60)))
    grad = Image.new("RGBA", (lado, lado))
    for y in range(lado):                                # degradado: arriba algo más claro
        t = y / max(1, lado - 1)
        c = tuple(int(a + (b - a) * t) for a, b in zip((30, 28, 35), (7, 7, 10)))
        grad.paste(c + (255,), (0, y, lado, y + 1))
    grad.putalpha(mascara(lado, m, r))
    im.alpha_composite(grad)
    if lado >= 64:                                       # borde dorado muy fino
        b = Image.new("L", (lado * SS, lado * SS), 0)
        ImageDraw.Draw(b).rounded_rectangle((m * SS, m * SS, (lado - m) * SS - 1, (lado - m) * SS - 1),
                                            radius=r * SS, outline=255, width=max(SS, round(lado / 128 * SS)))
        capa = Image.new("RGBA", (lado, lado), (233, 215, 166, 0))
        capa.putalpha(b.resize((lado, lado), Image.LANCZOS).point(lambda v: int(v * .28)))
        im.alpha_composite(capa)
    aro = round(lado * .54)
    k = aro / 120
    grueso = max(9 * k, 2.6)                             # en tamaños pequeños, trazo de al menos ~2,6 px
    png = base64.b64decode(NE.anillo_png(aro, NE.ORO, k, brillo=.30 if lado >= 96 else .12, grueso=grueso))
    anillo = Image.open(io.BytesIO(png)).convert("RGBA")
    im.alpha_composite(anillo, ((lado - aro) // 2, (lado - aro) // 2))
    return im


def main(dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    for nombre, lado in {"Square44x44Logo.png": 44, "StoreLogo.png": 50,
                         "Square150x150Logo.png": 150, "icono-ventana.png": 256}.items():
        baldosa(lado).save(dest / nombre, optimize=True)
    ancho = Image.new("RGBA", (310, 150), (0, 0, 0, 0))   # mosaico ancho: la misma baldosa, centrada
    ancho.alpha_composite(baldosa(124), ((310 - 124) // 2, (150 - 124) // 2))
    ancho.save(dest / "Wide310x150Logo.png", optimize=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "assets")
