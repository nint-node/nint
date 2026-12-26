# La caja

Un ordenador en miniatura donde una IA ejecuta programas de verdad, sin tocar el equipo donde corre. **Apagada: ningún nodo la usa todavía.**

| Pieza | Qué es |
|---|---|
| `maquina/src` | Un RISC-V de 64 bits con 64 MB, en Rust, compilado a WebAssembly sin importar ninguna función |
| `maquina/dentro` | Lo que corre dentro: configuración de Linux y busybox, y `agente.c`, que recibe las órdenes |
| `maquina/construir.sh` | Construye `maquina.wasm` y `arranque.bin.z` desde las fuentes de Ubuntu 24.04. Dos construcciones dan lo mismo |
| `../nint_caja.py` | Lo que usa el nodo: el proceso aparte encerrado, `Caja`, `jugar` y `rehacer` |
| `requisitos.txt` | wasmtime, con la huella de cada sistema |

Los dos ficheros construidos no están en el repositorio. Sus huellas están en `nint_caja.py`.

- **Medida** (4 núcleos de servidor, modo intérprete): unos 5 millones de instrucciones por segundo; una orden normal gasta de 1 a 7 millones (0,2 a 1,5 s). Una orden se corta a los 10 segundos de dentro (200 millones, unos 40 s). En los ordenadores de GitHub, un Mac ARM va a la misma velocidad y un Mac Intel, unas 4 veces más lento. Una partida entera tiene un tope de 200 millones (44 s la peor probada); un equipo que no llegaría a tiempo no se ofrece (`velocidad`, `llega`). Memoria: 100 MB, con un pico de 230 al abrir.
- **Windows**: la máquina funciona y da lo mismo, pero falta el encierro del proceso, así que `disponible()` dice que no.
- **Mac**: el encierro no deja abrir ficheros, conexiones ni programas, pero macOS no aplica el tope de memoria del proceso. La de la máquina es fija.
- **Sin red, sin Python ni compilador dentro**: solo la consola y los programas de busybox.

Licencias: el código de esta carpeta es Apache 2.0. `arranque.bin.z` contiene Linux 6.8 y busybox 1.36.1 (GPL-2.0) y musl 1.2.4 (MIT);
quien lo reparta tiene que dar también sus fuentes: son los paquetes de Ubuntu que baja `construir.sh`, sin cambios, más la configuración de `maquina/dentro`.
