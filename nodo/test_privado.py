"""Quién ve qué de los registros (nint_privado.py): lo público sin datos del equipo, los nodos y el comité enteros,
y las apps ya instaladas, que no firman al leer, siguen bajando el trabajo de los demás."""
import datetime as dt, hashlib, json, os, subprocess, sys, threading, urllib.error, urllib.request
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import nint_buzon as B
import nint_firmante_red as FR
import nint_privado as P
from nint_nodo import canon, firma_valida, firmar, permiso_lectura, publica

HERE = Path(__file__).resolve().parent
EQUIPO = {"hora": None, "segundos": 42.6917, "ollama": "0.40.21", "clase_hw": "windows-amd64-cpu-ollama0.40.21", "ram_gb": 8,
          "disco_gb": 156, "idioma": "it", "presta": {"rpc": True, "llama": True}, "descarga": {"mbps": 7},
          "papeles": {"coordinador": "x"}, "motor": "b12977", "motor_huella": "abc"}
VER = {"de_clase_hw": "linux-x86_64-cpu", "misma_clase": False, "siguiente": "repetir en un nodo de clase linux-x86_64-cpu"}


def clave(i):
    return Ed25519PrivateKey.from_private_bytes(bytes([i + 1]) * 32)


YO, OTRO, COMITE, FUERA = (clave(i) for i in range(4))


def ahora(dias=0):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%SZ")


def fila(k, n=0, dias=0, **mas):
    return firmar(k, {"v": 1, "tipo": "respuesta", "nodo": publica(k)[:16], "clave_publica": publica(k), **EQUIPO, "hora": ahora(dias),
                      "tokens": ["r"], "caso_id": f"c{n}", "prompt": "p", "respuesta": "r", "veredicto": "VIOLATION", "modelo": "m", **mas})


def lineas(*filas):
    return "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in filas).encode()


@pytest.fixture
def red(tmp_path):
    """Función que arranca un buzón con ese modo de privacidad. Devuelve pedir(ruta, ...) -> (código, cuerpo)."""
    srvs = []

    def arrancar(modo, **conf):
        (tmp_path / "red.json").write_text(json.dumps({"network": "t", "chain_id": "t-1", "committee": [publica(COMITE)]}))
        (tmp_path / "nodos.json").write_text(json.dumps({publica(YO): {}, publica(OTRO): {"cuenta": "nint1x", "invitado_por": publica(YO)}}))
        (tmp_path / "modelos.json").write_text("{}")
        ep = tmp_path / "epocas" / "7"
        ep.mkdir(parents=True, exist_ok=True)
        r = fila(OTRO)
        v = firmar(YO, {"tipo": "verificacion", "clave_publica": publica(YO), "modelo": "m", "motivos": [], **EQUIPO, **VER, "hora": ahora(), "resultado": "ACEPTADA",
                        "respuesta_sha256": hashlib.sha256(canon(r)).hexdigest()})
        (ep / "registros.jsonl").write_bytes(lineas(r, v, {"tipo": "asignacion_presta", "memorias": {publica(YO): 12}}))
        (ep / "nodos.json").write_text((tmp_path / "nodos.json").read_text())
        (ep / "checkpoint.json").write_text("{}")
        c = {"datos": str(tmp_path / "datos"), "epocas": str(tmp_path / "epocas"), "privacidad": modo,
             **{x: str(tmp_path / f"{x}.json") for x in ("red", "nodos", "modelos")}, **conf}
        if modo is None:
            del c["privacidad"]
        b = B.Buzon(c)
        b.registros(lineas(fila(OTRO, 1)))
        srv = B.servidor(b, "127.0.0.1", 0, None)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        srvs.append(srv)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def pedir(ruta, ip="203.0.113.9", datos=None, cab=None):
            q = urllib.request.Request(base + ruta, datos, {**({"X-Forwarded-For": ip} if ip else {}), **(cab or {})})
            try:
                with urllib.request.urlopen(q, timeout=10) as x:
                    return x.status, x.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
        pedir.base, pedir.b = base, b
        return pedir
    yield arrancar
    for s in srvs:
        s.shutdown(); s.server_close()


DE_OTRO = f"/v1/registros/{publica(OTRO)[:16]}/"
EPOCA = "/v1/epocas/7/registros.jsonl"


def test_publico_sin_datos_del_equipo(red):
    pedir = red("encendido")
    codigo, cuerpo = pedir(EPOCA)
    assert codigo == 200
    filas = {x["tipo"]: x for x in map(json.loads, cuerpo.decode().splitlines())}
    assert set(filas) == {"respuesta", "verificacion"}            # los papeles de préstamo no salen
    for x in filas.values():
        assert not (set(EQUIPO) | set(VER) | {"firma"}) & set(x)
        assert x["dia"] == ahora()[:10]
    for secreto in ("windows", "linux", "0.40.21", "156", ahora()[:13]):
        assert secreto not in cuerpo.decode()
    assert filas["respuesta"]["huella"] == filas["verificacion"]["respuesta_sha256"]   # se sigue viendo quién comprobó qué
    assert filas["respuesta"]["veredicto"] == "VIOLATION" and filas["respuesta"]["prompt"] == "p"
    for r in (DE_OTRO, DE_OTRO + ahora()[:10] + ".jsonl", "/v1/epocas/7/nodos.json"):
        assert pedir(r)[0] == 403
    assert pedir("/v1/epocas/7/checkpoint.json")[0] == 200 and pedir("/v1/epocas")[0] == 200


def test_campo_nuevo_no_sale_solo():
    assert "inventado" not in P.limpio(fila(YO, inventado="x"))


def test_app_vieja_lee_tras_subir_su_trabajo(red):
    pedir = red("encendido")
    f = DE_OTRO + ahora()[:10] + ".jsonl"
    assert pedir(f, "198.51.100.1")[0] == 403
    assert json.loads(pedir("/v1/registros", "198.51.100.1", lineas(fila(YO, 5)))[1])["guardados"] == 1
    codigo, cuerpo = pedir(f, "198.51.100.1")
    assert codigo == 200 and all(firma_valida(json.loads(l), publica(OTRO)) for l in cuerpo.splitlines())
    assert pedir(f, "198.51.100.2")[0] == 403                       # otra dirección, no
    assert pedir("/v1/epocas/7/nodos.json", "198.51.100.1")[0] == 403   # un nodo no ve cuentas ni invitadores
    guardado = (pedir.b.datos / "permisos.json")
    assert "198.51" not in guardado.read_text() and guardado.stat().st_mode & 0o077 == 0
    assert P.Privado(pedir.b.conf, pedir.b.datos).quien("198.51.100.1", False, "", f, {}, []) == "nodo"   # aguanta un reinicio


def test_no_se_gana_permiso_reenviando_lo_de_otro(red):
    pedir = red("encendido")
    for cuerpo in (lineas(fila(OTRO, 9, dias=30)), lineas(fila(FUERA, 1)), lineas({**fila(YO, 2), "respuesta": "tocada"})):
        pedir("/v1/registros", "198.51.100.3", cuerpo)
    pedir("/v1/registros", "198.51.100.4", lineas(fila(OTRO, 10)))
    pedir("/v1/registros", "198.51.100.3", lineas(json.loads(pedir(DE_OTRO + ahora()[:10] + ".jsonl", "198.51.100.4")[1].splitlines()[-1])))
    assert pedir(DE_OTRO, "198.51.100.3")[0] == 403


def test_permiso_firmado(red):
    pedir = red("encendido")
    assert pedir(DE_OTRO, cab=permiso_lectura(YO, DE_OTRO))[0] == 200
    assert pedir(DE_OTRO, cab=permiso_lectura(FUERA, DE_OTRO))[0] == 403
    assert pedir(DE_OTRO, cab=permiso_lectura(YO, "/v1/otra"))[0] == 403          # vale solo para su ruta
    assert pedir(DE_OTRO, cab={"X-NINT-Permiso": "basura"})[0] == 403
    entero = (Path(pedir.b.conf["epocas"]) / "7" / "registros.jsonl").read_bytes()
    assert pedir(EPOCA, cab=permiso_lectura(COMITE, EPOCA))[1] == entero          # el comité recalcula con lo entero
    assert pedir(EPOCA, cab=permiso_lectura(YO, EPOCA))[1] == entero              # y cualquier nodo puede repasar la época
    n = "/v1/epocas/7/nodos.json"
    assert pedir(n, cab=permiso_lectura(COMITE, n))[0] == 200 and pedir(n, cab=permiso_lectura(YO, n))[0] == 403


def test_permiso_caducado(monkeypatch):
    cab = permiso_lectura(YO, "/x")["X-NINT-Permiso"]
    assert P.Privado.firmante(cab, "/x") == publica(YO)
    t = P.time.time()
    monkeypatch.setattr(P.time, "time", lambda: t + P.RELOJ + 5)
    assert P.Privado.firmante(cab, "/x") is None


def test_comite_viejo_por_direccion_y_la_propia_maquina(red):
    pedir = red("encendido", confianza=["192.0.2.7"])
    entero = (Path(pedir.b.conf["epocas"]) / "7" / "registros.jsonl").read_bytes()
    assert pedir(EPOCA, "192.0.2.7")[1] == entero and pedir("/v1/epocas/7/nodos.json", "192.0.2.7")[0] == 200
    assert pedir(EPOCA, None)[1] == entero
    assert pedir(EPOCA, "192.0.2.7, 203.0.113.9")[1] != entero      # una X-Forwarded-For inventada no cuela: vale la última


def test_ipv6_vale_la_red_del_equipo():
    assert P._red_de("2001:db8:1:2:aaaa::1") == P._red_de("2001:db8:1:2:bbbb::9") != P._red_de("2001:db8:1:3::1")
    assert P._red_de("::ffff:192.0.2.7") == "192.0.2.7"


@pytest.mark.parametrize("modo", [None, "observar"])
def test_apagado_y_observar_no_cambian_nada(red, modo, capfd):
    pedir = red(modo)
    entero = (Path(pedir.b.conf["epocas"]) / "7" / "registros.jsonl").read_bytes()
    assert pedir(EPOCA)[1] == entero and pedir(DE_OTRO)[0] == 200 and pedir("/v1/epocas/7/nodos.json")[0] == 200
    err = capfd.readouterr().err
    assert ("observar" in err) == (modo == "observar")
    pedir("/v1/registros", "198.51.100.1", lineas(fila(YO, 5)))
    assert (pedir.b.datos / "permisos.json").exists() == (modo == "observar")


def test_modo_mal_escrito_no_arranca(tmp_path):
    with pytest.raises(ValueError):
        P.Privado({"privacidad": "si"}, tmp_path)


def _nodo(d: Path):
    (d / "datos" / "propios").mkdir(parents=True)
    (d / "datos" / "clave.pem").write_bytes(YO.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (d / "datos" / "propios" / f"{ahora()[:10]}.jsonl").write_bytes(lineas(fila(YO, 50)))
    (d / "nodo.json").write_text(json.dumps({"nodo": "yo", "dir": str(d / "datos")}))


def _sincronizar(d, base, viejo):
    codigo = "import runpy,sys\nsys.path.insert(0,sys.argv.pop(1))\n"
    if viejo:   # como las apps instaladas: no mandan la cabecera
        codigo += "import nint_nodo\nnint_nodo.permiso_lectura=lambda *a: {}\n"
    codigo += "sys.argv=['nint_enlace.py']+sys.argv[1:]\nrunpy.run_path(sys.path[0]+'/nint_enlace.py',run_name='__main__')"
    r = subprocess.run([sys.executable, "-c", codigo, str(HERE), "--config", str(d / "nodo.json"), "--url", base, "sincronizar"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.splitlines()[-1])


def test_cliente_nuevo_baja_a_la_primera(red, tmp_path):
    pedir = red("encendido")
    _nodo(tmp_path / "n")
    out = _sincronizar(tmp_path / "n", pedir.base.replace("127.0.0.1", "localhost"), False)
    assert out["lineas_traidas"] == 1 and out["subidos"] == 1


def test_cliente_viejo_no_pierde_nada(red, tmp_path, monkeypatch):
    """Primer ciclo: no puede leer, sigue adelante y sube lo suyo. Segundo: ya baja todo, sin saltarse líneas."""
    pedir = red("encendido")
    monkeypatch.setattr(B, "ip_cliente", lambda h: "198.51.100.20")
    _nodo(tmp_path / "n")
    uno, dos = _sincronizar(tmp_path / "n", pedir.base, True), _sincronizar(tmp_path / "n", pedir.base, True)
    assert (uno["lineas_traidas"], uno["cortes"], uno["subidos"]) == (0, 1, 1)
    assert (dos["lineas_traidas"], dos["cortes"]) == (1, 0)


def test_firmante_manda_su_permiso(red, tmp_path):
    pedir = red("encendido")
    (tmp_path / "clave.pem").write_bytes(COMITE.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    assert pedir(EPOCA, cab=FR.permiso(tmp_path, EPOCA))[1].count(b'"firma"') == 2
    assert FR.permiso(tmp_path / "sin-clave", EPOCA) == {}
