const {chromium}=require('playwright');
(async()=>{const b=await chromium.launch();const p=await b.newPage({viewport:{width:1200,height:900},deviceScaleFactor:1});
await p.route('**/*',r=>{const u=r.request().url(); if(u.startsWith('file:'))return r.continue(); return r.abort();});
const shots=[['es/recompensa.html','#reparto','rec-reparto'],['es/recompensa.html','.recibo','rec-recibo'],['es/preguntas.html','#validadores','faq-val']];
for(const [f,sel,n] of shots){await p.goto('file:///tmp/wvb/out/'+f);await p.addStyleTag({content:'.revela{opacity:1!important;transform:none!important}'});
await p.evaluate(()=>document.querySelectorAll('.recibo').forEach(e=>e.classList.add('ver')));await p.waitForTimeout(2500);if(sel=='#validadores')await p.evaluate(()=>document.querySelector('#validadores').open=true);
await p.locator(sel).first().screenshot({path:'/tmp/wvb/'+n+'.png'});}
await b.close();})();
