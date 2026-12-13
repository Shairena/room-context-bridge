"use strict";
const $=id=>document.getElementById(id);
const statusLine=text=>$("status").textContent=text;
let latest=null, cursor=null, sequence=0, timer, busy=false, loading=false;
const drafts=new Map();
let current=null;
async function api(action,params={}){
  const res=await fetch("/api",{method:"POST",redirect:"error",headers:{"Content-Type":"application/json",
    "X-Room-Session":sessionStorage.getItem("room")||""},
    body:JSON.stringify({action,...params}),signal:AbortSignal.timeout(45000)});
  if(res.status===401){$("pair").hidden=false;$("chat").hidden=true;}
  if(!res.ok)throw Error(String(res.status));
  return res.json();
}
function schedule(){
  clearTimeout(timer);
  if(busy&&!$("chat").hidden)timer=setTimeout(()=>historyPage(),4000);
}
async function historyPage(older=false){
  const id=$("threads").value,seq=++sequence,feed=$("feed");
  if(!id)return;
  loading=true;
  $("send").disabled=true;
  $("refresh").disabled=$("older").disabled=true;
  try{
    const page=await api("history",{id,cursor:older?cursor:null});
    if(seq!==sequence)return;
    const before=feed.scrollHeight, top=feed.scrollTop;
    cursor=page.cursor;
    $("older").hidden=!cursor;
    if(!older){latest=page.latest;$("messages").replaceChildren()}
    const frag=document.createDocumentFragment();
    for(const entry of page.messages){
      const p=document.createElement("p");
      p.className=entry.role;
      p.textContent=entry.text;
      frag.append(p);
    }
    $("messages").prepend(frag);
    feed.scrollTop=older?top+feed.scrollHeight-before:feed.scrollHeight;
    busy=page.status==="busy";
    const uncertain=page.status==="unknown";
    $("send").disabled=busy||uncertain||!latest;
    statusLine(busy?"Codex работает…":uncertain?"Отправка не подтверждена. Проверьте чат на ПК.":$("compose").hidden?"Только чтение":"Готово");
  }catch{
    if(seq===sequence)statusLine("История недоступна. Проверьте соединение и обновите.");
  }finally{
    if(seq===sequence){
      loading=false;$("refresh").disabled=$("older").disabled=false;schedule();
    }
  }
}
async function start(){
  try{
    const result=await api("list");
    $("threads").replaceChildren();
    for(const [id,title] of Object.entries(result.chats))$("threads").add(new Option(title,id));
    $("pair").hidden=true;$("chat").hidden=false;$("compose").hidden=!result.writable;
    current=$("threads").value;
    await historyPage();
  }catch{statusLine("Введите код с компьютера.")}
}
$("connect").onclick=async()=>{
  $("connect").disabled=true;
  try{const pair=await api("pair",{pin:$("code").value});sessionStorage.setItem("room",pair.session);$("code").value="";await start()}
  catch{statusLine("Проверьте код и срок подключения.")}
  finally{$("connect").disabled=false}
};
$("threads").onchange=()=>{
  drafts.set(current,$("text").value);
  current=$("threads").value;
  $("text").value=drafts.get(current)||"";
  $("messages").replaceChildren();latest=null;cursor=null;busy=false;
  clearTimeout(timer);historyPage();
};
$("older").onclick=()=>historyPage(true);
$("refresh").onclick=()=>historyPage();
$("send").onclick=async()=>{
  const text=$("text").value.trim();
  if(!text||!latest||busy||loading||$("send").disabled)return;
  clearTimeout(timer);
  for(const key of ["send","threads","text","refresh","older"])$(key).disabled=true;
  statusLine("Отправка…");
  try{
    await api("send",{id:current,latest,text});
    $("text").value="";busy=true;
    statusLine("Запрос передан на ПК…");schedule();
  }catch(e){
    statusLine(e.message==="409"?"Чат изменился или занят. Обновите.":"Результат неизвестен. Проверьте историю перед повтором.");
  }finally{
    for(const key of ["threads","text","refresh","older"])$(key).disabled=false;
  }
};
start();
