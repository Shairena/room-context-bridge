"use strict";
const $=id=>document.getElementById(id);
const statusLine=text=>$("status").textContent=text;
let cursor=null, sequence=0, timer;
const drafts=new Map();
let current=null;
let mail=false,posting=false;
let wakeChat=null;
let voiceEnabled=false,voice=null;
let speakers=[],chosen=null,playing=null;
let playback=null,lastPlayed=null;
const outgoing=new Map();
async function api(action,params={}){
  const res=await fetch("/api",{method:"POST",redirect:"error",headers:{"Content-Type":"application/json",
    "X-Room-Session":sessionStorage.getItem("room")||""},
    body:JSON.stringify({action,...params}),signal:AbortSignal.timeout(action==="play_queued"?150000:45000)});
  if(res.status===401){stopSound();cancelVoice();$("speakerDialog").close();$("pair").hidden=false;$("chat").hidden=true;}
  if(!res.ok)throw Error(String(res.status));
  if(res.headers.get("content-type")?.startsWith("audio/wav"))return res.blob();
  return res.json();
}
function stopSound(cancel=true){
  const active=playing;
  if(!active)return;
  playing=null;
  $("speaking").hidden=true;
  if(cancel)api("stop_speech",{id:active.chat,request:active.request}).catch(()=>{});
  active.player.pause();
  if(active.url)URL.revokeObjectURL(active.url);
  active.button.replaceChildren(...active.original);
  active.button.setAttribute("aria-label",active.label);
  active.button.title=active.label;
}
async function playSound(button,mid=null,output=null){
  const same=playing?.button===button;
  stopSound();
  if(same||voice)return;
  $("playStatus").hidden=true;
  $("sampleStatus").textContent="";
  const active=playing={button,player:new Audio(),chat:current,original:[...button.childNodes],
    request:Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-"),
    label:button.getAttribute("aria-label")||button.textContent};
  if(output){
    $("speaking").hidden=false;
    $("playDevice").textContent=output==="redmi"?"Озвучка · телефон с камерой":"Озвучка · этот телефон";
  }else button.textContent="…";
  button.title="Остановить";
  button.setAttribute("aria-label",button.title);
  active.player.onended=()=>{if(playing===active)stopSound(false)};
  try{
    const blob=await api(output?"play_queued":mid===null?"preview_voice":"speak",
      {id:current,mid,output,request:active.request,speaker:$("speaker").value,speed:+$("rate").value,volume:+$("volume").value});
    if(playing!==active)return;
    if(output==="redmi"){stopSound(false);return}
    active.url=URL.createObjectURL(blob);
    active.player.src=active.url;
    await active.player.play();
    if(playing===active&&!output)button.textContent=mid===null?"Остановить":"■";
  }catch{
    if(playing!==active)return;
    stopSound(false);
    const error=$(mid===null?"sampleStatus":"playStatus");
    error.hidden=false;error.textContent="Не удалось воспроизвести. Проверьте подключение и звук.";
  }
}
$("stopPlayback").onclick=()=>stopSound();
function showLevels(){
  $("rateLabel").textContent=$("rate").value+"%";
  $("volumeLabel").textContent=$("volume").value+"%";
}
$("rate").oninput=$("volume").oninput=showLevels;
function options(id,values,selected){
  const field=$(id);
  field.replaceChildren(...values.map(([key,label])=>new Option(label,key)));
  if(values.some(([key])=>key===selected))field.value=selected;
}
function updateSpeakers(preferred){
  stopSound();
  const lang=speakers.filter(v=>v.language===$("replyLanguage").value);
  options("gender",Object.entries({female:"Женский",male:"Мужской"}).filter(([g])=>lang.some(v=>v.gender===g)),
    preferred?.gender||$("gender").value);
  options("speaker",lang.filter(v=>v.gender===$("gender").value).map(v=>[v.id,v.name]),preferred?.id);
}
$("speakerSettings").onclick=()=>{
  if(!playback||voice)return;
  $("output").value=playback.output;
  $("rate").value=playback.speed;
  $("volume").value=playback.volume;
  showLevels();
  const preferred=speakers.find(v=>v.id===chosen);
  options("replyLanguage",Object.entries({ru:"Русский",en:"English"}).filter(([l])=>speakers.some(v=>v.language===l)),preferred?.language);
  updateSpeakers(preferred);
  $("sampleStatus").textContent="";
  $("speakerDialog").showModal();
};
for(const id of ["replyLanguage","gender"])$(id).onchange=()=>updateSpeakers();
$("speaker").onchange=stopSound;
$("sample").onclick=()=>playSound($("sample"));
$("speakerDialog").onclose=stopSound;
$("cancelSpeaker").onclick=()=>$("speakerDialog").close();
$("saveSpeaker").onclick=async()=>{
  stopSound();
  const id=current;
  $("saveSpeaker").disabled=true;
  try{
    const page=await api("speaker",{id,speaker:$("speaker").value,output:$("output").value,
      speed:+$("rate").value,volume:+$("volume").value});
    if(id===current&&mail){chosen=page.speaker;playback=page.playback;$("speakerDialog").close()}
  }catch{$("sampleStatus").textContent="Настройки не сохранены"}
  finally{$("saveSpeaker").disabled=false}
};
function schedule(){
  clearTimeout(timer);
  if(mail){
    if(!$("chat").hidden)timer=setTimeout(()=>mailPage(),2500);
    return;
  }
}
let scene=null;
function showScene(){
  const label=$("sceneStatus");
  if(!scene?.enabled){
    label.textContent=scene?.available?"":"Нет разрешения на снимки";
    return;
  }
  if(!scene.received){label.textContent="Ожидаю первый автокадр с ПК";return}
  const now=Date.now()/1000;
  const age=Math.max(0,Math.floor(now-scene.received));
  const phase={baseline:"Первый кадр",describing:"Qwen описывает",changed:"Сцена изменилась",
    unchanged:"Без изменений",stopped:"Съёмка остановлена",error:"Нет описания · съёмка остановлена"}[scene.phase];
  const next=scene.next_at?Math.ceil(scene.next_at-now):null;
  label.textContent=`Кадр на ПК: ${age} с назад · ${phase}`+
    (next===null?"":next>0?` · запрос через ${next} с`:" · ожидаю кадр");
}
setInterval(()=>{if(mail&&scene?.enabled&&!document.hidden)showScene()},1000);
let shotTicket=null,shotPending=false;
function showShot(shot){
  $("shutter").hidden=!shot;
  shotTicket=shot?.ticket;
  if(!shot)return;
  const receipt=shot.received?"Кадр на ПК · "+shot.received+". Можно двигаться. ":"";
  $("shoot").disabled=shotPending||["capture","describing"].includes(shot.phase);
  $("shotStatus").textContent=receipt+({
    idle:"Один кадр с камеры",capture:"Получаю кадр…",describing:"Qwen описывает…",
    ready:"Описание в чате.",no_caption:"Без описания · проверьте Ollama.",
    delivery_error:"Не удалось передать в чат.",camera_error:"Кадр не получен."
  }[shot.phase]||"");
}
$("shoot").onclick=async()=>{
  if(!mail||!shotTicket||shotPending||$("shoot").disabled)return;
  const id=current,ticket=shotTicket;
  shotPending=true;
  $("shoot").disabled=true;
  $("shotStatus").textContent="Получаю кадр…";
  try{
    const result=await api("shot",{id,ticket});
    if(mail&&current===id)showShot(result);
  }catch{
    if(mail&&current===id)$("shotStatus").textContent="Нет подтверждения. Проверяю статус…";
  }finally{
    shotPending=false;
    if(mail&&current===id&&!posting)mailPage();
  }
};
function drawMail(page,force){
  if(!shotPending)showShot(page.shot);
  chosen=page.speaker;
  playback=page.playback;
  $("hearing").hidden=!page.hearing;
  $("hearingStatus").textContent=page.hearing==="playback"?"Автослух на паузе":page.hearing==="recognizing"?"Распознавание речи":"Микрофон камеры включён";
  scene=page.scene;
  $("scenePanel").hidden=!scene;
  $("scenes").checked=!!scene?.enabled;
  $("scenes").disabled=!scene?.available;
  showScene();
  if($("goal").textContent!==(page.goal||"")){
    $("goal").textContent=page.goal||"";
    $("intent").open=false;
  }
  $("intent").hidden=!page.goal;
  $("activity").textContent=page.activity||"";
  const box=$("mail"),bottom=box.scrollHeight-box.scrollTop-box.clientHeight<60;
  const revision=page.messages.map(m=>m.id+":"+m.received).join(",");
  if(box.dataset.revision!==revision){
    box.dataset.revision=revision;
    const frag=document.createDocumentFragment();
    for(const entry of page.messages){
      const p=document.createElement("p"),meta=document.createElement("small");
      p.className=entry.role;
      p.textContent=entry.text;
      if(entry.role==="agent"&&speakers.some(v=>v.id===chosen)){
        const listen=document.createElement("button");
        listen.className="listen";
        listen.title="Озвучить ответ";
        listen.setAttribute("aria-label",listen.title);
        listen.append($("speakerSettings").querySelector("svg").cloneNode(true));
        listen.onclick=()=>playSound(listen,entry.id);
        p.prepend(listen);
      }
      const date=new Date(entry.sent*1000);
      meta.textContent=date.toLocaleString("ru",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
      if(entry.role==="user")meta.textContent+=entry.received?" · Получено инструментом":" · В очереди";
      p.append(meta);frag.append(p);
    }
    if(playing&&box.contains(playing.button))stopSound();
    box.replaceChildren(frag);
    if(!page.messages.length)box.textContent="Пока нет сообщений";
    if(bottom||force)box.scrollTop=box.scrollHeight;
  }
  $("wake").checked=!!page.armed;
  const next=page.speak_next;
  if(next&&next.mid!==lastPlayed&&next.output===playback.output&&!playing&&!voice&&!document.hidden&&!$("speakerDialog").open){
    lastPlayed=next.mid;
    playSound($("stopPlayback"),next.mid,next.output);
  }
  statusLine(page.listening?"Codex ждёт сообщение":page.armed?"Включено · ожидание начнётся в конце хода":
    page.waiting?"Агент ждёт сообщения":"Агент сейчас не в режиме ожидания");
}
async function mailPage(post=null){
  if(!mail||posting)return;
  clearTimeout(timer);
  const seq=++sequence,id=current;
  if(post){
    posting=true;
    $("mic").disabled=true;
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
      $("mic").disabled=false;
      for(const key of ["send","threads","text","refresh","history","inbox"])$(key).disabled=false;
    }
    if(seq===sequence)schedule();
  }
}
async function switchFeed(key){
  if(current!==wakeChat||!mail)return;
  if(key==="scenes"&&$("scenes").checked&&!confirm("Передавать в выбранный чат описания и разрешённые миниатюры автокадров до отключения или конца сеанса? Изменения могут вызвать ответ Codex.")){
    $("scenes").checked=false;
    return;
  }
  const seq=++sequence;
  clearTimeout(timer);
  $("wake").disabled=$("scenes").disabled=true;
  try{
    const page=await api(key,{id:current,enabled:$(key).checked});
    if(seq===sequence)drawMail(page,false);
  }catch{if(seq===sequence)statusLine("Проверьте состояние подключения на ПК")}
  finally{
    $("wake").disabled=false;
    $("scenes").disabled=!scene?.available;
    if(seq===sequence)schedule();
  }
}
$("wake").onchange=()=>switchFeed("wake");
$("scenes").onchange=()=>switchFeed("scenes");
$("mute").onclick=()=>switchFeed("mute");
function setMode(useMail){
  if(posting||voice)return;
  stopSound();
  playback=null;
  $("playStatus").hidden=true;
  clearTimeout(timer);sequence++;
  mail=useMail;
  $("speakerSettings").hidden=!mail||!speakers.length;
  scene=null;
  showShot(null);
  $("hearing").hidden=true;
  $("scenePanel").hidden=true;
  $("intent").hidden=true;
  $("activity").textContent="";
  $("goal").textContent="";
  $("wakeLabel").hidden=!mail||current!==wakeChat;
  $("wake").checked=false;
  $("mic").hidden=!mail||!voiceEnabled;
  $("voiceInfo").hidden=true;
  $("feed").hidden=mail;$("mail").hidden=!mail;
  $("inbox").setAttribute("aria-pressed",String(mail));
  $("history").setAttribute("aria-pressed",String(!mail));
  $("compose").hidden=!mail;
  $("older").hidden=true;
  $("send").disabled=$("refresh").disabled=false;
  $("messages").replaceChildren();cursor=null;
  $("mail").replaceChildren();delete $("mail").dataset.revision;
  statusLine("Загрузка…");
  return mail?mailPage():historyPage();
}
$("history").onclick=()=>setMode(false);
$("inbox").onclick=()=>setMode(true);
async function historyPage(older=false){
  const id=$("threads").value,seq=++sequence,feed=$("feed");
  if(!id)return;
  $("send").disabled=true;
  $("refresh").disabled=$("older").disabled=true;
  try{
    const page=await api("history",{id,cursor:older?cursor:null});
    if(seq!==sequence)return;
    const before=feed.scrollHeight, top=feed.scrollTop;
    cursor=page.cursor;
    $("older").hidden=!cursor;
    if(!older){$("messages").replaceChildren()}
    const frag=document.createDocumentFragment();
    for(const entry of page.messages){
      const p=document.createElement("p");
      p.className=entry.role;
      p.textContent=entry.text;
      frag.append(p);
    }
    $("messages").prepend(frag);
    feed.scrollTop=older?top+feed.scrollHeight-before:feed.scrollHeight;
    statusLine("История · только чтение");
  }catch{
    if(seq===sequence)statusLine("История недоступна. Проверьте соединение и обновите.");
  }finally{
    if(seq===sequence){
      $("refresh").disabled=$("older").disabled=false;schedule();
    }
  }
}
async function start(){
  try{
    const result=await api("list");
    $("threads").replaceChildren();
    for(const [id,title] of Object.entries(result.chats))$("threads").add(new Option(title,id));
    $("pair").hidden=true;$("chat").hidden=false;
    current=$("threads").value;
    wakeChat=result.wakeChat;
    voiceEnabled=!!result.voice;
    speakers=result.speakers||[];
    $("modes").hidden=false;
    await setMode(true);
  }catch{statusLine("Введите код с компьютера.")}
}
$("connect").onclick=async()=>{
  $("connect").disabled=true;
  try{const pair=await api("pair",{pin:$("code").value});sessionStorage.setItem("room",pair.session);$("code").value="";await start()}
  catch(e){statusLine(e.message==="409"?"Чат уже подключён. Закройте прежний сеанс на ПК.":"Проверьте код и срок подключения.")}
  finally{$("connect").disabled=false}
};
$("threads").onchange=()=>{
  drafts.set(current,$("text").value);
  current=$("threads").value;
  $("text").value=drafts.get(current)||"";
  $("messages").replaceChildren();cursor=null;
  setMode(mail);
};
$("older").onclick=()=>historyPage(true);
$("refresh").onclick=()=>mail?mailPage():historyPage();
$("send").onclick=async()=>{
  if(voice)return;
  const text=$("text").value.trim();
  if(mail){
    if(!text||posting)return;
    if(outgoing.get(current)?.text!==text){
      const nonce=Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
      outgoing.set(current,{text,nonce});
    }
    return mailPage(outgoing.get(current));
  }
};
function voiceInfo(label,choose=false){
  $("voiceInfo").hidden=!label;
  $("voiceState").textContent=label;
  $("chooseAudio").hidden=!choose;
  $("cancelVoice").hidden=!voice;
}
function voiceControls(recording=false){
  for(const key of ["send","threads","text","history","inbox"])$(key).disabled=!!voice;
  $("mic").disabled=!!voice&&!recording;
  $("mic").classList.toggle("recording",recording);
  $("mic").title=recording?"Остановить и распознать":"Записать голос";
  $("mic").setAttribute("aria-label",$("mic").title);
}
function releaseMic(v){
  clearInterval(v.timer);
  if(v.recorder?.state==="recording")v.recorder.stop();
  v.stream?.getTracks().forEach(t=>t.stop());
}
function finishVoice(v,label="",choose=false){
  if(v!==voice)return;
  voice=null;
  v.controller.abort();
  releaseMic(v);
  voiceControls();
  voiceInfo(label,choose);
}
function cancelVoice(){if(voice)finishVoice(voice)}
function beginVoice(){
  stopSound();
  voice={controller:new AbortController(),chat:current};
  voiceControls();
  return voice;
}
async function dictate(v,blob){
  if(v!==voice)return;
  releaseMic(v);
  voiceControls();
  voiceInfo("Распознаю на ПК…");
  if(!blob.size||blob.size>8*1024*1024)return finishVoice(v,"Запись пустая или больше 8 МБ");
  const limit=setTimeout(()=>finishVoice(v,"Время ожидания истекло"),90000);
  try{
    const audio=await new OfflineAudioContext(1,1,16000).decodeAudioData(await blob.arrayBuffer());
    if(v!==voice)return;
    if(audio.duration<0.2||audio.duration>61)return finishVoice(v,"Нужна запись до одной минуты");
    const pcm=new Int16Array(Math.min(audio.length,960000));
    const samples=audio.getChannelData(0);
    for(let i=0;i<pcm.length;i++)pcm[i]=Math.round(32767*Math.max(-1,Math.min(1,samples[i])));
    const res=await fetch("/voice",{method:"POST",redirect:"error",signal:v.controller.signal,
      headers:{"Content-Type":"application/octet-stream","X-Room-Session":sessionStorage.getItem("room")||"",
               "X-Room-Chat":v.chat},body:pcm});
    if(!res.ok)return finishVoice(v,res.status===409?"Распознавание занято":"Не удалось распознать на ПК");
    const {text,engine}=await res.json();
    if(v!==voice||v.chat!==current)return;
    const model=engine==="medium_gpu"?"Whisper Medium · GPU":"Whisper Small · CPU";
    if(!text)return finishVoice(v,"Не расслышала речь · "+model);
    const input=$("text"),draft=[input.value.trimEnd(),text].filter(Boolean).join(" ");
    if(draft.length>input.maxLength)return finishVoice(v,"В черновике не хватает места");
    input.value=draft;
    drafts.set(current,draft);
    finishVoice(v,model);
    input.scrollTop=input.scrollHeight;
  }catch{finishVoice(v,"Проверьте соединение и формат записи",true)}
  finally{clearTimeout(limit)}
}
$("mic").onclick=async()=>{
  if(!mail||posting)return;
  if(voice){releaseMic(voice);voiceControls();return}
  const v=beginVoice();
  voiceInfo("Доступ к микрофону…");
  try{
    if(!window.MediaRecorder||!navigator.mediaDevices?.getUserMedia)throw Error();
    v.stream=await navigator.mediaDevices.getUserMedia({audio:true});
    if(v!==voice){releaseMic(v);return}
    const chunks=[],rec=v.recorder=new MediaRecorder(v.stream);
    rec.ondataavailable=e=>chunks.push(e.data);
    rec.onerror=()=>finishVoice(v,"Ошибка записи",true);
    rec.onstop=()=>dictate(v,new Blob(chunks,{type:rec.mimeType}));
    rec.start();
    voiceControls(true);
    const start=performance.now();
    voiceInfo("Запись 0:00 / 1:00");
    v.timer=setInterval(()=>{
      const sec=Math.floor((performance.now()-start)/1000);
      if(sec>=60){releaseMic(v);voiceControls();return}
      voiceInfo("Запись 0:"+String(sec).padStart(2,"0")+" / 1:00");
    },250);
  }catch{finishVoice(v,"Микрофон недоступен",true)}
};
$("cancelVoice").onclick=cancelVoice;
$("chooseAudio").onclick=()=>$("audioFile").click();
$("audioFile").onchange=()=>{
  const file=$("audioFile").files[0];
  $("audioFile").value="";
  if(file&&mail&&!voice&&!posting)dictate(beginVoice(),file);
};
document.addEventListener("visibilitychange",()=>{
  if(document.hidden)stopSound();
  if(document.hidden&&voice?.stream&&voice.recorder?.state==="recording")cancelVoice();
});
window.addEventListener("pagehide",cancelVoice);
window.addEventListener("pagehide",stopSound);
start();
