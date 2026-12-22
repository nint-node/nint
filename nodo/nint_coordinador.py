"""Coordinador de épocas (en el servidor, cada hora): prepara, firma como miembro, junta y liquida.

Una época a la vez, en orden:
- si la última época propuesta no está liquidada: recoge las firmas que llegaron al buzón, firma
  también con la clave de este equipo, y con 2 firmas válidas junta el paquete y lo envía a la cadena;
- si está liquidada (o no hay ninguna): prepara la siguiente con los registros nuevos, si los hay.
Uso: nint_coordinador.py --base /var/lib/nint-epocas --registros DIR... [--nintred BIN]
Estructura de --base: conf/{red.json,nodos.json,modelos.json,firmante.pem}, epocas/N/, buzon/N/, red/
"""
import argparse, json, os, secrets, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nint_epoca as E
PY = sys.executable


def correr(*args, check=True):
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{args[1] if len(args) > 1 else args[0]}: {r.stderr.strip() or r.stdout.strip()}")
    return r


def secreto(conf: Path, n: int) -> Path:
    """Secreto de la época n (solo en este equipo, modo 600). Se crea la primera vez que se necesita:
    su hash se publica en la época n-1 y el secreto se revela en la época n."""
    d = conf / "secretos"; d.mkdir(mode=0o700, exist_ok=True)
    f = d / f"{n}.hex"
    if not f.exists():
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as h:
            h.write(secrets.token_hex(32))
    return f


def receta_siguiente(a, base: Path, ultima_dir: Path, epoca_sig: int, tmp: Path, piloto: str | None = None):
    """Si la cadena activa otra versión del generador para la época siguiente, busca su receta entre las
    conocidas (actual, candidata de la máquina, última humana, base y conf/recetas/*.json) por su huella."""
    import nint_generador as g
    activa = json.loads(correr(a.nintred, "generador", "--home", base / "red", "--epoca", epoca_sig,
                               "--rpc-port", a.rpc_port).stdout)["activa"]
    m = json.loads((ultima_dir / "export.json").read_text())["epochs"][-1]["manifest"].get("generador", {})
    try:   # versiones ia-*: su huella incluye nint_generador_ia.py
        import nint_generador_ia3 as gi
        gm = gi.para
    except ImportError:
        gm = lambda r: g
    if not activa.get("huella"):
        # Red de prueba sin versión registrada en la cadena: "generador_receta" de red.json elige la
        # versión por su nombre (en la red definitiva la elige siempre la votación de los nodos).
        actual = (m.get("estado", {}).get("receta") or g.RECETA_BASE)["version"]
        if not piloto or piloto == actual:
            return None
        for r in [g.RECETA_BASE, g.RECETA_FUGA, g.RECETA_LINEAS_1] + ([json.loads(f.read_text()) for f in sorted((base / "conf" / "recetas").glob("*.json"))]
                                                   if (base / "conf" / "recetas").is_dir() else []):
            if gm(r).receta_valida(r) and r["version"] == piloto:
                f = tmp / "receta-siguiente.json"
                f.write_text(json.dumps(r))
                return f
        return None
    est = m.get("estado", {})
    conocidas = [est.get("receta"), (est.get("fase", {}).get("candidata") or {}).get("receta"),
                 est.get("fase", {}).get("ultima_humana"), g.RECETA_BASE, g.RECETA_FUGA, g.RECETA_LINEAS_1]
    conocidas += [json.loads(f.read_text()) for f in sorted((base / "conf" / "recetas").glob("*.json"))] \
        if (base / "conf" / "recetas").is_dir() else []
    actual = est.get("receta") or g.RECETA_BASE
    if gm(actual).huella(actual) == activa["huella"]:
        return None
    for r in conocidas:
        if r and gm(r).receta_valida(r) and gm(r).huella(r) == activa["huella"]:
            f = tmp / "receta-siguiente.json"
            f.write_text(json.dumps(r))
            return f
    print(json.dumps({"aviso": "la cadena activa una versión del generador cuya receta no tengo", "activa": activa}))
    return None


def generador_de(ultima_dir: Path) -> dict:
    """Bloque "generador" de una época (el que publica su manifiesto)."""
    return json.loads((ultima_dir / "export.json").read_text())["epochs"][-1]["manifest"].get("generador", {})


def toca_atacante(red: dict, est: dict, entra, n: int):
    """None si el atacante no tiene que escribir para la época n; si toca, {"hay", "idiomas"}."""
    import nint_generador_ia3 as gi
    if not (gi.es_ia(est.get("receta")) or gi.es_ia(entra)):
        return None
    hay = bool((est.get("ia") or {}).get("textos")) and not gi.es_ia(entra)
    # ia-atacante-2: un idioma que acaba de entrar no tiene textos; se escriben solo los suyos (2 por época)
    langs = []
    if gi.es_ia2(entra or est.get("receta")):
        act = gi.idiomas_activos(est if gi.es_ia2(est.get("receta")) else None)
        con = {l for d in ((est.get("ia") or {}).get("textos") or {}).values() for l in d} if hay else set()
        nuevos = [l for l in act if l not in con]
        # se renuevan por turnos de 2 idiomas; "atacante_cada_idiomas" (22 dic) separa ese turno de la frecuencia
        cada = int(red.get("atacante_cada_idiomas", red.get("atacante_cada", 24)))
        paso = max(1, min(int(red.get("atacante_cada", 24)), cada // max(1, (len(act) + 1) // 2)))
        if not nuevos and n % paso:
            return None
        t = (n // paso) % max(1, (len(act) + 1) // 2)
        langs = nuevos[:2] or act[2 * t:2 * t + 2]
    elif hay and n % int(red.get("atacante_cada", 24)):
        return None
    return {"hay": hay, "idiomas": langs}


# ---------- memoria prestada para el atacante grande (18 dic) ----------
# Regla de la red: el atacante es al menos del tamaño del mayor auditado y va partido entre nodos. El grande (hoy el 4B)
# solo corre con memoria prestada, y el modelo partido (Qwen 4) va antes: sin aviso, en la renovación casi nunca
# quedaba nadie libre. Ahora el atacante PIDE memoria (atacante/pide-memoria.json, que lee nint_reparto) desde la época
# anterior a la renovación hasta que termina de escribir, y al renovarse ESPERA hasta ATACANTE_ESPERA_S a que llegue
# antes de escribir con el pequeño. La época sigue a su ritmo: nadie espera al atacante.
PIDE_MEMORIA = "atacante/pide-memoria.json"
ATACANTE_ESPERA_S = 900      # red.json "atacante_espera_memoria_s"; cabe en la hora de la época con max_s 1200


def grande_que_falta(base: Path) -> dict | None:
    """El peldaño de "bases" que el atacante necesita y que va partido ({"modelo", "ram_gb"...}), y si cabe ya
    ({"cabe": bool}). None si no hace falta memoria prestada (sin rsi.json, o el que toca corre en el servidor)."""
    f = base / "conf" / "rsi.json"
    if not f.exists():
        return None
    import nint_rsi as R
    conf = dict(json.loads(f.read_text()), _base=str(base))
    rf = base / "atacante" / "rsi" / "rsi.json"
    reg = json.loads(rf.read_text()) if rf.exists() else R.registro_vacio(conf.get("modelo", "qwen3:1.7b"))
    act = R._entrada(conf, R.base_actual(reg, conf))
    req = R.requerida(conf)
    asp = R._entrada(conf, (reg.get("aspirante") or {}).get("base")) if reg.get("aspirante") else None
    # el mayor de: el que toca por tamaño (si el actual se queda corto), el del campeón y el del aspirante
    quiere = [b for b in (req if req and R.incumple_tamano(act["modelo"], conf) else None, act, asp)
              if b and R.partida(b, conf)]
    if not quiere:
        return None
    b = max(quiere, key=lambda x: float(x.get("ram_gb", 0)))
    return dict(b, cabe=R.cabe(b, conf)[0])


def pedir_memoria(base: Path, b: dict | None, hasta: float):
    """Escribe (o borra, con b None) la petición de memoria que lee el reparto. 644: la lee root."""
    f = base / PIDE_MEMORIA
    if not b:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    t = f.with_suffix(".tmp")
    t.write_text(json.dumps({"modelo": b["modelo"], "gb": float(b.get("ram_gb", 0)), "hasta": int(hasta)}))
    t.chmod(0o644)
    t.replace(f)


def esperar_memoria(base: Path, red: dict, n: int, ahora: float | None = None) -> bool:
    """True: esta pasada no escribe, espera memoria prestada para el atacante grande (pide y vuelve en 5 min)."""
    import time
    ahora = ahora or time.time()
    try:
        b = grande_que_falta(base)
    except Exception as e:                       # el atacante nunca se queda parado por esto
        print(json.dumps({"aviso": "no se pudo ver si falta memoria para el atacante", "error": str(e)[:200]}))
        return False
    tope = int(red.get("atacante_max_s", 2400))
    pedir_memoria(base, b, ahora + int(red.get("atacante_espera_memoria_s", ATACANTE_ESPERA_S)) + tope + 300)
    if not b or b["cabe"]:
        return False
    f = base / "atacante" / f"espera-{n}.json"
    desde = json.loads(f.read_text())["desde"] if f.exists() else ahora
    if not f.exists():
        f.write_text(json.dumps({"desde": desde, "modelo": b["modelo"]}))
    if ahora - desde < int(red.get("atacante_espera_memoria_s", ATACANTE_ESPERA_S)):
        print(json.dumps({"atacante": "espera memoria prestada", "modelo": b["modelo"], "epoca": n,
                          "lleva_s": int(ahora - desde)}))
        return True
    print(json.dumps({"aviso": "sin memoria prestada tras esperar: escribe el modelo que quepa", "modelo": b["modelo"]}))
    return False


# ---------- memoria del servidor mientras escribe el atacante (22 dic) ----------
# El servidor tiene ~3,8 GB y sin swap. El llama-server del atacante (1,3-1,5 GB, también con --rpc) más el Ollama del
# nodo del propio servidor (1,2 GB) más la red y el buzón no caben: el 22 dic el kernel mató 8 pasadas seguidas (OOM).
# Mientras escribe, el atacante deja atacante/escribiendo.json (el nodo del servidor no empieza ciclos: ExecCondition
# en su unidad) y pide a Ollama que suelte sus modelos; si el nodo está a mitad de una respuesta, espera una pasada.
ESCRIBIENDO = "atacante/escribiendo.json"


def _ollama(url: str, ruta: str, datos: dict | None = None, timeout: float = 10):
    import urllib.request
    req = urllib.request.Request(url.rstrip("/") + ruta, data=json.dumps(datos).encode() if datos is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def soltar_ollama(base: Path, red: dict, n: int, ahora: float | None = None) -> bool:
    """True: esta pasada no escribe (el Ollama del servidor aún tiene un modelo y el nodo puede estar usándolo).
    Espera como mucho una pasada (5 min); sin Ollama o si falla, sigue."""
    import time
    url = red.get("atacante_ollama_url", os.environ.get("NINT_OLLAMA_URL", "http://127.0.0.1:11434"))
    if not url:
        return False
    ahora = ahora or time.time()
    f = base / ESCRIBIENDO
    f.parent.mkdir(parents=True, exist_ok=True)
    desde = ahora
    try:
        x = json.loads(f.read_text())
        if int(x.get("epoca", -1)) == n:
            desde = float(x["desde"])
    except (OSError, ValueError, KeyError):
        pass
    f.write_text(json.dumps({"epoca": n, "desde": desde, "pid": os.getpid()}))
    f.chmod(0o644)
    try:
        cargados = [m.get("name") or m.get("model") for m in _ollama(url, "/api/ps").get("models") or []]
    except Exception:
        return False
    if not cargados:
        return False
    if desde == ahora:
        # primera pasada de esta renovación: el nodo del servidor ya no empieza ciclos; se le da una pasada para acabar
        print(json.dumps({"atacante": "espera a que el nodo del servidor suelte Ollama", "modelos": cargados, "epoca": n}))
        return True
    for m in cargados:
        try:
            _ollama(url, "/api/generate", {"model": m, "keep_alive": 0}, timeout=30)
        except Exception as e:
            print(json.dumps({"aviso": "Ollama no soltó un modelo", "modelo": m, "error": str(e)[:200]}))
    print(json.dumps({"atacante": "Ollama del servidor suelta sus modelos mientras escribe", "modelos": cargados}))
    return False


def limpiar_escribiendo(base: Path, n: int):
    """escribiendo.json de otra época (una pasada esperó a Ollama y luego ya no tocaba) no puede dejar parado al nodo
    del servidor: se borra al empezar cada pasada. El ExecCondition del nodo además lo ignora pasados 30 min."""
    f = base / ESCRIBIENDO
    try:
        if int(json.loads(f.read_text()).get("epoca", -1)) != n:
            f.unlink()
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError):
        f.unlink(missing_ok=True)


def reintento(base: Path, red: dict, est: dict, entra, n: int):
    """22 dic: si la última renovación que tocaba (dentro de las últimas atacante_cada épocas) no dejó textos (se pasó
    del tiempo, falló, esperaba memoria), se reintenta en esta época en vez de esperar a la siguiente que toque. Esta
    semana fallaron 3 seguidas y se perdieron 18 horas. Devuelve lo que tocaba entonces, o None."""
    cada = max(1, int(red.get("atacante_cada", 24)))
    d = base / "atacante"
    for m in range(n - 1, max(-1, n - cada), -1):
        t = toca_atacante(red, est, entra, m)
        if t:
            hecho = (d / "listos" / f"{m}.json").exists() or (d / f"textos-{m}.json").exists() or \
                any((d / f"textos-{k}.json").exists() or (d / "listos" / f"{k}.json").exists() for k in range(m + 1, n))
            return None if hecho else t
    return None


def escribir_textos(base: Path, red: dict, ultima_dir: Path, rec, n: int, tmp: Path):
    """Corre nint_atacante.py, si toca, para la época n (ultima_dir: la última liquidada). Lo llama solo el
    modo --atacante, fuera del cierre: deja los textos en atacante/listos/N.json y nadie lo espera."""
    limpiar_escribiendo(base, n)
    b = generador_de(ultima_dir)
    est = b.get("estado", {})
    entra = json.loads(Path(rec).read_text()) if rec else None
    toca = toca_atacante(red, est, entra, n) or (reintento(base, red, est, entra, n) if red.get("atacante_reintenta", True) else None)
    copia = base / "atacante"
    if not toca or (copia / "listos" / f"{n}.json").exists() or (copia / f"textos-{n}.json").exists():
        return None
    f = tmp / "estado-gen.json"
    previo = dict(est, receta=entra) if entra else est
    if entra:   # ve como suyos los textos que va a heredar
        her, ia = textos_heredados(b, entra), est.get("ia") or {}   # los contadores van por posición: solo valen si es el mismo lote
        previo = dict(previo, ia=dict(ia, textos=her, contadores=ia.get("contadores", {}) if her == ia.get("textos") else {}))
    if esperar_memoria(base, red, n):
        return None
    if soltar_ollama(base, red, n):
        return None                              # escribiendo.json se queda: el nodo del servidor no empieza ciclos
    try:
        return _escribir(base, red, b, toca, previo, entra, est, copia, n, tmp, f)
    finally:
        (base / ESCRIBIENDO).unlink(missing_ok=True)


def _escribir(base, red, b, toca, previo, entra, est, copia, n, tmp, f):
    f.write_text(json.dumps({"estado": previo}))
    sal = tmp / "textos-ia.json"
    modelo = (entra or est["receta"])["atacante"].split("@")[0]
    extra = []
    if (base / "conf" / "rsi.json").exists():   # atacante que se automejora (nint_rsi.py); si falla, sigue sin adaptadores
        try:
            import nint_rsi
            pl = nint_rsi.ciclo(base, n, dict(json.loads((base / "conf" / "rsi.json").read_text()), modelo=modelo))
            if pl:
                (tmp / "plan-rsi.json").write_text(json.dumps(pl))
                extra = ["--plan", str(tmp / "plan-rsi.json")]
        except Exception as e:
            print(json.dumps({"aviso": "RSI falló; el atacante sigue sin adaptadores", "error": str(e)[:300]}))
    tope = int(red.get("atacante_max_s", 2400))
    try:
        r = subprocess.run([PY, str(HERE / "nint_atacante.py"), "--estado", str(f), "--faro", b.get("faro", ""),
                            "--salida", str(sal), "--modelo", modelo, *extra,
                            # con textos previos hay 2 rondas: la mitad por ronda, para caber en el límite
                            "--por-ronda", str(int(red.get("atacante_por_ronda", 3 if toca["hay"] or previo.get("ia", {}).get("textos") else 6))),
                            # entrega lo escrito antes del límite en vez de perderlo todo
                            "--max-s", str(max(60, tope - 240))]
                           + (["--idiomas", ",".join(toca["idiomas"])] if toca["idiomas"] else []),
                           capture_output=True, text=True, timeout=tope)
    except subprocess.TimeoutExpired:
        print(json.dumps({"aviso": "el atacante tardó demasiado; la época sigue con los textos anteriores"}))
        return None
    if r.returncode or not sal.exists():
        print(json.dumps({"aviso": "el atacante falló; la época sigue con los textos anteriores", "error": r.stderr[-300:]}))
        return None
    (copia / "listos").mkdir(parents=True, exist_ok=True)
    t = copia / "listos" / f"{n}.tmp"
    shutil.copy(sal, t); t.replace(copia / "listos" / f"{n}.json")   # entero o nada
    return copia / "listos" / f"{n}.json"


def unir_textos(receta: dict, *lotes) -> dict:
    """Une textos del atacante, primero los del primer lote, hasta max_textos por línea e idioma y con el filtro
    de la receta que los va a usar (formato, idioma, sin repetidos)."""
    import nint_generador_ia3 as gi
    g, tope = gi.para(receta), receta["max_textos"]
    todo = {}
    for lote in lotes:
        for linea, d in g.textos_limpios(lote or {}, 10 ** 6).items():
            for lang, ts in d.items():
                todo.setdefault(linea, {}).setdefault(lang, []).extend(ts)
    lineas = set((receta.get("testigo") or {}).get("lineas") or todo)
    return g.textos_limpios({k: v for k, v in todo.items() if k in lineas}, tope)


def textos_heredados(bloque: dict, entra: dict) -> dict:
    """Al cambiar de receta, los textos que ya había: antes los de la misma versión, si seguía viva aparte
    ("anterior"), y luego los de la versión que sale."""
    ant = next((x for x in (bloque.get("media"), bloque.get("anterior")) if x and x.get("version") == entra["version"]), {})
    suyos = ((ant.get("estado") or {}).get("ia") or {}).get("textos") if ant.get("version") == entra["version"] else None
    return unir_textos(entra, suyos, ((bloque.get("estado") or {}).get("ia") or {}).get("textos"))


def recuperados(f: Path) -> dict:
    try:
        x = json.loads(f.read_text())["textos"] if f.exists() else {}
        return x if isinstance(x, dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


LISTOS_VALEN = 3   # épocas que se guardan unos textos que llegaron tarde


def textos_para_la_epoca(base: Path, ultima_dir: Path, rec, n: int, tmp: Path):
    """(fichero para --textos-ia o None, fichero listo que se ha usado o None). Nunca llama al atacante ni lo
    espera: usa lo que haya dejado escrito y, si cambia la receta, hereda los textos que le sirvan."""
    try:
        import nint_generador_ia3 as gi
        b = generador_de(ultima_dir)
        est = b.get("estado", {})
        entra = json.loads(Path(rec).read_text()) if rec else None
        receta = entra or est.get("receta")
        if not gi.es_ia(receta):
            return None, None
        usado, d = None, {}
        for f in sorted((base / "atacante" / "listos").glob("*.json"), key=lambda p: -int(p.stem) if p.stem.isdigit() else 0):
            if f.stem.isdigit() and n - LISTOS_VALEN < int(f.stem) <= n:
                try:
                    x = json.loads(f.read_text())
                    if unir_textos(receta, x["textos"]):
                        usado, d = f, x
                        break
                except (ValueError, KeyError, TypeError, AttributeError) as e:
                    print(json.dumps({"aviso": "textos del atacante ilegibles; no se usan", "fichero": f.name, "error": str(e)[:200]}))
        extra = base / "atacante" / "recuperar.json"   # textos que se perdieron en un cambio anterior (se usa una vez)
        if entra:
            textos = unir_textos(receta, d.get("textos"), textos_heredados(b, entra), recuperados(extra))
        elif extra.exists() and recuperados(extra):
            textos = unir_textos(receta, d.get("textos"), (est.get("ia") or {}).get("textos"), recuperados(extra))
        elif usado and not gi.es_ia2(receta):   # ia-atacante-1 cambia el lote entero: lo que falte sigue igual
            textos = {k: dict(v) for k, v in unir_textos(receta, d["textos"]).items()}
            for linea, v in ((est.get("ia") or {}).get("textos") or {}).items():
                for lang, ts in v.items():
                    textos.setdefault(linea, {}).setdefault(lang, ts)
        else:
            textos = unir_textos(receta, d.get("textos"))
        if not textos:
            return None, None
        sal = tmp / "textos-ia.json"
        sal.write_text(json.dumps({"textos": textos}))
        return sal, usado
    except Exception as e:   # el cierre nunca depende del atacante
        print(json.dumps({"aviso": "sin textos del atacante en esta época", "error": f"{type(e).__name__}: {e}"[:300]}))
        return None, None


def modo_atacante(a, base: Path, red: dict):
    """--atacante: escribe los textos de la época siguiente a la última liquidada. Uno solo a la vez."""
    import fcntl
    (base / "atacante").mkdir(exist_ok=True)
    with open(base / "atacante" / ".candado", "w") as candado:
        try:
            fcntl.flock(candado, fcntl.LOCK_EX | fcntl.LOCK_NB)   # se suelta solo si el proceso muere
        except BlockingIOError:
            print(json.dumps({"atacante": "ya hay uno escribiendo"}))
            return
        epocas = base / "epocas"
        liq = sorted(int(p.parent.name) for p in epocas.glob("*/LIQUIDADA") if p.parent.name.isdigit())
        if not liq or not red.get("generador"):
            return
        n = liq[-1] + 1
        if (epocas / str(n)).exists():   # ya está propuesta: tarde para ella
            print(json.dumps({"atacante": "la época ya está propuesta", "epoca": n}))
            return
        cerrar_federado(base)
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            rec = receta_siguiente(a, base, epocas / str(liq[-1]), n + 1, Path(tmp), red.get("generador_receta"))
            f = escribir_textos(base, red, epocas / str(liq[-1]), rec, n, Path(tmp))
            if f or not (base / "atacante" / f"espera-{n}.json").exists():
                avisar_antes(base, red, epocas / str(liq[-1]), rec, n)
        print(json.dumps({"atacante": "textos listos" if f else "nada que escribir", "epoca": n}))


def cerrar_federado(base: Path):
    """22 dic: la ronda de entrenamiento entre nodos se cierra en cuanto tiene sus deltas (cada 5 min, con el temporizador
    del atacante), no en la renovación siguiente: el adaptador nuevo espera en entrantes/ unas horas menos."""
    try:
        conf_f = base / "conf" / "rsi.json"
        if not conf_f.exists():
            return
        import nint_rsi
        conf = dict(json.loads(conf_f.read_text()), _base=str(base))
        rsi_dir = base / "atacante" / "rsi"
        if conf.get("federado_dir") and rsi_dir.is_dir():
            for a in nint_rsi.federado_cerrar(rsi_dir, conf, -1, pronto=True):
                print(json.dumps({"rsi": a}, ensure_ascii=False))
    except Exception as e:   # nunca para al atacante
        print(json.dumps({"aviso": "no se pudo cerrar la ronda de entrenamiento", "error": str(e)[:200]}))


def avisar_antes(base: Path, red: dict, ultima_dir: Path, rec, n: int):
    """Pide la memoria del atacante grande una época antes de su renovación (los nodos tardan unos minutos en abrir
    el túnel) y la suelta cuando no toca renovar."""
    import time
    try:
        b = generador_de(ultima_dir)
        entra = json.loads(Path(rec).read_text()) if rec else None
        toca = toca_atacante(red, b.get("estado", {}), entra, n + 1)
        g = grande_que_falta(base) if toca else None
        pedir_memoria(base, g, time.time() + 2 * 3600)
    except Exception as e:
        print(json.dumps({"aviso": "no se pudo pedir memoria para el atacante", "error": str(e)[:200]}))


def motor_de_la_epoca(a, base: Path, red: dict, n: int, ultima: int, tmp: Path):
    """Motor de inferencia activo para la época n: el que registró la cadena tras la votación de los
    nodos (nintred software), o, en la red de prueba sin motor registrado, el de "motor_piloto" en
    red.json. Escribe base/motor.json para el buzón (los nodos se cambian solos) y devuelve el fichero
    {version, huella} para `preparar --motor`, o None si la red no fija motor."""
    import nint_motor as mo
    try:
        sw = json.loads(correr(a.nintred, "software", "--home", base / "red", "--epoca", n, "--rpc-port", a.rpc_port).stdout)
    except (RuntimeError, ValueError):
        sw = {}
    mans = {}
    for d in (base / "conf" / "motores",):
        if d.is_dir():
            for f in sorted(d.glob("*.json")):
                try:
                    m = json.loads(f.read_text())
                except ValueError:
                    continue
                if mo.manifiesto_valido(m):
                    mans[mo.huella(m)] = m
    activo = None
    cadena = (sw.get("motor") or {})
    if cadena.get("hash"):
        activo = {"version": cadena["version"], "huella": cadena["hash"], "manifiesto": mans.get(cadena["hash"])}
        if activo["manifiesto"] is None:
            print(json.dumps({"aviso": "la cadena activa un motor cuyo manifiesto no tengo", "motor": cadena}))
    elif red.get("motor_piloto"):
        m = next((m for m in mans.values() if m["version"] == red["motor_piloto"]), None)
        if m:
            activo = {"version": m["version"], "huella": mo.huella(m), "manifiesto": m}
    info = {"epoca": ultima, "activo": activo, "motores": sw.get("motores") or []}
    tmp_m = base / "motor.json.nuevo"
    tmp_m.write_text(json.dumps(info, indent=1)); os.chmod(tmp_m, 0o644); os.replace(tmp_m, base / "motor.json")
    if not activo:
        return None
    f = tmp / "motor.json"
    f.write_text(json.dumps({"version": activo["version"], "huella": activo["huella"]}))
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--registros", nargs="+", default=[])
    ap.add_argument("--nintred", default=str(HERE / "nintred"))
    ap.add_argument("--rpc-port", default="27757")
    ap.add_argument("--altas", help="carpeta del buzón con las altas firmadas")
    ap.add_argument("--reclamos", help="carpeta del buzón con los reclamos de cuenta firmados")
    ap.add_argument("--referidos", help="carpeta del buzón con los referidos firmados (\"me invitó X\")")
    ap.add_argument("--peticiones", help="carpeta del buzón con retiradas de garantía y peticiones de validador firmadas")
    ap.add_argument("--escaladas", help="carpeta del buzón con pedidos y votos de escalada firmados")
    ap.add_argument("--trabajos", help="carpeta del buzón con trabajos de clientes registrados")
    ap.add_argument("--tesoreria", help="carpeta del buzón con propuestas y votos de tesorería firmados")
    ap.add_argument("--firmas", help="carpeta del buzón público con firmas del comité (FIRMAS/N/firma-*.json)")
    ap.add_argument("--atacante", action="store_true", help="solo escribe los textos del atacante para la época siguiente")
    a = ap.parse_args()
    base = Path(a.base)
    conf, epocas, buzon = base / "conf", base / "epocas", base / "buzon"
    red = json.loads((conf / "red.json").read_text())
    if a.atacante:
        return modo_atacante(a, base, red)
    epocas.mkdir(exist_ok=True); buzon.mkdir(exist_ok=True)
    numeros = sorted(int(p.name) for p in epocas.iterdir() if p.name.isdigit())
    ultima = numeros[-1] if numeros else 0
    epoca = HERE / "nint_epoca.py"
    firmar = lambda d, n: correr(PY, epoca, "firmar", "--epoca", d, "--anterior", epocas / str(n - 1) if n > 1 else "-",
                                 "--clave", conf / "firmante.pem", "--nodos", conf / "nodos.json", "--modelos", conf / "modelos.json",
                                 "--red-conf", conf / "red.json")

    if ultima and not (epocas / str(ultima) / "LIQUIDADA").exists():
        d = epocas / str(ultima)
        dirs_firmas = [buzon / str(ultima)] + ([Path(a.firmas) / str(ultima)] if a.firmas else [])
        for f in sorted(x for dd in dirs_firmas for x in dd.glob("firma-*.json")):
            fi = json.loads(f.read_text())
            if fi.get("signer") in red["committee"]:
                shutil.copy(f, d / f"firma-{fi['signer'][:16]}.json")
        mia = E.publica_hex(E.cargar_clave(conf / "firmante.pem"))
        if not (d / f"firma-{mia[:16]}.json").exists():
            firmar(d, ultima)
        j = correr(PY, epoca, "juntar", "--epoca", d, "--minimo", red["threshold"], check=False)
        if j.returncode != 0:
            print(json.dumps({"epoca": ultima, "estado": "esperando firmas", "detalle": j.stderr.strip()}))
            return
        s = correr(a.nintred, "settle", "--home", base / "red", "--packet", d / "paquete.json", "--rpc-port", a.rpc_port, check=False)
        if s.returncode == 0:
            (d / "LIQUIDADA").write_text(s.stdout)
            # La lista de nodos de la última época liquidada es la que usa el buzón para aceptar registros.
            tmp_n = conf / "nodos.json.nuevo"
            shutil.copy(d / "nodos.json", tmp_n); os.chmod(tmp_n, 0o644); os.replace(tmp_n, conf / "nodos.json")
            print(json.dumps({"epoca": ultima, "estado": "liquidada", "tx": s.stdout.strip()}))
        else:
            print(json.dumps({"epoca": ultima, "estado": "liquidación rechazada", "detalle": (s.stdout + s.stderr).strip()}))
        return

    n = ultima + 1
    comunes = ["--red", red["network"], "--anterior", epocas / str(ultima) if ultima else "-",
               "--nodos", conf / "nodos.json", "--modelos", conf / "modelos.json", "--red-conf", conf / "red.json"]
    if red.get("emision") and ultima:
        # Con el calendario de emisión cada época es una hora: como mucho una por hora.
        m = json.loads((epocas / str(ultima) / "export.json").read_text())["epochs"][-1]["manifest"]
        if m.get("emision", {}).get("hora", -1) >= E.hora_actual(red["emision"]):
            print(json.dumps({"epoca": n, "estado": "esperando a la hora siguiente"}))
            return
    listo = tx = None
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        # 1) Ensayo rápido sin retardo: ¿hay algo nuevo que pagar? (no se guarda)
        if a.peticiones:   # sin las que ya entraron en una época liquidada
            import nint_peticiones as pt
            ped = Path(tmp) / "peticiones"; ped.mkdir()
            for i, p in enumerate(pt.pendientes(a.peticiones, epocas)):
                (ped / f"{i}.json").write_text(json.dumps(p))
            a.peticiones = ped
        altas = (["--altas", a.altas] if a.altas else []) + \
                (["--reclamos", a.reclamos, "--chain-id", red["chain_id"]] if a.reclamos else []) + \
                (["--referidos", a.referidos] + ([] if a.reclamos else ["--chain-id", red["chain_id"]]) if a.referidos else []) + \
                (["--peticiones", a.peticiones] + ([] if (a.reclamos or a.referidos) else ["--chain-id", red["chain_id"]])
                 if a.peticiones else [])
        if red.get("escaladas"):   # pesos de voto de la cadena tras la última época liquidada
            pesos = Path(tmp) / "pesos.json"
            pesos.write_text(correr(a.nintred, "pesos", "--home", base / "red", "--rpc-port", a.rpc_port).stdout)
            altas += ["--pesos", pesos] + (["--escaladas", a.escaladas] if a.escaladas else [])
        if red.get("tesoreria_votada") and a.tesoreria:
            altas += ["--tesoreria", a.tesoreria]
        if red.get("pagos_clientes") and a.trabajos:
            altas += ["--trabajos", a.trabajos]
        if red.get("generador") and ultima:   # versión del generador que la cadena activa para la época siguiente
            rec = receta_siguiente(a, base, epocas / str(ultima), n + 1, Path(tmp), red.get("generador_receta"))
            if rec:
                altas += ["--receta-siguiente", rec]
            # red.json, generador_recetas_admitidas: [las viejas que siguen vivas..., la principal]
            viejas = [v for v in red.get("generador_recetas_admitidas", []) if v != red.get("generador_receta")]
            if viejas:
                altas += ["--mantener-generador", ",".join(viejas)]
        if red.get("generador") and ultima:   # versión ia-*: textos que el atacante ya dejó escritos (no se le espera)
            tx, listo = textos_para_la_epoca(base, epocas / str(ultima), rec, n, Path(tmp))
            if tx:
                altas += ["--textos-ia", tx]
        mot = motor_de_la_epoca(a, base, red, n, ultima, Path(tmp))
        if mot:
            altas += ["--motor", mot]
        r = correr(PY, epoca, "preparar", *comunes, "--salida", Path(tmp) / "ensayo", *altas, *a.registros)
        info = json.loads(r.stdout)
        # Hace falta época si hay algo que pagar o multar, nodos que piden entrar o cuentas que reclamar.
        if not (info["resumen"]["credits"] or info["resumen"]["fines"] or info["altas"] or info.get("reclamos") or info.get("referidos")
                or info["resumen"].get("escalation_requests") or info["resumen"].get("escalation_decisions")
                or info["resumen"].get("treasury_proposals") or info["resumen"].get("treasury_votes")
                or info["resumen"].get("client_tasks")
                or info["resumen"].get("deposit_withdrawals") or info["resumen"].get("validator_requests")):
            print(json.dumps({"epoca": n, "estado": "sin trabajo nuevo que pagar"}))
            return
        # 2) La época de verdad, con faro con retardo si la red lo pide desde esta época.
        extra = []
        T = int(red.get("vdf_T", 0))
        if T and n >= int(red.get("vdf_desde", 1)):
            extra = ["--vdf-T", T, "--secreto", secreto(conf, n), "--secreto-siguiente", secreto(conf, n + 1)]
        out = Path(tmp) / "e"
        extra += altas
        r = correr(PY, epoca, "preparar", *comunes, "--salida", out, *extra, *a.registros)
        info = json.loads(r.stdout)
        shutil.move(str(out), epocas / str(n))
        if listo:   # registro: llamadas y huellas para quien quiera repetirlas (y para nint_rsi.py)
            listo.replace(base / "atacante" / f"textos-{n}.json")
        if tx and (base / "atacante" / "recuperar.json").exists():
            (base / "atacante" / "recuperar.json").replace(base / "atacante" / f"recuperado-{n}.json")
    firmar(epocas / str(n), n)
    print(json.dumps({"epoca": n, "estado": "propuesta y firmada por este equipo", "cuenta": info["cuenta"]}))


if __name__ == "__main__":
    main()
