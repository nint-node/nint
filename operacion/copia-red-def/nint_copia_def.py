#!/usr/bin/env python3
"""Copia cifrada de la red definitiva (nint-1): nadie la puede leer solo.

Órdenes:
  llave   DIR            crea la llave de la copia: escribe DIR/publica.txt y 3 trozos DIR/trozo-{1,2,3}.txt
                         (hacen falta 2 de 3 para abrir). La llave privada entera NO se guarda en ningún sitio.
  cifrar  PUBLICA < tar > copia.nint1     cifra con la llave pública (X25519 + HKDF + AES-256-GCM por bloques)
  abrir   TROZO TROZO < copia.nint1 > tar junta 2 trozos y descifra
  probar                 ensayo completo en una carpeta temporal

Solo usa la biblioteca estándar y cryptography (la misma que ya usan los nodos y el servidor).
"""
import hashlib, hmac, os, secrets, struct, sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import hashes, serialization

MAGIA = b"NINT-COPIA-1\n"
BLOQUE = 1 << 20
RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)

# ---------- Shamir 2 de 3 sobre GF(256), byte a byte ----------
EXP, LOG = [0] * 512, [0] * 256
x = 1
for i in range(255):
    EXP[i] = x
    LOG[x] = i
    x ^= (x << 1) ^ (0x11b if x & 0x80 else 0)   # multiplicar por 3 (generador) módulo x^8+x^4+x^3+x+1
    x &= 0xff
for i in range(255, 512):
    EXP[i] = EXP[i - 255]


def mul(a, b):
    return 0 if a == 0 or b == 0 else EXP[LOG[a] + LOG[b]]


def div(a, b):
    return 0 if a == 0 else EXP[(LOG[a] - LOG[b]) % 255]


def partir(secreto: bytes, n=3, k=2):
    coef = [secrets.token_bytes(len(secreto)) for _ in range(k - 1)]
    trozos = []
    for xi in range(1, n + 1):
        y = bytearray()
        for j, s in enumerate(secreto):
            v, p = s, 1
            for c in coef:
                p = mul(p, xi)
                v ^= mul(c[j], p)
            y.append(v)
        trozos.append((xi, bytes(y)))
    return trozos


def juntar(trozos):
    out = bytearray()
    for j in range(len(trozos[0][1])):
        v = 0
        for i, (xi, yi) in enumerate(trozos):
            num = den = 1
            for m, (xm, _) in enumerate(trozos):
                if m != i:
                    num = mul(num, xm)
                    den = mul(den, xm ^ xi)
            v ^= mul(yi[j], div(num, den))
        out.append(v)
    return bytes(out)


def trozo_txt(xi, y, huella):
    cuerpo = f"{xi}-{y.hex()}"
    suma = hashlib.sha256(cuerpo.encode()).hexdigest()[:8]
    return f"nint-copia-trozo {cuerpo}-{suma} llave {huella}\n"


def leer_trozo(texto):
    _, cuerpo_suma, *_ = texto.split()
    xi, y, suma = cuerpo_suma.split("-")
    if hashlib.sha256(f"{xi}-{y}".encode()).hexdigest()[:8] != suma:
        raise SystemExit("trozo mal copiado (la suma no cuadra)")
    return int(xi), bytes.fromhex(y)


# ---------- cifrado por bloques ----------
def _clave(compartido, efimera_pub, receptor_pub):
    return HKDF(hashes.SHA256(), 32, efimera_pub + receptor_pub, b"nint-copia-1").derive(compartido)


def cifrar(pub: bytes, ent, sal):
    efimera = X25519PrivateKey.generate()
    epub = efimera.public_key().public_bytes(**RAW)
    aes = AESGCM(_clave(efimera.exchange(X25519PublicKey.from_public_bytes(pub)), epub, pub))
    sal.write(MAGIA + epub)
    n, dato = 0, ent.read(BLOQUE)
    while True:
        sig = ent.read(BLOQUE)
        ultimo = not sig
        nonce = struct.pack(">IQ", int(ultimo), n)
        c = aes.encrypt(nonce, dato, MAGIA + epub)
        sal.write(struct.pack(">I", len(c)) + c)
        if ultimo:
            return
        n, dato = n + 1, sig


def abrir(priv: bytes, ent, sal):
    if ent.read(len(MAGIA)) != MAGIA:
        raise SystemExit("no es una copia NINT")
    epub = ent.read(32)
    k = X25519PrivateKey.from_private_bytes(priv)
    pub = k.public_key().public_bytes(**RAW)
    aes = AESGCM(_clave(k.exchange(X25519PublicKey.from_public_bytes(epub)), epub, pub))
    n = 0
    while True:
        cab = ent.read(4)
        if len(cab) < 4:
            raise SystemExit("copia cortada: falta el último bloque")
        c = ent.read(struct.unpack(">I", cab)[0])
        try:
            sal.write(aes.decrypt(struct.pack(">IQ", 1, n), c, MAGIA + epub))
            if ent.read(1):
                raise SystemExit("datos de más tras el último bloque")
            return
        except Exception as e:
            if isinstance(e, SystemExit):
                raise
            sal.write(aes.decrypt(struct.pack(">IQ", 0, n), c, MAGIA + epub))
        n += 1


def huella(pub: bytes) -> str:
    return hashlib.sha256(pub).hexdigest()[:16]


def llave(d: Path):
    d.mkdir(parents=True, exist_ok=True)
    k = X25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(**RAW)
    (d / "publica.txt").write_text(pub.hex() + "\n")
    for xi, y in partir(priv):
        (d / f"trozo-{xi}.txt").write_text(trozo_txt(xi, y, huella(pub)))
    assert juntar([leer_trozo((d / "trozo-1.txt").read_text()), leer_trozo((d / "trozo-3.txt").read_text())]) == priv
    print(f"llave {huella(pub)}: publica.txt + 3 trozos (2 de 3). Reparte cada trozo a una persona y borra esta carpeta.")


def probar():
    import io, tempfile
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        llave(d)
        pub = bytes.fromhex((d / "publica.txt").read_text())
        for tam in (0, 10, BLOQUE, BLOQUE + 1, 3 * BLOQUE + 7):
            datos = os.urandom(tam)
            c = io.BytesIO()
            cifrar(pub, io.BytesIO(datos), c)
            for a, b in ((1, 2), (1, 3), (2, 3)):
                priv = juntar([leer_trozo((d / f"trozo-{a}.txt").read_text()), leer_trozo((d / f"trozo-{b}.txt").read_text())])
                o = io.BytesIO()
                abrir(priv, io.BytesIO(c.getvalue()), o)
                assert o.getvalue() == datos, (tam, a, b)
            # un solo trozo no sirve y una copia cortada se detecta
            uno = leer_trozo((d / "trozo-1.txt").read_text())[1]
            try:
                abrir(uno, io.BytesIO(c.getvalue()), io.BytesIO())
                raise AssertionError("un trozo solo abrió la copia")
            except Exception as e:
                assert not isinstance(e, AssertionError)
            if tam > BLOQUE:
                try:
                    abrir(priv, io.BytesIO(c.getvalue()[:-100]), io.BytesIO())
                    raise AssertionError("copia cortada aceptada")
                except Exception as e:
                    assert not isinstance(e, AssertionError)
    print("ensayo OK: cifrar, abrir con cada par de trozos, un trozo solo no abre, copia cortada se detecta")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["llave"]:
        llave(Path(a[1]))
    elif a[:1] == ["cifrar"]:
        cifrar(bytes.fromhex(Path(a[1]).read_text().strip()), sys.stdin.buffer, sys.stdout.buffer)
    elif a[:1] == ["abrir"]:
        priv = juntar([leer_trozo(Path(p).read_text()) for p in a[1:3]])
        abrir(priv, sys.stdin.buffer, sys.stdout.buffer)
    elif a[:1] == ["probar"]:
        probar()
    else:
        print(__doc__)
