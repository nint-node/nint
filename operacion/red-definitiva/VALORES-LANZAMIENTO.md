# Valores del génesis de la red definitiva

Tras la revisión final del 16 dic 2026. Se ensayan con `ensayo_lanzamiento.py` (2 validadores por defecto; `NINT_VALIDADORES=4` para 4; 2 épocas).

## red-definitiva.json (cadena), `policy`
| Campo | Valor | Por qué |
|---|---|---|
| `treasury_bps` / `treasury_account` | 700 / cuenta de tesorería | 7 %; sin cuenta la cadena no arranca |
| `bridge_fund_unint` y `bridge_debt_unint` | 70000000000 | fondo de arranque de 70.000 NINT |
| `loan_unint` / `phi_bps` | 1500000000 / 2900 | garantía de 1.500 NINT, se aparta el 29 % |
| `auto_deposit` | true | la cadena da la garantía sola a cada nodo (PR 43) |
| `min_inviter_epochs` | 0 (o sin poner) | con 168 se perderían las invitaciones de la primera semana |
| `max_referral_depth` | 2 | invitaciones a 2 niveles |
| `open_validators` | true | validadores abiertos tras el génesis |
| `validator_reward_bps` | 500 | el 5 % de cada época a los validadores que firman ≥90 % de los bloques (PR 53) |
| `genesis_validator_nodes` | lo pone crear_red_definitiva.py con el "nodo" de cada identidad | donde cobra cada validador del génesis |
| `genesis_referrals` | de `genesis_desde_piloto.py --buzon`, regenerado ese día | sin el nodo de prueba 7e5d1fef |
| `test_balances` | NO | saldos a cero |

`nodes`: solo el servidor de NINT. Los fundadores cobran en su cuenta de nodo (la que luego reclaman) y sus
invitaciones del piloto apuntan a esa misma cuenta, así el 5 % nunca cae en una cuenta sin llave.

`nintred`: `{url, sha256}` de un nintred compilado desde main con los PR 40 (gas), 43 (garantía automática) y 53 (pago a validadores).

A cada persona que lleve un validador hay que pedirle también la clave de su nodo de la app y añadirla
como "nodo" a su identidad.json antes de crear red-definitiva.json; si no, su validador no cobra.

## Arranque con 2 validadores (decisión del 16 dic: Sebastian y Miguel)
Crear el fichero con `crear_red_definitiva.py plantilla.json sebastian.json miguel.json --hora … --minimo 2 --comite-solo-validadores`.
- El comité de pagos son solo los 2 firmantes de los validadores, sin la clave del servidor: firman los dos
  (umbral 2). Con el servidor dentro, una sola persona con dos claves llegaría al umbral.
- Con 2 validadores la cadena necesita los dos para cada bloque: si uno se apaga, la red se para sin perder
  nada y sigue al volver (ensayado). El firmante vive en el mismo servidor que el validador, así que el
  comité no añade otro punto de fallo.
- El red.json de las épocas (buzón y firmantes) lleva el mismo `committee` y `threshold` 2.
- Un validador nuevo que entre por la vía abierta NO entra solo en el comité de pagos: hace falta un
  `committee_update` firmado por los dos actuales (y actualizar config/red.json guardado).

Después del génesis este fichero NO se toca: un validador que se reinicie con otro `nodes` o `accounts`
calcularía otro estado.

## red.json de las épocas (buzón y firmantes)
| Campo | Valor | Por qué |
|---|---|---|
| `min_clase` | 1 (o sin poner) | con 3, nadie cobra mientras siga trabajando y el panel de 3 revisores no está conectado |
| `pago_partido` | sin poner | el pago por prestar memoria se enciende cuando haya comprobador de Qwen 4 |
| `vdf_T` | > 0 | faro con retardo desde la época 1 |
