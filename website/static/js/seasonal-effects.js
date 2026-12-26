/* WoodsClub seasonal atmosphere: intentionally lightweight and shared across site + marketplace. */
(()=>{'use strict';
 const start=()=>{
  const body=document.body;
  if(!body||body.dataset.seasonEffects==='off'||window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;
  const season=body.dataset.seasonTheme||'default';
  const themes={
   winter:{kind:'snow',glyphs:['❄','❅','✧'],count:[16,28,42]},
   spring:{kind:'petal',glyphs:['✿','❀','❋'],count:[12,22,34]},
   autumn:{kind:'leaf',glyphs:['🍂','🍁','🍃'],count:[12,20,30]},
   summer:{kind:'sun',glyphs:[''],count:[9,15,22]}
  };
  const theme=themes[season];if(!theme)return;
  const layer=document.createElement('div');layer.id='wc-season-layer';layer.setAttribute('aria-hidden','true');
  const intensity=Math.max(1,Math.min(3,parseInt(body.dataset.seasonIntensity||'2',10)||2));
  const count=theme.count[intensity-1];
  const fragment=document.createDocumentFragment();
  for(let i=0;i<count;i++){
   const particle=document.createElement('span');
   particle.className='wc-season-particle';particle.dataset.kind=theme.kind;
   if(theme.kind!=='sun')particle.textContent=theme.glyphs[i%theme.glyphs.length];
   particle.style.setProperty('--x',(Math.random()*100).toFixed(2)+'vw');
   particle.style.setProperty('--size',(theme.kind==='snow'?8+Math.random()*13:theme.kind==='sun'?5+Math.random()*12:12+Math.random()*14).toFixed(1)+'px');
   particle.style.setProperty('--opacity',(0.28+Math.random()*0.58).toFixed(2));
   particle.style.setProperty('--duration',(theme.kind==='snow'?10+Math.random()*13:theme.kind==='petal'?12+Math.random()*12:theme.kind==='leaf'?10+Math.random()*12:8+Math.random()*12).toFixed(1)+'s');
   particle.style.setProperty('--delay',(-Math.random()*22).toFixed(1)+'s');
   particle.style.setProperty('--drift',(-55+Math.random()*110).toFixed(0)+'px');
   fragment.appendChild(particle);
  }
  layer.appendChild(fragment);document.body.appendChild(layer);
 };
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();