"""Aplica el cambio de prefijo (nint1…) a los ficheros SERVIDOS del buzón (que no son iguales a main).
Uso: python3 parchear_servido.py CARPETA   (con nint_epoca.py, nint_buzon.py, nint_clientes.py,
nint_tesoreria.py y nint_enlace.py). Cambia solo lo mismo que la rama prefijo-nint; si un patrón no
está, se para sin tocar nada.
"""
import sys
from pathlib import Path

CAMBIOS = {
    "nint_epoca.py": [
        ('''    if not isinstance(c, str) or c != c.lower() or not c.startswith("cosmos1") or len(c) != 45:
        return False
    hrp, datos = "cosmos", c[7:]
''', '''    if not isinstance(c, str) or c != c.lower():
        return False
    for hrp in ("nint", "cosmos") if legado else ("nint",):
        if c.startswith(hrp + "1") and len(c) == len(hrp) + 39:
            break
    else:
        return False
    datos = c[len(hrp) + 1:]
'''),
        ("def cuenta_valida(c) -> bool:", "def cuenta_valida(c, legado=False) -> bool:"),
        ('and r["llave"] != r["nodo"] and cuenta_valida(r["cuenta"])', 'and r["llave"] != r["nodo"] and cuenta_valida(r["cuenta"], legado=True)'),
        ('and cuenta_valida(r["cuenta"]) and re.fullmatch(r"[0-9a-f]{128}", r["prueba"])',
         'and cuenta_valida(r["cuenta"], legado=True) and re.fullmatch(r"[0-9a-f]{128}", r["prueba"])'),
    ],
    "nint_buzon.py": [('return bech32("cosmos", hashlib', 'return bech32("nint", hashlib')],
    "nint_clientes.py": [('return bech32("cosmos", hashlib', 'return bech32("nint", hashlib')],
    "nint_tesoreria.py": [('p["to"].startswith("cosmos1")', 'p["to"].startswith("nint1")')],
    "nint_enlace.py": [('(cuenta.startswith("cosmos1") and len(cuenta) == 45 and', '(cuenta.startswith("nint1") and len(cuenta) == 43 and'),
                       ("dirección cosmos1… (45 caracteres", "dirección nint1… (43 caracteres")],
}

d = Path(sys.argv[1])
nuevos = {}
for f, cambios in CAMBIOS.items():
    t = (d / f).read_text(encoding="utf-8")
    for a, b in cambios:
        if t.count(a) != 1:
            sys.exit(f"{f}: patrón no encontrado (o repetido): {a[:60]!r}")
        t = t.replace(a, b)
    nuevos[f] = t
for f, t in nuevos.items():
    (d / f).write_text(t, encoding="utf-8")
    print("cambiado:", f)
