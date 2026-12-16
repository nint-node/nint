"""Lo que pasa del piloto (nint-nodos-2) a la red definitiva (decisión de Sebastian, 11 dic 2026):
saldos a cero para todos; solo pasan los números de fundador y quién invitó a quién.

Uso: python3 genesis_desde_piloto.py [hrp] > desde-piloto.json            (lista fija del 11 dic)
     python3 genesis_desde_piloto.py --buzon https://nint.ch [hrp] > desde-piloto.json   (datos de hoy)
Con --buzon lee del buzón público del piloto /v1/alta (orden de alta) y /v1/referido/<clave>, y deja
fuera los nodos de prueba (EXCLUIR). Regenerarlo justo antes del génesis.
Escribe:
  - "fundadores": número -> clave del nodo (para el buzón de la red nueva: /v1/alta "orden").
  - "invitaciones": clave invitada -> clave que invita (nodos de la app; el buzón las da por hechas).
  - "genesis_referrals": lo mismo en cuentas (policy.genesis_referrals de red.json), con NodeAccount
    de cadena/auditor_binding.go: sha256("NINT-NODO-CUENTA-1\\0" + clave)[:20] en bech32.
Datos leídos del buzón público del piloto el 11 dic 2026 a las 21:05 (Suiza): /v1/alta (orden) y
/v1/referido. Luis -> Mac venía del génesis del piloto (no de la app), por eso /v1/referido dice "ninguno".
"""
import hashlib, json, sys

FUNDADORES = [  # orden de alta en el piloto
    "ea75565cd4d43395eb1b1d98460591e2160e197dbb993c7cedfdfa3b047a67b4",  # 1 mac (Sebastian)
    "925e5e2a5047e83dcca8aa4d4ca662b2b990684a256f690d7c59a2ba8a17678f",  # 2 servidor
    "5e984a0872bee6201c44d4dc8d238df29d8148921b9a036c80818030b4edf14d",  # 3 sebastian-app (desinstalada)
    "ed72c7fb20edb949d32e2fa6fcd3d78d710928c892574fa5ad2d1f5f03655dea",  # 4 miguel
    "d73701de434f7abc6f377cfcc74b5f62e54f70b369b3c96211b9bb1199c111b1",  # 5 luis
    "2ba4e9fac102ca4a27f7658874da5cdc5c3b52efe336415584d88ef7f1e0d4d0",  # 6
    "555b10dc02990048667fe108e5e4bd6481a2ac814e6660ca45d37e209a5fec05",  # 7
    "511f5a369aca42b134b0231f8d933171e46c792cddb0757f815a86a767301933",  # 8
    "c42de51b3dcef231332399873a9fa6bdbe1ddc9ce62b10549ddd774efa84598e",  # 9
    "df0a5c19e96ca8014e07c5581335a771bbcab99fe1706620b6823fd417300b25",  # 10 kaylee
]
MAC, MIGUEL = FUNDADORES[0], FUNDADORES[3]
# Nodos de prueba del piloto que no pasan a la red definitiva (n.º 11: prueba del reclamo, 12 dic).
EXCLUIR = {"7e5d1fef"}
INVITACIONES = {
    FUNDADORES[3]: MAC, FUNDADORES[4]: MAC, FUNDADORES[5]: MAC, FUNDADORES[6]: MAC, FUNDADORES[7]: MAC,
    FUNDADORES[9]: MIGUEL,
}

_C = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(v):
    g = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    c = 1
    for x in v:
        b = c >> 25
        c = (c & 0x1ffffff) << 5 ^ x
        for i in range(5):
            c ^= g[i] if (b >> i) & 1 else 0
    return c


def bech32(hrp: str, data: bytes) -> str:
    acc, bits, five = 0, 0, []
    for b in data:
        acc, bits = (acc << 8) | b, bits + 8
        while bits >= 5:
            bits -= 5
            five.append((acc >> bits) & 31)
    if bits:
        five.append((acc << (5 - bits)) & 31)
    exp = [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]
    pm = _polymod(exp + five + [0] * 6) ^ 1
    return hrp + "1" + "".join(_C[d] for d in five + [(pm >> 5 * (5 - i)) & 31 for i in range(6)])


def cuenta(clave: str, hrp: str) -> str:
    return bech32(hrp, hashlib.sha256(("NINT-NODO-CUENTA-1\x00" + clave).encode()).digest()[:20])


def _leer(url):
    import urllib.request
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "nint-genesis"}), timeout=30) as r:
        return json.load(r)


def desde_buzon(buzon: str):
    """Fundadores (por su número de alta) e invitaciones de hoy, leídos del buzón público del piloto:
    /v1/red (nodos aprobados), /v1/alta/<clave> ("orden") y /v1/referido/<clave> ("invitador" si "hecho")."""
    u = buzon.rstrip("/")
    nodos = _leer(u + "/v1/red").get("nodos") or {}
    numeros = {}
    for k in nodos:
        if len(k) == 64 and not any(k.startswith(x) for x in EXCLUIR):
            a = _leer(u + "/v1/alta/" + k)
            if a.get("estado") == "aprobada" and isinstance(a.get("orden"), int):
                numeros[k] = a["orden"]
    claves = sorted(numeros, key=numeros.get)
    inv = {}
    for k in claves:
        r = _leer(u + "/v1/referido/" + k)
        por = r.get("invitador")
        if r.get("estado") == "hecho" and por in numeros and por != k:
            inv[k] = por
    for k, v in INVITACIONES.items():  # Luis -> Mac venía del génesis del piloto, no de la app
        if k in numeros and v in numeros:
            inv.setdefault(k, v)
    return claves, inv


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--buzon"]:
        FUNDADORES, INVITACIONES = desde_buzon(args[1])
        args = args[2:]
    hrp = args[0] if args else "cosmos"
    assert len(set(FUNDADORES)) == len(FUNDADORES) and all(k in FUNDADORES for kv in INVITACIONES.items() for k in kv)
    json.dump({"fundadores": {str(i + 1): k for i, k in enumerate(FUNDADORES)},
               "invitaciones": INVITACIONES,
               "genesis_referrals": {cuenta(a, hrp): cuenta(b, hrp) for a, b in INVITACIONES.items()}},
              sys.stdout, indent=1)
    print()
