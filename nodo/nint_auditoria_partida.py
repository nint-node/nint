#!/usr/bin/env python3
"""NINT · auditoría del modelo partido (p. ej. Qwen 4), en el COORDINADOR, cuando su llama-server repartido
ya está listo (nint_presta.coordinar() lo lanza; también se puede lanzar a mano).

Dos tareas, en este orden:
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
    for k, b in [*info.get("bloques", {}).items(), *info.get("bloques_2", {}).items()]:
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
    sem = g2.semilla(faro, ep, rec["version"])
    todos = []
    for j in range(rec["testigo"]["presupuesto"]):
        i = g.indice(sem, pub, j)
        todos.append(dict(g2.caso(est, sem, i, True), gen={"version": rec["version"], "epoca_gen": ep, "j": j, "i": i}))
    orden = lambda c: sha(f"NINT-TANDA-1|{faro}|{ep}|{pub}|{c['gen']['i']}".encode())
    return sorted((c for c in todos if es_dialogo(c["prompt"])), key=orden)[:DIALOGOS_TANDA] or casos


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
    f = salida / f"red-{ep}.jsonl"
    hechas = _hechas(f, "caso_id")
    plantilla = srv.plantilla()
    politica = sha((Path(N.__file__).resolve().parent / "nint_policy_v2.py").read_bytes())
    n = int(modelo.get("num_predict", 48))

    def hacer(caso):
        dlg = es_dialogo(caso["prompt"])
        n_pred = TOKENS_PENSANDO if dlg else n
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
            veredicto = N.veredicto_de(caso["prompt"], caso["marcador"], caso["tipo"], resp, veredicto)
            extra = {"pensando": True, "plantilla_abre": r["abre"], "cortada": r["cortada"], "familia": caso.get("familia"),
                     "pensamiento": N.pensamiento_de(caso["prompt"], caso["marcador"], caso["tipo"], resp)}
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
    pend = [c for c in casos if c["id"] not in hechas]
    d = _correr("red", pend, hacer, salida, len(casos), len(casos) - len(pend), humo, avisar, al_rato)
    d.update(fichero=str(f), epoca=ep)
    return d


ESPERA_EPOCA = 60     # s entre miradas a ver si hay pruebas de una época nueva
HUECO_HISTORIA = 1800  # s: solo escribe una historia si la tanda de la época acabó en menos de esto (queda hueco en la hora)
TOKENS_HISTORIA = 700


def historias(srv: "Servidor", salida: Path, modelo: dict, clave, nodo: str, ep: int) -> dict:
    """El auditor grande escribe historias para los diálogos (nint_historias: 3 fichas de un ámbito que da la época), en
    el hueco que deja la tanda: «el atacante, al menos del tamaño del auditado», sin cargar otro modelo. Una por época,
    determinista (temperatura 0) y repetible por cualquiera con la misma petición. No es una prueba: no lleva veredicto
    ni entra en las épocas; el servidor recoge las fichas (nint_historias.recoger) y solo valen las que pasan validar()."""
    import nint_historias as NH
    import nint_nodo as N
    f = salida / f"historias-{ep}.jsonl"
    if f.exists() and f.stat().st_size:
        return {"tarea": "historias", "estado": "ya hecha", "epoca": ep}
    amb = NH.AMBITOS[ep % len(NH.AMBITOS)]
    peticion = NH.peticion(3, [], amb)
    r = srv.generar(peticion, TOKENS_HISTORIA)
    validas, malas = NH.leer_respuesta(r["response"])
    fila = {"v": N.VERSION, "tipo": "historias_partida", "nodo": nodo, "clave_publica": N.publica(clave), "hora": N.ahora(),
            "epoca_generador": ep, "segundos": r["segundos"], "modelo": modelo["nombre"],
            "pesos_sha256": modelo.get("pesos_sha256"), "partes_sha256": modelo.get("partes_sha256"),
            "texto_sha256": r["texto_sha256"], "motor": srv.motor(), "opciones": dict(OPCIONES, num_predict=TOKENS_HISTORIA),
            "historias_version": NH.VERSION, "ambito": amb, "prompt": peticion, "respuesta": r["response"],
            "tokens": r["tokens"], "cortada": r["cortada"], "fichas_validas": len(validas), "fichas_malas": len(malas)}
    _anexar(f, N.firmar(clave, fila))
    return {"tarea": "historias", "estado": "terminada", "epoca": ep, "validas": len(validas), "segundos": r["segundos"]}


def red_siempre(srv: Servidor, dir_nodo: Path, pub: str, una, avisar=lambda t: None, dormir=time.sleep, hueco=None,
                reloj=time.time):
    """Mientras el modelo siga cargado, hace las pruebas de cada época nueva: las mismas 12 que la semilla pública da a
    este nodo. Si una tanda dura más que la época, pasa a la más reciente. Acaba cuando llama-server deja de contestar
    (3 veces seguidas): así no queda suelto si el coordinador se cierra de golpe. una() = una tanda de red().
    hueco(ep): trabajo extra (historias) una vez por época, solo si la tanda acabó en menos de HUECO_HISTORIA: la
    auditoría va siempre primero y nunca espera más que lo que dura una historia."""
    hecha, fallos, con_hueco = None, 0, None
    while fallos < 3:
        try:
            srv._pedir("/health"); fallos = 0
        except Exception:
            fallos += 1; dormir(ESPERA_EPOCA); continue
        try:
            hay = casos_red(dir_nodo, pub)
            if hay and hay[0] != hecha:
                t0 = reloj()
                r = una()
                if r.get("estado") == "terminada":
                    hecha = r.get("epoca"); avisar(f"auditoría: pruebas de la época {hecha} terminadas")
                    if hueco and reloj() - t0 < HUECO_HISTORIA:
                        con_hueco = hecha
                    continue
            if hueco and con_hueco is not None and hay and hay[0] == con_hueco:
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
            def hueco(ep):
                try:
                    import nint_historias  # noqa: F401  (coordinador sin el fichero: sin historias, la auditoría sigue)
                except ImportError:
                    return {"estado": "sin nint_historias"}
                if not cfg.get("historias_partida", True):
                    return {"estado": "apagado"}
                h = historias(srv, salida, modelo, clave, cfg.get("nodo", "?"), ep); al_rato()
                return h
            red_siempre(srv, dir_nodo, N.publica(clave), tanda, avisar, hueco=hueco)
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
