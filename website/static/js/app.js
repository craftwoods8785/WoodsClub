document.addEventListener('DOMContentLoaded',()=>{
  document.querySelectorAll('.toast').forEach((node,index)=>{
    node.setAttribute('role','status');
    window.setTimeout(()=>node.remove(),6500+index*500);
  });
  const bindMenu=(buttonId,navId)=>{
    const button=document.getElementById(buttonId);
    const nav=document.getElementById(navId);
    if(!button||!nav)return;
    const close=()=>{
      nav.classList.remove('is-open');
      button.setAttribute('aria-expanded','false');
      button.setAttribute('aria-label','Open navigation');
    };
    button.addEventListener('click',()=>{
      const open=!nav.classList.contains('is-open');
      nav.classList.toggle('is-open',open);
      button.setAttribute('aria-expanded',String(open));
      button.setAttribute('aria-label',open?'Close navigation':'Open navigation');
    });
    nav.querySelectorAll('a').forEach(link=>link.addEventListener('click',close));
    document.addEventListener('keydown',event=>{if(event.key==='Escape')close();});
    document.addEventListener('click',event=>{
      if(!nav.contains(event.target)&&!button.contains(event.target))close();
    });
  };
  bindMenu('wc-mobile-menu-toggle','wc-primary-nav');
  bindMenu('mp-mobile-menu-toggle','mp-primary-nav');
  document.querySelectorAll('[data-current-year]').forEach(node=>node.textContent=String(new Date().getFullYear()));
  document.querySelectorAll('img').forEach(img=>{
    if(!img.closest('header,.nav,.mp-nav,.wc-sidebar-brand,.brand'))img.loading='lazy';
    img.decoding='async';
  });
  document.querySelectorAll('a[href^="#"]').forEach(link=>link.addEventListener('click',event=>{
    const target=document.querySelector(link.getAttribute('href'));
    if(target){event.preventDefault();target.scrollIntoView({behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});}
  }));
});