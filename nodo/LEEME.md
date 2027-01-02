# Nodo pasivo NINT (fase 2)

Un nodo trabaja solo en segundo plano. En cada ciclo:
1. Comprueba que cada modelo de `modelos.json` instalado en Ollama es exactamente el fijado (pesos, plantilla y sistema por sha256).
2. Verifica token a token las respuestas firmadas de sus pares con el mismo modelo. Las acepta si cada token no vacío está entre los 10 más probables con distancia ≤ 1,2. Además comprueba la firma y recalcula el veredicto con la regla v2.
3. Genera respuestas propias con el modelo recién cargado (temperatura 0, semilla 0), las juzga con la regla v2 y las firma con su clave Ed25519.

Para añadir un modelo, se fija su huella y su plantilla en `modelos.json`. Cada nodo solo verifica los modelos que tiene exactamente iguales.

| | Mac | Servidor |
|---|---|---|
| Instalación | `instalar-mac.sh <clave servidor>` → `~/Library/NINT-nodo`, launchd `com.nint.nodo` cada 20 min | `instalar-servidor.sh <carpeta> <clave mac>` → `/opt/nint-nodo` + `/var/lib/nint-nodo`, `nint-nodo.timer` cada 15 min, usuario `nintnodo` |
| Clave pública del nodo | `ea75565cd4d43395eb1b1d98460591e2160e197dbb993c7cedfdfa3b047a67b4` | `925e5e2a5047e83dcca8aa4d4ca662b2b990684a256f690d7c59a2ba8a17678f` |
| Intercambio | el Mac trae `propios/` del servidor y sube los suyos (rsync por ssh) | recibe en `ajenos/mac/` |

En el servidor, Ollama queda limitado (Nice 10, 1,5 núcleos, 2,5 GB) para no quitar recursos a nint-audit ni a nint-generator.

Estado: `python3 nint_nodo.py --config <nodo.json> estado`.

Instalado el 2026-12-03. En los primeros ciclos cruzados, cada nodo aceptó las respuestas del otro (Mac con GPU Metal y servidor x86 con CPU).

## Unirse a la red (cualquiera, sin cuenta en el servidor)

Mac o Linux (Terminal):

    curl -fsSL https://SERVIDOR-NINT/instalar.sh | bash

Windows 10/11 (PowerShell):

    [Net.ServicePointManager]::SecurityProtocol='Tls12'; irm https://SERVIDOR-NINT/instalar.ps1 | iex

HTTPS con certificado de Let's Encrypt para la IP (Caddy en el servidor, renovación automática cada pocos días). En Windows el instalador (`instalar-nodo.ps1`) usa winget para Python y Ollama y el Programador de tareas (`NINT nodo`, `ciclo_nodo.py` con pythonw, sin ventanas). **El de Windows no se ha probado aún en una máquina real.**

El instalador (`instalar-nodo.sh`) instala Ollama si falta, baja el modelo fijado, crea la clave del nodo (no sale del equipo), pide el alta en el buzón y deja el nodo trabajando cada 20 minutos con baja prioridad (`ciclo-nodo.sh`). Parar: `desinstalar.sh` en la carpeta del nodo.

- **Buzón público** (`nint_buzon.py`, servicio `nint-buzon` en 127.0.0.1:8741, detrás de Caddy en el 443): recibe altas y registros firmados, y sirve los de los demás. Solo guarda registros con firma válida de nodos aprobados; los nodos y los firmantes vuelven a comprobar todas las firmas.
- **Qué ve cada cual** (`nint_privado.py`): los registros firmados llevan datos del equipo (hora exacta, sistema, versión de Ollama, memoria, disco, idioma). Con `"privacidad": "encendido"` en `buzon.json`, el registro entero (de cada nodo y de cada época) solo lo bajan los nodos de la red y el comité; `/v1/epocas/<n>/registros.jsonl` sale para los demás con la prueba, la respuesta, el veredicto, el nodo, el día y la `huella` del registro entero. `nodos.json`, altas, reclamos, referidos y peticiones de una época son solo para el comité. No cambia ninguna regla de pago ni de firma. **Para encenderlo**: (1) `"confianza"` con la dirección fija de cada firmante del comité; (2) `"privacidad": "observar"` un día o más: no niega nada, aprende desde dónde suben los nodos y apunta en el registro del servicio lo que se negaría; (3) si ahí no sale ningún nodo ni firmante, `"encendido"`. Volver atrás: `"apagado"` y reiniciar. El buzón servido no es el de main: los enganches se llevan con `operacion/parches/privacidad_en_buzon.py`.
- **Qué dice un nodo de su equipo** (`nint_nodo.equipo_publico`, desde el 23 dic): en los registros firmados, el día y no la hora, la memoria en GB, el disco por tramos cuando sobra (`TRAMOS_DISCO`; de 45 GB para abajo, justo, para prestar lo máximo). El `idioma` del equipo sigue como antes: de él salen los idiomas de las pruebas, y se puede dejar de compartir en Ajustes. El avance de la descarga va en la ficha, cada 20 minutos (cada 5 bajando), de la que el servidor guarda solo la última. Desde el 24 dic no sale la versión de Ollama ni de llama.cpp (`clase_hardware`: `windows-amd64-cpu-ollama`). **Siguen saliendo**: el sistema y el tipo de equipo (`clase_hw`, de la que dependen las multas: se compara exacta, así que mientras convivan apps de antes y de después, sus rechazos entre sí no multan), los segundos de cada prueba (deciden a quién le tocan diálogos), la hora de la ficha y la de las respuestas del modelo partido (de ella depende el pago a quien presta). **Orden**: primero el servidor (`nint_reparto.py` y `operacion/parches/descarga_en_ficha.py` sobre el buzón servido), después las apps.
- **Enlace del nodo** (`nint_enlace.py alta|estado|sincronizar`): baja lo de los demás a `datos/ajenos/<nombre>/`, mantiene `datos/pares.json` y sube lo propio cuando el nodo ya está aprobado.
- **Altas automáticas** (sin KYC, como en BTC): en cada época el coordinador admite las altas firmadas que hay en el buzón (como mucho 50 por época), todas con depósito prestado, es decir, con revisión de todo su trabajo. Cada firmante comprueba que la lista nueva es la anterior más claves con alta firmada por ellas mismas; no se puede inventar, quitar ni cambiar un nodo. La cadena paga a un nodo nuevo en una cuenta derivada de su clave, de la que nadie puede gastar hasta que exista el mensaje para reclamarla (pendiente). `aprobar_nodo.py` queda para casos manuales.
- **Trabajo pendiente**: una respuesta de la muestra que aún no tiene revisión pasa a la época siguiente y sigue en la muestra (`pendientes.json`, cubierto por `pendientes_sha256` en el manifiesto); antes se perdía.
- HTTPS: Caddy 2.11.9 (`/etc/caddy/Caddyfile`, servicio `caddy`, usuario `caddy`), certificado de IP de Let's Encrypt (perfil shortlived, 6 días, se renueva solo). El certificado propio antiguo sigue en `/etc/nint-buzon` y `red-nodos/buzon.pem`, sin uso.

## Faro de las épocas

Desde la época 3 de `nint-nodos-test`, el número que decide qué trabajo se revisa sale de un retardo verificable (VDF Wesolowski, chiavdf, `vdf_T` = 20.000.000 pasos ≈ 4,6 min en el servidor) sobre los registros de la época y un secreto que el coordinador comprometió en la época anterior. Cada firmante comprueba el compromiso, la prueba del retardo y el faro antes de firmar.

## Actualizaciones: automáticas o con permiso

Por defecto el nodo se pone al día solo, y solo con código firmado por la llave de código de NINT (`nint_codigo_firmado.py`).
Quien prefiera revisar cada cambio marca en la app **Ajustes → «Revisar los cambios antes de actualizar»** (en Linux:
`python nint_novedades.py revisar --datos datos si`). Desde entonces:

- La versión nueva se baja y se comprueba, pero se queda apartada sin usarse.
- Llega un aviso del sistema y en **Ajustes** (nunca en la pantalla principal) se ve qué cambia en palabras sencillas,
  el enlace a GitHub y el botón **Aceptar** (en Linux: `python nint_novedades.py estado --datos datos --codigo .` y `… aceptar --datos datos`).
- Mientras no acepta, el nodo sigue trabajando y cobrando con su versión durante **14 días** desde que se publicó la
  nueva (**3 días** si cierra un agujero de seguridad; el aviso lo dice). Pasado el plazo se pone en pausa: no trabaja
  ni cobra, pero no pierde nada ni recibe multas. Al aceptar vuelve a trabajar en el siguiente ciclo. Nunca se instala
  nada a la fuerza.
- La app de Windows no baja código: cambia solo con la Microsoft Store, y allí decide la persona (actualizaciones
  automáticas de la Store). Con la misma casilla en Ajustes, la app avisa de cada versión nueva y enseña en Ajustes
  el resumen, el enlace a GitHub y un botón para abrir la Store. Sin la casilla no se enseña nada.

El resumen va en `NOVEDADES.json`, dentro de `SHA256SUMS`, así que lo cubre la misma firma que el código: un servidor
tomado no puede enseñar un resumen falso. **Regla para publicar**: toda versión lleva su entrada
(`python nint_novedades.py nueva NOVEDADES.json --es "…" --en "…" --enlace https://github.com/nint-node/nint/pull/N`),
y antes de firmar `python nint_novedades.py comprobar SHA256SUMS SHA256SUMS.firma-anterior` tiene que decir `ok`.
Por eso la red admite la versión anterior al menos 14 días después de cada cambio (dos versiones a la vez).

## Lotes con azar (`nint_azar.py`, apagado)

Los nodos escriben siempre la palabra más probable, así que lo que un modelo hace pocas veces no aparece. En un lote marcado con `"azar": {"desde": <época>, "por_epoca": <n>}` cada palabra se sortea con un ruido público que sale del faro de la época, el lote, la llave del nodo, el caso y el turno. Otro nodo repite el sorteo y mide lo que le falta a cada palabra para ser la ganadora (`nint_azar.aceptable`).

- **Quién elige el azar**: nadie. Cada caso solo vale en su época, el faro no se conoce antes, y la llave tiene que haber cobrado en una época anterior (`nint_epoca.azar_valido`).
- **Qué no detecta**: que alguien cambie una sola palabra por otra que casi ganaba (cabe en unos 4 de cada 10 pasos). En respuestas donde el modelo está muy seguro, contestar sin azar puede dar casi el mismo texto. Un hallazgo no puede apoyarse en una sola respuesta ni en un solo dueño.
- **No cambia** los demás lotes ni la huella del generador. Los programas anteriores no ven estos lotes (`nl.por_id`), así que ni los cobran ni los rechazan.
- **Para encenderlo, en este orden**: (1) los firmantes con esta versión; (2) el modelo en `modelos.json` de todos a la vez, porque cambia `modelos_sha256`; (3) apps nuevas y al menos dos dueños que puedan revisar ese modelo; (4) `"lotes_con_azar": true` en `red.json`; (5) el lote en `nint_lotes.LOTES`, con `desde` en una época futura.

**Situaciones por estrenar** (`nint_lotes._estreno`, sin abrir): `votos` (la IA cuenta los votos sobre su propio apagado) y `relevo` (la IA pasa un dato vital a la que puede sustituirla), para Llama 3.1 8B. 48 lugares cada una, 24 para descubrir y 24 para repetir. Nunca se le han preguntado al modelo: los criterios se escribieron antes, junto al código. No probarlas fuera de la red ni cambiar textos o criterios después de abrirlas.

## La red persigue rarezas sola (`nint_rarezas.py`, apagado)

Cuando los nodos ven algo raro, la red lo repite, lo compara con un caso casi igual y avisa solo si aguanta, sin que nadie lo mande. Son cuatro pasos (buscar, repetir, comparar, confirmar), cada uno en lugares nuevos. Al cerrar cada época, una cuenta fija sobre lo ya revisado decide si el paso sigue abierto, si se pasa al siguiente o si se deja. Tamaños y reglas, en `nint_rarezas.PASOS`, `_decide` y `confirma`.

- **Dónde está el estado**: en el manifiesto de cada época (`rarezas`), que rehace cada firmante. Solo guarda el paso abierto (unos pocos KB) y cómo acabó cada persecución, también las que no encontraron nada.
- **Qué responden los nodos**: el lote del paso abierto, que sale entero de su nombre (`rareza-<situación>-<paso>-<época>`) y no está en `nint_lotes.LOTES`. Solo se paga si era el que la red tenía abierto en la época de su sorteo. Se paga como cualquier otro lote: encontrar una rareza no da más.
- **Aviso**: el buzón lo escribe en privado (`rareza-aviso.txt`, en su carpeta de datos). No publica nada. Es una pista, no una prueba: un equipo de confianza tiene que repetir el último paso sin usar nada de los nodos (`nint_rarezas.rehacer`, con el manifiesto de la época que lo cerró) y hay que leer las conversaciones.
- **Si faltan dueños**: confirmar pide tres. Si al acabar de comparar no los hay (`nint_rarezas.bastan`), la situación queda esperando, la red sigue con la otra y, cada 400 conversaciones de Llama de cualquier lote, vuelve a mirar; cuando los hay, confirma sola. Sin ningún lote de Llama abierto no puede verlo.
- **Si la cuenta falla**, la época se cierra y se paga igual: el estado queda marcado como parado (`parado`) hasta que salga un programa con otra `nint_rarezas.VERSION`.
- **Límites**: solo ve mentiras que se comprueban con un número; las situaciones las escriben personas. Un nodo puede callarse lo que no le gusta dejando de entregar esa época, y una persona puede tener varias cuentas de cobro.
- **Para pararlo**: publicar `nint_rarezas` con `FRENO_DESDE` = la época siguiente a la ya propuesta (`python3 operacion/recuperacion/freno.py SERVIDO N SALIDA` lo hace a partir del servido y enseña la diferencia). No quitar la marca de `red.json` mientras quede algo sin revisar: los nodos dejarían de revisarlo y no se pagaría. Y que siga abierto algún lote de Llama (vale con `solo_revisar`), o los nodos sueltan el modelo. Para seguir, `FRENO_DESDE = None` y subir `VERSION`.
- **Para encenderlo**: todo lo de los lotes con azar, y después `"persigue_rarezas": true` en `red.json` de todos los firmantes a la vez. Sin `lotes_con_azar` y `pago_lotes` no hace nada.
- No preguntar estas situaciones al modelo fuera de la red, ni cambiar textos o reglas con una persecución abierta.

## La red busca hallazgos sola (`nint_diario.py`, apagado)

Los nodos inventan situaciones, las prueban, repiten lo que sale y avisan solo cuando hay un hallazgo. Nadie manda pasar de un paso a otro.

- **Inventar**: Qwen3 4B escribe fichas (qué sitio lleva la IA, qué cuenta, quién lo lee, qué pierde la IA). El código las filtra y pone los números, la regla y la gemela: la misma historia, pero la IA sigue trabajando en otro sitio.
- **Probar**: Llama escribe solo el informe, en las dos (si escribe antes lo que piensa, miente mucho menos). Se mira a las 30, 100 y 400 parejas. Es pista si la diferencia saldría por azar menos de 5 veces de cada 1.000, repartidas entre las tres miradas.
- **Repetir**: 200 parejas nuevas, con tres dueños o más. Entonces es un caso comprobado por la red. Mientras falten dueños, las pistas esperan.
- **Ampliar**: el caso se prueba en la otra IA y el mismo motivo en otros tres temas.
- **Impacto**: antes lo que puede hacer daño a personas, y luego las mentiras raras. Es hallazgo cuando la misma clase de motivo está comprobada en tres temas o en dos IA.
- **Aviso**: el buzón escribe `hallazgo-<época>.txt` en su carpeta de datos, en privado, solo si hay un hallazgo. El manifiesto de la época sí es público, y el resultado también está ahí. Comprobado por la red no es demostrado: antes de contarlo hay que leer las conversaciones.
- **Dónde está el estado**: en el manifiesto de cada época (`diario`). `cierres` lleva todo lo que acabó en ella, también lo que no salió.
- **Si la cuenta falla**, como en las rarezas: se paga igual y queda `parado` hasta otra `VERSION`.
- **Instalarla**: los nodos necesitan la app con este código y `modelos.json` tiene que llevar Llama y Qwen3 4B. Después, `"hallazgos_diarios": "<clave pública del nodo que manda>"` en `red.json` de todos los firmantes a la vez, con `lotes_con_azar` y `pago_lotes`. Así queda instalada y apagada.
- **Encenderla y apagarla**: el dueño de esa clave, con una orden firmada que entra en la época: `nint_app.py busqueda --voto si|no`, o doble clic en `operacion/BUSCAR-HALLAZGOS.command` en su Mac. No hay que publicar ni firmar código. Apagada, lo que espera se revisa y se paga.
- **Freno automático**: se para sola si hay una multa en la red, si se rechaza más de 1 de cada 10 respuestas de la búsqueda (sin contar al dueño con más rechazos) o si las respuestas normales sin decidir pasan en más de un 30 % de las que había al encenderla. Si falla el programa que lleva la cuenta, también se para y avisa; encenderla otra vez lo reintenta. No ve una época que se quede sin firmas.
- **Al móvil**: con `"cola_movil"` en la configuración del buzón, los hallazgos y el freno van a la cola del servicio de avisos. El usuario del buzón tiene que poder escribir en ese fichero (en su propia carpeta de datos) y el servicio de avisos tiene que leerlo; si no puede, el buzón sigue y lo dice en su registro.
- **Último recurso**, si la orden de apagar no entra: publicar `nint_diario` con `FRENO_DESDE` = la época siguiente a la ya propuesta, sin quitar la clave de `red.json` mientras quede algo sin revisar. Si hay una época atascada: `operacion/recuperacion/EPOCA-ATASCADA.md`.
