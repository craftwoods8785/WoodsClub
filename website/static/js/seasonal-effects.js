/* WoodsClub visible winter snowfall — independent of stylesheet animation rules. */
(()=>{'use strict';
 const run=()=>{
  const body=document.body;if(!body)return;
  const flag=String(body.dataset.seasonEffects??'on').trim().toLowerCase();
  if(['off','0','false','no','disabled'].includes(flag))return;
  let season=String(body.dataset.seasonTheme||'default').toLowerCase();
  if(['default','auto','classic',''].includes(season)){
   const m=new Date().getMonth()+1;
   season=m===12||m<=2?'winter':m<=5?'spring':m<=8?'summer':'autumn';
  }
  body.dataset.activeSeason=season;
  if(season!=='winter')return;
  const old=document.getElementById('wc-season-layer');if(old)old.remove();
  const layer=document.createElement('div');layer.id='wc-season-layer';layer.setAttribute('aria-hidden','true');
  Object.assign(layer.style,{position:'fixed',inset:'0',width:'100vw',height:'100vh',overflow:'hidden',pointerEvents:'none',zIndex:'2147483647',opacity:'1',display:'block',contain:'none'});
  const count=48;
  for(let i=0;i<count;i++){
   const flake=document.createElement('span');flake.className='wc-season-particle';flake.textContent=['❄','❅','✧'][i%3];
   const size=11+Math.random()*15, x=Math.random()*100, delay=-Math.random()*18, duration=10+Math.random()*13;
   Object.assign(flake.style,{position:'absolute',display:'block',visibility:'visible',left:x+'vw',top:(Math.random()*95)+'vh',fontSize:size+'px',lineHeight:'1',color:'#fff',opacity:String(.58+Math.random()*.4),textShadow:'0 0 5px #fff,0 0 13px rgba(190,225,255,.95)',filter:'drop-shadow(0 0 3px rgba(255,255,255,.8))',pointerEvents:'none',willChange:'transform'});
   const wind=-110+Math.random()*220;
   const sway=25+Math.random()*75, driftMid=wind*.55, driftEnd=wind+(Math.random()-.5)*70;
   const spin=180+Math.random()*540;
   /* Web Animations API avoids CSS calc() compatibility issues on mobile browsers. */
   if(typeof flake.animate==='function'){
    flake.animate([
     {transform:'translate3d(0,-12vh,0) rotate(0deg)'},
     {transform:'translate3d('+(wind*.28+sway)+'px,20vh,0) rotate('+(spin*.2)+'deg)'},
     {transform:'translate3d('+(wind*.72-driftMid-sway*.35)+'px,48vh,0) rotate('+(spin*.5)+'deg)'},
     {transform:'translate3d('+(wind+sway)+'px,78vh,0) rotate('+(spin*.8)+'deg)'},
     {transform:'translate3d('+driftEnd+'px,125vh,0) rotate('+spin+'deg)'}
    ],{duration:duration*1000,delay:delay*1000,iterations:Infinity,easing:'linear'});
   }else{
    flake.style.animation='wc-visible-snowfall '+duration+'s linear '+delay+'s infinite';
    flake.style.setProperty('--drift',wind+'px');
    flake.style.setProperty('--sway',sway+'px');
    flake.style.setProperty('--spin',spin+'deg');
   }
   layer.appendChild(flake);
  }
  document.documentElement.appendChild(layer);
  const decorate=scope=>{
   const nodes=[];if(scope.matches?.('button,.btn,.nav-btn,.mp-button,.mp-pill,.wc-ai-launcher,.wc-motion-toggle'))nodes.push(scope);
   nodes.push(...(scope.querySelectorAll?.('button,.btn,.nav-btn,.mp-button,.mp-pill,.wc-ai-launcher,.wc-motion-toggle')||[]));
   nodes.forEach(el=>{if(el.querySelector('.wc-button-snow'))return;el.classList.add('wc-winter-button');const cap=document.createElement('span');cap.className='wc-button-snow';cap.setAttribute('aria-hidden','true');Object.assign(cap.style,{position:'absolute',zIndex:'2',top:'0',left:'0',right:'0',height:'7px',borderRadius:'inherit',background:'linear-gradient(180deg,#fff 0%,#e8f4ff 55%,rgba(210,230,255,.3) 100%)',boxShadow:'0 1px 5px rgba(220,240,255,.6)',pointerEvents:'none'});if(getComputedStyle(el).position==='static')el.style.position='relative';el.appendChild(cap)});
  };
  decorate(document);
  new MutationObserver(records=>records.forEach(r=>r.addedNodes.forEach(n=>{if(n.nodeType===1)decorate(n)}))).observe(body,{childList:true,subtree:true});
 };
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',run,{once:true});else run();
})();