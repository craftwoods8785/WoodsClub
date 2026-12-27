document.addEventListener('DOMContentLoaded',()=>{
  const form=document.querySelector('form[data-order-form]');
  const review=document.querySelector('[data-order-review]');
  if(!form||!review)return;
  const fields=review.querySelector('[data-review-fields]');
  const packageSummary=review.querySelector('[data-review-package]');
  const confirm=review.querySelector('[data-order-confirm]');
  const edit=review.querySelector('[data-order-edit]');
  const openReview=()=>{
    if(!form.reportValidity())return;
    fields.replaceChildren();
    for(const control of form.elements){
      if(!control.name||control.name==='csrf'||control.disabled||['submit','button','hidden'].includes(control.type))continue;
      if(['checkbox','radio'].includes(control.type)&&!control.checked)continue;
      const value=(control.value||'').trim();
      if(!value)continue;
      const label=control.closest('label');
      const title=(label?.firstChild?.textContent||control.name.replaceAll('_',' ')).trim();
      const item=document.createElement('div');
      const dt=document.createElement('dt');dt.textContent=title;
      const dd=document.createElement('dd');dd.textContent=value;
      item.append(dt,dd);fields.append(item);
    }
    const selected=document.querySelector('.mp-selected-package');
    packageSummary.textContent=selected?selected.innerText.replace(/\n{2,}/g,'\n').trim():'Custom quote — scope and price will be discussed in Discord.';
    review.hidden=false;
    const reduce=window.matchMedia('(prefers-reduced-motion: reduce)').matches||document.body.classList.contains('wc-reduced-motion');
    review.scrollIntoView({behavior:reduce?'auto':'smooth',block:'center'});
    confirm.focus();
  };
  form.addEventListener('submit',event=>{
    if(form.dataset.confirmed==='yes')return;
    event.preventDefault();openReview();
  });
  edit.addEventListener('click',()=>{
    review.hidden=true;form.dataset.confirmed='no';
    form.querySelector('[type="submit"]')?.focus();
  });
  confirm.addEventListener('click',()=>{
    if(!form.reportValidity())return;
    form.dataset.confirmed='yes';form.requestSubmit();
  });
});
