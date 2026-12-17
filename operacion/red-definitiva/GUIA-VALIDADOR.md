# Cómo ser validador de NINT

Toma unos 15 minutos, más la verificación de la cuenta de Hetzner, que puede tardar hasta un día: **empieza el día antes**. No hace falta saber de computadoras ni escribir comandos.

Un validador es una computadora pequeña que se alquila en internet. Guarda una copia del registro de NINT y lo confirma junto con los demás validadores. Cuesta unos 6 € al mes (unos 10 € si el plan más barato no está disponible) y lo pagas tú directamente a Hetzner, la empresa que alquila la computadora.

Nadie más entra en tu servidor. Sus llaves se crean dentro de él y nunca salen de ahí.

---

## Qué recibe un validador

- **Cada hora** la red reparte NINT entre los nodos que trabajan. El **5 %** de ese reparto va a los validadores, **a partes iguales** entre todos. No se crean NINT de más: sale del mismo reparto.
- Lo recibe el validador que estuvo **encendido y firmó al menos el 90 %** de los bloques desde el reparto anterior. Si tu servidor estuvo apagado, esa hora no recibe nada.
- Llega al **nodo de tu app de NINT** (por eso te pedimos su clave en el paso 13), y desde ahí lo puedes pasar a tu cartera como cualquier otro pago del nodo.
- Como en todos los nodos, al principio se aparta el **29 %** de lo que recibes para formar el depósito de tu nodo, hasta llegar a 1.500 NINT. A partir de ahí ya no se aparta nada para el depósito. Como en cualquier pago de la red, el 7 % va a la tesorería común y, si alguien te invitó, su parte.
- **Cuánto:** depende del reparto de cada hora y de cuántos validadores haya. Hoy el 5 % son como mucho unos **70 NINT al día** en total (menos si esa hora la red trabajó poco); con 2 validadores, hasta unos 35 al día para cada uno. Cuantos más validadores entren, más se reparte esa parte.
- No es una inversión ni un sueldo fijo: es la parte de la red que reconoce el trabajo de mantener el registro.
- Ten en cuenta que el servidor se paga en euros y lo que recibes es en NINT, cuyo valor en euros no está garantizado.

## Antes de empezar

Descarga el archivo **[nint-validador.yaml](https://nint.ch/descargas/validador/nint-validador.yaml)** (botón «Descargar nint-validador.yaml» en https://nint.ch/descargas/validador/) y ábrelo con el Bloc de notas (Windows) o con TextEdit (Mac). Lo vas a copiar en el paso 9.

---

## Paso a paso

**1. Crea tu cuenta y verifícala (hazlo con un día de margen).** Entra en **console.hetzner.com** y elige la opción para registrarte. Pon tu correo y una contraseña y confirma el correo que te llega.

Después Hetzner te pedirá **verificar la cuenta**. Hasta que esté verificada no deja crear servidores. Te ofrecerá una de estas dos formas; sigue la que te aparezca en pantalla:
- **Pago por adelantado con tarjeta:** pagas una pequeña cantidad con tu propia tarjeta de crédito. No se pierde: queda como saldo para pagar el servidor.
- **Documento de identidad:** subes una foto de tu cédula, DNI o pasaporte (a veces también una selfie). Los datos tienen que coincidir con los que pusiste al registrarte.

La verificación puede tardar desde unos minutos hasta un día. Por eso conviene crear la cuenta **el día antes**. Te avisan por correo cuando está lista. Si tienes dudas, Hetzner atiende en cda-review@hetzner.com.

Ojo: la página de tu cuenta (accounts.hetzner.com, con tus datos y facturas) NO sirve para esto. Los servidores se crean en la **consola**: **console.hetzner.com**.

**2. Crea o abre un proyecto.** En **console.hetzner.com** verás la página **Projects** (si no, entra directo en **console.hetzner.com/projects**).
- Si ya hay un proyecto (por ejemplo **Default**), haz clic en él.
- Si no hay ninguno, haz clic en la tarjeta **+ New project**, escribe `NINT` como nombre, confirma y luego haz clic en el proyecto nuevo para entrar.

Si no ves la tarjeta **+ New project**, casi siempre es porque la cuenta aún no está verificada: vuelve al paso 1 y espera el correo de Hetzner.

**3. Ve a Servers.** Dentro del proyecto, en el menú de la izquierda, haz clic en **Servers**.

**4. Pulsa «Create» y elige «Server».** El botón **Create** está arriba. En algunas pantallas aparece como **Add server**: es lo mismo.

**5. Type (tamaño).** Arriba de la lista elige **x86** (nunca **Arm**).

- **Recomendado: CX23**, en la pestaña **Cost-Optimized**. Tiene 2 procesadores y 4 GB de memoria, y cuesta unos 6 € al mes. Ojo: **a veces no está disponible**, porque Hetzner se queda sin plazas de este plan.
- **Si CX23 no aparece o sale como no disponible: CPX12**, en la pestaña **Regular Performance**. Tiene 1 procesador y 2 GB, y cuesta unos 10 € al mes en Helsinki (unos 12 € en Falkenstein o Nuremberg). Es la siguiente opción más barata que sirve y alcanza para el validador.
- No elijas nunca planes **CAX**: son Arm y el programa no funciona en ellos. Tampoco hace falta nada más grande.

**6. Location (lugar).** Elige una ciudad de Europa: **Helsinki**, **Falkenstein** o **Nuremberg**. Si el plan que buscas no aparece, prueba con otra de estas ciudades: cada una tiene planes distintos disponibles. **Helsinki** suele ser la más barata. (Si la pantalla te muestra primero el lugar y después el tamaño, es lo mismo.)

**7. Image (sistema).** Elige **Ubuntu** y, en la versión, **24.04**. Ojo: Hetzner suele poner **26.04** por defecto. Cámbialo a **24.04**: el validador está preparado y probado para esa versión. En el resumen de la derecha debe decir **Ubuntu 24.04**.

**8. Deja todo lo demás como está.**
- **Networking:** deja marcadas **Public IPv4** y **Public IPv6**. La IPv4 es necesaria.
- **SSH key:** no añadas ninguna. Hetzner te enviará por correo la contraseña del servidor. Guárdala y no se la des a nadie, tampoco a nosotros.
- **Volumes, Firewalls, Backups, Placement groups, Labels:** no toques nada.

**9. Cloud config.** Baja hasta la sección **Cloud config**. Copia **todo** el texto del archivo `nint-validador.yaml` (Ctrl+A y luego Ctrl+C; en Mac, Cmd+A y Cmd+C) y pégalo en el recuadro. Tiene que empezar por `#cloud-config`. Si no lo tienes, descárgalo aquí: [nint-validador.yaml](https://nint.ch/descargas/validador/nint-validador.yaml).

**10. Name (nombre).** Abajo del todo, escribe un nombre, por ejemplo `nint-validador`.

**11. Revisa el resumen de la derecha y pulsa «Create & Buy now».** Debe decir **CX23** (o **CPX12**), **Ubuntu 24.04** e **IPv4, IPv6**. Hetzner prepara el servidor en un minuto. Después, el servidor se configura solo durante unos 5 minutos más.

**12. Copia la IP.** En la lista de **Servers**, tu servidor aparece con un punto verde y una **IP** que son cuatro números separados por puntos, por ejemplo `65.21.10.4`. Cópiala.

**13. Envíanos la IP** por el mismo medio por el que te llegó esta guía. Si tienes la app de NINT, mándanos también la clave de tu nodo, que es donde recibirás tu parte. Te decimos dónde encontrarla.

Eso es todo.

---

## Qué pasa después

- Con tu IP comprobamos que el servidor quedó bien preparado.
- El día del arranque empieza a trabajar solo. Si alguna vez se reinicia, vuelve a arrancar solo.
- Mantenlo encendido y con la cuenta de Hetzner al día. Si un día quieres dejarlo, avísanos antes.

## Si algo no sale

- **El resumen de la derecha cuesta más de 12 €:** revisa que el tamaño sea **CX23** o **CPX12** (paso 5), y no CPX22 u otro más caro.
- **Me pide verificar la cuenta:** es normal en cuentas nuevas. Mira el paso 1.
- **No encuentro CX23:** comprueba que elegiste **x86** y la pestaña **Cost-Optimized**, y prueba otra ciudad. Si sigue sin salir, usa **CPX12** en **Regular Performance** (paso 5). Nunca **CAX** (Arm).
- **No me aparece «Cloud config»:** baja hasta el final de la página. Está justo antes de **Name**.
- **Ya creé el servidor sin pegar el texto:** bórralo (en el servidor, **Delete**) y créalo de nuevo siguiendo los pasos. Hetzner solo cobra las horas que estuvo encendido.
