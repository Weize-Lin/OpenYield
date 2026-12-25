"use strict";
// Archived comparisons stay outside the live job list and its experiment filters.
window.OpenYieldResearch = ({ $, api, node, table, button, saveBlob }) => {
  const host = $("study-content");
  const tabs = [...document.querySelectorAll("[data-study]")];
  const titles = {model:"固定模型 · 七种算法", math:"已知答案的数学题", circuit:"6T 保持裕量 · 接入检查"};
  const names = {ais_width1:"AIS · 核宽 1σ", ais_target60:"AIS · 常规抽样 60%"};
  const lab = window.StudyViews({ $, api, node, table, button, saveBlob });
  let requestNumber=0, math, modelTable;
  const fmt = (n, places=4) => Number.isFinite(n) ? n.toFixed(places) : "—";
  const count = n => Number.isFinite(n) ? Math.round(n).toLocaleString("zh-CN") : "—";
  const cases = [["one_side","单侧"], ["two_sides","双侧"]];
  let data, study = "model", group = "A", batch = "confirm", side = "one_side";

  function select(label, options, value, update) {
    const field = node("label", "", label), input = node("select");
    for (const [id, title] of options) input.add(new Option(title, id));
    input.value = value;
    input.addEventListener("change", () => { update(input.value); refresh(); });
    field.append(input);
    return field;
  }

  function modelData() {
    const ref = modelTable.refs[group];
    const rows = modelTable.cells.filter(r => r.group === group).map(r => ({
      name:r.id.toUpperCase(), valid:Number(r.available), planned:Number(r.planned),
      estimate:r.mean_pct, mae:r.mae_pp,
      cost:r.mean_queries, relative:r.mre_pct
    }));
    return { rows, ref:ref.model_p, refName:"模型参考失效率", budget:modelTable.budget,
      note:"模型用 100 万次抽样估计参考值。下表只列有正式结果的七种算法，FUSIS 尚无这一批的成绩。",
      source:"七算法汇总 · seven_current_summary.csv  /  references.json",
      filters:[select("保持裕量门限",Object.values(modelTable.refs).map(r=>[r.group,r.group+"  ·  "+fmt(r.threshold_mv,3)+" mV"]),group,v=>group=v)] };
  }

  function mathData() {
    const rows=math.rows.map(r=>({name:names[r.id]||r.id.toUpperCase(),valid:r.n,planned:r.planned,
      estimate:r.mean*100,mae:r.mae_pp,cost:r.mean_queries,wins:r.wins==null?"—":r.wins+" / "+r.planned}));
    const details=node("details","study-detail");
    details.append(node("summary","","查看各轮估计和查询次数"),
      table(["算法","种子","估计值","绝对误差（百分点）","查询次数"],
        math.rows.flatMap(r=>r.runs.map(v=>[names[r.id]||r.id.toUpperCase(),v.seed,fmt(v.estimate*100)+"%",fmt(v.absolute_pp),count(v.queries)]))));
    return { rows,ref:math.reference.p,refName:"数学题理论概率",budget:math.conditions.budget,details,
      note:"每个候选与默认 AIS 使用相同种子。胜出次数指候选的绝对误差更小的次数。两种候选均未设为默认配置。",
      source:"独立复算 · "+data.checks.revision+"  /  independent_checks_20261217.json",
      filters:[select("评测批次",[["confirm","候选复测 · 16 个种子"],["base","首批评测 · 8 个种子"]],batch,v=>batch=v),
        select("失效判据",cases,side,v=>side=v)] };
  }

  function draw() {
    if (!data) return;
    const top = node("div","study-top"), title = node("div");
    title.append(node("h2","",titles[study]),node("p","hint","已保存的实验记录 · 只读"));
    top.append(title);
    const card = node("section","card study-card");
    let source, payload;
    if (study === "circuit") {
      const rows = data.checks.circuit;
      card.append(node("h3","","2026 年 12 月 17 日 · 两场 Xyce 实验"),
        node("p","hint","1 × 1 阵列，门限 327.65 mV。两场 MC 使用相同种子，重复计算计入实际成本。"),
        table(["任务","方法","种子","请求","提交","返回","正式样本","估计值"],rows.map(r=>[
          r.job.slice(0,8),r.method, r.seed, r.cost.algorithm_requests,r.cost.xyce_submitted,
          r.cost.xyce_returned,r.cost.formal_draws,fmt(r.estimate*100,2)+"%"])));
      if (rows.some(r=>r.warnings.includes("uploaded_proposal_unverified"))) {
        card.append(node("p","study-alert","上传算法的抽样密度待独立核对。每轮仅 4 条样本，本次检查只验证了执行流程。"));
      }
      source="旧研究版 · 9a78a07  /  independent_checks_20261217.json";
      payload=rows;
    } else {
      const model = study === "model", view = model ? modelData() : mathData();
      top.append(...view.filters);
      const stats = node("div","study-stats");
      const sum = k => view.rows.reduce((n,r)=>n+r[k],0);
      for(const [label,value] of [[view.refName,fmt(view.ref*100)+"%"],["每轮查询上限",count(view.budget)],["有估计的轮次",sum("valid")+" / "+sum("planned")]]) {
        const box = node("div");
        box.append(node("span","hint",label),node("strong","",value));
        stats.append(box);
      }
      const peak = Math.max(...view.rows.map(r=>r.mae).filter(Number.isFinite),Number.EPSILON);
      const entries = view.rows.map(r=>{
        const error = node("div","study-error");
        const track=node("span","study-track"), bar=node("span");
        if(Number.isFinite(r.mae)) bar.style.width=100*r.mae/peak+"%";
        track.append(bar);
        error.append(track,node("strong","",fmt(r.mae,5)));
        return [r.name,error,fmt(r.estimate)+"%",model?fmt(r.relative,3)+"%":r.wins,count(r.cost),r.valid+" / "+r.planned];
      });
      card.append(stats,node("h3","","平均绝对误差（百分点）"),
        node("p","hint","条形越短，估计值平均越接近本组参考值。各组按本组最大误差缩放。"),
        table(["方法","平均绝对误差","平均估计值",model?"平均相对误差":"胜过默认 AIS","平均查询次数","有估计 / 计划"],entries,"study-table"),
        node("p","study-note",view.note));
      if(view.details) card.append(view.details);
      source=view.source;
      payload=model ? {reference:modelTable.refs[group],rows:modelTable.cells.filter(r=>r.group===group),budget:modelTable.budget,sources:modelTable.sources}
        : {batch,side,reference:view.ref,cap:view.budget,groups:data.checks.math[batch].groups.filter(g=>g.case===side)};
    }
    const foot=node("div","study-foot");
    const tag=study==="math" ? batch+"-"+side : study==="model" ? group : "20261217";
    foot.append(node("small","hint",source),button("下载本组 JSON",()=>saveBlob(
      new Blob([JSON.stringify({study,source,payload},null,2)],{type:"application/json"}),"openyield-"+study+"-"+tag+".json")));
    if(study==="model" || study==="math"){
      const link=node("a","download","查看改动前后");
      link.href=study==="model" ? "#research?tab=compare&kind=efial&group="+group :
        "#research?tab=compare&kind=ais&group="+side;
      if(study!=="math"||batch==="confirm")foot.prepend(link);
    }
    host.replaceChildren(top,card,foot);
  }

  async function refresh() {
    const token=++requestNumber;
    const encoded=new URLSearchParams({tab:study});
    if(study==="model")encoded.set("group",group);
    if(study==="math"){encoded.set("side",side);encoded.set("batch",batch);}
    history.replaceState(null,"","#research?"+encoded);
    host.textContent="正在核对保存记录…";
    try{
      if(!data)data=await api("/api/research");
      if(token!==requestNumber)return;
      if(study==="math"){
        const snapshot=await api("/api/studies/ais/summary?"+new URLSearchParams({case:side,batch}));
        if(token!==requestNumber)return;
        math=snapshot;
      }else if(study==="model"){
        const snapshot=await api("/api/studies/model/table");
        if(token!==requestNumber)return;
        modelTable=snapshot;
      }
      draw();
    }catch(error){
      if(token===requestNumber)host.replaceChildren(node("p","feedback error","无法读取研究记录。"+error.message),button("重新载入",refresh));
    }
  }
  function open() {
    const params=new URLSearchParams(location.hash.split("?")[1]||"");
    const requested=params.get("tab");
    if(tabs.some(t=>t.dataset.study===requested))study=requested;
    if(["A","B","C"].includes(params.get("group")))group=params.get("group");
    if(["base","confirm"].includes(params.get("batch")))batch=params.get("batch");
    if(cases.some(c=>c[0]===params.get("side")))side=params.get("side");
    tabs.forEach(t=>t.setAttribute("aria-pressed",String(t.dataset.study===study)));
    const extra=lab.supports(study);
    host.hidden=extra;
    $("study-lab").hidden=!extra;
    ++requestNumber;
    if(extra){host.replaceChildren();lab.open(study,params)}
    else {lab.leave();$("study-lab").replaceChildren();refresh();}
  }
  for(const tab of tabs)tab.addEventListener("click",()=>{
    history.replaceState(null,"","#research?tab="+tab.dataset.study);
    open();
  });
  return {open};
};
