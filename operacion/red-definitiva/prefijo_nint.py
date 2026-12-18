"""Paso de direcciones «cosmos1…» a «nint1…» (los mismos 20 bytes; solo cambian las letras).

Uso:
  python3 prefijo_nint.py json  entrada.json salida.json   # cambia toda cadena bech32 cosmos* de un JSON
  python3 prefijo_nint.py texto fichero...                  # cambia en el sitio los literales de ficheros
  python3 prefijo_nint.py una cosmos1…                      # imprime la dirección nint1… equivalente

Solo cambia cadenas que son una dirección bech32 válida (con su suma de control) con prefijo cosmos,
cosmospub, cosmosvaloper, cosmosvaloperpub, cosmosvalcons o cosmosvalconspub. El resto no se toca.
"""
import json, re, sys

_C = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_G = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
VIEJO, NUEVO = "cosmos", "nint"
SUFIJOS = ("", "pub", "valoper", "valoperpub", "valcons", "valconspub")


def _polymod(v):
    c = 1
    for x in v:
        b = c >> 25
        c = (c & 0x1ffffff) << 5 ^ x
        for i in range(5):
            c ^= _G[i] if (b >> i) & 1 else 0
    return c


def _exp(hrp):
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def decodificar(s: str):
    """(hrp, datos de 5 bits) o None si no es bech32 válido."""
    if not isinstance(s, str) or s != s.lower() or "1" not in s or len(s) > 200:
        return None
    hrp, _, resto = s.rpartition("1")
    if not hrp or len(resto) < 7 or any(ch not in _C for ch in resto):
        return None
    datos = [_C.index(ch) for ch in resto]
    if _polymod(_exp(hrp) + datos) != 1:
        return None
    return hrp, datos[:-6]


def codificar(hrp: str, datos) -> str:
    pm = _polymod(_exp(hrp) + list(datos) + [0] * 6) ^ 1
    return hrp + "1" + "".join(_C[d] for d in list(datos) + [(pm >> 5 * (5 - i)) & 31 for i in range(6)])


def a_bytes(datos) -> bytes:
    acc, bits, out = 0, 0, bytearray()
    for d in datos:
        acc, bits = (acc << 5) | d, bits + 5
        while bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 255)
    return bytes(out)


def convertir(s):
    """La misma dirección con prefijo nint; cualquier otra cosa sale igual."""
    d = decodificar(s)
    if not d:
        return s
    hrp, datos = d
    for suf in SUFIJOS:
        if hrp == VIEJO + suf:
            return codificar(NUEVO + suf, datos)
    return s


def convertir_json(x):
    if isinstance(x, str):
        return convertir(x)
    if isinstance(x, list):
        return [convertir_json(v) for v in x]
    if isinstance(x, dict):
        return {convertir(k): convertir_json(v) for k, v in x.items()}
    return x


_RE = re.compile(r"\bcosmos(?:pub|valoper|valoperpub|valcons|valconspub)?1[02-9ac-hj-np-z]{6,}\b")


def convertir_texto(t: str) -> str:
    return _RE.sub(lambda m: convertir(m.group(0)), t)


if __name__ == "__main__":
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    if orden == "json" and len(sys.argv) == 4:
        d = json.load(open(sys.argv[2]))
        json.dump(convertir_json(d), open(sys.argv[3], "w"), indent=1, ensure_ascii=False)
    elif orden == "texto":
        for f in sys.argv[2:]:
            t = open(f, encoding="utf-8").read()
            n = convertir_texto(t)
            if n != t:
                open(f, "w", encoding="utf-8").write(n)
                print("cambiado:", f)
    elif orden == "una" and len(sys.argv) == 3:
        print(convertir(sys.argv[2]))
    else:
        print(__doc__)
        sys.exit(2)
