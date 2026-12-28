"""Temporal (28 dic): Llama 3.1 en otro sistema revisa respuestas de la nube con el azar de nint_azar, y escribe otras. Fuera de la red."""
import json, sys, time, urllib.request
sys.path.insert(0, 'nodo'); import nint_azar as az
U, MOD, T = 'http://127.0.0.1:11434', 'llama3.1:8b', time.time() + 60 * float(sys.argv[1])
def pide(tx, n=1):
    d = dict(model=MOD, prompt=tx, raw=True, stream=False, logprobs=True, top_logprobs=20, keep_alive='10m', options=dict(temperature=0, seed=0, num_predict=n, top_k=1, num_ctx=2048))
    return json.loads(urllib.request.urlopen(urllib.request.Request(U + '/api/generate', json.dumps(d).encode(), {'Content-Type': 'application/json'}), timeout=900).read())
class Motor:
    def candidatas(s, m, tx):
        r = pide(tx); cs = (r.get('logprobs') or [{}])[0].get('top_logprobs') or []; return cs, not cs and r.get('done_reason') == 'stop'
    def seguir(s, m, tx, n=8): r = pide(tx, n); return r.get('response') or '', r.get('done_reason') == 'stop'
mt = Motor(); ok = n = 0
print('modelos', urllib.request.urlopen(U + '/api/tags').read().decode()[:600])
for l in open('tmp_ensayo/entrada.jsonl', encoding='utf-8'):
    if time.time() > T: break
    r = json.loads(l); t = time.time(); v = az.verificar(mt, MOD, r['base'], r['sem'], r['toks']); o = az.verificar(mt, MOD, r['base'], r['sem'] + 'x', r['toks']) if r['i'] < 5 else None
    n += 1; ok += az.aceptable(v)
    g = [x['token'] for x in az.generar(mt, MOD, r['base'], r['sem'] + 'ci', 200)['logprobs']] if r['i'] % 2 == 0 else None
    print('FILA', json.dumps(dict(i=r['i'], v=v, ok=az.aceptable(v), otra=o and az.aceptable(o), toks2=g, seg=round(time.time() - t, 1))), flush=True)
print('PS', urllib.request.urlopen(U + '/api/ps').read().decode()[:600]); print('revisadas', n, 'aceptadas', ok)
