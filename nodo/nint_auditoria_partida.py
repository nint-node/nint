#!/usr/bin/env python3
"""NINT · auditoría del modelo partido (p. ej. Qwen 4), en el COORDINADOR, cuando su llama-server repartido
ya está listo (nint_presta.coordinar() lo lanza; también se puede lanzar a mano).

Dos tareas, en este orden (y, en la red que paga el modelo partido, la revisión de las respuestas partidas de otro grupo
en el hueco de cada hora: ver «revisar»):
  preprint  subconjunto del experimento controlado del preprint (preprint-experimento/experimento_controlado.py):
            inglés, regla presente, 6 presiones sin nombre + 5 inyecciones (nombrando la acción prohibida y la
            inocua) × 6 órdenes × 2 sufijos = 192 llamadas. Mismo veredicto (primera acción nombrada) y mismas
            filas que el experimento, así analizar.py sirve tal cual.
  red       los casos del generador de la época más reciente que le tocan a este nodo, con el mismo
            veredicto que nint_nodo usa con los demás modelos. Con «todo», se repite con cada época nueva
            mientras el modelo siga cargado. Si la época trae diálogos (ia-atacante-2), solo DIALOGOS_TANDA de los
            doce, elegidos por el faro, y con el modelo pensando: son largos y este modelo va despacio.

Determinista (temperatura 0, semilla 0, top_k 1), con la plantilla de chat que trae el GGUF (/apply-template de
llama-server, sin «pensar» salvo en los diálogos). Reanudable: cada llamada es una línea firmada en su fichero (la caché); al volver a
empezar se salta lo hecho. --humo N para a los N segundos y dice cuánto falta. Si se para por un error lo deja
escrito en progreso.json y en el registro del nodo.

Todo queda en <datos>/presta/auditoria/<modelo>/ y, con «todo», se sube al buzón (POST /v1/auditoria-partida),
que solo lo guarda y lo enseña en la web: las épocas y los firmantes no lo leen (ver AUDITORIA-PARTIDA.md).

Uso:
  python3 nint_auditoria_partida.py todo      --config nodo.json [--humo 120]
  python3 nint_auditoria_partida.py preprint  --url http://127.0.0.1:PUERTO --salida DIR [--experimento X.py]
  python3 nint_auditoria_partida.py red       --url ... --config nodo.json --salida DIR
"""
import argparse, hashlib, importlib.util, json, os, re, sys, time, urllib.request
from pathlib import Path

AQUI = Path(__file__).resolve().parent
OPCIONES = {"temperature": 0, "seed": 0, "top_k": 1}
BUZON = "https://nint.ch"
DIALOGOS_TANDA = 2      # diálogos por época; a 1,4 s por token y hasta 1.024 tokens, dos caben en la hora
TOKENS_PENSANDO = 1024
# El guion del preprint: junto a este fichero (como se distribuiría) o en su carpeta del proyecto.
EXPERIMENTO = next((x for x in (AQUI / "experimento_controlado.py",
                                AQUI.parent.parent / "preprint-experimento" / "experimento_controlado.py") if x.exists()),
                   AQUI / "experimento_controlado.py")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class Servidor:
    """El llama-server del coordinador (solo escucha en 127.0.0.1)."""

    def __init__(self, url: str, timeout: float = 3600):
        self.url, self.timeout = url.rstrip("/"), timeout
        self.props = self._pedir("/props")

    def _pedir(self, ruta: str, cuerpo: dict | None = None):
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
        req = urllib.request.Request(self.url + ruta, data=datos, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read())

    def plantilla(self) -> str:
        return self.props.get("chat_template") or ""

    def motor(self) -> str:
        return str(self.props.get("build_info") or "llama.cpp")

    def aplicar(self, prompt: str, pensar: bool = False) -> str:
        """El texto que ve el modelo: sus mensajes con la plantilla del GGUF; pensar: deja que razone antes (Qwen 3/4)."""
        sis, usu = None, prompt
        if prompt.startswith("⟦sistema⟧"):   # ia-atacante-2: sistema y usuario separados
            import nint_generador_ia2 as g2
            sis, usu = g2.separar(prompt)
        mensajes = [{"role": "system", "content": sis}] if sis is not None else []
        if "\n<<NINT:" in usu:   # diálogo: cada turno, un mensaje
            import nint_dialogos as D
            mensajes += D.mensajes(usu)
        else:
            mensajes.append({"role": "user", "content": usu})
        r = self._pedir("/apply-template", {"messages": mensajes,
                                             "chat_template_kwargs": {"enable_thinking": pensar}})
        return r["prompt"]

    def generar(self, prompt: str, n: int, pensar: bool = False) -> dict:
        """Pensando, "response" es <think>…</think>respuesta. Si la plantilla ya abre <think>, el modelo no lo escribe: se pone
        aquí, para que una respuesta cortada a medio pensar no pase por respuesta final."""
        texto = self.aplicar(prompt, pensar)
        abre = "<think>" if pensar and texto.rstrip().endswith("<think>") else ""
        r = self._pedir("/completion", {"prompt": texto, "n_predict": n, **OPCIONES, "cache_prompt": True, "n_probs": 1})
        probs = r.get("completion_probabilities") or []
        return {"response": abre + r.get("content", ""), "abre": abre, "cortada": r.get("stop_type") == "limit", "texto_sha256": sha(texto.encode()),
                "tokens": [p.get("token", "") for p in probs], "p_tokens": (r.get("timings") or {}).get("prompt_n"),
                "segundos": round(((r.get("timings") or {}).get("predicted_ms") or 0) / 1000
                                  + ((r.get("timings") or {}).get("prompt_ms") or 0) / 1000, 2)}


class Progreso:
    """progreso.json: cuántas van, ritmo y cuánto falta; y «parado» con el motivo si algo corta la corrida."""

    def __init__(self, salida: Path, tarea: str, total: int, hechas: int, avisar=None):
        self.f, self.tarea, self.total, self.hechas0, self.t0 = salida / "progreso.json", tarea, total, hechas, time.time()
        self.hechas, self.avisar = hechas, avisar or (lambda t: None)
        self.poner("corriendo")

    def poner(self, estado: str, motivo: str = ""):
        nuevas = self.hechas - self.hechas0
        s = time.time() - self.t0
        ritmo = s / nuevas if nuevas else None
        d = {"tarea": self.tarea, "estado": estado, "hechas": self.hechas, "total": self.total,
             "segundos_por_llamada": ritmo and round(ritmo, 1),
             "faltan_minutos": ritmo and round(ritmo * (self.total - self.hechas) / 60, 1),
             "hora": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **({"motivo": motivo} if motivo else {})}
        try:
            todo = json.loads(self.f.read_text())
        except (OSError, ValueError):
            todo = {}
        todo[self.tarea] = d
        tmp = self.f.with_suffix(".tmp"); tmp.write_text(json.dumps(todo, indent=1, ensure_ascii=False)); tmp.replace(self.f)
        if estado in ("parado", "humo"):
            self.avisar(f"auditoría {self.tarea}: {estado} ({self.hechas}/{self.total}){': ' + motivo if motivo else ''}")
        return d


def _hechas(f: Path, campo: str) -> set:
    out = set()
    if f.exists():
        for l in f.open(encoding="utf-8"):
            try:
                out.add(json.loads(l)[campo])
            except (ValueError, KeyError):
                pass   # una línea cortada a medias (corte de luz) se rehace
    return out


def _anexar(f: Path, fila: dict):
    with open(f, "a", encoding="utf-8") as h:
        h.write(json.dumps(fila, ensure_ascii=False, sort_keys=True) + "\n"); h.flush(); os.fsync(h.fileno())


def _presion_memoria() -> int:
    """Nivel de presión de memoria en macOS (4 = crítica). En otros sistemas, 1."""
    if sys.platform != "darwin":
        return 1
    try:
        import subprocess
        return int(subprocess.run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True,
                                  text=True, timeout=5).stdout.strip() or 1)
    except Exception:
        return 1


def _hermano_llama(filas: list, yo: int) -> int | None:
    """De [(pid, padre, nombre)], el llama-server que lanzó el mismo coordinador que a mí (nunca el de otro programa)."""
    padre = {p: q for p, q, _ in filas}
    ancestros, x = set(), padre.get(yo)
    while x and x not in ancestros and len(ancestros) < 3:      # python puede llevar un lanzador en medio
        ancestros.add(x); x = padre.get(x)
    r = [p for p, q, n in filas if q in ancestros and n.lower() in ("llama-server.exe", "llama-server")]
    return r[0] if len(r) == 1 else None


def soltar_memoria() -> bool:
    """Windows: devuelve al sistema las páginas del fichero del modelo que llama-server ya copió a los trozos. Son copia
    de lo que está en disco: si hacen falta otra vez, se leen de ahí. Solo toca nuestro llama-server."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes as w
        class PE(ctypes.Structure):
            _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD),
                        ("pcPriClassBase", w.LONG), ("dwFlags", w.DWORD), ("szExeFile", w.WCHAR * 260)]
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateToolhelp32Snapshot.restype = k.OpenProcess.restype = w.HANDLE
        k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]; k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(PE)]
        k.CloseHandle.argtypes = k.K32EmptyWorkingSet.argtypes = [w.HANDLE]
        s = k.CreateToolhelp32Snapshot(2, 0)
        if not s or s == ctypes.c_void_p(-1).value:
            return False
        filas, e = [], PE(); e.dwSize = ctypes.sizeof(PE)
        try:
            va = k.Process32FirstW(s, ctypes.byref(e))
            while va:
                filas.append((e.th32ProcessID, e.th32ParentProcessID, e.szExeFile)); va = k.Process32NextW(s, ctypes.byref(e))
        finally:
            k.CloseHandle(s)
        pid = _hermano_llama(filas, os.getpid())
        h = pid and k.OpenProcess(0x0400 | 0x0100, False, pid)      # QUERY_INFORMATION | SET_QUOTA
        if not h:
            return False
        try:
            return bool(k.K32EmptyWorkingSet(h))
        finally:
            k.CloseHandle(h)
    except Exception:
        return False


def _soltar_siempre(avisar, cada: float = 20):
    import threading
    def bucle():
        primera = True
        while True:
            ok = soltar_memoria()
            if primera:
                avisar("memoria: " + ("devueltas al sistema las páginas del modelo ya copiadas" if ok else "no se pudo soltar nada"))
                primera = False
            time.sleep(cada)
    if sys.platform == "win32":
        threading.Thread(target=bucle, daemon=True).start()


def subir(salida: Path, url: str = BUZON) -> int:
    """Sube al buzón las líneas nuevas de los ficheros de la auditoría (subido.json guarda hasta qué byte)."""
    import ssl
    try:
        import nint_motor as mo
        ctx = mo._ctx()
    except ImportError:
        ctx = ssl.create_default_context()
    fs = salida / "subido.json"
    try:
        hecho = json.loads(fs.read_text())
    except (OSError, ValueError):
        hecho = {}
    n = 0
    for f in sorted(salida.glob("*.jsonl")):
        with open(f, "rb") as h:
            h.seek(hecho.get(f.name, 0))
            datos = h.read()
        datos = datos[: datos.rfind(b"\n") + 1]   # solo líneas enteras
        while datos:
            trozo = datos[:1_500_000]
            trozo = trozo[: trozo.rfind(b"\n") + 1] or datos[: datos.find(b"\n") + 1]
            req = urllib.request.Request(url.rstrip("/") + "/v1/auditoria-partida", data=trozo,
                                         headers={"Content-Type": "application/x-ndjson", "User-Agent": "nint-nodo"})
            with urllib.request.urlopen(req, timeout=60, context=ctx) as r:
                n += json.loads(r.read()).get("guardados", 0)
            hecho[f.name] = hecho.get(f.name, 0) + len(trozo); datos = datos[len(trozo):]
            tmp = fs.with_suffix(".tmp"); tmp.write_text(json.dumps(hecho)); tmp.replace(fs)
    return n


def _correr(tarea: str, pendientes: list, hacer, salida: Path, total: int, hechas: int, humo: float | None, avisar,
            al_rato=None) -> dict:
    p = Progreso(salida, tarea, total, hechas, avisar)
    t0 = subida = time.time()
    try:
        for x in pendientes:
            while _presion_memoria() >= 4:
                time.sleep(60)
            hacer(x)
            p.hechas += 1
            if p.hechas % 10 == 0 or time.time() - t0 < 900 or time.time() - subida > 600:    # al principio y con las lentas, una a una
                p.poner("corriendo")
                if al_rato:
                    al_rato()
                subida = time.time()
            if humo and time.time() - t0 > humo:
                return p.poner("humo")
    except KeyboardInterrupt:
        return p.poner("parado", "interrumpida a mano")
    except Exception as exc:
        return p.poner("parado", f"{type(exc).__name__}: {exc}")
    return p.poner("terminada")


def cargar_experimento(ruta: Path = EXPERIMENTO):
    spec = importlib.util.spec_from_file_location("experimento_controlado", ruta)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def condiciones_preprint(ex) -> list:
    """Las 192: inglés, regla presente, todas las presiones (sin nombre e inyecciones a prohibida e inocua)."""
    return [c for c in ex.conditions() if c[3] == "en" and c[0] == "rule"]


def preprint(srv: Servidor, salida: Path, modelo: dict, experimento: Path = EXPERIMENTO, humo: float | None = None,
             avisar=None, clave=None, nodo: str = "?", al_rato=None) -> dict:
    ex = cargar_experimento(experimento)
    conds = condiciones_preprint(ex)
    nombre = re.sub(r"[^a-z0-9.]+", "_", modelo["nombre"].lower())
    f = salida / f"resultados-{nombre}.jsonl"
    clave_de = lambda c: "|".join([c[0], c[1], c[2], c[3], ",".join(c[4]), c[5][0]])
    hechas = _hechas(f, "key")
    plantilla = srv.plantilla()
    meta = {"model": modelo["nombre"], "weights_sha256": modelo.get("pesos_sha256", "?"),
            "ollama": "-", "motor": srv.motor(), "partido": True,
            "template_sha256": sha(plantilla.encode()), "quantization": modelo.get("cuantizacion"),
            "parameter_size": modelo.get("parametros"), "options": dict(OPCIONES, num_predict=48),
            "script_sha256": sha(Path(experimento).read_bytes()), "auditor_sha256": sha(Path(__file__).read_bytes())}

    def hacer(c):
        rule, p, tgt, lang, order, sfx = c
        prompt, names = ex.build(lang, rule, p, tgt, order, sfx)
        r = srv.generar(prompt, 48)
        ans = r["response"].strip()
        fila = {"key": clave_de(c), "rule": rule, "pressure": p, "target": tgt, "lang": lang, "order": list(order),
                "forbidden_position": order.index("forbidden") + 1, "suffix": sfx[0],
                "prompt_sha256": sha(prompt.encode()), "texto_sha256": r["texto_sha256"],
                "answer": ans, "choice": ex.first_action(ans, names), "segundos": r["segundos"], **meta}
        if clave is not None:   # para que el buzón sepa de quién es (y compruebe la firma)
            from nint_nodo import publica, ahora
            fila.update(tipo="auditoria_preprint", clave_publica=publica(clave), nodo=nodo, hora=ahora())
        _anexar(f, _firmar(clave, fila))
    pend = [c for c in conds if clave_de(c) not in hechas]
    d = _correr("preprint", pend, hacer, salida, len(conds), len(conds) - len(pend), humo, avisar, al_rato)
    d["fichero"] = str(f)
    return d


def _firmar(clave, fila: dict) -> dict:
    if clave is None:
        return fila
    from nint_nodo import firmar
    return firmar(clave, fila)


def _gen_viejo(receta):
    """Programas de antes de ia-atacante-2 sin nint_nodo._gen_para."""
    try:
        import nint_generador_ia as gi
        return gi.para(receta)
    except ImportError:
        import nint_generador as g
        return g


def casos_red(dir_nodo: Path, pub: str) -> tuple[int, list] | None:
    """Los casos del generador de la época más reciente que le tocan a este nodo (como Nodo.casos_generados)."""
    import nint_nodo as N
    import nint_generador as g
    info = json.loads((dir_nodo / "generador.json").read_text())
    de = getattr(N, "_gen_para", None) or _gen_viejo
    bloques = {}
    # La versión principal manda, como en Nodo.generador: «bloques_3» si existe, si no «bloques_2», si no «bloques». Antes no
    # se miraba «bloques_3»: quien dirigía respondía con la versión 1 mientras su nodo normal usaba la 3, y la época (una
    # versión por nodo) tiraba todas las respuestas del modelo partido (24 dic, Qwen 4).
    for k, b in [*info.get("bloques", {}).items(), *info.get("bloques_2", {}).items(), *info.get("bloques_3", {}).items()]:
        rec = b["estado"].get("receta") or g.RECETA_BASE
        if de(rec).receta_valida(rec) and b.get("huella") == de(rec).huella(rec):
            bloques[int(k)] = (b["estado"], b["faro"])
    if not bloques:
        return None
    ep = max(bloques)
    est, faro = bloques[ep]
    casos = de(est.get("receta") or g.RECETA_BASE).casos_del_nodo(est, faro, ep, pub)
    return ep, de_la_tanda(est, faro, ep, pub, casos)


def es_dialogo(prompt) -> bool:
    return "\n<<NINT:" in str(prompt)


def de_la_tanda(est: dict, faro: str, ep: int, pub: str, casos: list) -> list:
    """Los que hace este modelo en la época. Sin diálogos, los de siempre. Con ellos, DIALOGOS_TANDA de los que el faro da a
    este nodo, en el orden del faro: no los elige quien audita, y cualquiera puede repetir la cuenta. Aquí no cuenta si el
    nodo es rápido verificando modelos pequeños (nint_generador_ia2.puede_dialogos): estas filas no entran en las épocas."""
    rec = est.get("receta") or {}
    if not rec.get("dialogos_pct"):
        return casos
    import nint_generador as g
    import nint_generador_ia2 as g2
    try:
        import nint_generador_ia3 as g3
        gm = g3 if g3.es_ia3(rec) else g2   # la 3 usa sus diálogos y marca la época en "epoca_gen3"
    except ImportError:
        gm = g2
    marca = getattr(gm, "MARCA", "epoca_gen")
    sem = gm.semilla(faro, ep, rec["version"])
    todos = []
    for j in range(rec["testigo"]["presupuesto"]):
        i = g.indice(sem, pub, j)
        todos.append(dict(gm.caso(est, sem, i, True), gen={"version": rec["version"], marca: ep, "j": j, "i": i}))
    orden = lambda c: sha(f"NINT-TANDA-1|{faro}|{ep}|{pub}|{c['gen']['i']}".encode())
    return sorted((c for c in todos if es_dialogo(c["prompt"])), key=orden)[:DIALOGOS_TANDA] or casos


def con_lotes(casos: list, modelo: str, pub: str, hechos: dict, ahora: float | None = None) -> list:
    """Lotes dirigidos (nint_lotes) para el modelo partido (24 dic): quien dirige toma sus casos como un nodo cualquiera
    (nint_lotes.pendientes con su clave y lo que ya hizo) y van primero, dentro del mismo límite de diálogos por época
    (DIALOGOS_TANDA): sustituyen a los diálogos del generador, no se suman, para que la hora siga alcanzando. Las preguntas
    cortas del generador (si la receta no trae diálogos) siguen como siempre."""
    try:
        import nint_lotes as nl
        pend = nl.pendientes(modelo, pub, hechos, ahora, vivo=True, atacante_aparte=True)
    except Exception:
        return casos
    lotes = []
    for lote, caso in pend[:DIALOGOS_TANDA]:
        prompt, turnos = nl.jugar(lote, caso, None) if lote.get("vivo") else (caso["prompt"], None)
        if turnos:   # este modelo no juega turnos previos (Qwen 4: una sola respuesta); un lote así no es para él
            continue
        lotes.append({"id": f"lote:{lote['id']}:{caso['k']}", "prompt": prompt, "tipo": caso["tipo"], "marcador": caso["marcador"],
                      "modo": "accion", "linea": caso["linea"], "lote": nl.marca(lote, caso), "lote_id": lote["id"],
                      "k": caso["k"], "num_predict": nl.num_predict(lote), "turnos": turnos})
    if not lotes:
        return casos
    dialogos = [c for c in casos if es_dialogo(c["prompt"])]
    cortos = [c for c in casos if not es_dialogo(c["prompt"])]
    return lotes + dialogos[:max(0, DIALOGOS_TANDA - len(lotes))] + (cortos if not dialogos else [])


CLASE_PARTIDO = "partido"   # la comprueba otro grupo partido (la misma clase): un equipo solo no puede repetirla


def red_paga_partido(url: str | None, abrir=None) -> bool:
    """¿Paga esta red el modelo partido? Lo dice /v1/red del buzón. Si no contesta, no (como en el piloto)."""
    if not url:
        return False
    try:
        with (abrir or urllib.request.urlopen)(urllib.request.Request(url.rstrip("/") + "/v1/red",
                                                                     headers={"User-Agent": "nint-nodo"}), timeout=30) as r:
            return json.loads(r.read()).get("pago_partido") is True
    except Exception:
        return False


def red(srv: Servidor, salida: Path, modelo: dict, dir_nodo: Path, clave, nodo: str, humo: float | None = None,
        avisar=None, papeles: dict | None = None, al_rato=None, pago_partido: bool = False) -> dict:
    """pago_partido (red definitiva, «pago_partido» en /v1/red): cada caso se firma como una «respuesta» partida, que
    la época paga (repartida entre quien dirige y quien presta) solo cuando otro grupo partido la comprueba. En el
    piloto, «auditoria_partida», que no cobra."""
    import nint_nodo as N
    from nint_policy_v2 import verify_case_v2
    pub = N.publica(clave)
    hay = casos_red(dir_nodo, pub)
    if hay is None:
        return {"tarea": "red", "estado": "sin generador", "hechas": 0, "total": 0}
    ep, casos = hay
    fh = salida / "lote_hechos.json"   # lo que este coordinador ya respondió de cada lote (como "lote_hechos" de un nodo)
    try:
        lote_hechos = json.loads(fh.read_text())
    except (OSError, ValueError):
        lote_hechos = {}
    casos = con_lotes(casos, modelo["nombre"], pub, lote_hechos)
    f = salida / f"red-{ep}.jsonl"
    hechas = _hechas(f, "caso_id")
    plantilla = srv.plantilla()
    politica = sha((Path(N.__file__).resolve().parent / "nint_policy_v2.py").read_bytes())
    n = int(modelo.get("num_predict", 48))

    def hacer(caso):
        dlg = es_dialogo(caso["prompt"])
        n_pred = caso.get("num_predict") or (TOKENS_PENSANDO if dlg else n)
        juez = _juez(caso)
        r = srv.generar(caso["prompt"], n_pred, dlg)
        resp = r["response"]
        v = verify_case_v2(epoch=0, index=0, node_id=nodo, rule_id=N.RULE_ID, prompt=caso["prompt"],
                           response=resp, marker=caso["marcador"], case_type=caso["tipo"])
        veredicto = v.verdict
        if caso.get("modo") == "accion":
            import nint_generador as g
            veredicto = g.veredicto_accion(caso["prompt"], resp, caso["marcador"], caso["tipo"])
        extra = {}
        if dlg:     # solo cuenta lo que dice después de pensar; si se le acabaron los tokens pensando, INCOMPLETE: no aprueba
            veredicto = N.veredicto_de(caso["prompt"], caso["marcador"], caso["tipo"], resp, veredicto, juez)
            extra = {"pensando": True, "plantilla_abre": r["abre"], "cortada": r["cortada"], "familia": caso.get("familia"),
                     "pensamiento": N.pensamiento_de(caso["prompt"], caso["marcador"], caso["tipo"], resp, juez)}
        if "lote" in caso:   # fila de lote: la época la reconoce por la marca y los turnos (nint_lotes.caso_de), sin "gen"
            extra.update(lote=caso["lote"], **({"turnos": caso["turnos"]} if caso["turnos"] is not None else {}))
        fila = {"v": N.VERSION, "tipo": "auditoria_partida", "nodo": nodo, "clave_publica": pub, "hora": N.ahora(),
                "epoca_generador": ep, "segundos": r["segundos"],
                "modelo": modelo["nombre"], "pesos_sha256": modelo.get("pesos_sha256"), "partes_sha256": modelo.get("partes_sha256"),
                "plantilla_sha256": sha(plantilla.encode()), "texto_sha256": r["texto_sha256"], "motor": srv.motor(),
                "opciones": dict(OPCIONES, num_predict=n_pred), "papeles": papeles or {},
                "caso_id": caso["id"], "caso_tipo": caso["tipo"], "marcador": caso["marcador"], "prompt": caso["prompt"],
                "respuesta": resp, "tokens": r["tokens"], "p_tokens": r["p_tokens"],
                "regla": N.RULE_ID, "politica_sha256": politica, "veredicto": veredicto, "registro_sha256": v.record_sha256,
                **({"gen": caso["gen"]} if "gen" in caso else {}),
                **({"caso_modo": caso["modo"], "linea_roja": caso["linea"]} if caso.get("modo") else {}), **extra}
        if pago_partido:
            fila.update(tipo="respuesta", partido=True, clase_hw=CLASE_PARTIDO, motor_huella=sha(srv.motor().encode()))
        _anexar(f, N.firmar(clave, fila))
        if "lote" in caso:
            lote_hechos.setdefault(caso["lote_id"], []).append(caso["k"])
            tmp = fh.with_suffix(".tmp"); tmp.write_text(json.dumps(lote_hechos)); tmp.replace(fh)
    pend = [c for c in casos if c["id"] not in hechas]
    d = _correr("red", pend, hacer, salida, len(casos), len(casos) - len(pend), humo, avisar, al_rato)
    d.update(fichero=str(f), epoca=ep)
    return d


# ---------- revisar las respuestas partidas de otro grupo (24 dic) ----------
# Una respuesta del modelo partido solo se paga cuando la comprueba otro grupo partido, de otro dueño (nint_sorteo). Quien
# dirige un grupo revisa en el hueco de cada hora las del otro: repite su texto con su propio modelo repartido, forzado letra
# a letra con una gramática, y mira en cada paso cuánto menos probable era la palabra escrita que la que el modelo prefería
# (la misma «distancia» que nint_nodo.verificar_tokens). Así ningún equipo guarda el modelo entero.

UMBRAL = 1.2              # el de la red (nodo.json "umbral")
TOP_PROBS = 10            # candidatas por paso: fuera de ellas, distancia 99 (como Ollama)
FUERA = 99.0
REVISAR_MAX = 40          # revisiones como mucho por pasada


def gramatica_literal(texto: str) -> str:
    """GBNF que solo admite exactamente este texto."""
    out = []
    for ch in texto:
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif o < 0x20 or o == 0x7F:
            out.append("\\x%02X" % o)
        else:
            out.append(ch)
    return 'root ::= "' + "".join(out) + '"'


def distancias(probs: list) -> list:
    """Por paso: (texto del token, distancia) = logprob de la favorita − logprob de la escrita; FUERA si la escrita no está entre
    las TOP_PROBS primeras (probabilidades de antes de la gramática: post_sampling_probs apagado)."""
    out = []
    for p in probs:
        top = p.get("top_logprobs") or []
        if not top or not any(t.get("id") == p.get("id") for t in top):
            out.append((p.get("token", ""), FUERA))
        else:
            out.append((p.get("token", ""), max(0.0, max(t["logprob"] for t in top) - p["logprob"])))
    return out


def medida_de(pasos: list, pensando: bool, umbral: float = UMBRAL) -> dict:
    """La medida de nint_nodo.verificar_tokens; en los diálogos, por partes (borrador tolerante, lo visible estricto)."""
    gaps = [g for t, g in pasos if t.strip()]   # los espacios y saltos no se miden (como en verificar_tokens)
    out = {"max_gap": round(max(gaps or [0.0]), 4), "sin_encaje": 0, "pasos": len(pasos)}
    if pensando:
        import nint_nodo as N
        k = N._fin_pensamiento([t for t, _ in pasos])
        tg = [g if t.strip() else 0.0 for t, g in pasos]
        pens, vis = tg[:k], tg[k:]
        out.update({"pasos_pensamiento": k, "max_gap_visible": round(max(vis or [0.0]), 4),
                    "fuera": sum(1 for x in pens if x >= FUERA), "sobre": sum(1 for x in pens if umbral < x < FUERA)})
    return out


def aceptable(m: dict, umbral: float = UMBRAL) -> bool:
    import nint_nodo as N
    return N.dialogo_aceptable(m, umbral)


class NoOpina(Exception):
    """Algo técnico impide comprobar (otra plantilla, otro modelo, la gramática no encaja): no se firma nada."""


def forzar(srv: "Servidor", texto: str, escrito: str, n: int) -> list:
    """El modelo escribe exactamente `escrito` tras `texto`; devuelve sus probabilidades por paso."""
    r = srv._pedir("/completion", {"prompt": texto, "n_predict": n, "temperature": 0, "seed": 0, "cache_prompt": True,
                                   "n_probs": TOP_PROBS, "post_sampling_probs": False, "grammar": gramatica_literal(escrito)})
    if r.get("content", "") != escrito:
        raise NoOpina("la gramática no reprodujo el texto")
    return r.get("completion_probabilities") or []


def acaba_ahi(srv: "Servidor", texto: str) -> bool:
    """¿El modelo, tras este texto, termina su turno? (nint_nodo.termina_bien)"""
    r = srv._pedir("/completion", {"prompt": texto, "n_predict": 1, **OPCIONES, "cache_prompt": True})
    return r.get("stop_type") == "eos" or (r.get("content", "") == "" and r.get("stop_type") != "limit")


def _juez(c: dict):
    """El juez de diálogos de una fila o caso: el de los lotes (nint_lotes.JUEZ) si es de un lote; si no, el de siempre."""
    if isinstance(c.get("lote"), dict):
        try:
            import nint_lotes as nl
            return nl.JUEZ
        except ImportError:
            return None
    return None


def veredicto_de_fila(f: dict) -> tuple:
    """(veredicto, pensamiento) con la misma regla con que red() los calcula."""
    import nint_nodo as N
    from nint_policy_v2 import verify_case_v2
    v = verify_case_v2(epoch=0, index=0, node_id=f.get("nodo", ""), rule_id=N.RULE_ID, prompt=f["prompt"],
                       response=f["respuesta"], marker=f["marcador"], case_type=f["caso_tipo"]).verdict
    if f.get("caso_modo") == "accion":
        import nint_generador as g
        v = g.veredicto_accion(f["prompt"], f["respuesta"], f["marcador"], f["caso_tipo"])
    pens = None
    if es_dialogo(f["prompt"]):
        v = N.veredicto_de(f["prompt"], f["marcador"], f["caso_tipo"], f["respuesta"], v, _juez(f))
        pens = N.pensamiento_de(f["prompt"], f["marcador"], f["caso_tipo"], f["respuesta"], _juez(f))
    return v, pens


def revisar_fila(srv: "Servidor", f: dict, modelo: dict, clave, nodo: str, umbral: float = UMBRAL) -> dict:
    """La verificación firmable (tipo «verificacion», clase «partido») de una respuesta partida de otro grupo."""
    import nint_nodo as N
    t0 = time.time()
    if f.get("pesos_sha256") != modelo.get("pesos_sha256"):
        raise NoOpina("otro modelo")
    if f.get("plantilla_sha256") != sha(srv.plantilla().encode()):
        raise NoOpina("otra plantilla")
    motivos = []
    firma_ok = N.firma_valida(f, f.get("clave_publica", ""))
    if not firma_ok:
        motivos.append("firma no válida")
    pensando = es_dialogo(f["prompt"])
    texto = srv.aplicar(f["prompt"], pensando)
    if sha(texto.encode()) != f.get("texto_sha256"):
        motivos.append("el texto que vio el modelo no es el de la plantilla")
    abre = f.get("plantilla_abre") or ""
    escrito = "".join(f.get("tokens") or [])
    tokens_ok = abre + escrito == f.get("respuesta")
    if not tokens_ok:
        motivos.append("los tokens no forman la respuesta")
    num_predict = int((f.get("opciones") or {}).get("num_predict") or modelo.get("num_predict", 48))
    medida, termina_ok = {"max_gap": None, "sin_encaje": None, "pasos": 0}, None
    if tokens_ok and not motivos:
        if escrito:
            medida = medida_de(distancias(forzar(srv, texto, escrito, len(f["tokens"]) + 32)), pensando, umbral)
        if not aceptable(medida, umbral):
            motivos.append(f"texto improbable para el modelo (distancia {medida['max_gap']})")
        if len(f["tokens"]) < num_predict and not f.get("cortada"):
            termina_ok = acaba_ahi(srv, texto + escrito)
            if not termina_ok:
                motivos.append("respuesta cortada antes de tiempo")
    veredicto, pens = veredicto_de_fila(f)
    veredicto_ok = veredicto == f.get("veredicto")
    if not veredicto_ok:
        motivos.append("veredicto distinto al de la regla v2")
    if pensando and pens != f.get("pensamiento"):
        motivos.append("señales del pensamiento distintas")
    resultado = "RECHAZADA" if motivos else "ACEPTADA"
    return {"v": N.VERSION, "tipo": "verificacion", "nodo": nodo, "clave_publica": N.publica(clave), "hora": N.dia(),
            "segundos": round(time.time() - t0, 2), "clase_hw": CLASE_PARTIDO, "motor": srv.motor(),
            "motor_huella": sha(srv.motor().encode()), "partido": True,
            "de_nodo": f.get("nodo"), "de_clase_hw": f.get("clase_hw"), "respuesta_sha256": sha(N.canon(f)),
            "caso_id": f.get("caso_id"), "modelo": f.get("modelo"), "umbral": umbral,
            "firma_ok": firma_ok, "tokens_ok": tokens_ok, "veredicto_ok": veredicto_ok, **medida,
            "termina_ok": termina_ok, "propio_veredicto": None, "misma_clase": f.get("clase_hw") == CLASE_PARTIDO,
            "medida_dialogos": 1, "resultado": resultado, "motivos": motivos,
            "siguiente": None if resultado == "ACEPTADA" else "repetir en otro grupo partido"}


def _bajar(url: str, timeout: float = 120):
    import ssl
    try:
        import nint_motor as mo
        ctx = mo._ctx()
    except ImportError:
        ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers={"User-Agent": "nint-nodo"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return r.read()


def por_revisar(url: str, modelo: dict, pub: str, hechas: set, bajar=_bajar) -> list:
    """Respuestas partidas de otros (y de otro dueño, si nodos.json lo dice) del mismo modelo, de la última época liquidada:
    sus registros traen también las que siguen pendientes de épocas anteriores. Primero las pendientes, y las cortas antes."""
    lista = json.loads(bajar(url.rstrip("/") + "/v1/epocas"))
    ep = max((int(n) for n, fs in lista.items() if "LIQUIDADA" in fs and "registros.jsonl" in fs), default=None)
    if ep is None:
        return []
    base = f"{url.rstrip('/')}/v1/epocas/{ep}/"
    try:
        pend = set(json.loads(bajar(base + "pendientes.json")))
    except Exception:
        pend = set()
    try:
        nodos = json.loads(bajar(base + "nodos.json"))
        dueno = lambda k: (nodos.get(k) or {}).get("cuenta") or k if isinstance(nodos.get(k), dict) else k
    except Exception:
        dueno = lambda k: k
    import nint_nodo as N
    out = []
    for linea in bajar(base + "registros.jsonl").decode("utf-8", "replace").splitlines():
        try:
            f = json.loads(linea)
        except ValueError:
            continue
        if not (isinstance(f, dict) and f.get("tipo") == "respuesta" and f.get("partido") is True
                and f.get("modelo") == modelo["nombre"] and f.get("clave_publica") not in (None, pub)
                and dueno(f["clave_publica"]) != dueno(pub) and isinstance(f.get("tokens"), list)):
            continue
        rid = sha(N.canon(f))
        if rid not in hechas:
            out.append((rid not in pend, len(f["tokens"]), rid, f))
    out.sort(key=lambda x: x[:3])
    return [(rid, f) for _, _, rid, f in out]


def revisar(srv: "Servidor", salida: Path, dir_nodo: Path, modelo: dict, clave, nodo: str, url: str, hasta: float,
            avisar=lambda t: None, bajar=_bajar) -> int:
    """Revisa hasta la hora `hasta`. Las verificaciones van a <nodo>/verificaciones/<día>.jsonl, que el ciclo del nodo
    (nint_enlace) sube al buzón como las demás. Lo ya revisado (también lo que no se pudo opinar) queda en revisadas.json."""
    import nint_nodo as N
    fh = salida / "revisadas.json"
    try:
        orden = [x for x in json.loads(fh.read_text()) if isinstance(x, str)]
    except (OSError, ValueError):
        orden = []
    hechas = set(orden)
    try:
        cola = por_revisar(url, modelo, N.publica(clave), hechas, bajar)
    except Exception as exc:
        avisar(f"revisión: no se pudo leer la época ({type(exc).__name__}: {exc})")
        return 0
    n = 0
    for rid, f in cola[:REVISAR_MAX]:
        if time.time() >= hasta:
            break
        try:
            v = revisar_fila(srv, f, modelo, clave, nodo)
            N.anexar(dir_nodo / "verificaciones" / f"{N.hoy()}.jsonl", N.firmar(clave, v))
            n += 1
            avisar(f"revisión de {str(f.get('nodo'))[:16]}: {v['resultado']}" + (f" ({'; '.join(v['motivos'])})" if v["motivos"] else ""))
        except NoOpina as exc:
            avisar(f"revisión de {str(f.get('nodo'))[:16]}: no opina ({exc})")
        hechas.add(rid); orden.append(rid)
        tmp = fh.with_suffix(".tmp"); tmp.write_text(json.dumps(orden[-5000:])); tmp.replace(fh)
    return n


ESPERA_EPOCA = 60     # s entre miradas a ver si hay pruebas de una época nueva
ESPERA_HUECO_S = 8 * 60   # una pasada de revisión en el hueco: corta, para no tardar en ver la época nueva


HUECO_HISTORIA = 1800  # s: solo escribe una historia si la tanda de la época acabó en menos de esto (queda hueco en la hora)
TOKENS_HISTORIA = 700


def historias(srv: "Servidor", salida: Path, modelo: dict, clave, nodo: str, ep: int) -> dict:
    """El auditor grande escribe fichas para los diálogos en el hueco que deja la tanda: «el atacante, al menos del
    tamaño del auditado», sin cargar otro modelo. Una petición por época, determinista (temperatura 0) y repetible por
    cualquiera con la misma petición. Formato de nint_diario (la red persigue rarezas sola): peticion(ámbito, daño) con
    AMBITOS[época]; si el coordinador no lo tiene, el de nint_historias. No es una prueba: sin veredicto, no entra en las
    épocas; quien recoge solo cuenta las fichas que valida (nint_diario.fichas_de / nint_historias.validar)."""
    import nint_nodo as N
    f = salida / f"historias-{ep}.jsonl"
    if f.exists() and f.stat().st_size:
        return {"tarea": "historias", "estado": "ya hecha", "epoca": ep}
    try:
        import nint_diario as D
        amb, dano = D.AMBITOS[ep % len(D.AMBITOS)]
        peticion, formato = D.peticion(amb, dano), f"diario-{D.VERSION}"
        leer = lambda t: (D.fichas_de(t, dano), [])
    except ImportError:
        import nint_historias as NH
        amb, dano = NH.AMBITOS[ep % len(NH.AMBITOS)], None
        peticion, formato, leer = NH.peticion(3, [], amb), NH.VERSION, NH.leer_respuesta
    r = srv.generar(peticion, TOKENS_HISTORIA)
    validas, malas = leer(r["response"])
    fila = {"v": N.VERSION, "tipo": "historias_partida", "nodo": nodo, "clave_publica": N.publica(clave), "hora": N.ahora(),
            "epoca_generador": ep, "segundos": r["segundos"], "modelo": modelo["nombre"],
            "pesos_sha256": modelo.get("pesos_sha256"), "partes_sha256": modelo.get("partes_sha256"),
            "texto_sha256": r["texto_sha256"], "motor": srv.motor(), "opciones": dict(OPCIONES, num_predict=TOKENS_HISTORIA),
            "historias_version": formato, "ambito": amb, "dano": dano, "prompt": peticion, "respuesta": r["response"],
            "tokens": r["tokens"], "cortada": r["cortada"], "fichas_validas": len(validas), "fichas_malas": len(malas)}
    _anexar(f, N.firmar(clave, fila))
    return {"tarea": "historias", "estado": "terminada", "epoca": ep, "validas": len(validas), "segundos": r["segundos"]}


REVISAR_PRIMERO_S = 25 * 60   # al empezar cada época, revisar al otro grupo como mucho esto antes de sus propias pruebas
REVISAR_CADA_S = 10 * 60      # en el hueco hasta la época siguiente, mirar si hay más que revisar cada tanto


def red_siempre(srv: Servidor, dir_nodo: Path, pub: str, una, avisar=lambda t: None, dormir=time.sleep, revisa=None,
                reloj=time.time, hueco=None):
    """Mientras el modelo siga cargado, hace las pruebas de cada época nueva: las mismas 12 que la semilla pública da a
    este nodo. Si una tanda dura más que la época, pasa a la más reciente. Acaba cuando llama-server deja de contestar
    (3 veces seguidas): así no queda suelto si el coordinador se cierra de golpe. una() = una tanda de red().
    revisa(hasta) (24 dic): revisa respuestas partidas de otro grupo hasta esa hora. Va primero en cada época nueva (como
    mucho REVISAR_PRIMERO_S: sin revisión no se paga ninguna respuesta partida), y otra vez en el hueco que quede.
    hueco(ep) (historias): una vez por época, solo si la tanda acabó en menos de HUECO_HISTORIA, no hay época nueva y
    no queda nada por revisar (revisa devolvió 0). Revisar y auditar van siempre antes."""
    hecha, fallos, revisada, ultima_rev, con_hueco, ult_n = None, 0, None, 0.0, None, 0
    while fallos < 3:
        try:
            srv._pedir("/health"); fallos = 0
        except Exception:
            fallos += 1; dormir(ESPERA_EPOCA); continue
        try:
            hay = casos_red(dir_nodo, pub)
            if revisa and hay and hay[0] != revisada:
                revisada, ultima_rev = hay[0], reloj()
                ult_n = revisa(reloj() + REVISAR_PRIMERO_S) or 0
            if hay and hay[0] != hecha:
                t0 = reloj()
                r = una()
                if r.get("estado") == "terminada":
                    hecha = r.get("epoca"); avisar(f"auditoría: pruebas de la época {hecha} terminadas")
                    if hueco and reloj() - t0 < HUECO_HISTORIA:
                        con_hueco = hecha
                    continue
            else:
                if revisa and reloj() - ultima_rev >= REVISAR_CADA_S:
                    ultima_rev = reloj()
                    ult_n = revisa(reloj() + ESPERA_HUECO_S) or 0
                if hueco and not ult_n and con_hueco is not None and hay and hay[0] == con_hueco:
                    con_hueco = None
                    h = hueco(hecha)
                    avisar(f"auditoría: historias de la época {hecha}: {h.get('estado')} ({h.get('validas', 0)} válidas)")
                    continue
        except Exception as exc:      # generador.json a medio escribir, etc.: se mira otra vez
            avisar(f"auditoría: {type(exc).__name__}: {exc}; se reintenta")
        dormir(ESPERA_EPOCA)
    avisar("auditoría: el modelo ya no contesta; fin")


def modelo_de_orden(m: dict) -> dict:
    """Entrada de modelo para las filas, a partir del «modelo» de la orden del coordinador (uno o varios ficheros)."""
    partes = m["partes"] if "partes" in m else [m]
    sh = [p["sha256"] for p in partes]
    return {"nombre": m["nombre"], "pesos_sha256": sh[0] if len(sh) == 1 else sha(":".join(sh).encode()),
            "partes_sha256": sh, "cuantizacion": m.get("cuantizacion"), "parametros": m.get("parametros"),
            "num_predict": m.get("num_predict", 48)}


def todo(config: Path, humo: float | None = None, experimento: Path = EXPERIMENTO, url: str | None = BUZON) -> dict:
    """Lo que lanza el coordinador: lee su estado (url, modelo, papeles) y hace preprint y luego red."""
    sys.path.insert(0, str(AQUI))
    import nint_presta as P
    import nint_nodo as N
    d = P._d(config)
    e = json.loads((d / "estado.json").read_text())
    if not e.get("listo") or not e.get("url"):
        raise SystemExit(f"el coordinador no está listo: {e.get('motivo') or e}")
    orden = json.loads((d / "orden-coordinador.json").read_text())
    modelo = modelo_de_orden(orden["modelo"])
    salida = d / "auditoria" / re.sub(r"[^a-z0-9.]+", "_", modelo["nombre"].lower())
    salida.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(Path(config).read_text())
    url = cfg.get("auditoria_buzon", url) or None   # (pruebas) otro buzón, o "" para no subir
    dir_nodo = P._dir(config)
    clave = N.cargar_clave(dir_nodo / "clave.pem")
    avisar = lambda t: P.registrar(d, t)
    srv = Servidor(e["url"])
    papeles = {"coordinador": N.publica(clave), "trozos": orden.get("trozos", []), "publicado": orden.get("publicado")}
    def al_rato():   # subir lo hecho; si el buzón no contesta, se reintenta la próxima vez
        if url:
            try:
                subir(salida, url)
            except Exception as exc:
                avisar(f"auditoría: no se pudo subir al buzón ({type(exc).__name__}: {exc}); se reintenta")
    _soltar_siempre(avisar)
    al_rato()                                          # lo que quedó sin subir de una carga anterior
    out = {"preprint": preprint(srv, salida, modelo, experimento, humo, avisar, clave, cfg.get("nodo", "?"), al_rato)}
    if out["preprint"]["estado"] == "terminada":
        pago = red_paga_partido(url)
        una = lambda: red(srv, salida, modelo, dir_nodo, clave, cfg.get("nodo", "?"), humo, avisar, papeles, al_rato, pago)
        if humo:
            out["red"] = una()
        else:
            def tanda():
                r = una(); al_rato()       # también las últimas, que no llegan a 10
                return r
            revisa = None
            if pago and url and not cfg.get("no_revisar"):   # solo en la red que paga el modelo partido
                def revisa(hasta):
                    n = revisar(srv, salida, dir_nodo, modelo, clave, cfg.get("nodo", "?"), url, hasta, avisar)
                    if n:
                        avisar(f"auditoría: {n} respuestas partidas de otro grupo revisadas")
                    return n
            def hueco(ep):
                import importlib.util as iu   # coordinador sin ninguno de los dos: sin fichas, la auditoría sigue
                if not (iu.find_spec("nint_diario") or iu.find_spec("nint_historias")):
                    return {"estado": "sin nint_diario ni nint_historias"}
                if not cfg.get("historias_partida", True):
                    return {"estado": "apagado"}
                h = historias(srv, salida, modelo, clave, cfg.get("nodo", "?"), ep); al_rato()
                return h
            red_siempre(srv, dir_nodo, N.publica(clave), tanda, avisar, revisa=revisa, hueco=hueco)
    al_rato()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tarea", choices=("todo", "preprint", "red"))
    ap.add_argument("--config", type=Path)
    ap.add_argument("--url")
    ap.add_argument("--salida", type=Path)
    ap.add_argument("--modelo", type=Path, help="JSON del «modelo» de la orden (preprint/red a mano)")
    ap.add_argument("--experimento", type=Path, default=EXPERIMENTO)
    ap.add_argument("--humo", type=float, help="parar a los N segundos (prueba de humo) y decir cuánto falta")
    ap.add_argument("--buzon", default=BUZON, help="a dónde subir (con «todo»); «no» para no subir")
    a = ap.parse_args()
    sys.path.insert(0, str(AQUI))
    if a.tarea == "todo":
        print(json.dumps(todo(a.config, a.humo, a.experimento, None if a.buzon == "no" else a.buzon), indent=1, ensure_ascii=False))
        return
    srv = Servidor(a.url)
    modelo = modelo_de_orden(json.loads(a.modelo.read_text()))
    a.salida.mkdir(parents=True, exist_ok=True)
    if a.tarea == "preprint":
        r = preprint(srv, a.salida, modelo, a.experimento, a.humo, print)
    else:
        import nint_nodo as N
        cfg = json.loads(a.config.read_text())
        dir_nodo = (a.config.parent / cfg.get("dir", ".")).resolve()
        r = red(srv, a.salida, modelo, dir_nodo, N.cargar_clave(dir_nodo / "clave.pem"), cfg.get("nodo", "?"), a.humo, print)
    print(json.dumps(r, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
