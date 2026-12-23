"""Lleva los enganches de nint_privado.py a un nint_buzon.py que no es el de main (el servido en nint.ch).

Uso: python3 privacidad_en_buzon.py nint_buzon.py > nint_buzon.nuevo.py
No toca el original. Si algún trozo no aparece exactamente una vez, para y dice cuál: ese se pone a mano (ver el diff de
nodo/nint_buzon.py). Si el buzón tiene /v1/ficha, una ficha aceptada también da permiso de lectura."""
import ast, hashlib, sys
from pathlib import Path

CAMBIOS = [
    ('\nUso: nint_buzon.py --conf /var/lib/nint-buzon/buzon.json\n',
     '\nQuién ve qué: con "privacidad": "encendido", los registros enteros solo van a los nodos y al comité, y el resto ve la versión\nlimpia, sin datos del equipo (nint_privado.py).\n\nUso: nint_buzon.py --conf /var/lib/nint-buzon/buzon.json\n'),
    ('from nint_nodo import canon, firma_valida   # noqa: E402\n',
     'from nint_nodo import canon, firma_valida   # noqa: E402\nimport nint_privado   # noqa: E402\n'),
    ('        self.cerrojo = threading.Lock()\n',
     '        self.cerrojo = threading.Lock()\n        self.privado = nint_privado.Privado(conf, self.datos)\n'),
    ('    def registros(self, cuerpo: bytes, equipo: str = "") -> tuple[int, dict]:\n',
     '    def registros(self, cuerpo: bytes, equipo: str = "", ip: str = "") -> tuple[int, dict]:\n'),
    ('            lineas.append((k, h, linea))\n',
     '            lineas.append((k, h, linea, k in nodos and nint_privado.reciente(r.get("hora"))))\n'),
    ('            for k, h, linea in lineas:\n                if h in self.vistos:\n',
     '            permiso = False\n            for k, h, linea, fresca in lineas:\n                if h in self.vistos:\n'),
    ('                self.vistos.add(h); ok += 1\n',
     '                self.vistos.add(h); ok += 1\n                permiso = permiso or fresca\n        if permiso:   # trabajo nuevo firmado por un nodo: desde esa dirección se pueden leer los registros enteros\n            self.privado.apuntar(ip)\n'),
    ('            self.wfile.write(datos)\n',
     '            self.wfile.write(datos)\n\n        def acceso(self, que: str) -> str:\n            ip = ip_cliente(self)\n            directo = ip == "127.0.0.1" and not self.headers.get("X-Forwarded-For")\n            return b.privado.acceso(que, lambda: b.privado.quien(\n                ip, directo, self.headers.get("X-NINT-Permiso", ""), urlparse(self.path).path, b.red()["nodos"],\n                leer_json(Path(b.conf["red"]), {}).get("committee", [])))\n'),
    ('                    return self.responder(200, crudo=(ep / partes[2] / partes[3]).read_bytes())\n',
     '                    f = ep / partes[2] / partes[3]\n                    if partes[3] in nint_privado.SOLO_COMITE and self.acceso("comite") == "no":\n                        return self.responder(403, {"error": "solo para el comité que firma las épocas"})\n                    if partes[3] == "registros.jsonl" and self.acceso("epoca") == "limpio":\n                        return self.responder(200, crudo=b.privado.epoca_limpia(f))\n                    return self.responder(200, crudo=f.read_bytes())\n'),
    ('            if len(partes) in (3, 4) and partes[:2] == ["v1", "registros"]:\n',
     '            if len(partes) in (3, 4) and partes[:2] == ["v1", "registros"]:\n                if self.acceso("registros") == "no":\n                    return self.responder(403, {"error": "solo para nodos de la red; lo público está en /v1/epocas"})\n'),
    ('                return self.responder(*b.registros(cuerpo, self.headers.get("X-NINT-Equipo", "")))\n',
     '                return self.responder(*b.registros(cuerpo, self.headers.get("X-NINT-Equipo", ""), ip_cliente(self)))\n'),
]


FICHA = ('                return self.responder(*b.ficha(d, self.headers.get("X-NINT-Equipo", "")))\n',
         '                codigo, out = b.ficha(d, self.headers.get("X-NINT-Equipo", ""))\n'
         '                if codigo == 200 and out.get("estado") == "hecho":\n'
         '                    b.privado.apuntar(ip_cliente(self))\n'
         '                return self.responder(codigo, out)\n')

# solo en el servido: cuánto y a qué velocidad baja cada nodo, con su hora. Es para operar la red, no para el público
DESCARGAS = ('            if partes == ["v1", "descargas"]:\n',
             '            if partes == ["v1", "descargas"]:\n'
             '                if self.acceso("comite") == "no":\n'
             '                    return self.responder(403, {"error": "solo para quien opera la red"})\n')


def main():
    t = Path(sys.argv[1]).read_text(encoding="utf-8")
    if "nint_privado" in t:
        sys.exit("este buzón ya lleva los enganches")
    for viejo, nuevo in CAMBIOS:
        if t.count(viejo) != 1:
            sys.exit(f"este trozo aparece {t.count(viejo)} veces y debe aparecer 1:\n{viejo}")
        t = t.replace(viejo, nuevo)
    if t.count(FICHA[0]) == 1:      # solo en el servido: la ficha de cada hora también da permiso
        t = t.replace(*FICHA)
    elif "/v1/ficha" in t:
        sys.exit("tiene /v1/ficha pero no con la forma esperada: añade b.privado.apuntar(ip_cliente(self)) a mano")
    if t.count(DESCARGAS[0]) == 1:
        t = t.replace(*DESCARGAS)
    elif '"descargas"]' in t:
        sys.exit("tiene /v1/descargas pero no con la forma esperada: limítalo a mano con self.acceso(\"comite\")")
    ast.parse(t)
    sys.stdout.write(t)
    sys.stderr.write(f"sha256 {hashlib.sha256(t.encode()).hexdigest()}\n")


if __name__ == "__main__":
    main()
