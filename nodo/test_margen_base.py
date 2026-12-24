import json,tempfile,unittest
from pathlib import Path
import nint_reparto as n
D=json.load(open("real_margen.json")); N=D["nodos"]; K=lambda p: next(k for k in N if k.startswith(p))
LIV,KAY,MIG,MAC,X,F,G=map(K,("9bd49ac7","df0a5c19","ed72c7fb","ea75565c","2e61cb28","fcce2ee6","253a9f09"))
class T(unittest.TestCase):
    """Nodos reales. Liv dirige (18 GB); F presta 10, Kaylee 11, Miguel, G y X 3. Pide 22; con margen, 27,5."""
    def setUp(s):
        s.d=Path(tempfile.mkdtemp()); s.t=__import__("time").time(); s.hay={LIV,MIG,F,G}; s.mudos=set(); s.uso=False; s.abiertos=set(); s.sal=s.d/"a.json"; s.n=0
        s.c=json.loads(json.dumps(dict(D["conf"],atacante={"gb":3.3,"min_ram_gb":8,"horas":3,"salida":str(s.sal)})))
        s.guarda({"completos":D["est"]["completos"],"caidos":{}})
    def guarda(s,e): (s.d/"e.json").write_text(json.dumps(e))
    def est(s): return json.loads((s.d/"e.json").read_text())
    def pub(s,c): n.publicar(c,s.d/"l",s.d/"p.json",s.d/"co"); s.n+=1
    def o(s): return json.loads((s.d/"p.json").read_text())["prestamistas"]
    def q4(s): return {k:v for k,v in s.o().items() if not v.get("atacante")}
    def at(s): return {k for k,v in s.o().items() if v.get("atacante")}
    def pasa(s,mas=120):
        s.t+=mas; o=s.o() if (s.d/"p.json").exists() else {}; de={v["puerto"]:k for k,v in o.items() if "puerto" in v}
        return n.auto(s.c,simulacro=False,nodos={k:dict(d,ultima=s.t if k in s.hay else 0) for k,d in N.items()},ahora=s.t,estado_f=s.d/"e.json",registro_f=s.d/"r",
            publicar_fn=s.pub,vivo_fn=lambda p:de.get(p) in s.hay-s.mudos,avisar_fn=lambda *a:None,completos_fn=lambda *a:[],en_uso_fn=lambda p:s.uso and p<50800,escucha_fn=lambda p:p in s.abiertos)
    def test_toma_lo_justo_y_cede_el_resto(s):
        s.pasa(); s.assertEqual(set(s.q4()),{LIV,F}); s.assertEqual(s.at(),{MIG,G})
        s.assertEqual(sum(t["memoria_gb"] for t in json.loads(s.sal.read_text())["trozos"]),6)
    def test_sin_margen_se_queda_con_todos(s):
        s.hay={LIV,MIG,G}; s.pasa(); s.assertEqual(set(s.q4()),{LIV,MIG,G}); s.assertEqual(s.at(),set())     # 24 < 27,5
    def test_no_recarga_lo_que_ya_va(s):
        c=s.c.pop("atacante"); s.pasa(); s.assertEqual(set(s.q4()),{LIV,MIG,F,G}); s.c["atacante"]=c; a=s.q4(); m=s.n
        for uso in (True,False,True): s.uso=uso; s.pasa()
        s.assertEqual(s.q4(),a); s.assertEqual(s.n,m)
        s.uso=False; s.hay-={G}; s.hay|={KAY}; s.pasa(); s.pasa(2500); s.pasa()                         # se cae uno de los que usa: carga natural
        s.assertLess(len(s.q4()),4); s.assertNotIn(G,s.q4())
    def test_si_lo_necesita_gana_qwen4(s):
        s.pasa(); s.abiertos={s.o()[k]["puerto"] for k in (MIG,G)}; s.hay-={F}                        # cae F: 18 + 3 + 3 = 24, hacen falta los dos
        s.pasa(2500); r=s.pasa(); s.assertEqual(r["accion"],"espera"); s.assertEqual(s.at(),set()); s.assertEqual(json.loads(s.sal.read_text())["hasta"],0)
        s.abiertos=set(); s.pasa(); s.assertEqual(set(s.q4()),{LIV,MIG,G}); s.assertTrue(all(v["puerto"]<50800 for k,v in s.q4().items() if k!=LIV))
    def test_prefiere_no_quitarle_al_atacante(s):
        s.pasa(); s.hay=(s.hay-{F})|{KAY}; s.pasa(2500); r=s.pasa(); s.assertNotEqual(r["accion"],"espera"); s.assertEqual(set(s.q4()),{LIV,KAY}); s.assertEqual(s.at(),{MIG,G})
    def test_2e61_no_sirve_para_ninguno(s):
        s.guarda({"completos":D["est"]["completos"],"caidos":{X:s.t+6*3600}}); s.hay|={X}; s.pasa(); s.assertNotIn(X,s.o())
    def test_dirige_quien_ya_tiene_el_modelo(s):
        m=max((k for k in s.hay),key=lambda k:N[k]["disco_gb"]); s.assertEqual(m,F); s.pasa(); s.assertEqual(s.o()[LIV].get("papel"),"coordinador")   # F tiene más disco
    def test_no_mete_prestamistas_callados(s):
        s.c.pop("atacante"); s.pasa(); s.assertEqual(set(s.q4()),{LIV,MIG,F,G})
        s.hay={LIV,KAY}; r=s.pasa(2500)                         # 18 dic: callados desde hace 40 min y sin túnel
        s.assertNotEqual(r["accion"],"espera"); s.assertEqual(set(s.q4()),{LIV,KAY})
    def test_no_echa_al_que_baja_su_parte(s):
        """24 dic: callado y sin túnel, pero el reparto espera su precarga: no está apagado."""
        s.c.pop("atacante"); s.pasa(); s.assertEqual(set(s.q4()),{LIV,MIG,F,G})
        e=s.est(); e["pre"]={F:{"capas":[0,10],"desde":s.t+1500}}; s.guarda(e)
        s.hay={LIV,MIG,G}; s.pasa(2500)                         # F, 40 min sin señal, pero su precarga empezó hace 17 min
        s.assertNotIn(F,s.est().get("caidos",{}))
        e=s.est(); e["pre"]={F:{"capas":[0,10],"desde":s.t-1900}}; s.guarda(e)
        s.pasa(); s.assertIn(F,s.est()["caidos"])                # pasada la espera, el de siempre: fuera
    def test_no_calla_el_que_baja_su_parte(s):
        """24 dic 12:36 UTC: sin túnel a los 15 min, pero aún dentro de la espera de su precarga."""
        s.c.pop("atacante"); s.pasa(); s.assertEqual(set(s.q4()),{LIV,MIG,F,G}); s.mudos={F}
        for _ in range(9):
            e=s.est(); e["pre"]={F:{"capas":[0,10],"desde":s.t}}; s.guarda(e); s.pasa(150)
        s.assertNotIn(F,s.est().get("caidos",{}))
    def test_coge_del_atacante_lo_ultimo(s):
        s.c["atacante"]["margen"]=1.0; s.hay={LIV,KAY}; s.pasa(); s.hay={LIV,KAY,F}; s.pasa(); s.assertEqual(s.at(),{F})
        s.hay={LIV,F,MIG,G}; s.pasa(2500); r=s.pasa()                                                 # F sola bastaría, pero la usa el atacante
        s.assertNotEqual(r["accion"],"espera"); s.assertEqual(set(s.q4()),{LIV,MIG,G}); s.assertEqual(s.at(),{F})
    def test_caida_vieja_de_6_horas_tampoco_frena_al_atacante(s):
        s.hay={LIV,F}; s.pasa(); s.assertEqual(s.at(),set()); e=s.est(); e["caidos"]={G:s.t-3600+6*3600}; s.guarda(e)
        s.hay={LIV,F,G,MIG}; s.uso=True; m=s.q4(); s.pasa()                # Qwen 4 en uso: no se reescribe la lista de caídos
        s.assertEqual(s.at(),{MIG,G}); s.assertEqual(s.q4(),m)
    def test_caida_reciente_si_frena_al_atacante(s):
        s.guarda({"completos":D["est"]["completos"],"caidos":{G:s.t-600+1800}}); s.pasa(); s.assertNotIn(G,s.o())
    def test_estable(s):
        s.pasa(); m=s.n
        for _ in range(10): s.pasa(); s.uso=not s.uso
        s.assertEqual(s.n,m)
    def test_sin_atacante_igual_que_antes(s):
        s.c.pop("atacante"); s.pasa(); s.assertEqual(set(s.q4()),{LIV,MIG,F,G})

