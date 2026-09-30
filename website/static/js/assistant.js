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
    panel.classList.toggle("open",open);
    launcher.setAttribute("aria-expanded",String(open));
    if(open) setTimeout(()=>input.focus(),80);
  }
  launcher.addEventListener("click",()=>toggle());
  close&&close.addEventListener("click",()=>toggle(false));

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
