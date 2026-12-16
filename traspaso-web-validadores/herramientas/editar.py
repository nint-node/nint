import sys,os
A,N=sys.argv[1],sys.argv[2]
def rep(h,a,b):
    assert h.count(a)==1,(a[:80],h.count(a)); return h.replace(a,b)
def S(es,en): return f'<span lang="es">{es}</span><span lang="en">{en}</span>'
# ---------- rewards ----------
h=open(f'{A}/rewards.html').read()
h=rep(h,S('El 7% de cada recompensa va a una tesorería común. Solo paga lo que votan los nodos.','7% of every reward goes to a shared treasury. It only pays out what the nodes vote for.'),
 S('Después de la parte de los validadores, el 7% de cada recompensa va a una tesorería común. Solo paga lo que votan los nodos.','After the validators\' share, 7% of every reward goes to a shared treasury. It only pays out what the nodes vote for.'))
val=('      <div class="dato revela"><b>'+S('Los validadores','The validators')+'</b><p>'+
 S('Unas pocas computadoras, los validadores, guardan el registro público de la red: firman cada bloque para que nadie pueda cambiar lo anotado. Reciben el 5% de cada recompensa, a partes iguales entre los que firmaron al menos el 90% de los bloques de esa hora. Sale de lo que ya se reparte: la red no crea NINT de más.',
   'A few computers, the validators, keep the network\'s public record: they sign every block so that no one can change what has been recorded. They receive 5% of every reward, split equally among those that signed at least 90% of that hour\'s blocks. It comes out of what is already handed out: the network creates no extra NINT.')+'</p></div>\n')
inv='      <div class="dato revela"><b>'+S('La tesorería común','The shared treasury')
h=rep(h,inv,val+inv)
h=rep(h,S('Por ejemplo, si después de la parte de la red y la de quien te invitó a tu nodo le quedan 100 NINT,','For example, if 100 NINT are left for your node after the network\'s share and your inviter\'s share,')[:0]+'Por ejemplo, si después de la parte de la red y la de quien te invitó a tu nodo le quedan 100 NINT,',
 'Por ejemplo, si después de las partes comunes (validadores y tesorería) y la de quien te invitó a tu nodo le quedan 100 NINT,')
h=rep(h,'For example, if 100 NINT are left for your node after the network\'s share and your inviter\'s share,',
 'For example, if 100 NINT are left for your node after the shared parts (validators and treasury) and your inviter\'s share,')
old_rec=('        <div class="fila"><span>'+S('Tesorería común (7%)','Shared treasury (7%)')+'</span><b>'+S('−7,00','−7.00')+'</b></div>\n'
 '        <div class="fila"><span>'+S('Para ti, que la invitaste (5% de lo que queda)','To you, who invited her (5% of what is left)')+'</span><b>'+S('−4,65','−4.65')+'</b></div>\n'
 '        <div class="fila"><span>'+S('A su depósito de arranque (29% de lo que queda)','Into her starter deposit (29% of what is left)')+'</span><b>'+S('−25,62','−25.62')+'</b></div>\n'
 '        <div class="fila total"><span>'+S('Ana puede usar ahora','Ana can use now')+'</span><b>'+S('62,73','62.73')+'</b></div>\n'
 '        <p class="recibo-nota">'+S('Los 25,62 no se pierden: quedan guardados a nombre del nodo de Ana, como su depósito propio. Cuando lo completa, de cada 100 NINT puede usar 88,35.','The 25.62 are not lost: they are kept under the name of Ana\'s node, as its own deposit. Once it is complete, she can use 88.35 of every 100 NINT.')+'</p>')
new_rec=('        <div class="fila"><span>'+S('Validadores (5%)','Validators (5%)')+'</span><b>'+S('−5,00','−5.00')+'</b></div>\n'
 '        <div class="fila"><span>'+S('Tesorería común (7% de lo que queda)','Shared treasury (7% of what is left)')+'</span><b>'+S('−6,65','−6.65')+'</b></div>\n'
 '        <div class="fila"><span>'+S('Para ti, que la invitaste (5% de lo que queda)','To you, who invited her (5% of what is left)')+'</span><b>'+S('−4,42','−4.42')+'</b></div>\n'
 '        <div class="fila"><span>'+S('A su depósito de arranque (29% de lo que queda)','Into her starter deposit (29% of what is left)')+'</span><b>'+S('−24,34','−24.34')+'</b></div>\n'
 '        <div class="fila total"><span>'+S('Ana puede usar ahora','Ana can use now')+'</span><b>'+S('59,59','59.59')+'</b></div>\n'
 '        <p class="recibo-nota">'+S('Los 24,34 no se pierden: quedan guardados a nombre del nodo de Ana, como su depósito propio. Cuando lo completa, de cada 100 NINT puede usar 83,93.','The 24.34 are not lost: they are kept under the name of Ana\'s node, as its own deposit. Once it is complete, she can use 83.93 of every 100 NINT.')+'</p>')
h=rep(h,old_rec,new_rec)
h=rep(h,'<meta name="description" content="How NINT is shared out: stages that shrink, never more than 10 million, a share-out every hour, invitations and a shared treasury.">','<meta name="description" content="How NINT is shared out: stages that shrink, never more than 10 million, a share-out every hour, validators, invitations and a shared treasury.">')
h=rep(h,'.anim .recibo.ver .fila:nth-child(6){transition-delay:1.25s}\n.anim .recibo.ver .recibo-nota{transition-delay:1.5s}','.anim .recibo.ver .fila:nth-child(6){transition-delay:1.15s}\n.anim .recibo.ver .fila:nth-child(7){transition-delay:1.4s}\n.anim .recibo.ver .recibo-nota{transition-delay:1.65s}')
open(f'{N}/rewards.html','w').write(h)
# ---------- faq ----------
h=open(f'{A}/faq.html').read()
q=('<details id="validadores"><summary>'+S('¿Qué es un validador? ¿Cobra algo?','What is a validator? Is it paid?')+'</summary><div class="resp"><p>'+
 S('Los validadores son unas pocas computadoras que guardan el registro público de NINT: firman cada bloque de la cadena para que nadie pueda cambiar lo que ya está anotado. No hacen las pruebas de IA; eso lo hacen los nodos. Sí cobran: el 5% de cada recompensa va a los validadores, a partes iguales entre los que firmaron al menos el 90% de los bloques de esa hora. Sale de lo que la red ya reparte, así que no se crean NINT de más. Les llega a la cuenta de su nodo y siguen las mismas reglas que todos: se aparta el 29% para su garantía hasta completarla.',
   'Validators are a few computers that keep NINT\'s public record: they sign every block of the chain so that no one can change what has already been recorded. They do not run the AI tests; the nodes do that. Yes, they are paid: 5% of every reward goes to the validators, split equally among those that signed at least 90% of that hour\'s blocks. It comes out of what the network already hands out, so no extra NINT is created. It reaches their node\'s account and follows the same rules as everyone else: 29% is set aside for their guarantee until it is complete.')+'</p><p>'+
 S('Cualquier nodo con su garantía completa y 7 días de actividad puede ser validador: uno por persona, todos con el mismo peso y hasta 100 plazas. Hace falta un pequeño servidor encendido todo el día, que paga su dueño. Un validador que deja de firmar muchos bloques sale solo, y uno que hace trampa pierde su garantía. Cómo empezar: <a href="https://nint.ch/descargas/validador/">guía del validador</a>.',
   'Any node with a complete guarantee and 7 days of activity can become a validator: one per person, all with the same weight and up to 100 places. It needs a small server switched on all day, paid for by its owner. A validator that stops signing many blocks is removed automatically, and one that cheats loses its guarantee. How to start: <a href="https://nint.ch/descargas/validador/">validator guide</a>.')+'</p></div></details>\n')
h=rep(h,'<details id="desinstalar">',q+'<details id="desinstalar">')
open(f'{N}/faq.html','w').write(h)
# ---------- index ----------
h=open(f'{A}/index.html').read()
h=rep(h,S('Los nodos votan las versiones de la app, las pruebas y la tesorería común, que recibe el 7% de cada recompensa y solo paga lo que ellos aprueban.','Nodes vote on the versions of the app, the tests and the shared treasury, which receives 7% of every reward and only pays out what they approve.'),
 S('Los nodos votan las versiones de la app, las pruebas y la tesorería común. De cada recompensa, un 5% va a los validadores, que guardan el registro público, y un 7% a la tesorería, que solo paga lo que los nodos aprueban.','Nodes vote on the versions of the app, the tests and the shared treasury. Of every reward, 5% goes to the validators, who keep the public record, and 7% to the treasury, which only pays out what the nodes approve.'))
open(f'{N}/index.html','w').write(h)
print('ok')
# ---------- whitepaper ----------
DOI=sys.argv[3] if len(sys.argv)>3 else '__DOI_V13__'
h=open(f'{A}/whitepaper.html').read()
h=rep(h,S('versión 1.2 · 11 dic 2026','version 1.2 · 11 Dec 2026'),S('versión 1.3 · 16 dic 2026','version 1.3 · 16 Dec 2026'))
h=rep(h,'quien entregue trabajo falso pierde 29 veces lo que habría ganado. Para empezar','quien entregue trabajo falso pierde 29 veces lo que habría ganado. Las computadoras que guardan el registro, los validadores, reciben el 5% de lo que se reparte cada hora, sin que se creen NINT de más. Para empezar')
h=rep(h,'a node caught submitting false work loses 29 times what it would have earned. Nobody','a node caught submitting false work loses 29 times what it would have earned. The computers that keep the record, the validators, receive 5% of what is handed out each hour, without any extra NINT being created. Nobody')
h=rep(h,'<small>PDF · 13 <span','<small>PDF · 14 <span')
h=rep(h,'(v1.2). Zenodo. <a href="https://doi.org/10.5281/zenodo.25103640">https://doi.org/10.5281/zenodo.25103640</a>',f'(v1.3). Zenodo. <a href="https://doi.org/{DOI}">https://doi.org/{DOI}</a>')
open(f'{N}/whitepaper.html','w').write(h)
print('ok wp')
