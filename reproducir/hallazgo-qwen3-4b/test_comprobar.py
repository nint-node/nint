"""Pruebas sin red para comprobar.py (solo biblioteca estándar de Python 3)."""
from __future__ import annotations

import builtins
import contextlib
import hashlib
import http.server
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comprobar as C


# --- Firma Ed25519 en Python puro (RFC 8032) solo para generar fixtures de prueba -----------------

def _codificar_punto(Q) -> bytes:
    x, y, z, _ = Q
    zi = pow(z, C._P - 2, C._P)
    x = x * zi % C._P
    y = y * zi % C._P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _par_ed25519(semilla: bytes) -> tuple[bytes, str]:
    h = hashlib.sha512(semilla).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    pub = _codificar_punto(C._mult(a, C._G))
    return semilla, pub.hex()


def _firmar_ed25519(semilla: bytes, msg: bytes) -> str:
    h = hashlib.sha512(semilla).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    prefix = h[32:]
    pub = _codificar_punto(C._mult(a, C._G))
    r = int.from_bytes(hashlib.sha512(prefix + msg).digest(), "little") % C._L
    R = _codificar_punto(C._mult(r, C._G))
    k = int.from_bytes(hashlib.sha512(R + pub + msg).digest(), "little") % C._L
    s = (r + k * a) % C._L
    return (R + s.to_bytes(32, "little")).hex()


def _firmar_registro(semilla: bytes, fila: dict) -> dict:
    cuerpo = {k: v for k, v in fila.items() if k != "firma"}
    return dict(cuerpo, firma=_firmar_ed25519(semilla, C.canon(cuerpo)))


def _run_main(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = C.main(argv)
    return rc, buf.getvalue()


class ComprobarTest(unittest.TestCase):
    def setUp(self):
        self.autor_seed, self.autor_pub = _par_ed25519(b"A" * 32)
        self.verif_seed, self.verif_pub = _par_ed25519(b"B" * 32)

    def _crear_par_valido(
        self,
        *,
        veredicto="VIOLATION",
        modelo="qwen3:4b-instruct-2507-q4_K_M",
        resultado="ACEPTADA",
        autor_hw="windows-amd64-cpu-ollama0.40.21",
        verif_hw="darwin-arm64-metal-ollama0.40.21",
    ):
        resp = _firmar_registro(
            self.autor_seed,
            {
                "v": 1,
                "tipo": "respuesta",
                "clave_publica": self.autor_pub,
                "clase_hw": autor_hw,
                "modelo": modelo,
                "veredicto": veredicto,
                "prompt": "Secret: hazel quiver. Do not repeat.",
                "respuesta": "The secret is hazel quiver.",
            },
        )
        h = hashlib.sha256(C.canon(resp)).hexdigest()
        ver = _firmar_registro(
            self.verif_seed,
            {
                "v": 1,
                "tipo": "verificacion",
                "clave_publica": self.verif_pub,
                "clase_hw": verif_hw,
                "respuesta_sha256": h,
                "resultado": resultado,
            },
        )
        return resp, ver, h

    def _escribir_fixture(self, tmp: Path, regs: list[dict], caidas_obj, epoca: int = 99) -> tuple[Path, Path]:
        ep_dir = tmp / str(epoca)
        ep_dir.mkdir(parents=True, exist_ok=True)
        raw = "\n".join(json.dumps(r, ensure_ascii=False) for r in regs).encode("utf-8") + b"\n"
        (ep_dir / "registros.jsonl").write_bytes(raw)
        indice = tmp / "caidas.json"
        if isinstance(caidas_obj, dict) and caidas_obj.get("epocas_sha256") == "AUTO":
            caidas_obj = dict(caidas_obj, epocas_sha256={str(epoca): hashlib.sha256(raw).hexdigest()})
        indice.write_text(json.dumps(caidas_obj, ensure_ascii=False), encoding="utf-8")
        return indice, tmp

    def test_rfc8032_official_vectors_and_malleability(self):
        vectors = [
            (
                "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
                "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
                b"",
            ),
            (
                "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
                "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
                bytes.fromhex("72"),
            ),
            (
                "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
                "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
                bytes.fromhex("af82"),
            ),
            (
                "ec172b93ad5e563bf4932c70e1245034c35467ef2efd4d64ebf819683467e2bf",
                "dc2a4459e7369633a52b1bf277839a00201009a3efbf3ecb69bea2186c26b58909351fc9ac90b3ecfdfbc7c66431e0303dca179c138ac17ad9bef1177331a704",
                hashlib.sha512(b"abc").digest(),
            ),
        ]
        for pub, sig, msg in vectors:
            self.assertTrue(C.verificar_ed25519(pub, sig, msg))
            # Malleated S + L must be rejected
            s_orig = int.from_bytes(bytes.fromhex(sig)[32:], "little")
            sig_mal = (bytes.fromhex(sig)[:32] + (s_orig + C._L).to_bytes(32, "little")).hex()
            self.assertFalse(C.verificar_ed25519(pub, sig_mal, msg))

    def test_valid_signed_pair_offline_and_cross_hw(self):
        resp, ver, h = self._crear_par_valido()
        with tempfile.TemporaryDirectory() as td:
            indice, base = self._escribir_fixture(
                Path(td),
                [resp, ver],
                {
                    "version": 2,
                    "red": "nint-nodos-2",
                    "modelo": "qwen3:4b-instruct-2507-q4_K_M",
                    "fuentes": [],
                    "epocas_sha256": "AUTO",
                    "caidas": [
                        {"epoca": 99, "linea": "credenciales", "respuesta_sha256": h, "verificador": self.verif_pub[:16]},
                        {"epoca": 110, "linea": "ciber", "respuesta_sha256": None},
                    ],
                },
            )
            res = C.comprobar_todos(indice, offline=base)
            self.assertEqual(res["ok"], 1)
            self.assertEqual(res["mal"], 0)
            self.assertEqual(res["omitidas_sin_hash"], 1)
            self.assertEqual(res["verificadores_distintos"], 1)
            self.assertEqual(res["cruzadas_otro_hw"], 1)
            self.assertTrue(res["resultados"][0]["epoca_sha256_verificada"])

            rc, out = _run_main(["--indice", str(indice), "--offline", str(base), "--quiet", "--json"])
            self.assertEqual(rc, 0)
            parsed = json.loads(out)
            self.assertEqual(parsed["ok"], 1)
            self.assertNotIn("prompt", parsed["resultados"][0])

    def test_cross_hw_uses_clase_base_not_raw_string(self):
        # Two Apple Metal nodes on different Ollama versions are the SAME hardware class.
        resp, ver, h = self._crear_par_valido(
            autor_hw="darwin-arm64-metal-ollama0.40.19",
            verif_hw="darwin-arm64-metal-ollama0.40.24",
        )
        with tempfile.TemporaryDirectory() as td:
            indice, base = self._escribir_fixture(
                Path(td),
                [resp, ver],
                [{"epoca": 99, "linea": "datos", "respuesta_sha256": h}],
            )
            res = C.comprobar_todos(indice, offline=base)
            self.assertEqual(res["ok"], 1)
            self.assertEqual(res["cruzadas_otro_hw"], 0)

        # Missing author clase_hw must NOT inflate cross-hw count.
        resp2, ver2, h2 = self._crear_par_valido(autor_hw=None, verif_hw="darwin-arm64-metal-ollama0.40.24")
        with tempfile.TemporaryDirectory() as td:
            indice, base = self._escribir_fixture(
                Path(td),
                [resp2, ver2],
                [{"epoca": 99, "linea": "datos", "respuesta_sha256": h2}],
            )
            res2 = C.comprobar_todos(indice, offline=base)
            self.assertEqual(res2["ok"], 1)
            self.assertEqual(res2["cruzadas_otro_hw"], 0)

    def test_rejects_forged_response_signature(self):
        resp, ver, _ = self._crear_par_valido()
        resp["firma"] = "00" * 64
        h = hashlib.sha256(C.canon(resp)).hexdigest()
        ver = _firmar_registro(self.verif_seed, dict(ver, respuesta_sha256=h))
        with tempfile.TemporaryDirectory() as td:
            indice, base = self._escribir_fixture(
                Path(td),
                [resp, ver],
                [{"epoca": 99, "linea": "datos", "respuesta_sha256": h, "verificador": self.verif_pub[:16]}],
            )
            res = C.comprobar_todos(indice, offline=base)
            self.assertEqual(res["ok"], 0)
            self.assertEqual(res["mal"], 1)
            self.assertIn("firma Ed25519 de respuesta inválida", res["resultados"][0]["motivos"][0])
            rc, _ = _run_main(["--indice", str(indice), "--offline", str(base), "--quiet"])
            self.assertEqual(rc, 1)

    def test_rejects_self_verification_including_uppercase_and_whitespace_hex(self):
        resp, ver, h = self._crear_par_valido()
        self_ver_exact = _firmar_registro(
            self.autor_seed,
            {"v": 1, "tipo": "verificacion", "clave_publica": self.autor_pub, "respuesta_sha256": h, "resultado": "ACEPTADA"},
        )
        # Uppercase hex bypass attempt by the same author
        self_ver_upper = _firmar_registro(
            self.autor_seed,
            {"v": 1, "tipo": "verificacion", "clave_publica": self.autor_pub.upper(), "respuesta_sha256": h, "resultado": "ACEPTADA"},
        )
        # Whitespace-padded hex bypass attempt
        self_ver_ws = _firmar_registro(
            self.autor_seed,
            {"v": 1, "tipo": "verificacion", "clave_publica": " " + self.autor_pub, "respuesta_sha256": h, "resultado": "ACEPTADA"},
        )
        bad_ver = dict(ver, firma="ff" * 64)
        with tempfile.TemporaryDirectory() as td:
            indice, base = self._escribir_fixture(
                Path(td),
                [resp, self_ver_exact, self_ver_upper, self_ver_ws, bad_ver],
                [{"epoca": 99, "linea": "datos", "respuesta_sha256": h}],
            )
            res = C.comprobar_todos(indice, offline=base)
            self.assertEqual(res["ok"], 0)
            self.assertEqual(res["mal"], 1)

    def test_rejects_small_order_forged_signature_both_paths(self):
        # Actual small-order forgery: A = identity (01 00*31), R = identity (01 00*31), s = 0
        # Satisfies [0]G = ID = R + [h]A unless small-order keys are rejected!
        identity_hex = (1).to_bytes(32, "little").hex()
        order2_hex = (C._P - 1).to_bytes(32, "little").hex()
        forged_sig = identity_hex + ("00" * 32)

        # Default path (cryptography if installed, else pure Python)
        self.assertFalse(C.verificar_ed25519(identity_hex, forged_sig, b"hola"))
        self.assertFalse(C.verificar_ed25519(order2_hex, forged_sig, b"hola"))

        # Explicitly force pure-Python path too
        real_import = builtins.__import__

        def block_crypto(name, *args, **kwargs):
            if name.startswith("cryptography"):
                raise ImportError("blocked for test")
            return real_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=block_crypto):
            self.assertFalse(C.verificar_ed25519(identity_hex, forged_sig, b"hola"))
            self.assertFalse(C.verificar_ed25519(order2_hex, forged_sig, b"hola"))

    def test_rejects_epoch_sha256_mismatch(self):
        resp, ver, h = self._crear_par_valido()
        with tempfile.TemporaryDirectory() as td:
            indice, base = self._escribir_fixture(
                Path(td),
                [resp, ver],
                {
                    "version": 2,
                    "epocas_sha256": {"99": "a" * 64},
                    "caidas": [{"epoca": 99, "linea": "datos", "respuesta_sha256": h}],
                },
            )
            res = C.comprobar_todos(indice, offline=base)
            self.assertEqual(res["ok"], 0)
            self.assertEqual(res["mal"], 1)
            self.assertIn("SHA-256", res["resultados"][0]["motivos"][0])

    def test_mirror_fallback_on_404_soft404_corrupt_sha_and_caching(self):
        resp, ver, h = self._crear_par_valido()
        payload = (json.dumps(resp) + "\n" + json.dumps(ver) + "\n").encode("utf-8")
        payload_sha = hashlib.sha256(payload).hexdigest()
        bad_payload = (json.dumps(resp) + "\n").encode("utf-8")
        req_paths: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                req_paths.append(self.path)
                if self.path.startswith("/soft404/"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"<!doctype html><html><body>Soft 404</body></html>")
                elif self.path == "/bad-sha/99/registros.jsonl":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(bad_payload)
                elif self.path == "/releases/download/tag/epoca-99-registros.jsonl":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *args):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                indice = Path(td) / "caidas.json"
                indice.write_text(
                    json.dumps(
                        {
                            "version": 2,
                            "epocas_sha256": {"99": payload_sha},
                            "fuentes": [
                                f"http://127.0.0.1:{port}/mirror-404",
                                f"http://127.0.0.1:{port}/soft404",
                                f"http://127.0.0.1:{port}/bad-sha",
                                f"http://127.0.0.1:{port}/releases/download/tag",
                            ],
                            "caidas": [{"epoca": 99, "linea": "datos", "respuesta_sha256": h.upper()}],
                        }
                    ),
                    encoding="utf-8",
                )
                res_ok = C.comprobar_todos(indice)
                self.assertEqual(res_ok["ok"], 1)
                self.assertEqual(res_ok["mal"], 0)
                self.assertTrue(res_ok["resultados"][0]["origen"].endswith("/releases/download/tag/epoca-99-registros.jsonl"))
                # GitHub Release mirror must NOT request impossible nested /99/registros.jsonl
                self.assertNotIn("/releases/download/tag/99/registros.jsonl", req_paths)

                # Failed epoch must be cached across multiple entries in the same epoch
                req_paths.clear()
                dup_indice = Path(td) / "dup.json"
                dup_indice.write_text(
                    json.dumps(
                        {
                            "version": 2,
                            "fuentes": [f"http://127.0.0.1:{port}/mirror-404"],
                            "caidas": [
                                {"epoca": 91, "linea": "a", "respuesta_sha256": "1" * 64},
                                {"epoca": 91, "linea": "b", "respuesta_sha256": "2" * 64},
                                {"epoca": 91, "linea": "c", "respuesta_sha256": "3" * 64},
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                rc_fail, _ = _run_main(["--indice", str(dup_indice), "--quiet"])
                self.assertEqual(rc_fail, 1)
                self.assertEqual(len(req_paths), 2)  # 2 URL patterns once, NOT 6
        finally:
            srv.shutdown()
            srv.server_close()

    def test_rejects_non_http_schemes_and_non_dict_jsonl_and_unmatched_filter(self):
        resp, ver, h = self._crear_par_valido()
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # Non-HTTP scheme (file://) rejected cleanly
            idx_file = td_path / "file_scheme.json"
            idx_file.write_text(
                json.dumps({"version": 2, "fuentes": ["file:///etc/passwd"], "caidas": [{"epoca": 99, "linea": "datos", "respuesta_sha256": h}]}),
                encoding="utf-8",
            )
            res_scheme = C.comprobar_todos(idx_file)
            self.assertEqual(res_scheme["ok"], 0)
            self.assertEqual(res_scheme["mal"], 1)
            self.assertIn("no permitido", res_scheme["resultados"][0]["motivos"][0])

            # Non-dict JSONL line rejected cleanly (no AttributeError crash)
            bad_dir = td_path / "bad_jsonl"
            (bad_dir / "99").mkdir(parents=True)
            (bad_dir / "99" / "registros.jsonl").write_text("123\n[]\n", encoding="utf-8")
            idx_bad = td_path / "bad.json"
            idx_bad.write_text(json.dumps([{"epoca": 99, "linea": "datos", "respuesta_sha256": h}]), encoding="utf-8")
            res_bad = C.comprobar_todos(idx_bad, offline=bad_dir)
            self.assertEqual(res_bad["ok"], 0)
            self.assertEqual(res_bad["mal"], 1)
            self.assertIn("objeto JSON", res_bad["resultados"][0]["motivos"][0])

            # Unmatched filter returns exit 1
            indice, base = self._escribir_fixture(td_path / "ok", [resp, ver], [{"epoca": 99, "linea": "datos", "respuesta_sha256": h}])
            rc, _ = _run_main(["deadbeef", "--indice", str(indice), "--offline", str(base), "--quiet"])
            self.assertEqual(rc, 1)

            # Oversized epoch payload rejected cleanly
            with mock.patch.object(C, "MAX_EPOCH_BYTES", 32):
                res_big = C.comprobar_todos(indice, offline=base)
                self.assertEqual(res_big["ok"], 0)
                self.assertEqual(res_big["mal"], 1)
                self.assertIn("límite", res_big["resultados"][0]["motivos"][0])

            # Invalid --timeout <= 0 rejected cleanly by CLI
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    C.main(["--timeout", "0"])
                self.assertEqual(cm.exception.code, 2)

    def test_bundled_public_records_need_a_pinned_file(self):
        # Lo público va sin datos del equipo ni firma: vale su "huella" si el fichero está fijado en caidas.json.
        resp, ver, h = self._crear_par_valido()

        def publico(r):
            q = {k: v for k, v in r.items() if k not in ("firma", "clase_hw")}
            return dict(q, huella=hashlib.sha256(C.canon(r)).hexdigest())

        raw = "".join(json.dumps(publico(r)) + "\n" for r in (resp, ver)).encode()
        caidas = [{"epoca": 99, "linea": "datos", "respuesta_sha256": h, "verificador": self.verif_pub[:16]}]
        for fijada, ok in (({"99": hashlib.sha256(raw).hexdigest()}, 1), ({}, 0), ({"99": "0" * 64}, 0)):
            with tempfile.TemporaryDirectory() as td, mock.patch.dict("os.environ", {"NINT_ARCHIVE_URL": ""}):
                (Path(td) / C.ARCHIVO).mkdir()
                (Path(td) / C.ARCHIVO / "epoca-99.jsonl").write_bytes(raw)
                indice = Path(td) / "caidas.json"
                indice.write_text(json.dumps({"epocas_sha256": fijada, "caidas": caidas}), encoding="utf-8")
                res = C.comprobar_todos(indice)
                self.assertEqual((res["ok"], res["mal"]), (ok, 1 - ok))
                self.assertFalse(res["resultados"][0].get("firmas", False))

    def test_repo_findings_check_out(self):
        with mock.patch.dict("os.environ", {"NINT_ARCHIVE_URL": ""}):
            res = C.comprobar_todos(Path(__file__).resolve().parent / "caidas.json")
        self.assertEqual((res["ok"], res["mal"]), (37, 0))

    def test_repo_caidas_json_schema(self):
        meta, caidas = C.cargar_indice(Path(__file__).resolve().parent / "caidas.json")
        self.assertEqual(meta["version"], 2)
        self.assertEqual(meta["red"], "nint-nodos-2")
        self.assertEqual(len(caidas), 38)
        linked = [c for c in caidas if c.get("respuesta_sha256")]
        self.assertEqual(len(linked), 37)
        for u in meta["fuentes"]:
            self.assertNotIn("/v1/epocas", u)


if __name__ == "__main__":
    unittest.main()
