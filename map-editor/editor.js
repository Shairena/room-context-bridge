"use strict";
const $ = id => document.getElementById(id);
const canvas = $("canvas"), ctx = canvas.getContext("2d");
const colors = ["#9cdccc","#adcdf5","#ffda95","#d0c0ed","#edb8bc","#bfde97","#9ddcef","#ecc89e"];
const DIRS = [[1,0],[0,1],[-1,0],[0,-1]];
const icon = name => '<svg aria-hidden="true"><use href="#'+name+'"/></svg>';
for (const el of document.querySelectorAll("[data-icon]")) {
  el.insertAdjacentHTML("afterbegin", icon(el.dataset.icon));
  if (el.title) el.setAttribute("aria-label", el.title);
}
function report(text, error=false) {
  $("msg").textContent=text;
  $("msg").classList.toggle("error",error);
}
function blank(w,h) {
  return {schema:"room-context/plan-1",width:w,height:h,cells:Array(w*h).fill(0),
    rooms:[],base:null,doors:[],crop:[0,0,w,h],source_size:null,
    units:"grid_cells",origin:"top_left",movement_authorized:false,meters_per_cell:null};
}
let plan, photo=null, current=1, mode="select", drag=null, dirty=false;
let shared=null, view="draft", loading=false;
let unit, ox, oy, fitScale, undo=[], redo=[];
const index=(x,y)=>y*plan.width+x;
const inside=(x,y)=>x>=0&&y>=0&&x<plan.width&&y<plan.height;
function eachNeighbor(i,fn) {
  const x=i%plan.width,y=Math.floor(i/plan.width);
  for(const [a,b] of DIRS) if(inside(x+a,y+b)) fn(index(x+a,y+b));
}
function addRoom(name) {
  const id=1+Math.max(0,...plan.rooms.map(r=>r.id));
  plan.rooms.push({id,name:name||"Комната "+id});
  return id;
}
function demo() {
  plan=blank(74,58);
  const rect=(x,y,w,h,id)=>{for(let j=y;j<y+h;j++)plan.cells.fill(id,index(x,j),index(x+w,j));};
  rect(4,4,30,22,addRoom("Гостиная"));
  rect(34,4,22,22,addRoom("Кухня"));
  rect(56,4,14,22,addRoom("Кабинет"));
  rect(4,26,66,8,addRoom("Коридор"));
  rect(4,34,32,20,addRoom("Спальня"));
  rect(36,34,17,20,addRoom("Гардероб"));
  rect(53,34,17,20,-1);
  plan.base=[7,7]; plan.doors=[[24,26],[44,26],[61,26],[22,34],[42,34]];
  initialize(null,"Вымышленный пример · откройте скриншот или вставьте его из буфера");
}

// Estimate a local palette from chromatic pixels, ignoring white paths and dark UI.
function detect() {
  const [x0,y0,x1,y1]=plan.crop, w=plan.width,h=plan.height;
  const temp=document.createElement("canvas");
  temp.width=w*5; temp.height=h*5;
  const g=temp.getContext("2d");
  g.drawImage(photo,0,0,temp.width,temp.height);
  const pixels=g.getImageData(0,0,temp.width,temp.height).data;
  const palette=[], labels=Array(w*h).fill(0), tolerance=+$("sat").value;
  for(let y=y0;y<y1;y++) for(let x=x0;x<x1;x++) {
    let count=0,r=0,b=0,v=0;
    for(let j=0;j<5;j++)for(let k=0;k<5;k++) {
      const t=4*((y*5+j)*temp.width+5*x+k);
      const R=pixels[t],G=pixels[t+1],B=pixels[t+2];
      const peak=Math.max(R,G,B);
      if(pixels[t+3]<160||peak<95||peak-Math.min(R,G,B)<tolerance)continue;
      count++;r+=R;v+=G;b+=B;
    }
    if(count<6)continue;
    const rgb=[r/count,v/count,b/count];
    let best=-1,dist=56;
    palette.forEach((p,k)=>{
      const d=Math.hypot(...rgb.map((a,i)=>a-p[i]));
      if(d<dist){best=k;dist=d;}
    });
    if(best<0)best=palette.push(rgb)-1;
    labels[index(x,y)]=best+1;
  }
  // Suppress stripes and isolated icons; do not extend beyond the selected rectangle.
  for(let step=0;step<3;step++){
    const prev=labels.slice();
    for(let y=y0;y<y1;y++)for(let x=x0;x<x1;x++){
      const i=index(x,y),votes=new Map();
      for(let j=Math.max(y0,y-1);j<Math.min(y1,y+2);j++)
        for(let k=Math.max(x0,x-1);k<Math.min(x1,x+2);k++){
          const a=prev[index(k,j)];
          if(a)votes.set(a,(votes.get(a)||0)+1);
        }
      let n=0,id=0,total=0;
      for(const [a,c] of votes){total+=c;if(c>n){n=c;id=a;}}
      labels[i]=total<3?0:n>=4?id:prev[i];
    }
  }
  const groups=[];
  for(let i=0;i<labels.length;i++){
    const key=labels[i];
    if(!key)continue;
    const q=[i]; labels[i]=0;
    for(let k=0;k<q.length;k++) eachNeighbor(q[k],j=>{
      if(labels[j]===key){labels[j]=0;q.push(j);}
    });
    if(q.length<Math.max(10,(x1-x0)*(y1-y0)*0.0015))continue;
    // Thin colored outlines and paths are not separate rooms.
    const region=new Set(q);
    if(q.some(j=>j%w>0&&j%w<w-1&&region.has(j-1)&&region.has(j+1)&&
      region.has(j-w)&&region.has(j+w)))groups.push(q);
  }
  groups.sort((a,b)=>b.length-a.length);
  plan.rooms=[];plan.cells.fill(0);plan.base=null;plan.doors=[];
  for(const q of groups.slice(0,32)){
    const id=addRoom();
    for(const i of q)plan.cells[i]=id;
  }
  if(!plan.rooms.length)addRoom();
  current=plan.rooms[0].id;
  report(groups.length?"Цветовых областей: "+Math.min(32,groups.length)+" · проверьте границы":"Нет крупных цветовых областей. Снизьте порог или используйте кисть.",!groups.length);
}
function initialize(image,msg) {
  view="draft";
  photo=image;undo=[];redo=[];current=plan.rooms[0]?.id;dirty=false;
  $("under").checked=!!photo;
  for(const id of ["under","sat","auto"])$(id).disabled=!photo;
  document.querySelector('[data-mode=crop]').disabled=!photo;
  if(photo){detect();dirty=true;}else report(msg);
  setMode("select");refresh();fit();
}
function checkpoint(){
  view="draft";
  undo.push(structuredClone(plan));if(undo.length>24)undo.shift();
  redo=[];dirty=true;
}
function historyStep(from,to){
  if(!from.length)return;
  to.push(plan);plan=from.pop();dirty=true;refresh();
}
function refresh(){
  showShared();
  $("source").textContent=(photo?photo.width+" × "+photo.height+" px · ":"")+"Сетка "+plan.width+" × "+plan.height;
  if(!plan.rooms.some(r=>r.id===current))current=plan.rooms[0].id;
  $("rooms").replaceChildren();
  for(const room of plan.rooms){
    const b=document.createElement("button"),sw=document.createElement("b");
    sw.className="swatch";sw.style.background=colors[(room.id-1)%colors.length];
    b.append(sw,document.createTextNode(room.name));b.classList.toggle("on",room.id===current);
    b.onclick=()=>{current=room.id;refresh();setMode("paint")};
    $("rooms").append(b);
    if(room.id===current)$("name").value=room.name;
  }
  $("delete").disabled=plan.rooms.length===1;
  $("add").disabled=plan.rooms.length>=64;
  $("undo").disabled=!undo.length;$("redo").disabled=!redo.length;
  draw();
}
function fit(){
  fitScale=Math.min((canvas.clientWidth-42)/plan.width,(canvas.clientHeight-42)/plan.height);
  unit=fitScale;ox=(canvas.clientWidth-unit*plan.width)/2;oy=(canvas.clientHeight-unit*plan.height)/2;
  draw();
}
function zoom(f,x=canvas.clientWidth/2,y=canvas.clientHeight/2){
  const next=Math.max(fitScale*.5,Math.min(fitScale*10,unit*f));
  ox=x-(x-ox)*next/unit;oy=y-(y-oy)*next/unit;unit=next;draw();
}
function escapeXML(s){return s.replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");}
// Use the same vector runs and boundaries for display and export.
function vector(){
  const {width:w,height:h,cells}=plan;
  let paths=new Map(),edges="",labels="",marks="";
  const stats=new Map();
  for(let y=0;y<h;y++)for(let x=0;x<w;){
    const id=cells[index(x,y)];
    if(!id){x++;continue;}
    const start=x;
    while(x<w&&cells[index(x,y)]===id){
      const stat=stats.get(id)||{x:0,y:0,n:0};
      stat.x+=x+.5;stat.y+=y+.5;stat.n++;stats.set(id,stat);
      if(!x||cells[index(x-1,y)]!==id)edges+='M'+x+' '+y+'v1';
      if(!y||cells[index(x,y-1)]!==id)edges+='M'+x+' '+y+'h1';
      if(x===w-1||!cells[index(x+1,y)])edges+='M'+(x+1)+' '+y+'v1';
      if(y===h-1||!cells[index(x,y+1)])edges+='M'+x+' '+(y+1)+'h1';
      x++;
    }
    paths.set(id,(paths.get(id)||"")+'M'+start+' '+y+'h'+(x-start)+'v1H'+start+'Z');
  }
  const fills=[...paths].map(([id,path])=>[id===-1?"#ffb4a3":colors[(id-1)%colors.length],path]);
  for(const [id,p] of stats){
    let best=Infinity,point;
    cells.forEach((v,i)=>{
      if(v!==id)return;
      const x=i%w+.5,y=Math.floor(i/w)+.5,d=(x-p.x/p.n)**2+(y-p.y/p.n)**2;
      if(d<best){point=[x,y];best=d;}
    });
    const text=id===-1?"Не заезжать":plan.rooms.find(r=>r.id===id).name;
    if($("labels").checked&&p.n>=22)labels+='<text x="'+point[0]+'" y="'+point[1]+'" dy=".34em">'+escapeXML(text)+'</text>';
  }
  for(const [x,y] of plan.doors)marks+='<path d="M'+x+' '+(y-1)+'l1 1-1 1-1-1Z" fill="#fff" stroke="#98531d" stroke-width=".25"/>';
  if(plan.base)marks+='<circle cx="'+plan.base[0]+'" cy="'+plan.base[1]+'" r="1.2" fill="#006b59" stroke="white" stroke-width=".35"/>';
  if(view==="annotated")shared.notes.forEach(({x,y,width,height,furniture,text},i)=>{
    if(furniture){
      marks+='<rect x="'+x+'" y="'+y+'" width="'+width+'" height="'+height+'" rx=".5" stroke="#674222" stroke-width=".28" fill="#eac498" fill-opacity=".92"/>';
      if(width>text.length*1.1&&height>=2)marks+='<text x="'+(x+width/2)+'" y="'+(y+height/2)+'" dy=".35em" text-anchor="middle" fill="#44270d" font-size="1.7">'+escapeXML(text)+'</text>';
    }
    marks+='<g transform="translate('+(x+.5)+' '+(y+.5)+')"><circle r="1.85" fill="#993740" stroke="white" stroke-width=".25"/><text text-anchor="middle" dy=".35em" font-size="2.3" fill="white">'+(i+1)+'</text></g>';
  });
  return {fills,edges,labels,marks};
}
function scene(){
  const {fills,edges,labels,marks}=vector(),w=plan.width,h=plan.height;
  const font=Math.max(w,h)/38;
  let svg='<svg xmlns="http://www.w3.org/2000/svg" width="'+w*16+'" height="'+h*16+'" viewBox="0 0 '+w+' '+h+'">';
  svg+='<g shape-rendering="crispEdges">';
  for(const [color,d] of fills)svg+='<path d="'+d+'" fill="'+color+'"/>';
  svg+='</g><path fill="none" stroke="#26474b" stroke-width="'+font*.17+'" stroke-linecap="square" d="'+edges+'"/>';
  svg+='<g font-family="Segoe UI, sans-serif" font-weight="600" font-size="'+font+'" text-anchor="middle" fill="#192f35" stroke="white" stroke-width="'+font*.18+'" paint-order="stroke">'+labels+'</g>'+marks;
  return svg+'</svg>';
}
let serial=0;
function draw(){
  if(!plan||!unit)return;
  const token=++serial;
  $("scale").textContent=Math.round(unit/fitScale*100)+"%";
  const picture=new Image();
  picture.onload=()=>{
    if(token!==serial)return;
    const dpr=window.devicePixelRatio||1;
    canvas.width=canvas.clientWidth*dpr;canvas.height=canvas.clientHeight*dpr;
    ctx.setTransform(unit*dpr,0,0,unit*dpr,ox*dpr,oy*dpr);
    const {width:w,height:h}=plan;
    if(photo&&$("under").checked){
      ctx.drawImage(photo,0,0,w,h);ctx.globalAlpha=.72;
    }
    ctx.drawImage(picture,0,0,w,h);ctx.globalAlpha=1;
    if(view==="annotated"&&journalVersion===shared?.version&&$("pins").checked){
      ctx.save();
      for(const pin of pins){
        ctx.beginPath();ctx.arc(pin.x,pin.y,10/unit,0,Math.PI*2);
        ctx.fillStyle="#67409f";ctx.fill();ctx.strokeStyle="white";ctx.lineWidth=2/unit;ctx.stroke();
        ctx.font="bold "+(12/unit)+"px sans-serif";ctx.textAlign="center";ctx.textBaseline="middle";
        ctx.fillStyle="white";ctx.fillText(pin.number,pin.x,pin.y);
      }
      ctx.restore();
    }
    if(view==="annotated"&&robot?.available&&robot.version===shared.version){
      ctx.save();
      const {path,step,position:[x,y],heading_deg,goal}=robot;
      ctx.lineWidth=Math.max(.6,3/unit);ctx.lineJoin="round";ctx.lineCap="round";
      ctx.strokeStyle="#165adc";ctx.beginPath();
      for(const [a,b] of path.slice(step))ctx.lineTo(a+.5,b+.5);
      ctx.stroke();
      if(goal){
        ctx.translate(goal[0]+.5,goal[1]+.5);
        ctx.fillStyle="#165adc";ctx.fillRect(-.2,-5,.45,5);ctx.fillRect(0,-5,3.8,2.4);
        ctx.translate(-goal[0]-.5,-goal[1]-.5);
      }
      ctx.translate(x+.5,y+.5);ctx.fillStyle="#00845b";ctx.strokeStyle="white";
      ctx.beginPath();ctx.arc(0,0,2.1,0,Math.PI*2);ctx.fill();ctx.stroke();
      if(heading_deg!==null){
        ctx.rotate(heading_deg*Math.PI/180);ctx.fillStyle="white";
        ctx.beginPath();ctx.moveTo(0,-1.7);ctx.lineTo(1.3,1);ctx.lineTo(-1.3,1);ctx.fill();
      }
      ctx.restore();
    }
    if(mode==="crop"){
      const [x,y,a,b]=drag?.crop||plan.crop;
      ctx.strokeStyle="#f46437";ctx.lineWidth=2/unit;ctx.setLineDash([6/unit,4/unit]);ctx.strokeRect(x,y,a-x,b-y);
    }
    if(mode==="furniture"&&drag?.crop){
      const [x,y,a,b]=drag.crop;
      ctx.strokeStyle="#724118";ctx.lineWidth=2/unit;ctx.strokeRect(x,y,a-x,b-y);
    }
  };
  picture.src="data:image/svg+xml;charset=utf-8,"+encodeURIComponent(scene());
}
function setMode(m){
  mode=m;canvas.style.cursor=m==="hand"?"grab":"crosshair";
  for(const b of document.querySelectorAll("[data-mode]"))b.classList.toggle("active",b.dataset.mode===m);
  draw();
}
function cell(e){return [Math.floor((e.offsetX-ox)/unit),Math.floor((e.offsetY-oy)/unit)]}
function paint(x,y){
  const r=(+$("brush").value-1)/2;
  for(let j=y-r;j<=y+r;j++)for(let i=x-r;i<=x+r;i++)if(inside(i,j))
    plan.cells[index(i,j)]=mode==="erase"?0:mode==="block"?-1:current;
}
canvas.onpointerdown=e=>{
  const [x,y]=cell(e);
  if(mode!=="hand"&&!inside(x,y))return;
  if(mode==="target"){setMode("select");navigate("preview",x,y);return}
  canvas.setPointerCapture(e.pointerId);
  if(mode==="hand"){drag={px:e.offsetX-ox,py:e.offsetY-oy};return}
  if(mode==="select"){
    const id=plan.cells[index(x,y)];
    if(id>0){current=id;refresh();$("name").focus();$("name").select()}
    return;
  }
  if(mode==="crop"||mode==="furniture"){drag={x,y};return}
  checkpoint();
  if(mode==="base")plan.base=[x,y];
  else if(mode==="door")plan.doors.push([x,y]);
  else {
    if(mode==="erase"){
      const near=p=>p&&Math.hypot(p[0]-x,p[1]-y)<1.6;
      if(near(plan.base)){plan.base=null;refresh();return}
      if(plan.doors.some(near)){plan.doors=plan.doors.filter(p=>!near(p));refresh();return}
    }
    drag={x,y};paint(x,y);
  }
  draw();
};
canvas.onpointermove=e=>{
  if(!drag)return;
  let [x,y]=cell(e);
  if(mode==="hand"){ox=e.offsetX-drag.px;oy=e.offsetY-drag.py}
  else if(mode==="crop"||mode==="furniture"){
    x=Math.max(0,Math.min(x,plan.width-1));y=Math.max(0,Math.min(y,plan.height-1));
    drag.crop=[Math.min(x,drag.x),Math.min(y,drag.y),Math.max(x,drag.x)+1,Math.max(y,drag.y)+1];
  }else if(inside(x,y)){
    const dx=x-drag.x,dy=y-drag.y,n=Math.max(Math.abs(dx),Math.abs(dy));
    for(let i=1;i<=n;i++)paint(Math.round(drag.x+dx*i/n),Math.round(drag.y+dy*i/n));
    drag={x,y};
  }
  draw();
};
canvas.onlostpointercapture=()=>{
  const area=drag?.crop;drag=null;
  if(area&&mode==="furniture"){
    const [x,y,a,b]=area;
    const text=prompt("Предмет мебели",moving?.text||"")?.trim();
    if(text)sync("furniture",{item:{id:moving?.id||"",text,x,y,width:a-x,height:b-y}});
    moving=null;setMode("select");
  }
  if(area&&mode==="crop"&&area[2]-area[0]>=3&&area[3]-area[1]>=3){
    checkpoint();plan.crop=area;detect();setMode("select");
    const [x,y,a,b]=area;
    unit=Math.min((canvas.clientWidth-48)/(a-x),(canvas.clientHeight-48)/(b-y));
    ox=(canvas.clientWidth-(a+x)*unit)/2;oy=(canvas.clientHeight-(b+y)*unit)/2;
  }
  refresh();
};
canvas.onwheel=e=>{e.preventDefault();zoom(e.deltaY<0?1.2:1/1.2,e.offsetX,e.offsetY)};
function validate(p){
  const int=Number.isInteger,w=p.width,h=p.height;
  if(p.schema!=="room-context/plan-1"||![w,h].every(n=>int(n)&&n>=1&&n<=200)||
     !Array.isArray(p.cells)||p.cells.length!==w*h||!Array.isArray(p.rooms)||!p.rooms.length||p.rooms.length>64)throw Error();
  const ids=new Set([-1,0]);
  const rooms=p.rooms.map(({id,name})=>{
    if(!int(id)||id<1||id>100000||ids.has(id)||typeof name!=="string"||!name.trim()||name.length>48)throw Error();
    ids.add(id);return {id,name};
  });
  const point=q=>Array.isArray(q)&&q.length===2&&q.every((n,i)=>int(n)&&n>=0&&n<(i?h:w));
  if(!p.cells.every(v=>ids.has(v))||!Array.isArray(p.doors)||p.doors.length>1000||
    !p.doors.every(point)||(p.base!==null&&!point(p.base)))throw Error();
  const result={...blank(w,h),rooms,cells:p.cells,doors:p.doors,base:p.base};
  if(Array.isArray(p.source_size)&&p.source_size.length===2&&p.source_size.every(v=>int(v)&&v>0))result.source_size=p.source_size;
  if(Array.isArray(p.crop)&&p.crop.length===4&&p.crop.every((v,i)=>int(v)&&v>=0&&v<=(i%2?h:w)))result.crop=p.crop;
  return result;
}
function legacy(data){
  const {areas,x,y,dock,passages,restricted_edge}=data.plan;
  const p=blank(120,180),row=i=>Math.round((y[i]-480)/6);
  // Convert the previous indexed rectangle notes to square cells, preserving the aspect ratio.
  const X=i=>Math.round((x[i]-120)/6);
  for(const [key,shape] of Object.entries(areas)){
    const id=p.rooms.length+1;p.rooms.push({id,name:data.rooms[key].label});
    for(const [a,b,c,d] of Array.isArray(shape[0])?shape:[shape]){
      for(let j=Math.max(0,row(b));j<Math.min(p.height,row(d));j++)
        for(let i=Math.max(0,X(a));i<Math.min(p.width,X(c));i++)p.cells[j*p.width+i]=id;
    }
  }
  p.base=[Math.round((dock[0]-120)/6),Math.round((dock[1]-480)/6)];
  p.doors=Object.values(passages).map(([a,b,c])=>[Math.round((X(a)+X(b))/2),row(c)]);
  const [i,j,,k]=restricted_edge;
  for(let r=Math.max(0,row(j));r<Math.min(row(k),p.height);r++)p.cells[r*p.width+X(i)]=-1;
  return validate(p);
}
function replaceOK(){return !dirty||confirm("Заменить текущий черновик? Несохранённые изменения пропадут.")}
async function openFile(file,isJson=false){
  if(!file||!replaceOK())return;
  try{
    if(file.size>(isJson?2:24)*1024*1024)throw Error();
    if(isJson){
      const obj=JSON.parse(await file.text());
      plan=obj.schema==="room-context/local-map-notes/v1"?legacy(obj):validate(obj);
      initialize(null,"План открыт · проверьте проходы и запреты");return;
    }
    if(!["image/png","image/jpeg","image/webp"].includes(file.type))throw Error();
    const img=await createImageBitmap(file);
    if(img.width*img.height>24000000||Math.min(img.width,img.height)<32)throw Error();
    const step=Math.max(img.width,img.height)/160;
    plan=blank(Math.max(1,Math.round(img.width/step)),Math.max(1,Math.round(img.height/step)));
    plan.source_size=[img.width,img.height];
    initialize(img,"");
  }catch{report("Не удалось открыть файл. Нужен PNG, JPEG, WebP или JSON плана.",true)}
}
function download(ext,body,type){
  const url=URL.createObjectURL(new Blob([body],{type})),a=document.createElement("a");
  a.href=url;a.download="room-plan."+ext;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
  if(ext==="json")dirty=false;
}
for(const button of document.querySelectorAll("[data-mode]"))button.onclick=()=>{
  setMode(button.dataset.mode);
  if(mode==="crop"){ $("under").checked=true;report("Обведите карту без панели приложения и лишних помещений") }
};
for(const [id,target] of [["open","imageFile"],["load","jsonFile"]]){
  $(id).onclick=()=>$(target).click();
  $(target).onchange=()=>{openFile($(target).files[0],target==="jsonFile");$(target).value=""};
}
document.onpaste=e=>{if(e.clipboardData.files.length)openFile(e.clipboardData.files[0])};
$("stage").ondragover=e=>e.preventDefault();
$("stage").ondrop=e=>{e.preventDefault();openFile(e.dataTransfer.files[0])};
$("auto").onclick=()=>{checkpoint();detect();refresh()};
$("add").onclick=()=>{checkpoint();current=addRoom();refresh();setMode("paint");$("name").select()};
$("delete").onclick=()=>{
  checkpoint();plan.cells=plan.cells.map(v=>v===current?0:v);plan.rooms=plan.rooms.filter(r=>r.id!==current);refresh();
};
$("name").onchange=()=>{
  const r=plan.rooms.find(r=>r.id===current),name=$("name").value.trim();
  if(name&&name!==r.name){checkpoint();r.name=name}
  refresh();
};
$("undo").onclick=()=>historyStep(undo,redo);$("redo").onclick=()=>historyStep(redo,undo);
$("fit").onclick=fit;$("plus").onclick=()=>zoom(1.25);$("minus").onclick=()=>zoom(.8);
$("reset").onclick=()=>{if(replaceOK())demo()};
$("svg").onclick=()=>download("svg",scene(),"image/svg+xml");
$("json").onclick=()=>download("json",JSON.stringify(view==="annotated"?{...plan,notes:shared.notes}:plan,null,2),"application/json");
for(const id of ["sat","brush"]){$(id).oninput=()=>$(id+"Val").textContent=$(id).value;$(id).oninput()}
$("under").onchange=$("labels").onchange=draw;
window.addEventListener("resize",fit);
window.onbeforeunload=e=>{if(dirty){e.preventDefault();e.returnValue=true}};
const connected=location.hostname==="127.0.0.1" && /^#[0-9a-f]{48}$/.test(location.hash);
let moving=null;
function showShared(){
  if(!connected)return;
  $("navigation").hidden=view!=="annotated";
  if(view!=="annotated"||robot?.version!==shared?.version){robot=null;navUI()}
  $("agents").hidden=false;
  const active=!!shared?.plan;
  for(const id of ["original","annotated","discard","unshare"])$(id).disabled=!active||loading;
  $("share").disabled=!shared||loading||view!=="draft";
  $("furniture").disabled=view!=="annotated";
  $("share").textContent=active?"Заменить исходную карту":"Сохранить для агентов";
  for(const id of ["original","annotated"])$(id).classList.toggle("active",view===id);
  $("sharedStatus").textContent=!shared?"Подключение…":!active?"Доступ выключен":
    (view==="draft"?"Локальный черновик · ":"")+"Пометок: "+shared.notes.length;
  $("notes").replaceChildren();
  if(view!=="annotated")return;
  shared.notes.forEach((n,i)=>{
    const row=document.createElement("p"),btn=document.createElement("button");
    row.textContent=(i+1)+". "+n.text+" ("+n.x+", "+n.y+") ";
    if(n.furniture){
      const move=document.createElement("button");
      move.textContent="Перенести";
      move.onclick=()=>{moving=n;setMode("furniture");report("Обведите новое место предмета")};
      row.append(move);
    }
    btn.textContent="×";btn.title="Убрать подпись, сохранив заполненные клетки";
    btn.onclick=()=>sync("remove",{note:n.id});row.append(btn);$("notes").append(row);
  });
}
function switchView(next,keepZoom=false){
  if(!shared?.plan||!replaceOK())return;
  const p=validate(next==="original"?shared.original:shared.plan);
  const same=plan.width===p.width&&plan.height===p.height;
  plan=p;view=next;photo=null;undo=[];redo=[];current=plan.rooms[0].id;dirty=false;
  $("under").checked=false;
  for(const id of ["under","sat","auto"])$(id).disabled=true;
  document.querySelector('[data-mode=crop]').disabled=true;
  setMode("select");refresh();if(!keepZoom||!same)fit();
  report(next==="original"?"Исходная карта":"Копия с пометками агентов");
}
async function sync(action,extra={}){
  if(!connected||drag)return;
  if(loading){if(action!=="read")report("Обновление карты, повторите действие",true);return}
  loading=true;
  const old=shared, local=plan, snapshot=action==="save"?JSON.stringify(plan):null;
  try{
    const r=await fetch("/plan",{method:"POST",headers:{"X-Editor":location.hash.slice(1),"Content-Type":"application/json"},
      body:JSON.stringify({action,version:old?.version||"",...extra}),signal:AbortSignal.timeout(4500)});
    if(!r.ok)throw Error(r.status===409?"Карта обновилась. Проверьте версию.":
      action==="furniture"?"Поместите предмет внутри одной комнаты, до 30×30 клеток.":"Не удалось сохранить карту");
    const result=await r.json();
    if(drag||result.version===old?.version)return;
    shared=result;
    if(action==="save"&&local===plan&&snapshot===JSON.stringify(plan))dirty=false;
    if(!shared.plan){
      view="draft";draw();if(action==="disable")report("Доступ для агентов отключён");
    }else if(!dirty&&local===plan&&(!old||view!=="draft"||action==="save"||action==="reset")){
      switchView(action==="read"&&view==="original"?"original":"annotated",!!old);
    }
    showShared();
  }catch(e){report(e.message||"Нет соединения с редактором",true)}
  finally{loading=false;if(action!=="read"||old!==shared)showShared()}
}
$("furniture").onclick=()=>{moving=null;setMode("furniture");report("Обведите предмет прямоугольником внутри комнаты")};
$("share").onclick=()=>{
  if(confirm("Открыть план и названия всем клиентам Room Context MCP? Скриншот не передаётся."+
    (shared.plan?" Обе сохранённые версии и пометки будут заменены.":"")))sync("save",{plan});
};
$("original").onclick=()=>switchView("original",true);
$("annotated").onclick=()=>switchView("annotated",true);
$("discard").onclick=()=>{if(confirm("Сбросить все пометки и дополнения агентов к исходной карте?"))sync("reset")};
$("unshare").onclick=()=>{if(confirm("Удалить обе версии из общего хранилища? Экспортированные файлы останутся."))sync("disable")};
let pins=[],journalVersion=null,cursors=[],journalSeq=0,previousPage="",timer;
async function journal(){
  const seq=++journalSeq;
  const payload={action:"journal",query:$("query").value,interested:$("interest").checked,before_id:cursors.at(-1)};
  try{
    const r=await fetch("/plan",{method:"POST",headers:{"X-Editor":location.hash.slice(1),"Content-Type":"application/json"},
      body:JSON.stringify(payload),signal:AbortSignal.timeout(4500)});
    if(!r.ok)throw Error();
    const page=await r.json();
    if(seq!==journalSeq)return;
    const fingerprint=JSON.stringify([page,payload]);
    if(fingerprint===previousPage)return;
    previousPage=fingerprint;
    journalVersion=page.version;pins=[];
    const list=$("entries");list.replaceChildren();
    const kinds={seen:"Замечено",event:"Событие",not_seen:"Не видно",hypothesis:"Предположение",correction:"Уточнение"};
    const sources={owner:"со слов владельца",agent:"агент",photo:"фото",model:"модель"};
    for(const entry of page.entries){
      const box=document.createElement("details"), title=document.createElement("summary");
      box.style.cssText="padding:9px 0;border-top:1px solid #d5dfe2;line-height:1.45";
      title.style.cursor="pointer";
      let mark="";
      if(entry.marker){
        let pin=pins.find(p=>p.anchor===entry.anchor);
        if(!pin){pin={anchor:entry.anchor,x:entry.marker[0],y:entry.marker[1],number:pins.length+1};pins.push(pin)}
        mark="["+pin.number+"] ";
      }
      title.textContent=mark+(entry.interest?"★ ":"")+entry.subject;
      box.append(title);
      const time=new Date(entry.observed_at||entry.recorded_at).toLocaleString("ru-RU");
      const line=(value,tag="small")=>{const el=document.createElement(tag);el.textContent=value;box.append(el)};
      line((entry.observed_at?"":"Записано: ")+time+" · "+sources[entry.source]);
      line(kinds[entry.kind]+" · "+(entry.place||"Место неизвестно"));
      line(entry.text,"p");
      if(entry.reference)line("Источник: "+entry.reference);
      if(entry.anchor_label)line("Ориентир на плане: "+entry.anchor_label);
      for(const c of entry.corrections)line("Уточнение ("+sources[c.source]+"): "+c.text);
      if(entry.interest)line("Интерес: "+entry.interest);
      list.append(box);
    }
    if(!page.entries.length)list.textContent="Записей нет";
    $("recent").disabled=!cursors.length;
    $("older").disabled=page.entries.length<20;
    $("older").onclick=()=>{cursors.push(page.entries.at(-1).id);journal()};
    draw();
  }catch{
    if(seq!==journalSeq)return;
    previousPage="";pins=[];$("entries").textContent="Журнал недоступен";draw();
  }
}
if(connected){
  $("journal").hidden=false;
  $("recent").onclick=()=>{cursors.pop();journal()};
  $("pins").onchange=draw;
  $("interest").onchange=()=>{cursors=[];journal()};
  $("query").oninput=()=>{clearTimeout(timer);cursors=[];timer=setTimeout(journal,250)};
  journal();setInterval(()=>{if(!document.hidden)journal()},6000);
}
let robot=null,navSeq=0,navBusy=false;
function navUI(){
  const states={idle:"На старте",moving:"В пути",preview:"Маршрут",stopped:"Остановлена",arrived:"Цель достигнута"};
  const errors={blocked_or_unreachable:"Нет прохода к цели",busy_stop_first:"Сначала остановите маршрут",
    map_changed_reset_required:"Карта изменилась. Нужен сброс",shared_map_with_base_required:"Укажите базу на карте",
    stale_map:"Дождитесь обновления карты"};
  $("navStatus").textContent=robot?.available?
    states[robot.state]+" · ["+robot.position.join(", ")+"]"+(robot.goal?" → ["+robot.goal.join(", ")+"]":"")+
    (robot.remaining_cells?" · "+robot.remaining_cells+" кл.":""):errors[robot?.reason]||"Нет данных симуляции";
  $("go").disabled=robot?.state!=="preview";
  $("stop").disabled=!["moving","preview"].includes(robot?.state);
  $("target").disabled=$("return").disabled=robot?.state==="moving";
}
async function navigate(command="status",x,y){
  if(!connected||view!=="annotated"||!shared?.plan)return;
  if(command==="status"&&(navBusy||drag||document.hidden))return;
  const seq=++navSeq;
  navBusy=true;
  try{
    const r=await fetch("/plan",{method:"POST",headers:{"X-Editor":location.hash.slice(1),"Content-Type":"application/json"},
      body:JSON.stringify({action:"virtual",command,x,y,version:shared.version}),signal:AbortSignal.timeout(6000)});
    if(!r.ok)throw Error();
    const next=await r.json();
    if(seq!==navSeq||view!=="annotated")return;
    if(command==="status"&&robot?.state==="preview"&&next.available&&next.state!=="moving"&&
       robot.version===next.version&&String(robot.position)===String(next.position))return;
    if(command==="status"&&robot?.state===next.state&&robot?.version===next.version&&
       robot?.step===next.step&&String(robot?.position)===String(next.position)&&
       String(robot?.goal)===String(next.goal)&&robot?.reason===next.reason)return;
    robot=next;navUI();draw();
    if(!next.available&&command!=="status")report($("navStatus").textContent,true);
  }catch{if(seq===navSeq){robot=null;navUI();draw();report("Нет связи с симулятором",true)}}
  finally{if(seq===navSeq)navBusy=false}
}
$("target").onclick=()=>{setMode("target");report("Нажмите на свободную клетку карты")};
$("go").onclick=()=>{if(robot?.state==="preview")navigate("go",...robot.goal)};
$("stop").onclick=()=>navigate("stop");
$("return").onclick=()=>{if(plan.base)navigate("preview",...plan.base)};
$("restart").onclick=()=>navigate("reset");
demo();
if(connected)setInterval(()=>navigate(),350);
if(connected){sync("read");setInterval(()=>{if(!document.hidden&&!drag)sync("read")},3000)}
