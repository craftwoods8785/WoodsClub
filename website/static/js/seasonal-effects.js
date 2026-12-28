/* WoodsClub seasonal atmosphere: resilient on public and authenticated pages. */
(()=>{'use strict';
 const isControl=(el)=>el instanceof Element&&el.matches('button,.btn,.nav-btn,.mp-button,.mp-pill,.nx-send,.wc-ai-launcher,.wc-motion-toggle');
 const decorateControls=(root)=>{
  if(!root)return;
  const controls=[];
  if(isControl(root))controls.push(root);
  if(root.querySelectorAll)controls.push(...root.querySelectorAll('button,.btn,.nav-btn,.mp-button,.mp-pill,.nx-send,.wc-ai-launcher,.wc-motion-toggle'));
  controls.forEach(control=>{
   control.classList.add('wc-winter-button');
   if(!control.querySelector('.wc-button-snow')){
    const cap=document.createElement('span');
    cap.className='wc-button-snow';
    cap.setAttribute('aria-hidden','true');
    control.appendChild(cap);
   }
  });
 };
 const start=()=>{
  const body=document.body;
  if(!body||body.dataset.seasonEffects==='off'||document.getElementById('wc-season-layer'))return;
  let season=(body.dataset.seasonTheme||'default').toLowerCase();
  if(['auto','default','classic',''].includes(season)){
   const month=new Date().getMonth()+1;
   season=month>=3&&month<=5?'spring':month>=6&&month<=8?'summer':month>=9&&month<=11?'autumn':'winter';
  }
  body.dataset.activeSeason=season;
  const themes={
   winter:{kind:'snow',glyphs:['❄','❅','✧'],count:[18,32,48]},
   spring:{kind:'petal',glyphs:['✿','❀','❋'],count:[12,22,34]},
   autumn:{kind:'leaf',glyphs:['🍂','🍁','🍃'],count:[12,20,30]},
   summer:{kind:'sun',glyphs:[''],count:[9,15,22]}
  };
  const theme=themes[season];
  if(!theme)return;
  let savedReducedMotion=false;
  try{savedReducedMotion=localStorage.getItem('wc-reduced-motion')==='1';}catch(_error){}
  const reducedMotion=savedReducedMotion||(window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  if(reducedMotion)body.classList.add('wc-season-reduced-motion');
  const layer=document.createElement('div');
  layer.id='wc-season-layer';
  layer.setAttribute('aria-hidden','true');
  const intensity=Math.max(1,Math.min(3,parseInt(body.dataset.seasonIntensity||'2',10)||2));
  const fragment=document.createDocumentFragment();
  for(let i=0;i<theme.count[intensity-1];i++){
   const particle=document.createElement('span');
   particle.className='wc-season-particle';
   particle.dataset.kind=theme.kind;
   if(theme.kind!=='sun')particle.textContent=theme.glyphs[i%theme.glyphs.length];
   particle.style.setProperty('--x',(Math.random()*100).toFixed(2)+'vw');
   particle.style.setProperty('--y',(Math.random()*92).toFixed(1)+'vh');
   particle.style.setProperty('--size',(theme.kind==='snow'?10+Math.random()*14:theme.kind==='sun'?5+Math.random()*12:12+Math.random()*14).toFixed(1)+'px');
   particle.style.setProperty('--opacity',(0.4+Math.random()*0.55).toFixed(2));
   particle.style.setProperty('--duration',(theme.kind==='snow'?10+Math.random()*13:theme.kind==='petal'?12+Math.random()*12:theme.kind==='leaf'?10+Math.random()*12:8+Math.random()*12).toFixed(1)+'s');
   particle.style.setProperty('--delay',(-Math.random()*22).toFixed(1)+'s');
   particle.style.setProperty('--drift',(-55+Math.random()*110).toFixed(0)+'px');
   fragment.appendChild(particle);
  }
  layer.appendChild(fragment);
  body.appendChild(layer);
  if(season==='winter'){
   decorateControls(body);
   if(window.MutationObserver){
    const observer=new MutationObserver(records=>{
     for(const record of records)for(const node of record.addedNodes)if(node.nodeType===1)decorateControls(node);
    });
    observer.observe(body,{childList:true,subtree:true});
   }
  }
 };
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();