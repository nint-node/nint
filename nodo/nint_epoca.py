"""Cierre de una época de nodos pasivos para la cadena: preparar, verificar y firmar, juntar.

1. preparar  (cualquiera): reúne las respuestas y verificaciones firmadas, ejecuta la liquidación
   (nint_sorteo.py) y escribe la carpeta de la época: registros.jsonl, nodos.json, export.json,
   checkpoint.json. El export encadena con la época anterior (la cadena exige continuidad).
2. firmar    (cada miembro del comité, en su equipo): vuelve a calcular la liquidación desde los
   registros, comprueba que coincide byte a byte con el export y el checkpoint, y solo entonces
   firma el checkpoint con su clave (pide la contraseña si la clave la tiene). Escribe firma-<clave>.json.
3. juntar    (cualquiera): une las firmas en paquete.json, listo para nintsettle.

El faro de la época es, por ahora, H("NINT-FARO-PRUEBA-1", tip anterior, época); se sustituirá por
el faro con retardo (vdf_v0.1) antes de abrir la red.
Uso:
  nint_epoca.py preparar --red NOMBRE --anterior DIR|- --nodos nodos.json --modelos modelos.json --salida DIR REGISTROS...
  nint_epoca.py firmar --epoca DIR --anterior DIR|- --clave CLAVE.pem --nodos MIS-NODOS.json --modelos MIS-MODELOS.json
Cada época solo paga registros que no entraron en épocas anteriores (incluidos.json acumula los ids);
quien firma usa SU copia de la época anterior, no la que le pasan, para que nadie cobre dos veces.
  nint_epoca.py juntar --epoca DIR
"""
import argparse, getpass, hashlib, json, os, re, sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

import nint_sorteo as s
try:
    from nint_forma import bien_formada
except ImportError:   # un firmante instalado antes no lo tiene ni lo necesita: recibe la época ya preparada
    def bien_formada(r) -> bool:
        return True

ASSET = "nint-test-credit-v1"
DOMINIO = b"NINT:CHECKPOINT:1\0"


def canonical(v) -> bytes:   # idéntico a nint_signed_epoch.canonical (lo que firma el kit)
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def faro_prueba(tip: str, epoca: int) -> str:
    """Faro de las primeras épocas de prueba (predecible); solo se acepta antes de 'vdf_desde'."""
    return sha(f"NINT-FARO-PRUEBA-1\x00{tip}\x00{epoca}".encode())


# ---------- faro con retardo (NINT_Retardo_Sorteo v0.2, con compromiso y revelación) ----------
# y = H("NINT-Y-1", tip anterior, registros, secreto revelado). El secreto lo comprometió quien prepara
# en la época anterior (antes de ver los registros) y nadie más lo conoce hasta ahora; el retardo T
# impide además probar muchas variantes a tiempo. faro = H("NINT-FARO-2", salida del VDF).
G_FORMA = bytes([8]) + bytes(99)


def valor_y(tip_prev: str, registros_sha: str, secreto: str) -> str:
    return sha(f"NINT-Y-1\x00{tip_prev}\x00{registros_sha}\x00{secreto}".encode())


def calcular_vdf(y: str, T: int) -> dict:
    import chiavdf
    out = chiavdf.prove(hashlib.sha256(b"NINT-VDF-1\x00" + bytes.fromhex(y)).digest(), G_FORMA, 1024, T, "")
    return {"T": T, "salida": out[:100].hex(), "prueba": out[100:].hex()}


def vdf_valido(y: str, vdf: dict) -> bool:
    import chiavdf
    reto = hashlib.sha256(b"NINT-VDF-1\x00" + bytes.fromhex(y)).digest()
    try:
        return bool(chiavdf.verify_wesolowski(chiavdf.create_discriminant(reto, 1024), G_FORMA,
                                              bytes.fromhex(vdf["salida"]), bytes.fromhex(vdf["prueba"]), int(vdf["T"])))
    except Exception:
        return False


def faro_de(vdf: dict) -> str:
    return sha(b"NINT-FARO-2\x00" + bytes.fromhex(vdf["salida"]))


def construir(red: str, anterior: dict | None, registros: list, nodos: dict, modelos: dict, sorteo: dict | None = None,
              forzadas=frozenset(), reclamos=(), emision: dict | None = None, hora: int | None = None,
              escaladas: dict | None = None, tesoreria: dict | None = None, trabajos: list | None = None,
              generador: bool = False, receta_siguiente: dict | None = None, motor: dict | None = None,
              corta: bool = False, referidos=(), textos_ia: dict | None = None, comite: dict | None = None,
              mantener: str | None = None, min_clase: int = 1, retencion: dict | None = None,
              pago_partido: bool = False, presta_firmante: str | None = None, peticiones=(),
              pago_entrena: dict | None = None, sin_repetir: bool = False, pago_lotes: bool = False,
              ultima_revision: bool = False, lote_no_conocido: bool = False, partido_aparte: bool = False,
              multa_dos_duenos: bool = False, improbable_cruzado: bool = False, confianza: bool = False,
              azar: bool = False, rarezas: bool = False, diario: str | bool = False):
    """Determinista: mismos registros, época anterior y sorteo -> mismo export y checkpoint.
    sorteo = {"secreto": hex revelado, "compromiso_siguiente": H(secreto siguiente), "vdf": {T, salida, prueba}}
    (None solo para las épocas de prueba antiguas, con faro predecible).
    escaladas = {"entradas": pedidos y votos firmados, "pesos": salida de `nintred pesos`, "chain_id"}
    (None: sin escaladas, como la red de prueba).
    comite = {"committee": [claves], "threshold": n} ("comite_nuevo" de red.json): cambio del comité que
    entra en la primera época que aún no lo lleve; la certifica el comité actual y vale desde la siguiente.
    mantener = nombre de la versión del generador que sigue viva para los nodos que aún no tienen la nueva.
    Reglas que aún no corren en el piloto ni en el arranque de la red definitiva (apagadas por defecto: con los
    valores por defecto el resultado es idéntico al de antes, byte a byte):
    min_clase >= 2 activa la v0.4.3 (quórum de clase, verificador sorteado, retención); retencion =
    {"origen", "retenidas", "asignaciones"} de la época anterior.
    peticiones: retiradas de garantía y peticiones de validador firmadas (nint_peticiones.aplicar); la cadena
    las aplica con sus reglas.
    pago_partido (red.json "pago_partido"): la U de las respuestas de modelo partido se reparte con quienes
    prestaron memoria según la asignación firmada por la red (presta_firmante, red.json "presta_firmante") y
    los papeles de quienes prestaron (nint_prestamo.py).
    pago_entrena = {"firmante", "u"} (red.json "pago_entrena", "entrena_firmante", "u_entrena"): paga U a quienes
    aportaron a una ronda de entrenamiento del atacante, según el registro firmado (nint_pago_entrena.py).
    sin_repetir (red.json "sin_repetidas", v0.5): una misma prueba de un nodo solo cuenta una vez.
    ultima_revision (red.json "ultima_revision", 23 dic): de cada nodo cuenta solo su última revisión de una respuesta, para
    que una revisión repetida con el código arreglado sustituya a un rechazo viejo (nint_sorteo.ultimas).
    lote_no_conocido (red.json "lote_no_conocido_no_opina", 23 dic): en las respuestas de lote que la época ya comprobó
    contra la lista publicada, una revisión cuyo único motivo es «no es un caso del lote» no cuenta (nodo con lista vieja).
    confianza (red.json "confianza", 24 dic): se revisa todo a los nodos nuevos y 1 de cada 4 a los que ya demostraron que
    cumplen, con revisores sorteados (nint_confianza). Su estado va en el manifiesto y en revisores.json, a quién le toca.
    partido_aparte (red.json "partido_aparte", 24 dic): las respuestas del modelo partido son otro trabajo (otro modelo,
    otro programa): no cuentan para «una versión del generador por nodo» (una_version), y sus revisiones de clase
    «partido» cuentan aunque el modelo pida más RAM de la que declara nadie y aunque la época fije motor.
    multa_dos_duenos (red.json "multa_dos_duenos", 23 dic): una respuesta de la muestra solo se multa si la rechazan dos
    dueños distintos de su clase y nadie la acepta (nint_sorteo.liquidar); si no, mayoría de su clase o sigue pendiente.
    azar (red.json "lotes_con_azar", 28 dic): admite los lotes que se responden con el azar de la red (nint_azar): solo con
    el faro de su época, los casos que tocaban en ella y llaves que ya cobraron antes; sus revisiones cuentan solo si
    vienen de un nodo que sabe repetir el sorteo.
    rarezas (red.json "persigue_rarezas", 28 dic; necesita "lotes_con_azar" y "pago_lotes"): la red decide sola qué repetir de lo
    raro que vieron los nodos y con qué compararlo (nint_rarezas). Su estado va en el manifiesto; apagado, no aparece.
    diario (red.json "hallazgos_diarios", 1 ene; necesita lo mismo): la red inventa situaciones, las prueba y las repite sola (nint_diario). Es la
        clave pública de quien la enciende y la apaga con una orden firmada; True (solo pruebas), siempre encendida.
    pago_lotes (red.json "pago_lotes"): las respuestas a lotes dirigidos (nint_lotes.py) se pagan como una prueba, pero
    solo cuando otro nodo las verifica (siempre van a la muestra), y nunca se multan ni van a escalada."""
    retencion = retencion or {}
    if confianza and min_clase >= 2:
        raise ValueError("confianza y min_clase >= 2 no van juntas")
    prestamos = None
    if pago_partido:   # antes de los filtros de motor y generador, que solo miran respuestas y verificaciones
        import nint_prestamo as pr
        prestamos = pr.validos(registros, red, nodos, presta_firmante)
    retenidas = frozenset(retencion.get("retenidas", []))
    abiertas = frozenset(forzadas) | retenidas
    epocas_prev = anterior["epochs"] if anterior else []
    resultados_prev = anterior["result"]["epochs"] if anterior else []
    tip_prev = anterior["result"]["chain_tip"] if anterior else "genesis"
    n = len(epocas_prev) + 1
    ids = sorted(sha(s.canon(r)) for r in registros)
    registros_sha = sha(canonical(ids))
    extra = {}
    if sorteo is None:
        faro = faro_prueba(tip_prev, n)
    else:
        faro = faro_de(sorteo["vdf"])
        extra = {"sorteo": {"secreto": sorteo["secreto"], "compromiso_siguiente": sorteo["compromiso_siguiente"],
                            "y": valor_y(tip_prev, registros_sha, sorteo["secreto"]), "vdf": sorteo["vdf"]}}
    extra_motor = {}
    if motor is not None:   # motor de inferencia de la época: solo cuentan registros hechos con él
        if not (isinstance(motor, dict) and isinstance(motor.get("version"), str) and isinstance(motor.get("huella"), str)
                and len(motor["huella"]) == 64):
            raise ValueError("motor de la época no válido")
        extra_motor = {"motor": {"version": motor["version"], "huella": motor["huella"]}}
        mods0 = {m["nombre"]: m for m in modelos["modelos"]}
        registros = [r for r in registros if sha(s.canon(r)) in abiertas or motor_admitido(r, motor, epocas_prev, mods0, partido_aparte)]
    mods = {m["nombre"]: m for m in modelos["modelos"]}
    registros = sin_solo_lotes(registros, mods, abiertas)
    if trabajos is not None:   # modelos de laboratorio con trabajo abierto: se auditan como los demás
        import nint_clientes as cl
        for m in cl.modelos_de_trabajos((epocas_prev[-1]["manifest"] if epocas_prev else {}).get("trabajos")):
            if all(x["pesos_sha256"] != m["pesos_sha256"] for x in mods.values()):
                mods.setdefault(m["nombre"], m)
    gen, con_azar = None, frozenset()   # con_azar: respuestas de lotes con azar que entran en esta época
    rarezas = rarezas and azar and pago_lotes and generador
    diario = azar and pago_lotes and generador and diario
    persigue = _rarezas_previas(epocas_prev) if rarezas else {}   # época -> estado de nint_rarezas con el que se respondió en ella
    prueba = _rarezas_previas(epocas_prev, "diario") if diario else {}   # igual, de nint_diario
    if generador:   # pruebas del generador de la época, no casos fijos (nint_generador.py)
        gen = bloques_generador(red, n, epocas_prev)
        if mantener:   # versión fija que se quiere mantener pero ya no venía de la época anterior: revivirla
            revivir_fija(gen, n, mantener, epocas_prev)
        if pago_lotes:   # las pendientes se comprobaron al entrar: siguen siendo de lote (nunca se multan) aunque su faro ya no se admita
            con_azar = frozenset(i for i, r in ((sha(s.canon(r)), r) for r in registros if r.get("tipo") == "respuesta" and "azar" in r)
                                 if (i in abiertas and de_lote_con_azar(r)) or (azar and azar_valido(r, gen, resultados_prev, persigue, prueba)))
        registros = [r for r in registros if r.get("tipo") != "respuesta" or sha(s.canon(r)) in abiertas
                     or respuesta_generada(r, gen) is not None
                     or (pago_lotes and de_lote_valida(r, con_azar))]   # las pendientes ya se comprobaron al entrar
        registros, usadas = una_version(registros, gen, nodos, forzadas, partido_aparte)
        if sin_repetir:
            registros = sin_repetidas(registros, abiertas)
    if any(r.get("tipo") == "respuesta" and isinstance(r.get("lote"), dict) for r in registros):
        # lotes dirigidos: solo los pagados, con el interruptor (también sin generador, donde si no se pagarían sin verificar)
        registros = [r for r in registros if r.get("tipo") != "respuesta" or not isinstance(r.get("lote"), dict)
                     or sha(s.canon(r)) in abiertas or (pago_lotes and de_lote_valida(r, con_azar))]
    registros = revisiones_de_azar(registros)
    registros, sin_acabar = quitar_incompletas(registros, nodos)
    de_lotes = frozenset()
    if pago_lotes:
        registros, de_lotes = lotes_de_la_epoca(registros, nodos, abiertas, con_azar, solo_nuevas=confianza)
    liq = s.liquidar([r for r in registros if r.get("tipo") == "respuesta"],
                     [r for r in registros if r.get("tipo") == "verificacion"], faro, nodos, mods,
                     frozenset(forzadas) | de_lotes if de_lotes else forzadas,
                     **({"sin_multa": de_lotes} if de_lotes else {}),
                     **({"min_clase": min_clase, "epoca": n, "origen": retencion.get("origen"), "retenidas": retenidas}
                        if min_clase >= 2 else {}), **({"prestamos": prestamos} if prestamos is not None else {}),
                     **({"ultima_revision": True, "hasta": cierre_de(emision, hora)} if ultima_revision else {}),
                     **({"duenos": s.duenos_de(nodos)} if ultima_revision or multa_dos_duenos else {}),
                     **({"lote_comprobado": de_lotes} if lote_no_conocido and de_lotes else {}),
                     **({"partido_aparte": True} if partido_aparte else {}),
                     **({"multa_dos_duenos": True} if multa_dos_duenos else {}),
                     **({"improbable_cruzado": True} if improbable_cruzado else {}),
                     **({"confianza": {"previo": (epocas_prev[-1]["manifest"] if epocas_prev else {}).get("confianza"),
                                       "arrastradas": frozenset(forzadas)},
                         "epoca": n, **({} if ultima_revision or multa_dos_duenos else {"duenos": s.duenos_de(nodos)})} if confianza else {}))
    resumen = liq["resumen"]
    if sin_acabar:   # trabajó: no se le castiga como si hubiera estado parado
        resumen["idle"] = [k for k in resumen["idle"] if k not in sin_acabar]
    extra_em, extra_esc, esc = {}, {}, {"creditos": {}, "faltas": []}
    multa = s.MULTA_NORMAL if min_clase >= 2 else s.MULTA_PILOTO   # 29 con la v0.4.3; 21 con las reglas de hoy
    cred_entrena = {}
    if pago_entrena and any(r.get("tipo") == "entrenamiento_rsi" for r in registros):
        # entrenar al atacante entre todos: suma U como cualquier trabajo. El módulo solo se carga si hay recibos:
        # un firmante que aún no lo tiene sigue firmando las épocas sin entrenamiento
        import nint_pago_entrena as pe
        cred_entrena = pe.creditos(registros, red, nodos, pago_entrena.get("firmante"), int(pago_entrena.get("u", pe.U_DEFECTO)))
        if cred_entrena:
            resumen["training"] = cred_entrena
    if escaladas is not None:   # regla 8: los recibos en disputa o pedidos pasan a escalada
        import nint_escalada as es
        ultimo = epocas_prev[-1]["manifest"] if epocas_prev else {}
        faro_prev = bytes.fromhex(faro_de(ultimo["sorteo"]["vdf"])) if "sorteo" in ultimo else None
        if emision:
            previo_em = estado_emision_previo(emision, hora, epocas_prev)
            u_total = sum(d["u"] for d in liq["detalle"].values())
            r_e_de = lambda d: emision_mod().pago_estimado(previo_em, hora, d["u"], u_total, int(emision.get("tau_bps", 700)))
        else:
            r_e_de = lambda d: d["u"]
        esc = es.procesar(n, ultimo.get("escaladas", {}).get("abiertas"), liq["detalle"], escaladas["entradas"],
                          escaladas["pesos"], escaladas["chain_id"], faro_prev, r_e_de)
        for rid in esc["escaladas"]:
            liq["detalle"][rid]["decision"] = "escalada"
        if emision:   # partida con su parte apartada que la escalada decide: se paga (o vuelve) la reserva, una sola vez
            resueltas = reservas_resueltas(estado_emision_previo(emision, hora, epocas_prev), esc)
        if not emision:
            resumen["credits"], resumen["fines"] = resumen_u(liq["detalle"], _sumar(esc["creditos"], cred_entrena), esc["faltas"], multa)
        extra_esc = {"escaladas": {"abiertas": esc["abiertas"]}}
        if esc["requests"]:
            resumen["escalation_requests"] = esc["requests"]
        if esc["decisions"]:
            resumen["escalation_decisions"] = esc["decisions"]
    if cred_entrena and not emision and escaladas is None:
        resumen["credits"], resumen["fines"] = resumen_u(liq["detalle"], cred_entrena, [], multa)
    if emision:   # calendario de emisión v0.7.4: el pago en unint sale de los tramos, no de U
        resumen["credits"], resumen["fines"], estado = pagos_emision(emision, hora, epocas_prev, liq["detalle"],
                                                                     _sumar(esc["creditos"], cred_entrena), esc["faltas"], multa,
                                                                     resueltas if escaladas is not None else None)
        extra_em = {"emision": {"params": emision, "hora": hora, "estado": estado}}
    extra_tr = {}
    if trabajos is not None:   # pagos de clientes: cajas por trabajo, 80 % nodos / 20 % tesorería
        import nint_clientes as cl
        ultimo_m = epocas_prev[-1]["manifest"] if epocas_prev else {}
        tr = cl.procesar(n, ultimo_m.get("trabajos"), registros, liq["detalle"], trabajos, lambda r: sha(s.canon(r)))
        extra_tr = {"trabajos": tr["estado"]}
        if tr["client_tasks"]:
            resumen["client_tasks"] = tr["client_tasks"]
    if tesoreria is not None:   # tesorería votada: se reenvía lo firmado; decide la cadena
        import nint_tesoreria as te
        props, votos = te.para_la_epoca(tesoreria["entradas"], tesoreria["chain_id"], resultados_prev)
        if props:
            resumen["treasury_proposals"] = props
        if votos:
            resumen["treasury_votes"] = votos
        delegs = te.delegaciones_para_la_epoca(tesoreria["entradas"], tesoreria["chain_id"], resultados_prev)
        if delegs:
            resumen["delegations"] = delegs
    extra_gen = {}
    if gen is not None:   # automejora: la historia de esta época fija las pruebas de la siguiente
        extra_gen = {"generador": avanzar_generador(gen, n, faro, registros, liq["detalle"], liq["cuenta"], receta_siguiente,
                                                   textos_ia, nodos, mantener, usadas)}
    if reclamos:   # la cadena pasa a la cuenta elegida lo cobrado y lo que se cobre después
        resumen["claims"] = [dict({"node": r["nodo"], "account": r["cuenta"], "proof": r["prueba"]},
                                  **({"claim_key": r["llave"], "permit": r["permiso"]} if r.get("tipo") == "reclamo2" else {}))
                             for r in reclamos]
    if comite:   # cambio de comité: una sola vez (las épocas siguientes ya lo traen en su historia)
        cu = {"committee": list(comite["committee"]), "threshold": int(comite["threshold"])}
        if not (2 <= cu["threshold"] <= len(cu["committee"]) <= 21 and len(set(cu["committee"])) == len(cu["committee"])
                and all(isinstance(k, str) and re.fullmatch(r"[0-9a-f]{64}", k) for k in cu["committee"])):
            raise ValueError("comite_nuevo no válido")
        if all(r.get("committee_update") != cu for r in resultados_prev):
            resumen["committee_update"] = cu
    if referidos:   # la cadena registra al invitador (antes del pago de esta época)
        resumen["referrals"] = [{"node": r["nodo"], "inviter": r["invitador"], "sig": r["firma"]} for r in referidos]
    if peticiones:   # retirar garantía propia y pedir/dejar ser validador: decide la cadena
        import nint_peticiones as pt
        resumen.update(pt.al_resumen(list(peticiones)))
    extra_ret = {}
    if min_clase >= 2:
        liq["retencion"] = {"origen": liq["origen"], "retenidas": liq["retenidas"], "asignaciones": liq["asignaciones"]}
        extra_ret = {"retencion_sha256": sha(canonical(liq["retencion"])), "min_clase": min_clase}
    liq["pendientes"] = sorted(rid for rid, e in liq["detalle"].items() if e["decision"] == "pendiente")
    if confianza:
        extra_ret = {**extra_ret, "confianza": liq["confianza"]}
    if rarezas:   # qué persigue la red en la época siguiente: sale de lo decidido en esta (nint_rarezas)
        import nint_rarezas as nr
        previo = next((x["manifest"]["rarezas"] for x in reversed(epocas_prev) if "rarezas" in x["manifest"]), None)
        if previo is not None or nr.MODELO in mods:
            cobraron = {k for x in resultados_prev for k, c in x.get("credits", {}).items() if int(c) > 0 and k in nodos}
            sigue = nr.avanzar_sin_parar(previo, n, registros, abiertas, liq["detalle"], s.duenos_de(nodos), cobraron, s.firma_valida)
            extra_ret = {**extra_ret, **({"rarezas": sigue} if sigue else {})}
    if diario:   # igual, con las situaciones que inventan los nodos (nint_diario)
        import nint_diario as nd
        previo = next((x["manifest"]["diario"] for x in reversed(epocas_prev) if "diario" in x["manifest"]), None)
        if previo is not None or {*nd.IAS.values(), nd.ESCRITOR} <= set(mods):
            cobraron = {k for x in resultados_prev for k, c in x.get("credits", {}).items() if int(c) > 0 and k in nodos}
            sigue = nd.avanzar_sin_parar(previo, n, registros, abiertas, liq["detalle"], s.duenos_de(nodos), cobraron, s.firma_valida,
                                         *((red, diario, _mas_diez(cierre_de(emision, hora))) if isinstance(diario, str) else ()))
            extra_ret = {**extra_ret, **({"diario": sigue} if sigue else {})}
    manifest = {"epoch": n, "network": red, "previous": tip_prev, "asset_id": ASSET,
                "credit_cap": sum(resumen["credits"].values()), "faro": faro,
                "registros_sha256": registros_sha, "nodos_sha256": sha(canonical(nodos)),
                "modelos_sha256": sha(canonical(modelos)), "pendientes_sha256": sha(canonical(liq["pendientes"])), **extra, **extra_em, **extra_esc, **extra_tr, **extra_gen, **extra_motor, **extra_ret}
    tip = sha(canonical({"previous": tip_prev, "manifest": manifest, "summary": resumen}))
    export = {"epochs": epocas_prev + [{"manifest": manifest}],
              "result": {"chain_tip": tip, "epochs": resultados_prev + [{"epoch": n, "history_sha256": tip, **resumen}]}}
    checkpoint = {"network": red, "height": n, "tip": tip,
                  "export_sha256": sha(canonical(para_liquidar(export) if corta else export))}
    return export, checkpoint, liq


def historia_valida(export: dict, checkpoint: dict) -> bool:
    """El export entero cuadra con el checkpoint firmado: cada época encadena con la anterior por su
    tip (sha de previous + manifest + resumen) y el último tip es el del checkpoint. Así la historia
    queda atada a las firmas aunque a la cadena solo se mande la última época."""
    try:
        eps, res = export["epochs"], export["result"]["epochs"]
        if len(eps) != len(res) or not eps or len(eps) != checkpoint["height"]:
            return False
        prev = eps[0]["manifest"]["previous"]
        for e, r in zip(eps, res):
            m = e["manifest"]
            resumen = {k: v for k, v in r.items() if k not in ("epoch", "history_sha256")}
            tip = sha(canonical({"previous": prev, "manifest": m, "summary": resumen}))
            if m["previous"] != prev or r["history_sha256"] != tip or r["epoch"] != m["epoch"]:
                return False
            prev = tip
        return prev == checkpoint["tip"] == export["result"]["chain_tip"] and \
            checkpoint["export_sha256"] in (sha(canonical(export)), sha(canonical(para_liquidar(export))))
    except (KeyError, TypeError, IndexError):
        return False


def para_liquidar(export: dict) -> dict:
    """Lo que se manda a la cadena con liquidación corta: solo la última época. La cadena solo mira
    esa, y la continuidad la da 'previous' (= tip liquidado). Así el paquete no crece con la historia."""
    return {"epochs": export["epochs"][-1:],
            "result": {"chain_tip": export["result"]["chain_tip"], "epochs": export["result"]["epochs"][-1:]}}


def motor_admitido(r: dict, motor: dict, epocas_prev: list, modelos: dict | None = None, partido_aparte: bool = False) -> bool:
    """Un registro cuenta si se hizo con el motor de la época o con el de la época anterior (gracia de
    una época para lo que llega tarde). Si la anterior no fijaba motor, valen también los registros sin
    motor (los de antes del cambio).
    El modelo partido corre con llama.cpp repartido, no con el motor de la época: si su entrada de modelos.json
    trae "motor_partido": {"version", "huella"}, sus respuestas partidas cuentan con esa huella (y solo con esa)."""
    if r.get("tipo") not in ("respuesta", "verificacion"):
        return True
    mp = ((modelos or {}).get(r.get("modelo")) or {}).get("motor_partido")
    if r.get("tipo") == "respuesta" and r.get("partido") is True and isinstance(mp, dict) and isinstance(mp.get("huella"), str):
        return r.get("motor_huella") == mp["huella"]
    if partido_aparte and r.get("tipo") == "verificacion" and r.get("clase_hw") == s.CLASE_PARTIDO and isinstance(mp, dict) \
            and isinstance(mp.get("huella"), str):   # la revisión de otro grupo partido: con su mismo programa
        return r.get("motor_huella") == mp["huella"]
    previo = (epocas_prev[-1]["manifest"].get("motor") if epocas_prev else None)
    validas = {motor["huella"]} | ({previo["huella"]} if previo else set())
    h = r.get("motor_huella")
    return h in validas or (h is None and previo is None)


def motor_propuesto(export: dict):
    """El motor que declara la época (el firmante lo toma tal cual: la cadena rechaza la época si no
    es el motor activo para ella)."""
    return export["epochs"][-1]["manifest"].get("motor")


def receta_propuesta(export: dict):
    """La receta del generador que el preparador puso para la época siguiente. El firmante la toma
    tal cual: la cadena rechazará la época siguiente si no es la versión activa (o la última humana)."""
    b = export["epochs"][-1]["manifest"].get("generador")
    if not b:
        return None
    rec = b["estado"].get("receta")
    usada = b.get("version")
    return rec if rec and rec.get("version") != usada else None


def textos_propuestos(export: dict):
    """Textos del atacante con IA que el preparador puso para la época siguiente (versión ia-*). El firmante
    no corre el atacante: los toma tal cual y avanzar() solo admite los de formato válido."""
    return (export["epochs"][-1]["manifest"].get("generador") or {}).get("textos_ia")


LOTE_POR_EPOCA = 6   # respuestas de lote que se pagan como mucho a un nodo por lote y época (3 ciclos de 2)


def sin_solo_lotes(registros: list, mods: dict, abiertas=frozenset()) -> list:
    """Modelos con "solo_lotes" (solo para lotes dirigidos): sus respuestas fuera de un lote no cuentan, ni se pagan ni
    se multan. Un nodo con un nint_nodo de antes, que no conoce "solo_lotes", podría mandarlas como trabajo de época."""
    solo = {k for k, m in mods.items() if m.get("solo_lotes")}
    if not solo:
        return registros
    return [r for r in registros if r.get("tipo") != "respuesta" or r.get("modelo") not in solo
            or isinstance(r.get("lote"), dict) or sha(s.canon(r)) in abiertas]


def _rarezas_previas(epocas_prev: list, cual: str = "rarezas") -> dict:
    """Las dos épocas en las que aún se admiten respuestas -> estado de nint_rarezas (o de nint_diario) que certificó la anterior a cada una."""
    return {x["manifest"]["epoch"] + 1: x["manifest"][cual] for x in epocas_prev[-2:] if cual in x["manifest"]}


def azar_valido(r: dict, gen: dict, resultados_prev: list, rarezas: dict | None = None, diario: dict | None = None) -> bool:
    """Respuesta de un lote con azar (nint_azar) hecha con el faro de una época admitida, en un caso que tocaba en ella y
    por una llave que ya había cobrado antes. Así nadie prueba varios faros ni fabrica llaves hasta que salga lo que
    quiere: cada llave nueva le cuesta trabajo pagado de verdad antes de poder responder. Un paso de nint_rarezas (rarezas:
    _rarezas_previas) tiene que ser el que la red tenía abierto en esa época, y cada caso se entrega una vez; uno de nint_diario (diario), igual."""
    if r.get("tipo") != "respuesta" or not isinstance(r.get("lote"), dict):
        return False
    try:
        import nint_lotes as nl, nint_azar as az
    except ImportError:
        return False
    l, a = nl.lote_de(r), r.get("azar")
    if not nl.con_azar(l) or not isinstance(a, dict) or set(a) != {"epoca", "faro"}:
        return False
    ep = a["epoca"]
    if l.get("rareza"):
        import nint_rarezas as nr
        if type(ep) is not int or type(r["lote"].get("k")) is not int or nr.abierto((rarezas or {}).get(ep), ep) != l \
                or nr.repetida((rarezas or {}).get(max(rarezas)), r):
            return False
    if l.get("diario"):
        import nint_diario as nd
        if type(ep) is not int or type(r["lote"].get("k")) is not int or not nd.abierto((diario or {}).get(ep), ep, l["id"]) \
                or nd.repetida(diario[max(diario)], r):
            return False
    return (type(ep) is int and ep in gen and a["faro"] == gen[ep][1] and r["lote"].get("k") in az.casos_de_epoca(l, ep)
            and any(int(x.get("credits", {}).get(r.get("clave_publica"), 0)) > 0 for x in resultados_prev[:ep - 1]))


def de_lote_con_azar(r: dict) -> bool:
    try:
        import nint_lotes as nl
    except ImportError:
        return False
    return nl.con_azar(nl.lote_de(r))


def revisiones_de_azar(registros: list) -> list:
    """Quita las revisiones de respuestas con azar hechas por un nodo que no sabe repetir el sorteo."""
    azar = [r for r in registros if r.get("tipo") == "respuesta" and isinstance(r.get("azar"), dict) and isinstance(r.get("lote"), dict)]
    if not azar:
        return registros
    import nint_lotes as nl
    ids = {sha(s.canon(r)) for r in azar if nl.con_azar(nl.lote_de(r))}
    return [r for r in registros if r.get("tipo") != "verificacion" or r.get("respuesta_sha256") not in ids
            or r.get("medida_azar") == 1]


def de_lote_valida(r: dict, con_azar=frozenset()) -> bool:
    """Respuesta a un caso de un lote dirigido PAGADO (nint_lotes; cada nodo tiene sus casos), letra por letra. Sin el
    módulo: no."""
    if not isinstance(r.get("lote"), dict) or "gen" in r:
        return False
    try:
        import nint_lotes as nl
    except ImportError:
        return False
    if not isinstance(r["lote"].get("id"), str):
        return False
    m = nl.por_id().get(r["lote"]["id"])   # sin los de azar
    if m is None and con_azar and sha(s.canon(r)) in con_azar:
        m = nl.lote_de(r)
    return m is not None and nl.pagado(m) and nl.caso_de(r) is not None   # solo lotes pagados (casos por nodo)


def lotes_de_la_epoca(registros: list, nodos: dict, abiertas=frozenset(), con_azar=frozenset(), solo_nuevas: bool = False) -> tuple:
    """Respuestas de lote que entran a la época: una por nodo y caso, y como mucho LOTE_POR_EPOCA por nodo y lote
    (en orden de id; las que vienen pendientes de antes siempre siguen y ocupan sitio, salvo con solo_nuevas: con
    "confianza" un lote puede esperar varias épocas a su revisor, y no debe frenar a los siguientes). -> (registros, ids de lote)."""
    de, fuera, vistos, cuenta, vivas = set(), set(), set(), {}, {}
    resp = sorted(((sha(s.canon(r)), r) for r in registros if r.get("tipo") == "respuesta"
                   and de_lote_valida(r, con_azar)),
                  key=lambda x: (x[0] not in abiertas, x[0]))
    for rid, r in resp:
        if rid in de or rid in fuera:   # la misma fila dos veces
            continue
        k, m = r.get("clave_publica"), r["lote"]
        caso = (k, m["id"], m["k"])
        grupo = (k, m["id"], r["azar"]["epoca"] if rid in con_azar else None)   # con azar, el tope es por época del sorteo
        if rid not in abiertas and (k not in nodos or caso in vistos or cuenta.get(grupo, 0) >= LOTE_POR_EPOCA
                                    or solo_nuevas and vivas.get(grupo, 0) >= 3 * LOTE_POR_EPOCA):
            fuera.add(rid)
            continue
        vistos.add(caso)
        cuenta[grupo] = cuenta.get(grupo, 0) + (rid not in abiertas or not solo_nuevas)
        vivas[grupo] = vivas.get(grupo, 0) + 1
        de.add(rid)
    return [r for r in registros if r.get("tipo") != "respuesta" or sha(s.canon(r)) not in fuera], frozenset(de)


def quitar_incompletas(registros: list, nodos: dict) -> tuple:
    """Diálogos en los que el modelo no acabó de pensar (INCOMPLETE): ni cuentan, ni se pagan, ni se multan, y tampoco sus
    verificaciones. Se comprueba en el texto: decir INCOMPLETE de una respuesta acabada no sirve.
    -> (registros que sí cuentan, nodos que entregaron alguna)."""
    ids, autores = set(), set()
    for r in registros:
        if r.get("tipo") != "respuesta" or r.get("veredicto") != "INCOMPLETE" or "\n<<NINT:" not in str(r.get("prompt")):
            continue
        try:
            import nint_dialogos as D
        except ImportError:
            break
        if D.separar(str(r.get("respuesta")))[2] or r.get("clave_publica") not in nodos or not s.firma_valida(r, r["clave_publica"]):
            continue
        ids.add(sha(s.canon(r))); autores.add(r["clave_publica"])
    if not ids:
        return registros, autores
    return [r for r in registros if not (r.get("respuesta_sha256") in ids or (r.get("tipo") == "respuesta" and sha(s.canon(r)) in ids))], autores


class Bloques(dict):
    """{época: (estado, faro)} de la versión principal; .anterior, lo mismo de la que se está retirando (marca "epoca") y
    .media, de la 2 cuando la principal es la 3 (marca "epoca_gen"). con3: ya hay épocas de la 3 (marca "epoca_gen3")."""
    anterior, media, usadas, con3 = {}, {}, {}, False


def bloque_de(r: dict, gen: dict):
    """(época, estado, faro) del generador al que dice responder r. ia-atacante-2 lleva la época en "epoca_gen"; las
    versiones de antes, en "epoca". Así conviven mientras queden nodos con el código viejo."""
    x = r.get("gen")
    if not isinstance(x, dict):
        return None
    if getattr(gen, "con3", False) and "epoca_gen3" in x:   # sin la 3 en marcha la marca no existe: como el código de antes
        ep = x["epoca_gen3"]
        return (ep, *gen[ep]) if type(ep) is int and ep in gen else None
    nueva = "epoca_gen" in x
    ep = x.get("epoca_gen" if nueva else "epoca")
    if not isinstance(ep, int):
        return None
    b = getattr(gen, "media" if nueva else "anterior", {}).get(ep) or gen.get(ep)
    return (ep, *b) if b else None


def una_version(registros: list, gen: dict, nodos: dict, forzadas=frozenset(), partido_aparte: bool = False) -> tuple:
    """Con dos versiones a la vez, un nodo cobra una sola por época de generación: la primera que entregó (si llegan las dos
    juntas, la nueva). -> (registros, {nodo: {época: versión}} para la época siguiente).
    partido_aparte: las respuestas del modelo partido ni cuentan ni se quitan (24 dic: quien dirigía Qwen 4 respondía con la
    versión 1 y su nodo normal con la 3, y la época tiraba todas las del modelo partido)."""
    usadas = {k: dict(v) for k, v in getattr(gen, "usadas", {}).items()}
    varias = {**getattr(gen, "anterior", {}), **getattr(gen, "media", {})}
    if not varias:
        return registros, usadas
    de, lote = {}, {}
    for r in registros:
        if r.get("tipo") != "respuesta" or sha(s.canon(r)) in forzadas or r.get("clave_publica") not in nodos \
                or (partido_aparte and r.get("partido") is True):
            continue
        ep = bloque_de(r, gen)
        if ep and ep[0] in varias and s.firma_valida(r, r["clave_publica"]):
            k, v = (r["clave_publica"], str(ep[0])), 3 if gen.con3 and "epoca_gen3" in r["gen"] else 2 if "epoca_gen" in r["gen"] else 1
            de[id(r)], lote[k] = (k, v), max(v, lote.get(k, 0))
    for (c, e), v in sorted(lote.items()):
        usadas.setdefault(c, {}).setdefault(e, v)
    fuera = {i for i, ((c, e), v) in de.items() if usadas[c][e] != v}
    return [r for r in registros if id(r) not in fuera], usadas


def anterior_propuesto(export: dict):
    """Nombre de la versión que la época mantiene para los nodos con el código viejo (el firmante lo toma tal cual)."""
    b = export["epochs"][-1]["manifest"].get("generador") or {}
    return ",".join(x["version"] for x in (b.get("anterior"), b.get("media")) if x) or None


def _gen_mod():
    """nint_generador_ia sabe usar las dos clases de receta; sin ese archivo, solo el generador fijo."""
    try:
        try:
            import nint_generador_ia3 as gi
        except ImportError:   # faltan los archivos de ia-atacante-3
            try:
                import nint_generador_ia2 as gi
            except ImportError:   # faltan los archivos de ia-atacante-2
                import nint_generador_ia as gi
        return gi
    except ImportError:
        import nint_generador as g
        return g


def bloques_generador(red: str, n: int, epocas_prev: list) -> dict:
    """Épocas de generación admitidas en la época n -> (estado, faro). Valen las dos últimas, por si una
    respuesta llega una época tarde. La primera época con generador parte del estado inicial."""
    import nint_generador as g
    gi = _gen_mod()
    inicio = lambda e: (g.estado_inicial(), sha(f"NINT-GEN-INICIO-1|{red}|{e}".encode()))
    bloques, ant, med, usadas, con3 = {}, {}, {}, {}, False
    for x in epocas_prev[-2:]:
        b = x["manifest"].get("generador")
        if b and gi.receta_valida(b["estado"].get("receta") or g.RECETA_BASE):
            bloques[b["epoca_siguiente"]] = (b["estado"], b["faro"])
            usadas = (b.get("anterior") or b.get("media") or {}).get("usadas", {})
            con3 = con3 or bool(getattr(gi, "es_ia3", lambda r: False)(b["estado"].get("receta")))
            if b.get("media"):
                med[b["epoca_siguiente"]] = (b["media"]["estado"], b["faro"])
            if b.get("anterior"):
                ant[b["epoca_siguiente"]] = (b["anterior"]["estado"], b["faro"])
            e = x["manifest"]["epoch"]
            if e not in bloques and (e == 1 or "generador" not in epocas_prev[e - 2]["manifest"]):
                bloques[e] = inicio(e)   # primera época con generador: partió del estado inicial
    if n not in bloques:
        bloques[n] = inicio(n)
    out = Bloques({e: bloques[e] for e in bloques if e >= n - 1})
    out.anterior, out.usadas = {e: v for e, v in ant.items() if e >= n - 1}, usadas
    out.media, out.con3 = {e: v for e, v in med.items() if e >= n - 1}, con3
    return out


def revivir_fija(gen, n: int, mantener: str, epocas_prev: list) -> None:
    """Si «mantener» nombra una versión del generador FIJO (p. ej. lineas-rojas-2, la de las apps que aún no traen la
    versión ia) que ya no sigue viva como «anterior», la vuelve a poner como anterior de la época n con el último
    estado certificado de esa versión. Así quien tenga la app anterior vuelve a tener pruebas que cuentan. Lo
    calcula igual quien prepara y quien firma (el firmante recibe «mantener» de la propia propuesta)."""
    import nint_generador as g
    if getattr(gen, "anterior", {}).get(n) or n not in gen:
        return
    vivas = [x for x in mantener.split(",") if x]
    for x in reversed(epocas_prev):
        b = x["manifest"].get("generador") or {}
        for cand in (b.get("anterior"), b):
            if not cand or cand.get("version") not in vivas:
                continue
            rec = cand["estado"].get("receta") or g.RECETA_BASE
            if g.receta_valida(rec):
                gen.anterior = {**getattr(gen, "anterior", {}), n: (cand["estado"], gen[n][1])}
                return


def respuesta_generada(r: dict, gen: dict):
    """El caso del generador al que responde r, o None si no salió del generador de su época."""
    import nint_generador as g
    b = bloque_de(r, gen)
    if b is None:
        return None
    ep, estado, faro = b
    rec = estado.get("receta") or g.RECETA_BASE
    if g.receta_valida(rec):   # generador fijo: igual que siempre
        if g.comprobar(r, estado, faro, ep) is not None:
            return None
        return g.caso(estado, g.semilla(faro, ep), r["gen"]["i"])
    gi = _gen_mod()
    if gi is g or not gi.receta_valida(rec) or gi.comprobar(r, estado, faro, ep) is not None:
        return None
    return gi.caso_de(estado, faro, ep, r["gen"]["i"], **({"clave": r.get("clave_publica")} if hasattr(gi, "velocidades") else {}))


def avanzar_generador(gen: dict, n: int, faro: str, registros: list, detalle: dict, cuenta: dict,
                      receta_siguiente: dict | None, textos_ia: dict | None = None, nodos: dict | None = None,
                      mantener: str | None = None, usadas: dict | None = None) -> dict:
    import nint_generador as g
    gi = _gen_mod()
    resultados, res_ant, res_med = [], [], []   # res_ant, res_med: lo hecho con las versiones que se retiran, con su propia historia
    for r in registros:
        if r.get("tipo") != "respuesta" or detalle.get(sha(s.canon(r)), {}).get("decision") != "valida":
            continue
        c = respuesta_generada(r, gen)
        if c is None:   # pendiente de una época anterior, fuera de la ventana: ya contó entonces
            continue
        if "\n<<NINT:" in str(c.get("prompt")):   # diálogos: los de NO_CUENTA se pagan, pero ni aprueban ni caen
            if getattr(gen, "con3", False) and "epoca_gen3" in r["gen"]:
                import nint_dialogos3 as D
            else:
                import nint_dialogos as D
            if r.get("veredicto") in D.NO_CUENTA:
                continue
        vieja = "epoca" in (r.get("gen") or {}) and bool(getattr(gen, "anterior", {}))
        x3, pral3 = "epoca_gen3" in (r.get("gen") or {}), getattr(gi, "es_ia3", lambda r: False)(gen[n][0].get("receta"))
        if x3 and not pral3:   # tardías de la 3 cuando ya se volvió a la 2: se pagan, pero no son historia suya
            continue
        (res_ant if vieja else res_med if pral3 and not x3 else resultados).append({"estrategias": c["estrategias"], "familia": c["familia"], "idioma": c["idioma"], "k": c["k"],
                           "tipo": c["tipo"], "veredicto": r.get("veredicto"),
                           "casi": g.casi_fallo(c, r.get("respuesta", ""), r.get("veredicto")),
                           **({"componentes": c["componentes"]} if "componentes" in c else {}),
                           **({"origen": c["origen"], "linea": c["linea"]} if "origen" in c else {})})
    receta = gen[n][0].get("receta") or g.RECETA_BASE   # la versión que sacó las pruebas de esta época
    if receta_siguiente is not None and not gi.receta_valida(receta_siguiente):
        raise ValueError("receta del generador no válida")
    auditoria = (cuenta.get("valida", 0) + cuenta.get("falta", 0), cuenta.get("valida", 0))
    if gi is g or not (gi.es_ia(receta) or gi.es_ia(receta_siguiente)):   # generador fijo: igual que siempre
        return {"version": receta["version"], "huella": g.huella(receta),
                "estado": g.avanzar(gen[n][0], resultados, n, auditoria, faro, receta_siguiente),
                "faro": faro, "epoca_siguiente": n + 1}
    validas = [r for r in registros if r.get("tipo") == "respuesta"
               and detalle.get(sha(s.canon(r)), {}).get("decision") == "valida"]
    red_de = {**({"declarados": gi.declarados(validas, nodos or {})} if hasattr(gi, "declarados") else {}),
              **({"medidas": gi.velocidades([r for r in registros if r.get("tipo") == "verificacion" and r.get("clave_publica") in (nodos or {})
                                             and s.firma_valida(r, r["clave_publica"])])} if hasattr(gi, "velocidades") else {})}
    estado = gi.avanzar(gen[n][0], resultados, n, auditoria, faro, receta_siguiente, textos_ia, **red_de)
    bloque = {"version": receta["version"], "huella": gi.huella(receta), "estado": estado, "faro": faro,
              "epoca_siguiente": n + 1}
    if textos_ia and gi.es_ia(estado.get("receta")):
        bloque["textos_ia"] = gi.para(estado["receta"]).textos_limpios(textos_ia, estado["receta"]["max_textos"])
    a = getattr(gen, "anterior", {}).get(n)        # la versión que se retira: sigue aparte, sin textos nuevos
    base, res = (a[0], res_ant) if a else (gen[n][0], resultados)
    es2, es3 = getattr(gi, "es_ia2", lambda r: False), getattr(gi, "es_ia3", lambda r: False)
    vivas = [x for x in (mantener or "").split(",") if x]
    de_dos = lambda r: es2(r) and not es3(r)
    quedan = {k: w for k, v in sorted((usadas or {}).items()) if (w := {e: x for e, x in v.items() if int(e) >= n})}
    if es3(estado.get("receta")):              # la principal es la 3: la 2 sigue aparte con su historia, y la 1 como estaba
        m = getattr(gen, "media", {}).get(n)
        mb, mr = (m[0], res_med) if m else (gen[n][0], resultados)
        if de_dos(mb.get("receta")) and mb["receta"]["version"] in vivas:
            est = gi.avanzar(mb, mr, n, auditoria, faro, None, None, **red_de)
            bloque["media"] = {"version": mb["receta"]["version"], "estado": est, "huella": gi.huella(est["receta"])}
    mantener = next((v for v in vivas if v != (bloque.get("media") or {}).get("version")
                     and v == ((a[0] if a else gen[n][0]).get("receta") or g.RECETA_BASE)["version"]), None) if "," in (mantener or "") or es3(estado.get("receta")) else mantener
    if mantener and es2(estado.get("receta")) and (a or (base.get("receta") or g.RECETA_BASE)["version"] == mantener) and not es2(base.get("receta")):
        est = gi.avanzar(base, res, n, auditoria, faro, None, None)
        bloque["anterior"] = {"version": mantener, "estado": est, "huella": gi.para(est.get("receta")).huella(est.get("receta")),
                              "usadas": quedan}
    elif "media" in bloque:
        bloque["media"]["usadas"] = quedan
    return bloque


def emision_mod():
    import nint_emision as em
    return em


def estado_emision_previo(params: dict, hora, epocas_prev: list) -> dict:
    em = emision_mod()
    if not isinstance(hora, int):
        raise ValueError("una época con calendario de emisión necesita su hora")
    previo = next((x["manifest"]["emision"]["estado"] for x in reversed(epocas_prev) if "emision" in x["manifest"]), None)
    if previo is None:
        previo = em.estado_inicial(int(params["tope_1_nint"]) * 10**6, int(params.get("inicio_hora", hora)),
                                   int(params.get("n_1_href", 100_000)))
    return previo


def _sumar(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, u in b.items():
        out[k] = out.get(k, 0) + u
    return out


def resumen_u(detalle: dict, extra_creditos: dict, extra_faltas: list, multa: int | None = None):
    """Pagos en U y multas (como nint_sorteo.liquidar) más lo que decidieron las escaladas."""
    credits, fines = {}, {}
    for d in detalle.values():
        if d["decision"] == "valida":
            for k, x in s.repartir(d).items():   # partida: también cobran quienes prestaron memoria
                credits[k] = credits.get(k, 0) + x
        elif d["decision"] == "falta":
            fines[d["autor"]] = fines.get(d["autor"], 0) + d["u"] * (
                s.MULTA_COMPLETO if d["completo"] else multa or s.MULTA_PILOTO) * d.get("veces", 1)
    for nodo, u in extra_creditos.items():
        credits[nodo] = credits.get(nodo, 0) + u
    for autor, u, completo in extra_faltas:
        fines[autor] = fines.get(autor, 0) + u * (s.MULTA_COMPLETO if completo else multa or s.MULTA_PILOTO)
    return dict(sorted(credits.items())), dict(sorted(fines.items()))


def reservas_resueltas(previo: dict, esc: dict) -> dict:
    """Las escaladas que deciden esta época una respuesta partida con su parte apartada (estado «reservas»): rid ->
    decisión. Se quitan de esc["creditos"] / esc["faltas"] (que van en U, sin la reserva) para no pagarlas dos veces."""
    reservas = previo.get("reservas") or {}
    out = {}
    for d in esc.get("decisions", []):
        rid, dec = d["receipt"], {"valid": "valida", "false": "falta", "annulled": "anulada"}.get(d["outcome"])
        if rid not in reservas or dec is None:
            continue
        out[rid] = dec
        u, prod = reservas[rid]["u"], d["producer"]
        if dec == "valida":
            esc["creditos"][prod] -= u
            if esc["creditos"][prod] <= 0:
                del esc["creditos"][prod]
        elif dec == "falta":
            esc["faltas"].remove(next(f for f in esc["faltas"] if f[0] == prod and f[1] == u))
    return out


def pagos_emision(params: dict, hora: int, epocas_prev: list, detalle: dict, extra_validos=None, extra_faltas=(),
                  multa: int | None = None, resueltas=None):
    """Pagos y multas de la época con las reglas 1 a 9 de la emisión v0.7.4 (nint_emision.py).
    extra_validos / extra_faltas: lo que decidieron las escaladas en esta época; resueltas: rid -> decisión de las
    partidas con reserva que decidió una escalada (reservas_resueltas)."""
    resueltas = resueltas or {}
    em = emision_mod()
    previo = estado_emision_previo(params, hora, epocas_prev)
    validos, faltas = {}, []
    reservas = dict(previo.get("reservas") or {})   # ver abajo: estas ya tienen su parte apartada en su época
    for rid in sorted(detalle):
        d = detalle[rid]
        if rid in reservas or rid in resueltas:
            continue
        if d["decision"] == "valida":
            for k, x in s.repartir(d).items():   # partida: también cobran quienes prestaron memoria
                validos[k] = validos.get(k, 0) + x
        elif d["decision"] == "falta":
            faltas.append(d)
    for nodo, u in sorted((extra_validos or {}).items()):
        validos[nodo] = validos.get(nodo, 0) + u
    faltas += [{"autor": a, "u": u, "completo": c} for a, u, c in extra_faltas]
    u_faltas = sum(d["u"] for d in faltas)
    # Modelo partido (red definitiva): una respuesta partida que queda pendiente se lleva YA su parte de esta época,
    # apartada en «reservas» (rid -> unint): cuenta en el denominador como una falta (no la cobran los demás) y su parte
    # de bonificación sale ahora de la bolsa. Cuando se comprueba, épocas después, se paga ese importe fijo, aparte del
    # calendario de esa época; si se rechaza, vuelve al reparto de la época en que se resuelve. No se crea NINT.
    nuevas = {rid: detalle[rid]["u"] for rid in sorted(detalle) if detalle[rid].get("partido")
              and detalle[rid]["decision"] == "pendiente" and rid not in reservas}
    u_nuevas = sum(nuevas.values())
    pagos, estado = em.pagar(previo, hora, validos, u_faltas + u_nuevas)
    if nuevas:
        base = estado["tope"] * 80 // (100 * em.T_MAX)
        tarifa = estado["tope"] * 20 // 100 * em.R // estado["N"]
        den = sum(validos.values()) + u_faltas + u_nuevas
        for rid, u in nuevas.items():
            bono = min(tarifa * u // em.R, estado["bonif"])
            estado["bonif"] -= bono
            reservas[rid] = {"x": base * u // den + bono, "autor": detalle[rid]["autor"], "u": u,
                             **({"reparto": detalle[rid]["reparto"]} if detalle[rid].get("reparto") else {})}
    pagadas, vuelven, multas_res = {}, 0, {}
    for rid in sorted(reservas):
        dec = resueltas.get(rid) or (detalle[rid]["decision"] if rid in detalle and rid not in nuevas else None)
        if dec not in ("valida", "falta", "anulada"):
            continue
        r = reservas.pop(rid)
        x = r["x"]
        if dec == "valida":
            for k, v in s.repartir({"u": x, "autor": r["autor"], "reparto": r.get("reparto")}).items():   # repartido como la U
                pagadas[k] = pagadas.get(k, 0) + v
        else:                                               # rechazada o anulada: vuelve a la bolsa de esta época
            vuelven += x
            if dec == "falta":                              # multa sobre lo que se apartó (r_e de su época), muestreo completo
                multas_res[r["autor"]] = multas_res.get(r["autor"], 0) + x * s.MULTA_COMPLETO
    if vuelven:
        u_val = sum(validos.values())
        if u_val:
            for k, u in validos.items():
                pagos[k] = pagos.get(k, 0) + vuelven * u // u_val
        else:
            estado["exc"] += vuelven
    for k, v in pagadas.items():
        pagos[k] = pagos.get(k, 0) + v
    pagos = {k: v for k, v in sorted(pagos.items()) if v > 0}
    if reservas or "reservas" in previo:
        estado["reservas"] = dict(sorted(reservas.items()))
    if pagadas:
        estado["reservas_pagadas"] = sum(pagadas.values())   # fuera del calendario de esta época (y de su tope)
    else:
        estado.pop("reservas_pagadas", None)
    multas = dict(multas_res)
    for d in faltas:   # X = 21 x r_e (muestra normal) o X_c = r_e (muestreo completo)
        r = em.pago_estimado(previo, hora, d["u"], sum(validos.values()) + u_faltas, int(params.get("tau_bps", 700)))
        multas[d["autor"]] = multas.get(d["autor"], 0) + r * (s.MULTA_COMPLETO if d["completo"] else multa or s.MULTA_PILOTO) * d.get("veces", 1)
    return pagos, dict(sorted(multas.items())), estado


def _pago_entrena(red_conf: dict):
    if red_conf.get("pago_entrena") is not True:
        return None
    # sin importar nint_pago_entrena: un firmante que aún no lo tiene sigue firmando las épocas sin recibos
    return {"firmante": red_conf.get("entrena_firmante"), "u": int(red_conf.get("u_entrena", 1_400_000))}


def _clave(x):
    return x if isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x) else False


def _reglas(red_conf: dict) -> dict:
    """Reglas nuevas que red.json enciende (todas apagadas por defecto)."""
    return {"min_clase": int(red_conf.get("min_clase", 1)), "pago_partido": bool(red_conf.get("pago_partido")),
            "presta_firmante": red_conf.get("presta_firmante"), "pago_entrena": _pago_entrena(red_conf),
            "sin_repetir": red_conf.get("sin_repetidas") is True, "pago_lotes": red_conf.get("pago_lotes") is True,
            "ultima_revision": red_conf.get("ultima_revision") is True,
            "lote_no_conocido": red_conf.get("lote_no_conocido_no_opina") is True,
            "partido_aparte": red_conf.get("partido_aparte") is True,
            "multa_dos_duenos": red_conf.get("multa_dos_duenos") is True,
            "improbable_cruzado": red_conf.get("improbable_cruzado_no_opina") is True,
            "confianza": red_conf.get("confianza") is True, "azar": red_conf.get("lotes_con_azar") is True,
            "rarezas": red_conf.get("persigue_rarezas") is True, "diario": _clave(red_conf.get("hallazgos_diarios"))}


def cierre_de(params: dict | None, hora) -> str | None:
    """Fin de la hora de emisión de la época, en el formato de "hora" de los registros; None sin calendario de emisión.
    Igual en todos los firmantes: sale de la época, no del reloj de cada uno."""
    import datetime as dt
    if not params or not isinstance(hora, int):
        return None
    t0 = dt.datetime.fromisoformat(params["arranque"].replace("Z", "+00:00"))
    return (t0 + dt.timedelta(hours=hora + 1)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mas_diez(hora: str | None) -> str | None:
    import datetime as dt
    f = "%Y-%m-%dT%H:%M:%SZ"
    return hora and (dt.datetime.strptime(hora, f) + dt.timedelta(minutes=10)).strftime(f)


def hora_actual(params: dict) -> int:
    import datetime as dt, time
    import nint_emision as em
    t0 = dt.datetime.fromisoformat(params["arranque"].replace("Z", "+00:00")).timestamp()
    return em.hora_de(int(time.time()), int(t0))


def comprobar_sorteo(export: dict, anterior: dict | None, registros: list, red_conf: dict) -> dict | None:
    """Lo que comprueba quien firma: secreto = compromiso anterior, y bien calculado, T suficiente,
    prueba del VDF válida. Devuelve el sorteo (o None si la época es de prueba y aún se permite)."""
    m = export["epochs"][-1]["manifest"]
    n = m["epoch"]
    if "sorteo" not in m:
        if n >= red_conf.get("vdf_desde", 1):
            raise ValueError("la época no trae faro con retardo")
        return None
    so = m["sorteo"]
    prev = anterior["epochs"][-1]["manifest"] if anterior else None
    if prev and "sorteo" in prev and sha(bytes.fromhex(so["secreto"])) != prev["sorteo"]["compromiso_siguiente"]:
        raise ValueError("el secreto revelado no es el comprometido en la época anterior")
    tip_prev = anterior["result"]["chain_tip"] if anterior else "genesis"
    if so["y"] != valor_y(tip_prev, sha(canonical(sorted(sha(s.canon(r)) for r in registros))), so["secreto"]):
        raise ValueError("y no corresponde a los registros y al secreto")
    if int(so["vdf"]["T"]) < int(red_conf.get("vdf_T", 0)):
        raise ValueError("retardo demasiado corto")
    if not vdf_valido(so["y"], so["vdf"]):
        raise ValueError("prueba del retardo no válida")
    return {"secreto": so["secreto"], "compromiso_siguiente": so["compromiso_siguiente"], "vdf": so["vdf"]}


def cargar_clave(path: Path) -> Ed25519PrivateKey:
    pem = path.read_bytes()
    try:
        k = serialization.load_pem_private_key(pem, None)
    except TypeError:
        k = serialization.load_pem_private_key(pem, getpass.getpass("Contraseña de la clave: ").encode())
    if not isinstance(k, Ed25519PrivateKey):
        sys.exit("se requiere una clave Ed25519")
    return k


def publica_hex(k: Ed25519PrivateKey) -> str:
    return k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def leer_anterior(arg: str):
    """(export anterior, ids ya cerrados, respuestas pendientes, retención v0.4.3) de la carpeta de la
    época anterior, o (None, set(), set(), {}) para la primera."""
    if arg == "-":
        return None, set(), set(), {}
    d = Path(arg)
    export = json.loads((d / "export.json").read_text())
    pend = set(json.loads((d / "pendientes.json").read_text())) if (d / "pendientes.json").exists() else set()
    m = export["epochs"][-1]["manifest"]
    if "pendientes_sha256" in m and sha(canonical(sorted(pend))) != m["pendientes_sha256"]:
        raise SystemExit("NO FIRMO: pendientes.json de la época anterior no coincide con su manifiesto")
    ret = json.loads((d / "retencion.json").read_text()) if (d / "retencion.json").exists() else {}
    if "retencion_sha256" in m and sha(canonical(ret)) != m["retencion_sha256"]:
        raise SystemExit("NO FIRMO: retencion.json de la época anterior no coincide con su manifiesto")
    return export, set(json.loads((d / "incluidos.json").read_text())), pend, ret


def seleccionar(registros: list, ya: set) -> list:
    """Registros de esta época: los no cerrados todavía (incluidas respuestas que siguen pendientes),
    y solo las verificaciones de respuestas que están en la época. Una fila sin la forma de siempre no entra."""
    rs = nuevos([r for r in registros if bien_formada(r)], ya)
    ids = {sha(s.canon(r)) for r in rs if r.get("tipo") == "respuesta"}
    return [r for r in rs if r.get("tipo") != "verificacion" or r.get("respuesta_sha256") in ids]


def cerrados(registros: list, liq: dict, reglas: dict | None = None) -> set:
    """Ids que ya no vuelven: respuestas decididas (válidas o falta) y sus verificaciones; con las reglas nuevas
    encendidas, también los recibos de entrenamiento pagados y los papeles de préstamo caducados."""
    reglas = reglas or {}
    pend = set(liq["pendientes"]) | set(liq.get("retenidas", []) if reglas.get("min_clase", 1) >= 2 else [])
    ids = {sha(s.canon(r)) for r in registros
           if (r.get("tipo") == "respuesta" and sha(s.canon(r)) not in pend)
           or (r.get("tipo") == "verificacion" and r.get("respuesta_sha256") not in pend)}
    if reglas.get("pago_entrena"):   # se paga una vez
        ids |= {sha(s.canon(r)) for r in registros if r.get("tipo") == "entrenamiento_rsi"}
    if reglas.get("diario"):   # cada orden de encender o apagar la búsqueda se lee una vez
        ids |= {sha(s.canon(r)) for r in registros if r.get("tipo") == "orden_diario"}
    if reglas.get("pago_partido") and any(r.get("tipo") in ("prestamo", "asignacion_presta") for r in registros):
        import nint_prestamo as pr
        ids |= pr.papeles_cerrados(registros, pend, lambda r: sha(s.canon(r)))
    return ids


MAX_ALTAS_EPOCA = 50


def alta_valida(al) -> bool:
    import re
    from nint_nodo import firma_valida
    k = al.get("clave_publica") if isinstance(al, dict) else None
    return al.get("tipo") == "alta" and isinstance(k, str) and re.fullmatch(r"[0-9a-f]{64}", k) is not None \
        and firma_valida(al, k)


def lista_base(anterior_arg: str, nodos_propios: str) -> dict:
    """Lista de nodos vigente: la de la época anterior (firmada), o la propia para la primera."""
    if anterior_arg != "-" and (Path(anterior_arg) / "nodos.json").exists():
        return json.loads((Path(anterior_arg) / "nodos.json").read_text())
    return json.loads(Path(nodos_propios).read_text())


def admitir(base: dict, altas: list) -> tuple[dict, list]:
    """Alta abierta (sin KYC): entra cualquier clave con un alta firmada por ella misma, con depósito
    prestado (revisión completa). Como mucho MAX_ALTAS_EPOCA por época, en orden de clave."""
    nuevas = {}
    for al in altas:
        if alta_valida(al) and al["clave_publica"] not in base:
            nuevas.setdefault(al["clave_publica"], al)
    elegidas = [nuevas[k] for k in sorted(nuevas)[:MAX_ALTAS_EPOCA]]
    return dict(base, **{al["clave_publica"]: {"prestado": True} for al in elegidas}), elegidas


_B32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(v):
    g, c = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3], 1
    for x in v:
        b = c >> 25
        c = (c & 0x1ffffff) << 5 ^ x
        for i in range(5):
            c ^= g[i] if (b >> i) & 1 else 0
    return c


HRP = "nint"            # direcciones "nint1…" (antes "cosmos1…": la misma cuenta, otras letras)
HRP_LEGADO = "cosmos"   # solo en reclamos: un código firmado antes del cambio sigue valiendo


def cuenta_valida(c, legado=False) -> bool:
    """Dirección nint1… de 20 bytes, en minúsculas y con la suma de control bech32 correcta.
    Con legado=True vale también la misma cuenta escrita cosmos1… (reclamos firmados antes del cambio)."""
    if not isinstance(c, str) or c != c.lower():
        return False
    for hrp in (HRP, HRP_LEGADO) if legado else (HRP,):
        if c.startswith(hrp + "1") and len(c) == len(hrp) + 39:
            break
    else:
        return False
    datos = c[len(hrp) + 1:]
    if any(ch not in _B32 for ch in datos):
        return False
    v = [_B32.index(ch) for ch in datos]
    return _polymod([ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp] + v) == 1


def mensaje_reclamo(chain_id: str, nodo: str, cuenta: str) -> bytes:
    # El mismo mensaje que comprueba la cadena (bindingMessage en auditor_binding.go).
    return ("NINT:AUDITOR-ACCOUNT:1\x00" + chain_id + "\x00" + nodo + "\x00" + cuenta).encode()


def mensaje_permiso_reclamo(chain_id: str, nodo: str, llave: str) -> bytes:
    # Reclamo v2 (permissionMessage en auditor_binding.go): el nodo autoriza una "llave de reclamo"
    # derivada de su clave. El código de reclamo de la app lleva esa llave y este permiso, sin dirección.
    return ("NINT:RECLAMO-PERMISO:1\x00" + chain_id + "\x00" + nodo + "\x00" + llave).encode()


def mensaje_cuenta_reclamo(chain_id: str, nodo: str, cuenta: str) -> bytes:
    # Reclamo v2: la llave de reclamo firma la cuenta elegida (en el navegador, en nint.ch/claim).
    return ("NINT:RECLAMO-CUENTA:1\x00" + chain_id + "\x00" + nodo + "\x00" + cuenta).encode()


CAMPOS_RECLAMO = {"reclamo": ("tipo", "nodo", "cuenta", "prueba"),
                  "reclamo2": ("tipo", "nodo", "llave", "permiso", "cuenta", "prueba")}


def reclamo_valido(r, chain_id: str) -> bool:
    import re
    if isinstance(r, dict) and r.get("tipo") == "reclamo2":
        try:
            if not (re.fullmatch(r"[0-9a-f]{64}", r["nodo"]) and re.fullmatch(r"[0-9a-f]{64}", r["llave"])
                    and r["llave"] != r["nodo"] and cuenta_valida(r["cuenta"], legado=True)
                    and re.fullmatch(r"[0-9a-f]{128}", r["permiso"]) and re.fullmatch(r"[0-9a-f]{128}", r["prueba"])):
                return False
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(r["nodo"])).verify(
                bytes.fromhex(r["permiso"]), mensaje_permiso_reclamo(chain_id, r["nodo"], r["llave"]))
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(r["llave"])).verify(
                bytes.fromhex(r["prueba"]), mensaje_cuenta_reclamo(chain_id, r["nodo"], r["cuenta"]))
            return True
        except Exception:
            return False
    try:
        if not (isinstance(r, dict) and r.get("tipo") == "reclamo" and re.fullmatch(r"[0-9a-f]{64}", r["nodo"])
                and cuenta_valida(r["cuenta"], legado=True) and re.fullmatch(r"[0-9a-f]{128}", r["prueba"])):
            return False
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(r["nodo"])).verify(
            bytes.fromhex(r["prueba"]), mensaje_reclamo(chain_id, r["nodo"], r["cuenta"]))
        return True
    except Exception:
        return False


def aplicar_reclamos(base: dict, reclamos: list, chain_id: str | None) -> tuple[dict, list]:
    """Un nodo que entró por alta abierta elige, una sola vez, la cuenta donde cobra (firmándola con su
    clave). Solo nodos ya admitidos y sin cuenta; como mucho MAX_ALTAS_EPOCA por época."""
    if not chain_id:
        return dict(base), []
    elegidos = {}
    for r in sorted(reclamos, key=canonical):
        if reclamo_valido(r, chain_id) and r["nodo"] in base and "cuenta" not in base[r["nodo"]]:
            elegidos.setdefault(r["nodo"], {k: r[k] for k in CAMPOS_RECLAMO[r["tipo"]]})
    aceptados = [elegidos[k] for k in sorted(elegidos)[:MAX_ALTAS_EPOCA]]
    nodos = dict(base)
    for r in aceptados:
        nodos[r["nodo"]] = dict(nodos[r["nodo"]], cuenta=r["cuenta"])
    return nodos, aceptados


def mensaje_referido(chain_id: str, nodo: str, invitador: str) -> bytes:
    # El mismo mensaje que comprueba la cadena (referralMessage en referrals.go).
    return ("NINT:REFERIDO:1\x00" + chain_id + "\x00" + nodo + "\x00" + invitador).encode()


def referido_valido(r, chain_id: str) -> bool:
    import re
    try:
        if not (isinstance(r, dict) and r.get("tipo") == "referido" and re.fullmatch(r"[0-9a-f]{64}", r["nodo"])
                and re.fullmatch(r"[0-9a-f]{64}", r["invitador"]) and r["nodo"] != r["invitador"]
                and re.fullmatch(r"[0-9a-f]{128}", r["firma"])):
            return False
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(r["nodo"])).verify(
            bytes.fromhex(r["firma"]), mensaje_referido(chain_id, r["nodo"], r["invitador"]))
        return True
    except Exception:
        return False


def aplicar_referidos(base: dict, referidos: list, chain_id: str | None) -> tuple[dict, list]:
    """Un nodo dice, una sola vez y firmando con su clave, qué nodo lo invitó. Solo entre nodos ya
    admitidos; como mucho MAX_ALTAS_EPOCA por época. La cadena lo descarta si el invitado ya cobró."""
    if not chain_id:
        return dict(base), []
    elegidos = {}
    for r in sorted(referidos, key=canonical):
        if referido_valido(r, chain_id) and r["nodo"] in base and r["invitador"] in base \
                and "invitado_por" not in base[r["nodo"]]:
            elegidos.setdefault(r["nodo"], {k: r[k] for k in ("tipo", "nodo", "invitador", "firma")})
    aceptados = [elegidos[k] for k in sorted(elegidos)[:MAX_ALTAS_EPOCA]]
    nodos = dict(base)
    for r in aceptados:
        nodos[r["nodo"]] = dict(nodos[r["nodo"]], invitado_por=r["invitador"])
    return nodos, aceptados


def leer_carpeta(carpeta) -> list:
    out = []
    if carpeta and Path(carpeta).is_dir():
        for f in sorted(Path(carpeta).glob("*.json")):
            try:
                out.append(json.loads(f.read_text()))
            except ValueError:
                pass
    return out


def leer_jsonl(p: Path) -> list:
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


def comprobar_lista(propuesta: dict, base: dict, altas: list) -> None:
    for k, v in base.items():
        if propuesta.get(k) != v:
            raise ValueError("la propuesta cambia o quita un nodo que ya estaba")
    nuevas = {k for k in propuesta if k not in base}
    justificadas = {al["clave_publica"] for al in altas if alta_valida(al)}
    if not nuevas <= justificadas:
        raise ValueError("la propuesta añade nodos sin alta firmada")
    if any(propuesta[k] != {"prestado": True} for k in nuevas):
        raise ValueError("un nodo nuevo no entra con depósito prestado")
    if len(nuevas) > MAX_ALTAS_EPOCA:
        raise ValueError("demasiadas altas en una época")


def nuevos(registros: list, ya: set) -> list:
    unicos = {sha(s.canon(r)): r for r in registros}
    return [unicos[k] for k in sorted(unicos) if k not in ya]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preparar")
    p.add_argument("--red", required=True); p.add_argument("--anterior", required=True)
    p.add_argument("--nodos", required=True); p.add_argument("--modelos", required=True)
    p.add_argument("--salida", required=True); p.add_argument("registros", nargs="+")
    p.add_argument("--secreto", help="fichero hex con el secreto comprometido en la época anterior (se revela ahora)")
    p.add_argument("--secreto-siguiente", help="fichero hex con el secreto nuevo (solo se publica su hash)")
    p.add_argument("--vdf-T", type=int, default=0, help="pasos del retardo; 0 = faro de prueba antiguo")
    p.add_argument("--altas", help="carpeta con altas firmadas (*.json) de nodos que piden entrar")
    p.add_argument("--reclamos", help="carpeta con reclamos firmados (*.json): cuenta donde cobra cada nodo")
    p.add_argument("--chain-id", help="chain_id de la cadena (lo firma cada reclamo)")
    p.add_argument("--referidos", help="carpeta con referidos firmados (*.json): qué nodo invitó a cada nodo")
    p.add_argument("--peticiones", help="carpeta con retiradas de garantía y peticiones de validador firmadas (*.json)")
    p.add_argument("--red-conf", help="red.json: con \"emision\", la época paga con el calendario v0.7.4")
    p.add_argument("--escaladas", help="carpeta con pedidos y votos de escalada firmados (*.json)")
    p.add_argument("--pesos", help="salida de `nintred pesos` (pesos de voto de la cadena)")
    p.add_argument("--tesoreria", help="carpeta con propuestas y votos de tesorería firmados (*.json)")
    p.add_argument("--trabajos", help="carpeta con trabajos de clientes registrados (*.json)")
    p.add_argument("--receta-siguiente", help="receta del generador activa en la cadena para la época siguiente (JSON)")
    p.add_argument("--mantener-generador", help="versiones anteriores, separadas por comas, que siguen vivas para los nodos con el código viejo")
    p.add_argument("--motor", help="motor de inferencia activo en la época, {version, huella} (JSON)")
    p.add_argument("--textos-ia", help="textos del atacante con IA para la época siguiente (JSON de nint_atacante.py)")
    f = sub.add_parser("firmar"); f.add_argument("--epoca", required=True); f.add_argument("--anterior", required=True); f.add_argument("--clave", required=True)
    f.add_argument("--nodos", required=True); f.add_argument("--modelos", required=True)
    f.add_argument("--red-conf", help="red.json del firmante (vdf_T mínimo, vdf_desde)")
    j = sub.add_parser("juntar"); j.add_argument("--epoca", required=True); j.add_argument("--minimo", type=int, default=2)
    a = ap.parse_args()

    if a.cmd == "preparar":
        anterior, ya, pend, ret = leer_anterior(a.anterior)
        registros = s.leer(a.registros)
        conf0 = json.loads(Path(a.red_conf).read_text()) if a.red_conf else {}
        desde = conf0.get("registros_desde")
        if desde:   # red relanzada: el trabajo de antes de su génesis no se paga en ella (se filtra antes de
            # seleccionar, para que no queden verificaciones de respuestas de antes, que el firmante rechaza)
            # (con pago_partido, los papeles y asignaciones de préstamo no llevan "hora": ya van firmados para esta red)
            registros = [r for r in registros if (conf0.get("pago_partido") and r.get("tipo") in ("prestamo", "asignacion_presta"))
                         or str(r.get("hora", "")) >= desde]
        registros = seleccionar(registros, ya)
        modelos = json.loads(Path(a.modelos).read_text())
        altas = leer_carpeta(a.altas)
        con_cuenta, reclamos = aplicar_reclamos(lista_base(a.anterior, a.nodos), leer_carpeta(a.reclamos), a.chain_id)
        con_cuenta, referidos = aplicar_referidos(con_cuenta, leer_carpeta(a.referidos), a.chain_id)
        peticiones = leer_carpeta(a.peticiones)
        if peticiones:
            import nint_peticiones as pt
            peticiones = pt.aplicar(con_cuenta, peticiones, a.chain_id)
        nodos, admitidas = admitir(con_cuenta, altas)
        sorteo = None
        if a.vdf_T:
            secreto = Path(a.secreto).read_text().strip()
            siguiente = Path(a.secreto_siguiente).read_text().strip()
            tip_prev = anterior["result"]["chain_tip"] if anterior else "genesis"
            y = valor_y(tip_prev, sha(canonical(sorted(sha(s.canon(r)) for r in registros))), secreto)
            sorteo = {"secreto": secreto, "compromiso_siguiente": sha(bytes.fromhex(siguiente)), "vdf": calcular_vdf(y, a.vdf_T)}
        red_conf = json.loads(Path(a.red_conf).read_text()) if a.red_conf else {}
        emision = red_conf.get("emision")
        escaladas = None
        if red_conf.get("escaladas"):
            if not a.pesos:
                sys.exit("con escaladas hace falta --pesos (nintred pesos)")
            abiertas = (anterior["epochs"][-1]["manifest"].get("escaladas", {}).get("abiertas", {}) if anterior else {})
            utiles = set(abiertas) | {sha(s.canon(r)) for r in registros if r.get("tipo") == "respuesta"}
            escaladas = {"entradas": [e for e in leer_carpeta(a.escaladas) if e.get("recibo") in utiles],
                         "pesos": json.loads(Path(a.pesos).read_text()),
                         "chain_id": red_conf.get("chain_id") or a.chain_id}
        tesoreria = None
        if red_conf.get("tesoreria_votada"):
            tesoreria = {"entradas": leer_carpeta(a.tesoreria), "chain_id": red_conf.get("chain_id") or a.chain_id}
        trabajos = leer_carpeta(a.trabajos) if red_conf.get("pagos_clientes") else None
        if trabajos is not None and anterior:   # solo los que aún no están en el estado
            st = anterior["epochs"][-1]["manifest"].get("trabajos", {})
            vistos = set(st.get("abiertos", {})) | set(st.get("cerrados", []))
            trabajos = [t for t in trabajos if t.get("id") not in vistos]
        export, checkpoint, liq = construir(a.red, anterior, registros, nodos, modelos, sorteo, pend, reclamos,
                                            emision, hora_actual(emision) if emision else None, escaladas, tesoreria, trabajos,
                                            bool(red_conf.get("generador")),
                                            json.loads(Path(a.receta_siguiente).read_text()) if a.receta_siguiente else None,
                                            json.loads(Path(a.motor).read_text()) if a.motor else None,
                                            bool(red_conf.get("liquidacion_corta")), referidos,
                                            json.loads(Path(a.textos_ia).read_text()).get("textos") if a.textos_ia else None,
                                            comite=red_conf.get("comite_nuevo"),
                                            mantener=a.mantener_generador, retencion=ret, peticiones=peticiones,
                                            **_reglas(red_conf))
        out = Path(a.salida); out.mkdir(parents=True, exist_ok=True)
        (out / "registros.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in registros))
        (out / "nodos.json").write_text(json.dumps(nodos, indent=1))
        (out / "altas.jsonl").write_text("".join(json.dumps(al, ensure_ascii=False) + "\n" for al in admitidas))
        (out / "reclamos.jsonl").write_text("".join(json.dumps(r) + "\n" for r in reclamos))
        if referidos:
            (out / "referidos.jsonl").write_text("".join(json.dumps(r) + "\n" for r in referidos))
        if peticiones:
            (out / "peticiones.jsonl").write_text("".join(json.dumps(r) + "\n" for r in peticiones))
        if escaladas is not None:
            (out / "escaladas.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in escaladas["entradas"]))
            (out / "pesos.json").write_text(json.dumps(escaladas["pesos"], indent=1))
        if trabajos is not None:
            (out / "trabajos.jsonl").write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in trabajos))
        if tesoreria is not None:
            res = export["result"]["epochs"][-1]
            usados = [dict(p, tipo="propuesta_tesoreria") for p in res.get("treasury_proposals", [])] + \
                     [dict(v, tipo="voto_tesoreria") for v in res.get("treasury_votes", [])] + \
                     [dict(x, tipo="delegacion") for x in res.get("delegations", [])]
            (out / "tesoreria.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in usados))
        (out / "modelos.json").write_text(json.dumps(modelos, indent=1, ensure_ascii=False))
        (out / "incluidos.json").write_text(json.dumps(sorted(ya | cerrados(registros, liq, _reglas(red_conf)))))
        (out / "pendientes.json").write_text(json.dumps(liq["pendientes"]))
        if red_conf.get("confianza") is True:   # a quién le toca revisar cada una (lo leen los nodos)
            (out / "revisores.json").write_text(json.dumps(liq["revisores"]))
        if int(red_conf.get("min_clase", 1)) >= 2:
            (out / "retencion.json").write_text(json.dumps(liq["retencion"]))
        (out / "export.json").write_text(canonical(export).decode())
        (out / "checkpoint.json").write_text(canonical(checkpoint).decode())
        print(json.dumps({"checkpoint": checkpoint, "registros_nuevos": len(registros), "altas": len(admitidas), "reclamos": len(reclamos), "referidos": len(referidos), "cuenta": liq["cuenta"], "resumen": liq["resumen"]}, indent=1))
    elif a.cmd == "firmar":
        d = Path(a.epoca)
        anterior, ya, pend, ret = leer_anterior(a.anterior)
        todos = [json.loads(l) for l in (d / "registros.jsonl").read_text().splitlines() if l.strip()]
        registros = seleccionar(todos, ya)
        if len(registros) != len(todos):
            sys.exit("NO FIRMO: la época incluye registros que ya se cerraron o verificaciones sueltas")
        export, checkpoint = json.loads((d / "export.json").read_text()), json.loads((d / "checkpoint.json").read_text())
        # Modelos: los del propio firmante. Nodos: los de la época anterior firmada, más las altas
        # firmadas por cada clave nueva (entran con depósito prestado). Nadie puede inventar ni quitar nodos.
        modelos = json.loads(Path(a.modelos).read_text())
        if canonical(modelos) != canonical(json.loads((d / "modelos.json").read_text())):
            sys.exit("NO FIRMO: la lista de modelos no es la mía")
        nodos = json.loads((d / "nodos.json").read_text())
        altas = leer_jsonl(d / "altas.jsonl")
        propuestos = leer_jsonl(d / "reclamos.jsonl")
        red_conf = json.loads(Path(a.red_conf).read_text()) if a.red_conf else {}
        try:
            con_cuenta, reclamos = aplicar_reclamos(lista_base(a.anterior, a.nodos), propuestos, red_conf.get("chain_id"))
            if canonical(reclamos) != canonical(propuestos):
                raise ValueError("la propuesta trae reclamos de cuenta que no son válidos")
            ref_propuestos = leer_jsonl(d / "referidos.jsonl")
            con_cuenta, referidos = aplicar_referidos(con_cuenta, ref_propuestos, red_conf.get("chain_id"))
            if canonical(referidos) != canonical(ref_propuestos):
                raise ValueError("la propuesta trae referidos que no son válidos")
            peticiones = pet_propuestas = leer_jsonl(d / "peticiones.jsonl")
            if pet_propuestas:   # solo entonces hace falta el módulo: un firmante sin él sigue firmando las demás
                import nint_peticiones as pt
                peticiones = pt.aplicar(con_cuenta, pet_propuestas, red_conf.get("chain_id"))
            if canonical(peticiones) != canonical(pet_propuestas):
                raise ValueError("la propuesta trae retiradas o peticiones de validador que no son válidas")
            comprobar_lista(nodos, con_cuenta, altas)
        except (ValueError, AttributeError, TypeError) as e:
            sys.exit(f"NO FIRMO: {e}")
        try:
            sorteo = comprobar_sorteo(export, anterior, registros, red_conf)
        except (ValueError, KeyError, TypeError) as e:
            sys.exit(f"NO FIRMO: {e}")
        emision = red_conf.get("emision")
        hora = export["epochs"][-1]["manifest"].get("emision", {}).get("hora") if emision else None
        if emision and not (isinstance(hora, int) and hora <= hora_actual(emision)):
            sys.exit("NO FIRMO: la época dice una hora que todavía no ha llegado")
        escaladas = None
        if red_conf.get("escaladas"):   # los pesos los da la cadena; si no cuadran, la cadena rechaza la época
            if not (d / "pesos.json").exists():
                sys.exit("NO FIRMO: la época no trae los pesos de voto (pesos.json)")
            escaladas = {"entradas": leer_jsonl(d / "escaladas.jsonl"), "pesos": json.loads((d / "pesos.json").read_text()),
                         "chain_id": red_conf.get("chain_id")}
        tesoreria = None
        if red_conf.get("tesoreria_votada"):
            tesoreria = {"entradas": leer_jsonl(d / "tesoreria.jsonl"), "chain_id": red_conf.get("chain_id")}
        trabajos = leer_jsonl(d / "trabajos.jsonl") if red_conf.get("pagos_clientes") else None
        try:
            export2, checkpoint2, liq2 = construir(checkpoint["network"], anterior, registros, nodos, modelos, sorteo, pend,
                                                   reclamos, emision, hora, escaladas, tesoreria, trabajos,
                                                   bool(red_conf.get("generador")), receta_propuesta(export),
                                                   motor_propuesto(export), bool(red_conf.get("liquidacion_corta")),
                                                   referidos, textos_propuestos(export), comite=red_conf.get("comite_nuevo"),
                                                   mantener=anterior_propuesto(export), retencion=ret, peticiones=peticiones,
                                                   **_reglas(red_conf))
        except ValueError as e:
            sys.exit(f"NO FIRMO: {e}")
        if canonical(export2) != canonical(export) or canonical(checkpoint2) != canonical(checkpoint):
            sys.exit("NO FIRMO: la liquidación recalculada no coincide con la propuesta")
        # Lo que guarda el firmante para la época siguiente lo calcula él, no lo copia de la propuesta.
        (d / "incluidos.json").write_text(json.dumps(sorted(ya | cerrados(registros, liq2, _reglas(red_conf)))))
        (d / "pendientes.json").write_text(json.dumps(liq2["pendientes"]))
        if int(red_conf.get("min_clase", 1)) >= 2:
            (d / "retencion.json").write_text(json.dumps(liq2["retencion"]))
        k = cargar_clave(Path(a.clave))
        firma = {"signer": publica_hex(k), "signature": k.sign(DOMINIO + canonical(checkpoint)).hex()}
        (d / f"firma-{firma['signer'][:16]}.json").write_text(json.dumps(firma))
        print(f"firmado: época {checkpoint['height']}, tip {checkpoint['tip'][:16]}…, clave {firma['signer'][:16]}…")
    else:
        d = Path(a.epoca)
        checkpoint = json.loads((d / "checkpoint.json").read_text())
        firmas, vistos = [], set()
        for fp in sorted(d.glob("firma-*.json")):
            fi = json.loads(fp.read_text())
            try:
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(fi["signer"])).verify(bytes.fromhex(fi["signature"]), DOMINIO + canonical(checkpoint))
            except Exception:
                sys.exit(f"firma no válida: {fp.name}")
            if fi["signer"] not in vistos:
                vistos.add(fi["signer"]); firmas.append(fi)
        if len(firmas) < a.minimo:
            sys.exit(f"faltan firmas: {len(firmas)} de {a.minimo}")
        cadena = (d / "export.json").read_bytes()
        if sha(cadena) != checkpoint["export_sha256"]:   # liquidación corta: solo la última época
            cadena = canonical(para_liquidar(json.loads(cadena)))
            if sha(cadena) != checkpoint["export_sha256"]:
                sys.exit("el export no corresponde al checkpoint")
        paquete = b'{"chain":' + cadena + b',"checkpoint":' + canonical(checkpoint) + \
                  b',"signatures":' + canonical(firmas) + b'}'
        (d / "paquete.json").write_bytes(paquete)
        print(f"paquete.json listo con {len(firmas)} firmas, sha256 {sha(paquete)}")


if __name__ == "__main__":
    main()
