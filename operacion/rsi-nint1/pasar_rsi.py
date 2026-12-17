#!/usr/bin/env python3
"""Pasa el estado del RSI del atacante del piloto a nint-1 y cierra la ronda federada 228 (17 dic).

    sudo python3 pasar_rsi.py mirar      # solo dice qué haría (no cambia nada)
    sudo python3 pasar_rsi.py hacer      # copia previa + cambio
    sudo python3 pasar_rsi.py volver     # deja todo como antes de «hacer»

Qué hace «hacer»:
 1. para nint-atacante-def.timer (y espera a que no corra nint-atacante-def.service);
 2. copia previa: /var/lib/nint-epocas-def/atacante/rsi y /var/lib/nint-rsi-federado -> /root/respaldo-rsi-nint1-<hora>/;
 3. copia /var/lib/nint-epocas/atacante/rsi/ (piloto, intacto) sobre /var/lib/nint-epocas-def/atacante/rsi/ (dueño nintnodo);
 4. en rsi.json: rutas del piloto -> -def; números de época del piloto a 0 («antes de nint-1»); borra ultima_medida;
    el aspirante (si hay) empieza su prueba de nuevo en nint-1 (desde_epoca None, rondas 0). Campeón y adaptadores se quedan;
 5. cierra la ronda 228 con los deltas recibidos (nint_rsi_federado.combinar_ronda, el mismo código que la cerraría):
    con ≥2 válidos deja el adaptador combinado en entrantes/ de -def (entra como aspirante en la próxima renovación);
    la siguiente renovación de nint-1 abre una ronda nueva con su numeración;
 6. vuelve a encender el timer.
No toca la cadena, el buzón, las épocas ni los firmantes. Fuera de xx:05-xx:30 UTC.
"""
import json, os, shutil, subprocess, sys, time
from pathlib import Path

PILOTO = Path("/var/lib/nint-epocas")
DEF = Path("/var/lib/nint-epocas-def")
ORIG, DEST = PILOTO / "atacante/rsi", DEF / "atacante/rsi"
FED = Path("/var/lib/nint-rsi-federado")
CODIGO = Path("/opt/nint-nodo")
TIMER, SERV = "nint-atacante-def.timer", "nint-atacante-def.service"
CLAVES_EPOCA = {"epoca", "desde_epoca", "campeon_desde", "hasta_epoca", "llego_epoca"}
ULTIMO = Path("/root/.respaldo-rsi-nint1-ultimo")


def sh(*a, check=True):
    return subprocess.run(a, check=check, capture_output=True, text=True).stdout.strip()


def traducir(x, cambios, ruta=""):
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if k in CLAVES_EPOCA and isinstance(v, int) and not isinstance(v, bool) and v > 0:
                cambios.append(f"{ruta}.{k}: {v} -> 0"); out[k] = 0
            else:
                out[k] = traducir(v, cambios, f"{ruta}.{k}")
        return out
    if isinstance(x, list):
        return [traducir(v, cambios, f"{ruta}[{i}]") for i, v in enumerate(x)]
    if isinstance(x, str) and x.startswith(str(PILOTO) + "/"):
        n = str(DEF) + x[len(str(PILOTO)):]
        cambios.append(f"{ruta}: {x} -> {n}"); return n
    return x


def nuevo_registro(reg):
    cambios = []
    reg = traducir(reg, cambios)
    if reg.pop("ultima_medida", None) is not None:
        cambios.append("ultima_medida: borrada")
    asp = reg.get("aspirante")
    if isinstance(asp, dict):
        asp.update(desde_epoca=None, rondas=0); asp.pop("ultima_comparacion", None)
        cambios.append(f"aspirante {str(asp.get('sha256'))[:16]}: empieza su prueba en nint-1")
    return reg, cambios


def mirar():
    assert (ORIG / "rsi.json").is_file(), "no está el rsi.json del piloto"
    reg = json.loads((ORIG / "rsi.json").read_text())
    print("campeón del piloto:", (reg.get("campeon") or {}).get("sha256"))
    print("lecciones:", (reg.get("lecciones") or {}).get("n", (reg.get("lecciones") or {}).get("sha256")))
    d = json.loads((DEST / "rsi.json").read_text()) if (DEST / "rsi.json").is_file() else None
    print("campeón ahora en nint-1:", (d or {}).get("campeon"))
    _, cambios = nuevo_registro(reg)
    print("\n".join("  " + c for c in cambios) or "  (sin cambios de época)")
    r = json.loads((FED / "ronda.json").read_text()) if (FED / "ronda.json").is_file() else None
    dd = FED / "deltas" / str((r or {}).get("ronda"))
    print("ronda abierta:", (r or {}).get("ronda"), "deltas:", sorted(p.stem[:16] for p in dd.glob("*.npz")) if dd.is_dir() else [])
    print("timer:", sh("systemctl", "is-active", TIMER, check=False), "servicio:", sh("systemctl", "is-active", SERV, check=False))
    return reg


def hacer():
    reg = mirar()
    hora = time.strftime("%Y%m%d-%H%M%S")
    resp = Path(f"/root/respaldo-rsi-nint1-{hora}")
    sh("systemctl", "stop", TIMER)
    for _ in range(120):
        if sh("systemctl", "is-active", SERV, check=False) not in ("active", "activating"):
            break
        time.sleep(5)
    else:
        sh("systemctl", "start", TIMER); sys.exit("el atacante sigue corriendo: no se cambia nada")
    try:
        resp.mkdir()
        if DEST.exists():
            shutil.copytree(DEST, resp / "rsi-def", symlinks=True)
        shutil.copytree(FED, resp / "federado", symlinks=True)
        ULTIMO.write_text(str(resp))
        if DEST.exists():
            shutil.rmtree(DEST)
        shutil.copytree(ORIG, DEST, symlinks=True)
        nuevo, cambios = nuevo_registro(reg)
        (DEST / "rsi.json").write_text(json.dumps(nuevo, indent=1, ensure_ascii=False))
        (resp / "cambios.txt").write_text("\n".join(cambios))
        sh("chown", "-R", "nintnodo:", str(DEST))
        aviso = None
        if (FED / "ronda.json").is_file():
            sys.path.insert(0, str(CODIGO))
            import nint_rsi_federado as F
            r = json.loads((FED / "ronda.json").read_text())
            aviso = F.combinar_ronda(FED, DEST / "entrantes", Path(r["gguf"]["ruta"]))
            sh("chown", "-R", "nintnodo:", str(DEST / "entrantes"))
            sh("chown", "-R", "nintnodo:nintbuzon", str(FED))
        print("ronda federada:", aviso)
        (resp / "ronda.txt").write_text(json.dumps(aviso))
    finally:
        sh("systemctl", "start", TIMER)
    print("HECHO. Respaldo:", resp)


def volver():
    resp = Path(ULTIMO.read_text().strip())
    sh("systemctl", "stop", TIMER)
    try:
        if DEST.exists():
            shutil.rmtree(DEST)
        if (resp / "rsi-def").exists():
            shutil.copytree(resp / "rsi-def", DEST, symlinks=True)
            sh("chown", "-R", "nintnodo:", str(DEST))
        shutil.rmtree(FED)
        shutil.copytree(resp / "federado", FED, symlinks=True)
        sh("chown", "-R", "nintnodo:nintbuzon", str(FED)); sh("chmod", "2770", str(FED))
    finally:
        sh("systemctl", "start", TIMER)
    print("VUELTO desde", resp)


if __name__ == "__main__":
    {"mirar": mirar, "hacer": hacer, "volver": volver}[sys.argv[1]]()
