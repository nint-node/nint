#!/usr/bin/env python3
"""Comprueba que cada programa de Windows del paquete encuentra sus DLL en un Windows recién instalado.
Uso: comprobar_dll.py CARPETA_DEL_PAQUETE   (sale con 1 y dice cuáles faltan)

Una app de la Store no busca DLL en el PATH: solo en la carpeta del .exe que las carga y en System32. Las que pide un
plugin de una subcarpeta (motor\\lib\\ollama\\vulkan\\ggml-vulkan.dll) también tienen que estar junto al .exe."""
import re
import struct
import sys
from pathlib import Path

# Carpeta del .exe → carpetas cuyos .exe/.dll/.pyd acaban cargados en ese proceso (él y sus plugins).
PROCESOS = {"motor": ["motor"], "motor/lib/ollama": ["motor/lib/ollama", "motor/lib/ollama/vulkan"], "trozo": ["trozo"],
            "python": ["python", "python/DLLs", "python/Lib/site-packages"]}
# Vienen con todo Windows 10/11. El runtime de Visual C++ (msvcp140, vcruntime140…) NO.
SISTEMA = {n + ".dll" for n in """advapi32 bcrypt bcryptprimitives bthprops.cpl cabinet cfgmgr32 comctl32 comdlg32 combase
 crypt32 cryptbase cryptui d3d12 d3d11 dbghelp dnsapi dwmapi dxgi gdi32 imm32 iphlpapi kernel32 kernelbase mswsock msi msvcrt
 ncrypt netapi32 normaliz ntdll ole32 oleaut32 pdh powrprof propsys psapi rpcrt4 secur32 setupapi shell32 shlwapi ucrtbase
 user32 userenv uxtheme version winhttp winmm winspool.drv wintrust wldp ws2_32""".split()} | {"winspool.drv", "bthprops.cpl"}
# La pone el controlador de la tarjeta gráfica: nint_store no enciende Vulkan si no está.
AVISADAS = {"vulkan-1.dll"}


def importa(datos: bytes) -> list:
    """Nombres de las DLL de la tabla de importación (carga normal) de un fichero PE."""
    pe = struct.unpack_from("<I", datos, 0x3C)[0]
    if datos[:2] != b"MZ" or datos[pe:pe + 4] != b"PE\0\0":
        raise ValueError("no es un programa de Windows")
    n_sec, tam_opc = struct.unpack_from("<H", datos, pe + 6)[0], struct.unpack_from("<H", datos, pe + 20)[0]
    opc = pe + 24
    dirs = opc + (112 if struct.unpack_from("<H", datos, opc)[0] == 0x20B else 96)
    rva = struct.unpack_from("<I", datos, dirs + 8)[0]
    if not rva:
        return []
    sec = [struct.unpack_from("<IIII", datos, opc + tam_opc + 40 * i + 8) for i in range(n_sec)]

    def pos(r):
        for v_tam, v_dir, f_tam, f_pos in sec:
            if v_dir <= r < v_dir + max(v_tam, f_tam):
                return r - v_dir + f_pos
        raise ValueError(f"dirección {r:#x} fuera de las secciones")
    out, p = [], pos(rva)
    while True:
        nombre = struct.unpack_from("<I", datos, p + 12)[0]
        if not nombre:
            return out
        a = pos(nombre)
        out.append(datos[a:datos.index(b"\0", a)].decode("ascii").lower())
        p += 20


def faltan(paquete: Path, leer=importa) -> dict:
    out = {}
    for exe, carpetas in PROCESOS.items():
        d = paquete / exe
        if not d.is_dir():
            out[exe] = {"(no está la carpeta)"}
            continue
        hay = {f.name.lower() for f in d.iterdir()}
        for c in carpetas:
            base = paquete / c
            libs = [p.name for p in base.glob("*.libs")]
            for f in sorted(base.rglob("*") if c.endswith("site-packages") else base.iterdir() if base.is_dir() else []):
                if f.suffix.lower() not in (".exe", ".dll", ".pyd"):
                    continue
                for dll in leer(f.read_bytes()):
                    if dll in SISTEMA or dll in AVISADAS or re.match(r"(api|ext)-ms-", dll) or dll in hay:
                        continue
                    # Python busca también junto al .pyd, y las ruedas añaden su carpeta .libs (delvewheel).
                    if exe == "python" and ((f.parent / dll).exists() or any((base / l / dll).exists() for l in libs)):
                        continue
                    out.setdefault(f"{exe}/{dll}", set()).add(f.relative_to(paquete).as_posix())
    return out


if __name__ == "__main__":
    r = faltan(Path(sys.argv[1]))
    for falta, quien in sorted(r.items()):
        print(f"falta {falta} (lo pide {', '.join(sorted(quien))})", file=sys.stderr)
    sys.exit(1 if r else 0)
