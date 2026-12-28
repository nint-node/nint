# La espera de 30 s antes de cada respuesta del modelo partido (28 dic)

Parche: `llama-b12977-preguntar-de-una-vez.diff` (sobre llama.cpp b12977). **Nada de la red lo usa todavía.**

## Causa
Antes de calcular, quien dirige pregunta a cada equipo que presta si sabe hacer cada operación. llama.cpp puede preguntarlo
todo de una vez (`ggml_backend_dev_graph_preprocess`), pero en b12977 solo lo hace al reservar memoria (`graph_reserve`).
Al contestar (`process_ubatch`) falta esa llamada: cada pregunta de una longitud nueva son unas 260 idas y vueltas más
por internet, una detrás de otra.

## Arreglo
`llama_context::graph_preprocess` hace esa llamada en los tres sitios donde se prepara un cálculo. Las dos operaciones por
capa que se consultaban mientras se construía (`norm` y `l_last`) esperan a que la respuesta conjunta haya llegado.
Quien presta sigue contestando lo mismo: vale igual con procesador o con tarjeta gráfica. Solo cambia el programa de quien
DIRIGE; quien presta no necesita nada nuevo.

## Medido
En una sola máquina de la nube que hace de 3 equipos de 4 GB, con 30 ms y 50 Mbps simulados entre ellos. Qwen4 35B-A3B Q4_K_M
real, parche de disco puesto, temperatura 0, 24 trozos de palabra por respuesta. Una pasada por caso.

| Pregunta | Sin arreglo: empieza a los | Con arreglo | Misma respuesta |
|---|---|---|---|
| 1 (39 trozos, la primera tras cargar) | 35,6 s | 9,8 s | sí |
| 2 (38 trozos) | 30,5 s | 5,9 s | sí |
| 3 (38 trozos, longitud ya vista) | 3,8 s | 3,9 s | sí |
| 4 (32 trozos) | 30,9 s | 5,8 s | sí |
| 5 (34 trozos) | 30,0 s | 5,5 s | sí |

La velocidad al escribir no cambia (~3,3 por segundo). Qwen3 4B en una sola máquina, sin reparto: mismas respuestas y tiempos.

## Falta antes de usarlo
- Probarlo entre equipos reales, en Windows y con tarjeta gráfica.
- Compilar un llama.cpp propio para quien dirige (hoy es el oficial) y repasar la huella del motor que usa la red.
- Quedan unos 2 s: las consultas de tamaño (`GET_ALLOC_SIZE`) siguen yendo de una en una.
