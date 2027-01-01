# Una época no se cierra porque los firmantes calculan distinto

Señal: el móvil avisa de que la red lleva más de hora y media sin cerrar una época, y el registro de un firmante dice «NO FIRMO: la liquidación recalculada no coincide con la propuesta». Con otro mensaje («faltan firmas» y nada más, servidor apagado, sin conexión), esta guía no es la que toca.

Nadie pierde trabajo mientras está atascada: lo que llega se paga cuando se cierra.

Regla: **nadie firma dos versiones de una época, y una propuesta no cambia**. Por eso se arregla al firmante, no la época. El paso 2 es la única excepción y se hace a mano.

Abajo, N es la época atascada.

## 1. Lo primero: el mismo programa para todos

Casi siempre un firmante tiene otra versión del código.

1. En `nodo/nint_diario.py`, pon `FRENO_DESDE = N + 1` (el número, no la cuenta). Así N se calcula igual que se propuso y desde la siguiente la búsqueda de hallazgos está parada.
2. Publica esa versión firmada como siempre (`nodo/FIRMAR-CODIGO.md`) y ponla también en el servidor que prepara las épocas.
3. Espera a que el segundo firmante pase otra vez. Firma N, la época se cierra y las siguientes salen sin búsqueda.

Comprueba antes que lo que vas a publicar es lo que ya sirve la red, con solo esa línea cambiada.

## 2. Último recurso: retirar la propuesta a mano

Solo si, con el mismo programa en todos, siguen calculando distinto. Hacen falta **todos** los firmantes del comité a la vez, también los que no van a cerrarla: uno apagado que guarde la propuesta vieja podría firmarla al encenderse, y con la firma del servidor ya serían dos. **Si alguno no contesta o no se puede parar, no se sigue.**

No se hace en la red real sin que otra persona que conozca el servidor haya comprobado antes estas carpetas, en el servidor y en las copias que se guarden fuera.

1. Para el que prepara las épocas y todos los firmantes del comité. Comprueba que están parados.
2. Mira las firmas de N en `epocas/N`, en `buzon/N` y en la carpeta `firmas/N` del buzón. Solo puede estar la del servidor que la preparó. Pregunta a los demás firmantes si la tienen en `firmadas/N`. **Si alguien más la firmó, no sigas**: dos versiones podrían reunir firmas.
3. Copia `epocas/N`, `buzon/N` y `firmas/N` a otro sitio y comprueba la copia.
4. Publica `nint_diario.py` con `FRENO_DESDE = N`, y ponlo también en el servidor que prepara.
5. Mueve (no borres) `epocas/N`, `buzon/N` y `firmas/N` fuera de su sitio. Mueve `propuestas/N` en **todos** los firmantes, y comprueba que no queda en ninguno.
6. Enciende el que prepara: propone N otra vez, sin búsqueda, y la firma. Enciende los firmantes: la bajan, la comprueban y la firman.
7. Comprueba que N tiene `LIQUIDADA`.

## Después

La búsqueda se queda parada aunque alguien la encienda, hasta publicar el programa con `FRENO_DESDE = None` y encenderla otra vez.

## Cómo se ensayó

1 de enero de 2027, en un solo equipo, con `nint_epoca.py` y `nint_firmante.py` de verdad y tres firmantes de los que bastan dos: los dos pasos. En el segundo, el tercer firmante se quedó con la propuesta vieja: no la firmó porque calculaba distinto, y se puso al día al cerrarse la siguiente época. No cuentes con eso: por eso se para a todos. No se ha ensayado en el servidor ni contra la cadena.
