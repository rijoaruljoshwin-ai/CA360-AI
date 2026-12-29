"use strict";
const $ = id => document.getElementById(id);
let actor=null, snapshot=null, loadedScope=null, history={}, epoch=0, busy=false;
const channel="BroadcastChannel" in window?new BroadcastChannel("ca360-secure-session"):null;
const status = msg => {$("status").textContent=msg;};
const scope = () => ({client:$("client").value,period:$("period").value});
const scopeKey = () => JSON.stringify(scope());
const permittedWrite = () => ["admin","staff"].includes(actor?.role);
const permittedReview = () => ["admin","reviewer"].includes(actor?.role);
function clearWorkspace(){
  $("members").replaceChildren();$("access").open=false;
  epoch++;snapshot=null;loadedScope=null;history={};
  for(const id of ["summary","findings","versions","finding","history","events","action"]) $(id).replaceChildren();
  $("review").hidden=true;$("import").reset();$("case-action").reset();
  $("select").disabled=true;$("run").disabled=true;
}
function signedOut(){
  actor=null;$("client").replaceChildren();clearWorkspace();$("identity").textContent="";
  $("login").hidden=false;$("workspace").hidden=true;$("logout").hidden=true;$("sign-in").reset();
}
async function api(path,body){
  const expected=actor?.context;
  const headers=actor?{"X-CA360-Session":actor.context}:{};
  const response=await fetch(path,body===undefined?{cache:"no-store",headers}:{method:"POST",headers:{...headers,"Content-Type":"application/json"},body:JSON.stringify(body)});
  const data=await response.json();
  if(expected!==actor?.context)throw Error("Session changed. Sign in again.");
  if(response.status===401 && path!=="/api/login"){signedOut();throw Error("Session expired. Sign in again.");}
  if(response.status===409&&data.error==="Session changed. Sign in again.")signedOut();
  if(!response.ok)throw Error(data.error||"Request failed.");
  return data;
}
function textNode(parent,cls,content){
  const div=document.createElement("div");div.className=cls;div.textContent=content;parent.append(div);return div;
}
function option(select,value,label){const o=document.createElement("option");o.value=value;o.textContent=label;select.append(o);}
function operate(fn){return async e=>{
  e?.preventDefault();if(busy)return;busy=true;
  try{status("Working…");await fn();status("Ready.");}
  catch(err){status(err.message||"Request failed.");}finally{busy=false;}
};}
async function me(){
  actor=await api("/api/me");clearWorkspace();$("login").hidden=true;$("workspace").hidden=false;
  $("logout").hidden=false;$("identity").textContent=actor.name+" · "+actor.username+" ("+actor.role+")";
  $("import").hidden=!permittedWrite();$("select-run").hidden=!permittedWrite();$("audit").hidden=actor.role!=="admin";
  $("client").replaceChildren();
  for(const id of actor.clients)option($("client"),id,"Practice client "+id.slice(1));
  $("empty").hidden=actor.clients.length>0;
  $("records").hidden=!actor.clients.length;
  $("access").hidden=actor.role!=="admin";
  if(actor.clients.length)await load();
}
function render(result){
  snapshot=result;loadedScope=scopeKey();const rec=result.reconciliation;
  for(const id of ["summary","findings","versions","finding","history"])$(id).replaceChildren();
  for(const v of result.versions)option($("versions"),v.id,v.files.join(" + ")+" · "+v.id);
  $("versions").value=rec?.run_id||"";$("select").disabled=!result.versions.length;$("run").disabled=false;
  if(!rec){textNode($("findings"),"entry","No reconciliation for this period.");$("review").hidden=true;return;}
  for(const [key,val] of Object.entries(rec.summary)){
    const div=document.createElement("div");div.className="metric";
    const label=document.createElement("small");label.textContent=key.replaceAll("_"," ");
    const value=document.createElement("strong");value.textContent=val??"Unavailable";div.append(label,value);$("summary").append(div);
  }
  for(const f of rec.findings){
    textNode($("findings"),"entry",f.invoice_id+" · "+f.status+" · Books "+(f.books_value??"Unavailable")+" · 2B "+(f.gstr2b_value??"Unavailable"));
    if(["VALUE_MISMATCH","MISSING_IN_2B","MISSING_IN_BOOKS"].includes(f.status))option($("finding"),f.finding_id,f.invoice_id+" · "+f.status);
  }
  $("review").hidden=!$("finding").options.length;
}
async function load(){
  const key=scopeKey(), seq=++epoch;
  const result=await api("/api/csv",{...scope(),action:"read"});
  if(seq!==epoch||key!==scopeKey()||!actor)return;
  render(result);await loadHistory();
}
async function csvAction(action,extra){
  if(!snapshot||loadedScope!==scopeKey())throw Error("Load this workspace first.");
  const key=scopeKey(),seq=++epoch;
  const result=await api("/api/csv",{...scope(),action,revision:snapshot.revision,...extra});
  if(seq!==epoch||key!==scopeKey()||!actor)return;
  render(result);await loadHistory();
}
async function loadHistory(){
  if($("review").hidden||!snapshot?.reconciliation)return;
  const key=scopeKey(),seq=epoch,run=snapshot.reconciliation.run_id;
  const result=await api("/api/cases",{...scope(),run,action:"read",finding:"",version:0,detail:""});
  if(seq!==epoch||key!==scopeKey()||!actor)return;
  history=result;renderHistory();
}
function renderHistory(){
  const entries=history[$("finding").value]||[];$("history").replaceChildren();$("action").replaceChildren();
  for(const e of entries)textNode($("history"),"entry",e.seq+" · "+e.action+" · "+(e.actor||"Unknown actor")+" · "+e.detail+" · "+e.stamp);
  const state=entries.at(-1)?.action||"new";
  const prepared=state==="reply" && entries.slice(Math.max(0,entries.map(e=>e.action).lastIndexOf("request")))
    .some(e=>["request","reply"].includes(e.action)&&(!e.actor||e.actor===actor.username));
  if(prepared)textNode($("history"),"entry","Verified evidence and an independent reviewer are required.");
  const allowed={new:["request"],request:["reply"],more:["reply"],reply:["more","accept","reject"],reject:["request"],accept:["reopen"],reopen:["request"]}[state]||[];
  for(const a of allowed)if(["request","reply"].includes(a)?permittedWrite():permittedReview()&&!prepared)option($("action"),a,a);
  $("case-action").hidden=!$("action").options.length;hint();
}
function hint(){
  const a=$("action").value;$("detail").disabled=a==="request";
  $("detail").value="";
  $("hint").textContent=a==="reply"?"Use MAIL-123 · Invoice supplied (or Correction promised / Clarification requested).":a==="request"?"Creates an unsent request.":a?"Enter reviewer note (8–80 characters).":"Your role has no available action at this stage.";
}
$("sign-in").addEventListener("submit",operate(async()=>{const form=new FormData($("sign-in"));try{await api("/api/login",{username:form.get("username"),password:form.get("password")});await me();channel?.postMessage("check");}finally{$("sign-in").reset();}}));
$("logout").addEventListener("click",operate(async()=>{await api("/api/logout",{});signedOut();channel?.postMessage("check");}));
$("load").addEventListener("click",operate(load));
for(const id of ["client","period"])$(id).addEventListener("change",clearWorkspace);
$("import").addEventListener("submit",operate(async()=>{
  const key=scopeKey(),files=await Promise.all(["books","two"].map(async id=>{const f=$(id).files[0];if(!f||f.size>2*1024*1024)throw Error("Choose CSV files up to 2 MiB.");return {name:f.name,text:await f.text()};}));
  if(key!==scopeKey())throw Error("Workspace changed. Load it again.");
  await csvAction("run",{books:files[0],two:files[1]});$("import").reset();
}));
$("select-run").addEventListener("submit",operate(()=>csvAction("select",{id:$("versions").value})));
$("finding").addEventListener("change",renderHistory);$("action").addEventListener("change",hint);
$("case-action").addEventListener("submit",operate(async()=>{
  const finding=$("finding").value,action=$("action").value,seq=epoch,key=scopeKey();
  const detail=action==="request"?"":$("detail").value;
  const result=await api("/api/cases",{...scope(),run:snapshot.reconciliation.run_id,action,finding,version:(history[finding]||[]).length,detail});
  if(seq===epoch&&key===scopeKey()&&actor){history=result;renderHistory();}
}));
$("refresh-audit").addEventListener("click",operate(async()=>{
  const data=await api("/api/audit");$("events").replaceChildren();
  for(const event of data.events)textNode($("events"),"entry",new Date(event.stamp*1000).toLocaleString()+" · "+event.actor+" · "+event.event+" · "+event.outcome+" · "+(event.target||"—")+" · "+event.request_id);
}));
async function verifyContext(){
  if(!actor)return;
  const expected=actor.context;
  try{const current=await api("/api/me");if(actor?.context===expected&&current.context!==expected)signedOut();}
  catch{if(actor?.context===expected)signedOut();}
}
window.addEventListener("focus",verifyContext);
window.addEventListener("pageshow",verifyContext);
document.addEventListener("visibilitychange",()=>{if(!document.hidden)verifyContext();});
if(channel)channel.onmessage=verifyContext;
me().catch(()=>signedOut());

async function members(change={}){
  const client=$("client").value, expected=actor.context;
  const result=await api("/api/access",{client,...change});
  if(actor?.context!==expected||client!==$("client").value||!$("access").open)return;
  const list=$("members");
  list.replaceChildren();
  textNode(list,"entry","Practice client "+client.slice(1));
  if(!result.users.length)textNode(list,"entry","No active staff or reviewers.");
  for(const user of result.users){
    const row=textNode(list,"entry",user.username+" · "+user.role+" ");
    const button=document.createElement("button");
    button.textContent=user.assigned?"Revoke access":"Grant access";
    button.setAttribute("aria-label",button.textContent+" for "+user.username);
    button.onclick=operate(async()=>{
      if(actor?.context!==expected||client!==$("client").value)return;
      if(user.assigned&&!window.confirm("Revoke "+user.username+"’s CSV access to "+client+" and sign them out?"))return;
      await members({username:user.username,grant:!user.assigned});
    });
    row.append(button);
  }
}
$("access").ontoggle=()=>{
  if($("access").open&&actor?.role==="admin")members().catch(err=>status(err.message));
};
setInterval(()=>{if(!document.hidden&&!busy)verifyContext();},30000);
window.addEventListener("pagehide",signedOut);
