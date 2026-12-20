import sys, numpy as np
sys.path.insert(0, "llama.cpp/gguf-py")
import gguf
src = gguf.GGUFReader("llama.cpp/models/ggml-vocab-qwen2.gguf")
w = gguf.GGUFWriter("moe-prueba.gguf", "qwen3moe")
for f in src.fields.values():
    if not f.name.startswith("tokenizer."): continue
    v = f.contents()
    t = f.types[0]
    if t == gguf.GGUFValueType.ARRAY:
        w.add_array(f.name, v)
    elif t == gguf.GGUFValueType.STRING: w.add_string(f.name, v)
    elif t == gguf.GGUFValueType.UINT32: w.add_uint32(f.name, v)
    elif t == gguf.GGUFValueType.BOOL: w.add_bool(f.name, v)
    else: print("skip", f.name, t)
V = len(src.fields["tokenizer.ggml.tokens"].contents())
E, L, H, KV, D, NE, NU, FF = 512, 4, 8, 2, 64, 64, 8, 1024
A = "qwen3moe"
w.add_context_length(4096); w.add_embedding_length(E); w.add_block_count(L); w.add_feed_forward_length(FF)
w.add_head_count(H); w.add_head_count_kv(KV); w.add_layer_norm_rms_eps(1e-6); w.add_rope_freq_base(1e6)
w.add_key_length(D); w.add_value_length(D); w.add_expert_count(NE); w.add_expert_used_count(NU)
w.add_expert_feed_forward_length(FF)
rng = np.random.default_rng(7)
r = lambda *s: (rng.standard_normal(s, dtype=np.float32) * 0.05).astype(np.float16)
one = lambda n: np.ones(n, dtype=np.float32)
w.add_tensor("token_embd.weight", r(V, E)); w.add_tensor("output_norm.weight", one(E)); w.add_tensor("output.weight", r(V, E))
for i in range(L):
    b = f"blk.{i}."
    w.add_tensor(b+"attn_norm.weight", one(E)); w.add_tensor(b+"ffn_norm.weight", one(E))
    w.add_tensor(b+"attn_q.weight", r(H*D, E)); w.add_tensor(b+"attn_k.weight", r(KV*D, E)); w.add_tensor(b+"attn_v.weight", r(KV*D, E))
    w.add_tensor(b+"attn_output.weight", r(E, H*D)); w.add_tensor(b+"attn_q_norm.weight", one(D)); w.add_tensor(b+"attn_k_norm.weight", one(D))
    w.add_tensor(b+"ffn_gate_inp.weight", (rng.standard_normal((NE, E), dtype=np.float32)).astype(np.float32))
    w.add_tensor(b+"ffn_gate_exps.weight", r(NE, FF, E)); w.add_tensor(b+"ffn_up_exps.weight", r(NE, FF, E)); w.add_tensor(b+"ffn_down_exps.weight", r(NE, E, FF))
w.write_header_to_file(); w.write_kv_data_to_file(); w.write_tensors_to_file(); w.close()
