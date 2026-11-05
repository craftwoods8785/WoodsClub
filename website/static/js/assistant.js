(function(){
  const launcher=document.getElementById("wc-ai-launcher");
  const panel=document.getElementById("wc-ai-panel");
  const close=document.getElementById("wc-ai-close");
  const messages=document.getElementById("wc-ai-messages");
  const form=document.getElementById("wc-ai-form");
  const input=document.getElementById("wc-ai-input");
  const send=document.getElementById("wc-ai-send");
  const suggestions=document.getElementById("wc-ai-suggestions");
  if(!launcher||!panel||!messages||!form||!input)return;

  const history=[];
  let busy=false;

  function scroll(){messages.scrollTop=messages.scrollHeight}
  function add(text,role,extra){
    const el=document.createElement("div");
    el.className="wc-ai-msg "+role+(extra?" "+extra:"");
    el.textContent=text;
    messages.appendChild(el); scroll(); return el;
  }
  function toggle(force){
    const open=typeof force==="boolean"?force:!panel.classList.contains("open");
    panel.classList.toggle("open",open);\n    if(open)positionPanel();
    launcher.setAttribute("aria-expanded",String(open));
    if(open) setTimeout(()=>input.focus(),80);
  }
  // Allow visitors to reposition the floating assistant; remember the position on this device.
  const positionKey="wc-ai-launcher-position-v1";
  let drag=null, dragged=false, suppressClick=false;
  function placeLauncher(x,y){
    const r=launcher.getBoundingClientRect();
    const left=Math.max(8,Math.min(window.innerWidth-r.width-8,x));
    const top=Math.max(8,Math.min(window.innerHeight-r.height-8,y));
    launcher.style.left=left+"px"; launcher.style.top=top+"px";
    launcher.style.right="auto"; launcher.style.bottom="auto";
    try{localStorage.setItem(positionKey,JSON.stringify({left,top}))}catch(e){}
    positionPanel();
  }
  function positionPanel(){
    if(!panel.classList.contains("open"))return;
    const r=launcher.getBoundingClientRect(), width=Math.min(390,window.innerWidth-28);
    const left=Math.max(14,Math.min(window.innerWidth-width-14,r.left+r.width/2-width/2));
    panel.style.left=left+"px"; panel.style.right="auto";
    panel.style.bottom=Math.max(14,window.innerHeight-r.top+12)+"px";
    panel.style.top="auto";
  }
  try{
    const saved=JSON.parse(localStorage.getItem(positionKey)||"null");
    if(saved&&Number.isFinite(saved.left)&&Number.isFinite(saved.top)){
      const r=launcher.getBoundingClientRect();
      placeLauncher(saved.left,saved.top);
    }
  }catch(e){}
  launcher.addEventListener("pointerdown",function(e){
    if(e.button!==0)return;
    const r=launcher.getBoundingClientRect();
    drag={id:e.pointerId,dx:e.clientX-r.left,dy:e.clientY-r.top,startX:e.clientX,startY:e.clientY};
    dragged=false;
    launcher.setPointerCapture(e.pointerId);
  });
  launcher.addEventListener("pointermove",function(e){
    if(!drag||drag.id!==e.pointerId)return;
    if(Math.hypot(e.clientX-drag.startX,e.clientY-drag.startY)>5)dragged=true;
    if(dragged){e.preventDefault();placeLauncher(e.clientX-drag.dx,e.clientY-drag.dy)}
  });
  function finishDrag(e){
    if(!drag||drag.id!==e.pointerId)return;
    if(dragged){suppressClick=true;setTimeout(()=>{suppressClick=false},0)}
    drag=null;
  }
  launcher.addEventListener("pointerup",finishDrag);
  launcher.addEventListener("pointercancel",finishDrag);
  launcher.addEventListener("click",function(e){if(suppressClick){e.preventDefault();e.stopImmediatePropagation();return}toggle()});
  close&&close.addEventListener("click",()=>toggle(false));
  window.addEventListener("resize",function(){
    const r=launcher.getBoundingClientRect();
    if(launcher.style.left)placeLauncher(r.left,r.top);
    positionPanel();
  });

  async function ask(text){
    text=(text||"").trim();
    if(!text||busy)return;
    busy=true; send.disabled=true;
    add(text,"user");
    const typing=add("Thinking…","assistant","wc-ai-typing");
    try{
      const res=await fetch("/api/assistant/chat",{
        method:"POST",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({
          message:text,
          history:history.slice(-6),
          page:location.pathname
        })
      });
      const data=await res.json().catch(()=>({}));
      typing.remove();
      if(!res.ok||!data.answer){
        add(data.error||"The WoodsClub Assistant is temporarily unavailable.","assistant","wc-ai-error");
        return;
      }
      add(data.answer,"assistant");
      history.push({role:"user",content:text.slice(0,1200)});
      history.push({role:"assistant",content:data.answer.slice(0,1200)});
    }catch(e){
      typing.remove();
      add("I couldn't connect to the WoodsClub Assistant. Please try again shortly.","assistant","wc-ai-error");
    }finally{
      busy=false; send.disabled=false; input.focus();
    }
  }

  form.addEventListener("submit",function(e){e.preventDefault();const text=input.value;input.value="";ask(text)});
  suggestions&&suggestions.addEventListener("click",function(e){
    const btn=e.target.closest("[data-question]"); if(!btn)return;
    ask(btn.getAttribute("data-question"));
  });
  input.addEventListener("keydown",function(e){
    if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();form.requestSubmit()}
  });
})();
