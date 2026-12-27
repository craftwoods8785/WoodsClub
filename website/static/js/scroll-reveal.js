/* WoodsClub scroll reveals: one-time, reduced-motion aware, and safe on older browsers. */
(()=>{'use strict';
 const init=()=>{
  const reduce=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const candidates=document.querySelectorAll('.mp-card,.mp-price-card,.mp-profile-card,.feature-card,.control-card,.server-card,.shop-card,.docs-card,.setup-card,.support-card,.status-card,.section-head,.mp-section-head,.showcase-card,.settings-card,.metric,.wc-landing-bottom');
  if(reduce||!('IntersectionObserver' in window)){candidates.forEach(el=>el.classList.add('is-visible'));return;}
  candidates.forEach((el,index)=>{el.dataset.reveal='';el.style.setProperty('--reveal-delay',Math.min(index%6,5)*55+'ms');});
  const observer=new IntersectionObserver(entries=>{
   entries.forEach(entry=>{if(entry.isIntersecting){entry.target.classList.add('is-visible');observer.unobserve(entry.target);}});
  },{threshold:.08,rootMargin:'0px 0px -35px 0px'});
  candidates.forEach(el=>observer.observe(el));
 };
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();