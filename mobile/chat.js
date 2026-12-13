"use strict";
const $=id=>document.getElementById(id);
const statusLine=text=>$("status").textContent=text;
let latest=null, cursor=null, sequence=0, timer, busy=false, loading=false;
const drafts=new Map();
const pendingDrafts=new Map();
let current=null;
let attempt=null;
let messaging=false,mail=false,posting=false;
const outgoing=new Map();
const reasons={provider:"Другой провайдер модели",protocol:"Неожиданный ответ Codex",timeout:"Время ожидания истекло",
  interrupted:"Ход прерван",directory:"Недоступна папка проекта",arguments:"Codex не принял параметры запуска",
  stdin:"Ошибка чтения сообщения",context:"Ошибка окна контекста",resume:"Ошибка открытия чата",
  connection:"Соединение прервано",limit:"Лимит использования",process:"Ошибка процесса Codex",
  different_thread:"ID чата не подтверждён",login:"Проверьте вход в Codex",access:"Доступ запрещён",
  config:"Настройки Codex",sandbox:"Ограничения среды",missing:"Не найден файл или компонент",
  size:"Превышен размер",interactive:"Нужно подтверждение на ПК",busy:"Чат занят",unsupported:"Не поддерживается"};
const stages={startup:"запуск Codex",resume:"открытие чата",opened:"чат открыт",started:"ожидание ответа",
  completed:"ход завершён",failed:"ошибка хода"};
function failureDetail(reason){
  if(!reason)return "нет данных";
  const [stage,code]=reason.split(":");
  return code ? `${stages[stage]||stage}: ${reasons[code]||code}` : reasons[reason]||reason;
}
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
  if(mail){
    if(!$("chat").hidden)timer=setTimeout(()=>mailPage(),2500);
    return;
  }
  if(busy&&!$("chat").hidden)timer=setTimeout(()=>historyPage(),4000);
}
function drawMail(page,force){
  const box=$("mail"),bottom=box.scrollHeight-box.scrollTop-box.clientHeight<60;
  const revision=page.messages.map(m=>m.id+":"+m.received).join(",");
  if(box.dataset.revision!==revision){
    box.dataset.revision=revision;
    const frag=document.createDocumentFragment();
    for(const entry of page.messages){
      const p=document.createElement("p"),meta=document.createElement("small");
      p.className=entry.role;
      p.textContent=entry.text;
      const date=new Date(entry.sent*1000);
      meta.textContent=date.toLocaleString("ru",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
      if(entry.role==="user")meta.textContent+=entry.received?" · Получено инструментом":" · В очереди";
      p.append(meta);frag.append(p);
    }
    box.replaceChildren(frag);
    if(!page.messages.length)box.textContent="Пока нет сообщений";
    if(bottom||force)box.scrollTop=box.scrollHeight;
  }
  statusLine(page.waiting?"Агент ждёт сообщения":"Агент сейчас не в режиме ожидания");
}
async function mailPage(post=null){
  if(!mail||posting)return;
  clearTimeout(timer);
  const seq=++sequence,id=current;
  if(post){
    posting=true;
    for(const key of ["send","threads","text","refresh","history","inbox"])$(key).disabled=true;
    statusLine("Отправка…");
  }
  try{
    const result=await api(post?"post":"inbox",{id,...post});
    if(seq!==sequence)return;
    if(post){
      $("text").value="";drafts.delete(id);outgoing.delete(id);
    }
    drawMail(result,!!post);
  }catch{
    if(seq===sequence)statusLine(post?"Отправка не подтверждена. Обновите переписку.":"Нет связи с ПК");
  }finally{
    if(post){
      posting=false;
      for(const key of ["send","threads","text","refresh","history","inbox"])$(key).disabled=false;
    }
    if(seq===sequence)schedule();
  }
}
function setMode(useMail){
  if(posting)return;
  clearTimeout(timer);sequence++;loading=false;busy=false;
  mail=messaging&&useMail;
  $("feed").hidden=mail;$("mail").hidden=!mail;
  $("inbox").setAttribute("aria-pressed",String(mail));
  $("history").setAttribute("aria-pressed",String(!mail));
  if(messaging)$("compose").hidden=!mail;
  $("ack").hidden=$("older").hidden=true;
  $("send").disabled=$("refresh").disabled=false;
  $("messages").replaceChildren();latest=null;cursor=null;
  $("mail").replaceChildren();delete $("mail").dataset.revision;
  statusLine("Загрузка…");
  return mail?mailPage():historyPage();
}
$("history").onclick=()=>setMode(false);
$("inbox").onclick=()=>setMode(true);
async function historyPage(older=false){
  const id=$("threads").value,seq=++sequence,feed=$("feed");
  if(!id)return;
  loading=true;
  $("ack").hidden=true;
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
    const notSent=page.status==="not_sent";
    const pending=pendingDrafts.get(id);
    if(pending&&!busy){
      if(notSent&&pending.attempt===page.attempt&&!$("text").value){
        $("text").value=pending.text;
      }
      pendingDrafts.delete(id);
    }
    attempt=page.attempt;
    $("ack").hidden=!uncertain||!attempt||$("compose").hidden;
    $("send").disabled=busy||uncertain||!latest;
    const detail=failureDetail(page.reason);
    const failure=/^(startup|resume):/.test(page.reason)
      ? `Сообщение не отправлено (${detail}).`
      : `Отправка не подтверждена (${detail}). Проверьте чат на ПК.`;
    statusLine(notSent?"Не отправлено. Чат открыт на запись в другом процессе Codex.":busy?"Codex работает…":uncertain?failure:$("compose").hidden?"Только чтение":"Готово");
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
    messaging=!!result.messaging;
    $("modes").hidden=!messaging;
    await setMode(messaging);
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
  setMode(mail);
};
$("older").onclick=()=>historyPage(true);
$("refresh").onclick=()=>mail?mailPage():historyPage();
$("ack").onclick=async()=>{
  if(loading||busy||!attempt)return;
  const id=current;
  $("ack").hidden=true;
  try{
    await api("acknowledge",{id,attempt});
    if(current===id)await historyPage();
  }catch{if(current===id)statusLine("Не удалось снять блокировку. Обновите историю.")}
};
$("send").onclick=async()=>{
  const text=$("text").value.trim();
  if(mail){
    if(!text||posting)return;
    if(outgoing.get(current)?.text!==text){
      const nonce=Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
      outgoing.set(current,{text,nonce});
    }
    return mailPage(outgoing.get(current));
  }
  if(!text||!latest||busy||loading||$("send").disabled)return;
  clearTimeout(timer);
  for(const key of ["send","threads","text","refresh","older"])$(key).disabled=true;
  statusLine("Отправка…");
  try{
    const queued=await api("send",{id:current,latest,text});
    pendingDrafts.set(current,{text,attempt:queued.attempt});
    drafts.delete(current);
    $("text").value="";busy=true;
    statusLine("Запрос передан на ПК…");schedule();
  }catch(e){
    statusLine(e.message==="409"?"Чат изменился или занят. Обновите.":"Результат неизвестен. Проверьте историю перед повтором.");
  }finally{
    for(const key of ["threads","text","refresh","older"])$(key).disabled=false;
  }
};
start();
