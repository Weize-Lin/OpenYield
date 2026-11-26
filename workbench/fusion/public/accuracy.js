"use strict";
const el = id => document.getElementById(id);
const text = (tag, value) => Object.assign(document.createElement(tag), {textContent: value});
let token, reports=[], submitting=false;
async function api(path,data) {
  const response=await fetch(path,data===undefined?{cache:"no-store"}:{method:"POST", headers:{"Content-Type":"application/json","X-OpenYield-Token":token},body:JSON.stringify(data)});
  const value=await response.json();
  if (!response.ok) throw Error(value.error || response.status);
  return value;
}
const pct = x => x==null?"—":(100*x).toFixed(2);
function render() {
  const rec=reports.find(item=>item.id===el("history").value);
  const host=el("detail"); host.replaceChildren();
  if (!rec) { host.append(text("p","尚无复测记录。")); return; }
  host.append(text("h2",rec.stage),text("p","批次 "+rec.id+" · "+rec.decision));
  if(rec.error)host.append(text("p",rec.error));
  for(const [key,check] of Object.entries(rec.rules)) host.append(text("p",key+" · 规则检查 "+(check.passed?"通过":"需核查")+" · 解析概率 15.87%，估计 "+pct(check.event.observed)+"%"));
  for(const [key,report] of Object.entries(rec.results)) {
    const r=report.reference;host.append(text("h3",key),text("p","参考失效 "+r.failure_count+" / "+r.samples+"，参考 "+pct(r.estimate)+"%，95% 区间 "+(r.interval||[]).map(pct).join("–")+"%"));
    const table=document.createElement("table");
    const header=table.createTHead().insertRow();
    for(const label of ["方法","有效误差 / 计划轮数","平均估计 (%)","平均绝对误差 (百分点)","种子间标准差 (百分点)"]) header.append(text("th",label));
    const body=table.createTBody();
    for(const m of report.methods) {
      const row=body.insertRow();
      for(const field of [m.estimator,m.error_runs+" / "+m.total_runs,pct(m.mean_estimate),pct(m.mean_absolute_error),pct(m.seed_std)])row.insertCell().textContent=field;
    }
    host.append(table,text("p",report.conclusion));
    if(report.paired) host.append(text("p","候选减原版的平均绝对误差差值 "+pct(report.paired.candidate_minus_original_mae)+" 个百分点；在参考区间内为 "+pct(report.paired.min_over_reference_interval)+" 至 "+pct(report.paired.max_over_reference_interval)+" 个百分点。"));
  }
  if(rec.diff){const diff=document.createElement("details");diff.append(text("summary","查看 AI 修改的源码"),text("pre",rec.diff));host.append(diff);}
  const evidence=document.createElement("details"); evidence.append(text("summary","查看冻结配置、种子和实验编号"),text("pre",JSON.stringify(rec,null,2)));host.append(evidence);
  for(const job of rec.jobs){const a=text("a",job.stage+" · 下载逐轮证据");a.href="/api/review?id="+encodeURIComponent(job.id);const p=document.createElement("p");p.append(a);host.append(p);}
  if(rec.state==="complete") for(const choice of ["保留原版","保留候选供后续研究","证据不足，暂缓"]){
    const b=text("button",choice);b.onclick=()=>act(async()=>{await api("/api/accuracy/decide",{id:rec.id,choice});await refresh();}); host.append(b);
  }
}
async function refresh(){
  const selected=el("history").value;
  reports=await api("/api/accuracy");el("history").replaceChildren(...reports.map(r=>new Option(r.stage+" · "+r.id.slice(0,8),r.id)));
  if(reports.some(r=>r.id===selected))el("history").value=selected;
  el("start").disabled=submitting || reports.some(r=>r.state==="running"); render();
}
async function act(fn){try{el("msg").textContent="";await fn();}catch(e){el("msg").textContent=e.message;}}
el("start").onclick=()=>act(async()=>{submitting=true;el("start").disabled=true;try{const file=el("baseline").files[0];if(file && file.size>49152)throw Error("源码超过 48 KiB");const r=await api("/api/accuracy/start",{suite:el("suite").value, baseline:file?await file.text():null});await refresh();el("history").value=r.id;render();}finally{submitting=false;await refresh();}});
el("history").onchange=render;
el("check").onclick=()=>act(async()=>{const file=el("source").files[0];if(!file||file.size>49152)throw Error("请选择 48 KiB 以内的 Python 源文件");el("check").disabled=true;try{el("probe").textContent="检查中…";const r=await api("/api/accuracy/check",{source:await file.text()});el("probe").textContent=JSON.stringify(r,null,2);}finally{el("check").disabled=false;}});
act(async()=>{token=(await api("/api/context")).token;el("check").disabled=false;await refresh();setInterval(()=>{if(reports.some(r=>r.state==="running"))act(refresh);},4000);});