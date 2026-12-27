/* One-time, reduced-motion-aware reveals for real content blocks across WoodsClub. */
(()=>{'use strict';
 const init=()=>{
  const reduce=(window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches)||document.body.classList.contains('wc-reduced-motion');
  const selectors=[
   '.mp-card','.mp-price-card','.mp-profile-card','.mp-selected-package',
   '.feature-card','.control-card','.server-card','.shop-card','.docs-card',
   '.setup-card','.support-card','.status-card','.section-head','.mp-section-head',
   '.showcase-card','.settings-card','.metric','.wc-landing-bottom',
   '.wc-master-card','.wc-dashboard-welcome','.wc-dashboard-profile-card',
   '.admin-item','.record','.gp-card','.command-card','.faq-list>details',
   '.step-list>li','.premium-banner','.console-hero','.wc-process-list>li','.wc-home-value-grid>.mp-card','.mp-service-faq>details'
  ];
  const nodes=document.querySelectorAll(selectors.join(','));
  // Admin is a long control surface: render every card immediately instead
  // of revealing/reflowing sections as the owner scrolls through forms.
  const isAdmin=document.body.className.split(/\s+/).some(name=>name.includes('admin'));
  if(isAdmin||reduce||!('IntersectionObserver' in window)){nodes.forEach(el=>el.classList.add('is-visible'));return;}
  const observer=new IntersectionObserver(entries=>{
   entries.forEach(entry=>{
    if(entry.isIntersecting){entry.target.classList.add('is-visible');observer.unobserve(entry.target);}
   });
  },{threshold:.07,rootMargin:'0px 0px -28px 0px'});
  nodes.forEach((el,index)=>{
   if(el.dataset.reveal!==undefined)return;
   el.dataset.reveal='';
   el.style.setProperty('--reveal-delay',Math.min(index%5,4)*45+'ms');
   observer.observe(el);
  });
 };
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();