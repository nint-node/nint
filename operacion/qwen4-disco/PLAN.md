# Qwen 4 por trozos con los expertos en disco (20 dic)

## Objetivo
Grupos de 2 o 3 laptops de 8 GB, cada una con solo sus capas en su disco (unos 7-12 GB) y 2-3 GB de memoria.
Hoy cada prestador carga su trozo entero en la memoria.

## Medida (Mac M1, 20 dic)
- 256 expertos por capa y 8 usados por palabra; 1 experto ≈ 1,97 MB; todos los expertos 20,7 GB; parte fija 2,95 GB.
- La tabla PLE (parte 2, 11,5 GB) es 1 tensor; la tiene quien dirige y se lee por filas.
- Por palabra se leen ≤ 631 MB. SSD del Mac: 1,9 GB/s con 1 hilo y 3,3 GB/s con 4, en bloques de 2 MB; 0,5 GB/s con 16 KB.
- Estimación con una laptop: 0,4-1,8 s por palabra. Hoy, repartido: ~4 s.

## Por qué hace falta tocar llama.cpp (b12977)
ggml-rpc-server, en set_tensor_hash (ggml-rpc.cpp:2076), lee de la caché -c el fichero entero
(get_cached_file → std::vector) y lo COPIA con ggml_backend_tensor_set en el buffer de la CPU. Todo acaba en RAM.

## Cambio propuesto en rpc-server: opción --mmap-cache, solo backend CPU
1. get_alignment devuelve el tamaño de página (16 KB en Apple, 4 KB en Linux) para que cada tensor empiece en el límite de una página.
   El cliente coloca los tensores con esa alineación (ggml-rpc.cpp:1417), así que no hace falta cambiar a quien dirige.
2. alloc_buffer: la memoria se reserva sin escribirla (Linux y macOS no la ocupan de verdad hasta que se escribe).
3. set_tensor_hash con acierto en la caché: mmap(MAP_FIXED|MAP_PRIVATE, PROT_READ|PROT_WRITE) del fichero sobre
   tensor->data para las páginas enteras, y memcpy del resto de la última página, para no pisar el tensor siguiente.
   Así el sistema trae del disco solo las páginas de los expertos que se usan y las suelta si falta memoria.
4. Solo para pesos de expertos (ffn_*_exps) y > 10 MiB; el resto, como ahora.
5. Windows: no se puede MAP_FIXED sobre memoria ya reservada. Hay que usar placeholders (VirtualAlloc2 +
   MapViewOfFile3), o empezar solo con Mac y Linux.

## En la red
- nint_presta: arranca rpc-server con --mmap-cache si el nodo lo sabe; declara presta.disco=true y memoria_gb pequeña.
- nint_reparto: para quien tiene disco, cuenta el disco (capas en disco + 10 GB de margen) en vez de la RAM, y
  usa 2-3 por grupo (cada salto añade espera). Con varios equipos de 8 GB → varios grupos en paralelo.
- llama.cpp propio = compilarlo y firmarlo para Mac/Linux/Windows; el binario va en las apps (Store y Mac).

## Prueba
1. En la nube: modelo MoE pequeño sintético, rpc-server con y sin --mmap-cache, salida idéntica byte a byte y RSS bajo.
2. Mac de Sebastian + otro equipo con trozos de Qwen 4 en disco (con permiso, sin prestar a la vez).

## Prototipo (20 dic, en la nube, llama.cpp b12977 + llama-b12977-rpc-mmap-cache.diff)
- Se enciende con la variable GGML_RPC_MMAP_CACHE=1 en el ggml-rpc-server, junto con -c. Sin la variable todo queda como antes.
- Modelo MoE sintético (mk.py): 4 capas y 64 expertos, de los que se usan 8; 768 MB de expertos en el prestador (-ot exps=RPC0[...]).
- Salida idéntica byte a byte a la del rpc-server normal (md5 6bfb93f6…).
- Memoria propia del prestador: 956 MB → 17 MB. El resto es caché de disco, que el sistema suelta cuando hace falta.
- Con un límite de 300 MB (cgroup): el normal muere por falta de memoria; el de disco termina y da la misma salida (corre3.sh).
- Falta: probarlo en macOS (MAP_FIXED sobre la memoria de malloc), medir con Qwen 4 real, Windows (placeholders),
  nint_presta con la opción, el reparto que cuenta el disco y binarios firmados en las apps.
