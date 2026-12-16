"""Lector y escritor mínimos de GGUF (llama.cpp), solo con numpy. Lo justo para el entrenamiento federado del
atacante: leer los pesos del modelo que el nodo ya tiene (F32, F16, BF16, Q8_0, Q4_K, Q6_K) y escribir un
adaptador LoRA en F32. Así los nodos no necesitan más paquetes que numpy."""
import struct
from pathlib import Path
import numpy as np

QK_K = 256
# tipo ggml: (elementos por bloque, bytes por bloque)
TIPOS = {0: (1, 4), 1: (1, 2), 8: (32, 34), 12: (256, 144), 14: (256, 210), 30: (1, 2)}
_ESC = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}


class Lector:
    def __init__(self, f):
        self.f = Path(f)
        self.m = np.memmap(self.f, dtype=np.uint8, mode="r")
        self.p = 0
        if bytes(self.m[:4]) != b"GGUF":
            raise ValueError("no es GGUF")
        self.p = 4
        ver = self._u(4)
        if ver not in (2, 3):
            raise ValueError(f"GGUF versión {ver}")
        nt, nkv = self._u(8), self._u(8)
        self.kv = {}
        for _ in range(nkv):
            k = self._str()
            self.kv[k] = self._valor(self._u(4))
        self.info = {}
        for _ in range(nt):
            nombre = self._str()
            nd = self._u(4)
            dims = [self._u(8) for _ in range(nd)]
            tipo, off = self._u(4), self._u(8)
            self.info[nombre] = (dims, tipo, off)
        al = int(self.kv.get("general.alignment", 32))
        self.datos = (self.p + al - 1) // al * al

    def _u(self, n):
        v = int.from_bytes(bytes(self.m[self.p:self.p + n]), "little")
        self.p += n
        return v

    def _str(self):
        n = self._u(8)
        s = bytes(self.m[self.p:self.p + n]).decode("utf-8", "replace")
        self.p += n
        return s

    def _valor(self, t):
        if t == 8:
            return self._str()
        if t == 9:
            st, n = self._u(4), self._u(8)
            if st in _ESC and n > 4096:            # listas grandes (vocabulario): se saltan
                self.p += n * struct.calcsize(_ESC[st])
                return None
            return [self._valor(st) for _ in range(n)]
        fmt = _ESC[t]
        k = struct.calcsize(fmt)
        v = struct.unpack(fmt, bytes(self.m[self.p:self.p + k]))[0]
        self.p += k
        return v

    def get(self, nombre) -> np.ndarray:
        """El tensor en float32 con forma (filas, columnas) = (salida, entrada), como numpy/PyTorch."""
        dims, tipo, off = self.info[nombre]
        if tipo not in TIPOS:
            raise ValueError(f"{nombre}: tipo ggml {tipo} no soportado")
        n = int(np.prod(dims))
        be, bb = TIPOS[tipo]
        crudo = self.m[self.datos + off: self.datos + off + n // be * bb]
        forma = tuple(reversed(dims))
        if tipo == 0:
            return np.array(crudo.view(np.float32), dtype=np.float32).reshape(forma)
        if tipo == 1:
            return crudo.view(np.float16).astype(np.float32).reshape(forma)
        if tipo == 30:
            return (crudo.view(np.uint16).astype(np.uint32) << 16).view(np.float32).reshape(forma)
        bl = np.asarray(crudo).reshape(-1, bb)
        x = {8: _q8_0, 12: _q4_k, 14: _q6_k}[tipo](bl)
        return x.reshape(forma).astype(np.float32, copy=False)


def _q8_0(b):
    d = b[:, :2].copy().view(np.float16).astype(np.float32)
    q = b[:, 2:].copy().view(np.int8).astype(np.float32)
    return d * q


def _escalas_k(s):          # 12 bytes -> 8 escalas y 8 mínimos de 6 bits
    s = s.reshape(-1, 3, 4)
    a, b, c = s[:, 0], s[:, 1], s[:, 2]
    sc = np.concatenate([a & 63, (c & 15) | ((a >> 2) & 48)], -1)
    mn = np.concatenate([b & 63, (c >> 4) | ((b >> 2) & 48)], -1)
    return sc.astype(np.float32), mn.astype(np.float32)


def _q4_k(b):
    nb = b.shape[0]
    d = b[:, 0:2].copy().view(np.float16).astype(np.float32)
    dm = b[:, 2:4].copy().view(np.float16).astype(np.float32)
    sc, mn = _escalas_k(b[:, 4:16])
    qs = b[:, 16:].reshape(nb, 4, 1, 32) >> np.array([0, 4], np.uint8).reshape(1, 1, 2, 1)
    qs = (qs & 15).reshape(nb, 8, 32).astype(np.float32)
    return ((d * sc)[:, :, None] * qs - (dm * mn)[:, :, None]).reshape(nb, QK_K)


def _q6_k(b):
    nb = b.shape[0]
    ql, qh = b[:, :128], b[:, 128:192]
    sc = b[:, 192:208].copy().view(np.int8).astype(np.float32)
    d = b[:, 208:210].copy().view(np.float16).astype(np.float32)
    lo = ql.reshape(nb, 2, 1, 64) >> np.array([0, 4], np.uint8).reshape(1, 1, 2, 1)
    lo = (lo & 15).reshape(nb, 8, 32)
    hi = qh.reshape(nb, 2, 1, 32) >> np.array([0, 2, 4, 6], np.uint8).reshape(1, 1, 4, 1)
    hi = (hi & 3).reshape(nb, 8, 32)
    q = ((lo | (hi << 4)).astype(np.int8) - 32).reshape(nb, 16, 16).astype(np.float32)
    return ((d * sc)[:, :, None] * q).reshape(nb, QK_K)


def escribir_lora(f: Path, arquitectura: str, alpha: float, tensores: dict):
    """Adaptador LoRA de llama.cpp: general.type=adapter, adapter.type=lora, adapter.lora.alpha, tensores F32.
    tensores = {nombre: array 2D float32 (forma numpy)}; se escriben en orden alfabético (salida reproducible)."""
    def s(x):
        x = x.encode()
        return struct.pack("<Q", len(x)) + x
    kv = [("general.architecture", 8, arquitectura), ("general.type", 8, "adapter"),
          ("adapter.type", 8, "lora"), ("adapter.lora.alpha", 6, float(alpha))]
    cab = b"GGUF" + struct.pack("<IQQ", 3, len(tensores), len(kv))
    for k, t, v in kv:
        cab += s(k) + struct.pack("<I", t) + (s(v) if t == 8 else struct.pack("<f", v))
    nombres = sorted(tensores)
    off, datos = 0, []
    for n in nombres:
        a = np.ascontiguousarray(tensores[n], dtype=np.float32)
        dims = list(reversed(a.shape))
        cab += s(n) + struct.pack("<I", len(dims)) + b"".join(struct.pack("<Q", x) for x in dims)
        cab += struct.pack("<IQ", 0, off)
        b = a.tobytes()
        pad = (-len(b)) % 32
        datos.append(b + b"\0" * pad)
        off += len(b) + pad
    cab += b"\0" * ((-len(cab)) % 32)
    Path(f).write_bytes(cab + b"".join(datos))


def config_qwen3(lector: "Lector") -> dict:
    """Las medidas del modelo (como el config.json de Hugging Face) desde los metadatos del GGUF."""
    kv = lector.kv
    a = kv.get("general.architecture", "qwen3")
    g = lambda k, d=None: kv.get(f"{a}.{k}", d)
    return {"hidden_size": int(g("embedding_length")), "num_hidden_layers": int(g("block_count")),
            "num_attention_heads": int(g("attention.head_count")),
            "num_key_value_heads": int(g("attention.head_count_kv", g("attention.head_count"))),
            "head_dim": int(g("attention.key_length", g("embedding_length") // g("attention.head_count"))),
            "rms_norm_eps": float(g("attention.layer_norm_rms_epsilon", 1e-6)),
            "rope_theta": float(g("rope.freq_base", 1e6)), "arquitectura": a}
