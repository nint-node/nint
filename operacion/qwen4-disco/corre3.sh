#!/bin/bash
M=/sys/fs/cgroup/memory/process_api/01a2930c-c0fd-7428-86ae-eecbe610018b/claude-code-bash/prueba
T=$1
export LLAMA_CACHE=/tmp/lc/cache
echo 0 > $M/memory.max_usage_in_bytes 2>/dev/null
sh -c "echo \$\$ > $M/cgroup.procs; exec ./llama.cpp/build/bin/ggml-rpc-server -p 50061 -c -t 2" > /tmp/lc/srv-$T.log 2>&1 &
S=$!; sleep 1
T0=$(date +%s.%N); ./llama.cpp/build/bin/llama-completion -m moe-prueba.gguf -n 24 -p "Hola mundo" --temp 0 --seed 1 -no-cnv \
  --rpc 127.0.0.1:50061 -ot "exps=RPC0[127.0.0.1:50061]" -t 2 2>/tmp/lc/cli-$T.log > /tmp/lc/out-$T.txt; echo "cliente: $? $(echo "$(date +%s.%N) - $T0" | bc) s $(tail -1 /tmp/lc/cli-$T.log)"
echo "$T: pico cgroup $(( $(cat $M/memory.max_usage_in_bytes)/1048576 )) MB, fallos $(cat $M/memory.failcnt)"
kill $S 2>/dev/null; wait $S 2>/dev/null; echo "servidor: $(tail -2 /tmp/lc/srv-$T.log | tr '\n' ' ')"
md5sum < /tmp/lc/out-$T.txt
