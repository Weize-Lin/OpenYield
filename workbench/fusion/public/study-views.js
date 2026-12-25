"use strict";
// Selection and formatting only. All estimates, paired statistics, intervals and limits come from Python.
window.StudyViews = ({ $, api, node, table, button, saveBlob }) => {
  const host=$("study-lab");
  const groups=[["A","A 组"],["B","B 组"],["C","C 组"]];
  const cases=[["one_side","单侧失效"],["two_sides","双侧失效"]];
  const methods=[["mc","MC"],["mnis","MNIS"],["ais","AIS"],["acs","ACS"],["hscs","HSCS"],
    ["bounded256","EFIAL · 旧 256 点"],["cumulative","EFIAL · 累计版"]];
  const name=id=>methods.find(([k])=>k===id)?.[1]||id.toUpperCase();
  const fmt=(n,d=3)=>!Number.isFinite(n)?"—":n!==0&&Math.abs(n)<0.5*10**-d?n.toExponential(3):n.toFixed(d);
  const pct=(n,d=6)=>fmt(n*100,d)+"%";
  const count=n=>n==null?"—":n.toLocaleString("zh-CN",{maximumFractionDigits:2});
  const selectValue=(options,value,fallback)=>options.some(([k])=>k===value)?value:fallback;
  const url=(route,query)=>"/api/studies/"+route+"?"+new URLSearchParams(query);
  const link=(text,hash)=>{const a=node("a","download",text);a.href=hash;return a};
  const hint=text=>node("p","hint",text);
  const header=text=>node("h3","",text);
  const saves=(file,data)=>button("下载数据 JSON",()=>saveBlob(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}),file+".json"));
  const page=(tab,opts={})=>"#research?"+new URLSearchParams({tab,...opts});
  let sequence=0, revision=0, timer, tab, controls, output;
  function setURL(opts) {
    if(location.hash.startsWith("#research"))history.replaceState(null,"",page(tab,opts));
  }
  function select(title,list,value,fn){
    const wrap=node("label","",title), input=node("select");
    input.setAttribute("aria-label",title);
    for(const [k,v] of list)input.add(new Option(v,k));
    input.value=value;
    input.addEventListener("change",()=>fn(input.value));
    wrap.append(input);
    return wrap;
  }
  function begin(title){
    const top=node("div","lab-controls");
    controls=node("div","lab-form");output=node("div","lab-output");
    output.setAttribute("aria-live","polite");
    top.append(node("h2","",title),controls);
    host.replaceChildren(top,output);
  }
  async function load(path,render){
    const n=++sequence;
    output.setAttribute("aria-busy","true");
    output.replaceChildren(hint("正在校验记录与来源…"));
    try{
      const value=await api(path);
      if(n!==sequence)return;
      output.replaceChildren();
      render(value);
    }catch(error){
      if(n===sequence)output.replaceChildren(node("p","feedback error","无法完成核对。"+error.message),
        button("重新核对",()=>load(path,render)));
    }finally{if(n===sequence)output.removeAttribute("aria-busy")}
  }
  function compare(params){
    const algorithms=[["efial","EFIAL · 固定模型"],["ais","AIS · 数学题"]];
    const kind=selectValue(algorithms,params.get("kind"),"efial");
    const model=kind==="efial", domains=model?groups:cases;
    const choices=model?[["cumulative","累计全部失效点"]]:[["ais_target60","正常抽样 60%"],["ais_width1","核宽 1σ"]];
    const opts={kind,group:selectValue(domains,params.get("group"),model?"C":"two_sides"),
      candidate:selectValue(choices,params.get("candidate"),choices[0][0])};
    let seed=params.get("seed");
    begin("改动前后");
    const rerun=()=>{seed=null;run()};
    const baseline=model?"bounded256":"ais";
    controls.append(select("研究对象",algorithms,kind,value=>open("compare",new URLSearchParams({kind:value}))),
      select(model?"门槛组":"题型",domains,opts.group,v=>{opts.group=v;rerun()}),
      select("原方案",[[baseline,model?"最近 256 个失效点":"默认 AIS · 20%"]],baseline,()=>{}),
      select("候选方案",choices,opts.candidate,v=>{opts.candidate=v;rerun()}),
      button("重新评测",rerun,"primary"));
    function run(){
      setURL(opts);
      const query={group:opts.group,baseline,candidate:opts.candidate};
      load(url(kind+"/comparison",{...query,format:"fragment"}),doc=>{
        const actions=node("div","lab-actions");
        actions.append(node("span","hint","只读复算 · 下载当前对照"));
        for(const [format,title] of [["html","离线 HTML"],["json","JSON"],["csv","CSV"],["svg","SVG 图"],["md","Markdown"]]){
          const anchor=link(title,url(kind+"/export",{...query,version:doc.analyzer,dataset:doc.dataset,format}));
          anchor.download="openyield-"+kind+"-"+opts.group+"-"+opts.candidate+"."+format;
          actions.append(anchor);
        }
        if(model)actions.append(link("检查参考区间",page("sensitivity",{group:opts.group,baseline,candidate:opts.candidate})));
        const report=node("div");
        // Trusted same-origin template with escaped report values, no scripts or file HTML.
        const tpl=document.createElement("template");tpl.innerHTML=doc.html;
        report.append(tpl.content);
        if(!model){
          actions.append(button("有限参考实验",()=>report.querySelector("#finite-reference")?.scrollIntoView({block:"start"})));
          for(const pair of report.querySelectorAll(".oy-pair")){
            const seed=pair.id.slice(5),bar=node("div","lab-actions");
            bar.append(link("复算原方案",page("replay",{batch:"confirm",case:opts.group,method:baseline,seed})),
              link("复算候选",page("replay",{batch:"confirm",case:opts.group,method:opts.candidate,seed})));
            pair.querySelector("pre").before(bar);
          }
        }
        output.append(actions,report);
        const focus=value=>{
          if(!/^[0-9]{1,16}$/.test(value))return;
          const target=report.querySelector("#seed-"+value);
          if(!target)return;
          target.open=true;target.scrollIntoView({block:"start"});
          setURL({...opts,seed:value});
        };
        report.addEventListener("click",e=>{
          const anchor=e.target.closest("a");
          if(!anchor)return;
          const href=anchor.getAttribute("href")||"";
          if(href.startsWith("#seed-")){e.preventDefault();focus(href.slice(6))}
        });
        if(seed)focus(seed);
      });
    }
    run();
  }
  function sensitivity(params){
    const opts={group:selectValue(groups,params.get("group"),"B"),
      baseline:selectValue(methods,params.get("baseline"),"mc"),
      candidate:selectValue(methods,params.get("candidate"),"acs")};
    if(opts.baseline===opts.candidate)opts.candidate=opts.baseline==="acs"?"mc":"acs";
    begin("改变参考值，顺序会翻转吗？");
    const change=(k,v)=>open("sensitivity",new URLSearchParams({...opts,[k]:v}));
    controls.append(select("门槛组",groups,opts.group,v=>change("group",v)),
      select("方法一",methods,opts.baseline,v=>change("baseline",v)),
      select("方法二",methods.filter(([id])=>id!==opts.baseline),opts.candidate,v=>change("candidate",v)));
    const row=node("div","lab-actions");
    for(const [title,q] of [["B 组 · MC / ACS",{group:"B"}],["C 组 · MC / ACS",{group:"C"}],
      ["A 组 · HSCS / EFIAL",{group:"A",baseline:"hscs",candidate:"cumulative"}],
      ["EFIAL 前后",{group:opts.group,baseline:"bounded256",candidate:"cumulative"}]]){
      row.append(link(title,page("sensitivity",q)));
    }
    controls.parentNode.after(row);
    setURL(opts);
    const req=point=>url("model/sensitivity",point==null?opts:{...opts,point});
    const initial=params.get("point");
    load(req(initial),doc=>{
      const {interval:s,reference:r}=doc,[lo,hi]=s.bounds;
      const [a,b]=[name(opts.baseline),name(opts.candidate)];
      const card=node("section","card lab-panel");
      const title=s.reverses?"误差顺序会随参考值变化":"区间内未发现反向排序";
      const crossings=s.zeroes.map(x=>pct(x)).join("、");
      card.append(header(title),hint("固定 v3 模型 · "+opts.group+" 组 · 保持裕量 < "+fmt(r.threshold_mv,6)+" mV · 参考由 "+count(r.model_n)+" 次模型抽样得到。"));
      if(crossings)card.append(node("p","study-note","交点 "+crossings+"。在交点处，两种方法的平均绝对误差相同。"));
      const chartBox=node("div","ref-plot"),score=node("div","ref-score"),slider=node("input","ref-range");
      slider.type="range";slider.min=lo;slider.max=hi;slider.step="any";slider.setAttribute("aria-label","探索参考值");
      const ends=node("div","range-ends");ends.append(node("span","",pct(lo)),node("span","",pct(hi)));
      const buttons=node("div","lab-actions"),status=node("p","hint"),download=node("div","lab-actions");
      const marker=referenceGraph(chartBox,s,a,b);
      card.append(chartBox,score,slider,ends,buttons,status);
      let pending=0;
      function show(data){
        const current=data.selected;
        const label=current.lower_error==="tie"?"并列":(current.lower_error==="baseline"?a:b)+" 误差较小";
        score.replaceChildren(node("b","","当前参考 "+pct(current.r)),
          node("span","",a+"  "+fmt(current.baseline.mre_pct)+"%"),
          node("span","",b+"  "+fmt(current.candidate.mre_pct)+"%"),node("b","",label));
        status.textContent=current.r===r.model_p?"当前采用原始参考。":"正在探索，原始参考 "+pct(r.model_p)+" 和保存记录均未改动。";
        slider.value=String(current.r);marker(current.r);
        download.replaceChildren(saves("sensitivity-"+opts.group,data));
        setURL(current.r===r.model_p?opts:{...opts,point:current.r});
      }
      function request(point,delay=0){
        const nth=++pending, rev=revision;
        clearTimeout(timer);marker(point);slider.value=point;
        status.textContent="正在按 "+pct(point)+" 重新评分…";
        download.replaceChildren();
        timer=setTimeout(async()=>{
          try{const data=await api(req(point));if(nth===pending&&rev===revision)show(data)}
          catch(e){if(nth===pending&&rev===revision)status.textContent=e.message}
        },delay);
      }
      slider.addEventListener("input",()=>request(Number(slider.value),75));
      for(const [label,value] of [["区间下限",lo],["恢复原参考",r.model_p],["区间上限",hi],...s.zeroes.map(x=>["交点 "+pct(x),x])]){
        buttons.append(button(label,()=>request(value)));
      }
      show(doc);
      card.append(table(["参考位置","参考失效率",a+" 平均相对误差",b+" 平均相对误差"],
        doc.checkpoints.map((x,i)=>[["下限","中心","上限"][i],pct(x.r),fmt(x.baseline.mre_pct)+"%",fmt(x.candidate.mre_pct)+"%"])));
      const details=node("details","study-detail");
      details.append(node("summary","","查看分段结论与计算依据"),
        hint("在参考区间端点和所有估计值处计算平均绝对误差之差。相邻转折点之间的差值为线性，逐段求交。"),
        table(["区间起点","区间终点","区间内部误差较小的方法"],s.segments.map(z=>[
          pct(z.lo,8),pct(z.hi,8),z.lower_error==="baseline"?a:z.lower_error==="candidate"?b:"并列"])));
      card.append(details,hint("两组终值使用同一个参考值。区间只反映固定模型抽样误差，不能覆盖真实电路与模型之间的偏差。"),download);
      output.append(card);
    });
  }

  function referenceGraph(box,s,a,b){
    const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg");
    svg.setAttribute("viewBox","0 0 840 245");svg.setAttribute("role","img");
    svg.setAttribute("aria-label","参考值变化下两种方法的平均绝对误差，单位为百分点");
    const add=(tag,attrs,text)=>{
      const e=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));
      if(text!==undefined)e.textContent=text;svg.append(e);return e;
    };
    const [lo,hi]=s.bounds;
    const peak=Math.max(...s.knots.flatMap(k=>[k.baseline.mae_pp,k.candidate.mae_pp]),1e-15);
    const X=x=>88+(x-lo)/(hi-lo||1)*715,Y=y=>205-y/peak*154;
    for(let i=0;i<=4;i++){
      const value=peak*i/4;
      add("line",{x1:88,x2:803,y1:Y(value),y2:Y(value),stroke:"#e7e9f0"});
      add("text",{x:78,y:Y(value)+4,"text-anchor":"end"},fmt(value,5));
    }
    for(const [key,label,color,px] of [["baseline",a,"#594dfe",240],["candidate",b,"#007960",525]]){
      add("polyline",{points:s.knots.map(k=>X(k.reference)+","+Y(k[key].mae_pp)).join(" "),fill:"none",stroke:color,"stroke-width":3});
      add("line",{x1:px,x2:px+25,y1:19,y2:19,stroke:color,"stroke-width":3});
      add("text",{x:px+32,y:23},label);
    }
    for(const root of s.zeroes){
      const knot=s.knots.find(k=>k.reference===root);
      add("circle",{cx:X(root),cy:Y(knot.baseline.mae_pp),r:5,fill:"#fff",stroke:"#b54727","stroke-width":2});
    }
    add("text",{x:8,y:23},"平均绝对误差 / 百分点");
    for(const [x,l,align] of [[88,pct(lo),"start"],[445,"参考失效率","middle"],[803,pct(hi),"end"]])add("text",{x,y:230,"text-anchor":align},l);
    const guide=add("line",{y1:40,y2:206,"stroke-dasharray":"4 4",stroke:"#414e67","stroke-width":1.5});
    box.append(svg);
    return point=>{guide.setAttribute("x1",X(point));guide.setAttribute("x2",X(point))};
  }

  function thresholds(params){
    const fields=[["mre_pct","平均相对误差 / %"],["mae_pp","平均绝对误差 / 百分点"],["sd_pp","样本标准差 / 百分点"],
      ["mean_queries","平均实际查询"],["available","有估计的轮次"]];
    let key=selectValue(fields,params.get("metric"),"mre_pct");
    begin("同一尺度比较三档门槛");
    controls.append(select("比较指标",fields,key,v=>open("thresholds",new URLSearchParams({metric:v}))));
    setURL({metric:key});
    load(url("model/table",{}),doc=>{
      const top=node("section","card lab-panel");
      top.append(header("固定 v3 模型 · "+count(doc.available)+" / "+count(doc.planned)+" 项有估计"),
        hint("同一 6T 存储单元，每轮上限 "+count(doc.budget)+" 次。条形长度共用同一尺度，每格同时标注可用轮数。"));
      const peak=Math.max(...doc.cells.map(c=>c[key]).filter(Number.isFinite),Number.EPSILON);
      const rows=[...doc.methods,...Object.keys(doc.missing)].map(m=>{
        const row=[m==="efial"?"EFIAL · 累计版":m==="opt"?"OPT · 固定设计":name(m)];
        for(const [g] of groups){
          const cell=doc.cells.find(c=>c.group===g&&c.id===m);
          if(!cell){row.push(doc.missing[m]||"缺少记录");continue}
          const val=cell[key], box=node("div","metric-cell");
          box.title=cell.locator+" · "+cell.revision.slice(0,7)+" · "+(cell.scope==="summary"?"仅有汇总":"已复算终值");
          const text=key==="available"||key==="mean_queries"?count(val):fmt(val,key==="mre_pct"?3:5);
          box.append(node("strong","",text),node("small","",cell.available+"/"+cell.planned));
          const track=node("span","study-track"),bar=node("span");
          bar.style.width=(100*val/peak)+"%";track.append(bar);box.append(track);
          row.push(box);
        }
        return row;
      });
      const grid=table(["方法",...groups.map(([g])=>g+" · "+fmt(doc.refs[g].threshold_mv,3)+" mV")],rows,"threshold-grid");
      grid.querySelectorAll("th").forEach((th,i)=>{
        if(!i)return;const r=doc.refs[groups[i-1][0]];
        th.title="保持裕量 < "+r.threshold_mv+" mV · "+r.threshold_origin+
          " · 模型参考 "+pct(r.model_p)+" · "+count(r.model_n)+" 条 · 95% 区间 "+r.model_ci.map(x=>pct(x)).join("–");
      });
      top.append(grid,hint("EFIAL 使用累计版。OPT 只有方法汇总，不能按种子追查。不同设备和计时范围的耗时不用于排名。"));
      const ref=node("section","card lab-panel");
      ref.append(header("门槛从哪里来？"),
        table(["门槛组","保持裕量下限 / mV","Xyce 观测比例","模型参考","模型参考 95% 区间"],groups.map(([g])=>{
          const r=doc.refs[g];return [g,String(r.threshold_mv),pct(r.real_p,3),pct(r.model_p,4),r.model_ci.map(x=>pct(x)).join(" – ")]
        })),hint("A 组沿用原实验门槛。B、C 分别取同一批十万条 Xyce 样本的 1% 和 0.1% 分位点。两组的观测比例来自选点数据，独立验证需要另一批输入。各组模型参考来自百万次抽样。"),
        saves("v3-thresholds-"+key,{metric:key,...doc}));
      output.append(top,ref);
    });
  }
  function cost(params){
    const opts={group:selectValue(groups,params.get("group"),"C"),target:params.get("target")??"10",
      coverage:params.get("coverage")??"100",consecutive:params.get("consecutive")??"1"};
    begin("达到相同误差需要多少次查询？");
    const field=(key,label,min,max)=>{
      const l=node("label","",label),input=node("input");
      input.type="number";input.min=min;if(max!=null)input.max=max;input.step=key==="consecutive"?"1":"any";
      input.required=true;input.value=opts[key];input.setAttribute("aria-label",label);
      input.addEventListener("input",()=>{opts[key]=input.value;output.replaceChildren(hint("目标已修改，请重新核算。"));++sequence});
      input.addEventListener("keydown",e=>{if(e.key==="Enter")score()});l.append(input);return l;
    };
    controls.append(select("门槛组",groups,opts.group,v=>{opts.group=v;score()}),field("target","相对误差上限 / %",0),
      field("coverage","最低覆盖率 / %",.01,100),field("consecutive","最少连续点数",1,4),button("核算成本",score,"primary"));
    function score(){
      for(const el of controls.querySelectorAll("input"))if(!el.reportValidity())return;
      setURL(opts);
      load(url("model/cost",opts),doc=>{
        const cap=doc.conditions.budget;
        const summary=node("section","card lab-panel");
        summary.append(header(doc.group+" 组 · 固定模型 · 平均相对误差 ≤ "+doc.target_pct+"%"),
          hint("每轮上限 "+count(cap)+"。只读取预算内最近完成的批次。达到目标后，直到最后一个已保存检查点都要满足误差和覆盖要求。"));
        const status=m=>m.earliest!=null?(m.last_only?"仅末点，持续性未知":"后续均达标"):
          m.last_only?"仅末点，连续点不足":m.final_meets?"连续点不足":"截至上限未达标";
        summary.append(table(["方法","首次达到","符合持续规则的起点","实际查询范围","末尾连续点","结论"],
          doc.methods.map(m=>{const p=m.points.find(x=>x.cap===m.earliest);
            return [name(m.id),count(m.first),count(m.earliest),p?count(p.lo)+"–"+count(p.hi):"—",m.trailing_points,
              node("span",p&&!m.last_only?"badge good":"badge warning",status(m))]
          })));
        const grid=node("section","card lab-panel");
        grid.append(header("每个检查点的平均相对误差"),hint("点击数值查看各个种子。分数表示有估计的轮数与计划轮数。"));
        const details=node("div","cost-details");
        function show(m,p){
          details.replaceChildren(header(name(m.id)+" · "+count(p.cap)+" 次上限"),
            hint("单轮达到误差目标 "+p.meets_count+" / "+p.planned+"。有估计 "+p.available+" / "+p.planned+"。"),
            table(["种子","实际查询","估计值","相对误差","该轮达标","原表行"],p.rows.map(r=>[
              r.seed,count(r.actual),r.estimate==null?"无估计":pct(r.estimate),r.relative_pct==null?"—":fmt(r.relative_pct)+"%",
              r.meets==null?"—":r.meets?"是":"否",r.locator.split(":").at(-1)])));
          details.scrollIntoView({block:"nearest"});
        }
        const peak=Math.max(doc.target_pct,...doc.methods.flatMap(m=>m.points.map(p=>p.mre_pct||0)),Number.EPSILON);
        grid.append(table(["方法",...doc.grid.map(count)],doc.methods.map(m=>[name(m.id),...m.points.map(p=>{
          const el=button((p.mre_pct==null?"无估计":fmt(p.mre_pct)+"%")+" · "+p.available+"/"+p.planned+
            (p.phase==="pilot"?" · 先导":""),()=>show(m,p),"cost-point"+(p.passes?" reached":""));
          el.title=p.lo==null?"没有已完成的估计批次":"查询范围 "+p.lo+"–"+p.hi+"，单轮达标 "+p.meets_count+"/"+p.planned;
          if(p.mre_pct!==null){
            const bar=node("span","cost-scale");
            bar.style.setProperty("--width",100*p.mre_pct/peak+"%");
            bar.style.setProperty("--target",100*doc.target_pct/peak+"%");
            el.append(bar);
          }
          return el;
        })]),"cost-grid"),hint("同一量程下，条形表示平均相对误差，竖线表示目标。空白表示该档没有可用估计。"),details);
        grid.append(hint("MNIS 的早期结果只有先导 MC 样本。离散预算点无法确定两点间的精确达标位置。EFIAL 使用不同检查点，OPT 和 FUSIS 缺少同协议明细。"),
          saves("cost-"+doc.group+"-"+doc.target_pct,doc));
        output.append(summary,grid);
      });
    }
    score();
  }
  function replay(params){
    begin("逐样本独立复算");
    load("/api/replay/options",doc=>{
      const batches=[["base","首批数学题"],["confirm","候选复测"]];
      const batch=selectValue(batches,params.get("batch"),"confirm"),opt=doc.batches[batch];
      const options={batch,case:params.get("case"),method:params.get("method"),seed:Number(params.get("seed"))};
      if(!opt.cases.includes(options.case))options.case="two_sides";
      if(!opt.methods.includes(options.method))options.method="ais";
      if(!opt.seeds.includes(options.seed))options.seed=opt.seeds[Math.min(6,opt.seeds.length-1)];
      const fields=opt.methods.map(v=>[v,({ais_target60:"AIS · 正常抽样 60%",ais_width1:"AIS · 核宽 1σ"})[v]||v.toUpperCase()]);
      const seeds=opt.seeds.map(v=>[String(v),String(v)]);
      const change=(k,v)=>open("replay",new URLSearchParams({...options,[k]:v}));
      setURL(options);
      const run=button("复算这一轮",async el=>{
        const token=revision;
        el.disabled=true;
        try{
          output.replaceChildren(hint("正在核对输入、回答、抽样密度、分母和计费…"));
          const result=await api("/api/replay",options);
          if(token!==revision)return;
          const row=result.runs[0],box=node("section","card lab-panel");
          if(row.status!=="checked"){
            box.append(header(({invalid:"原始记录存在冲突",insufficient:"证据不足",no_estimate:"无正式估计"})[row.status]||"未完成"),
              node("p","study-alert",row.folder+" · "+(row.issue||row.reason||"缺少依据")));
          }else{
            const shares=row.contribution;
            box.append(header("统计复算一致 · "+row.id.toUpperCase()+" · 种子 "+row.seed),
              hint("这是已知答案的数学题，本次只读取保存的输入和回答。"),
              table(["保存的估计","重新计算","概率绝对差","历史请求","正式样本","计入分母的先导","最终分母"],[[
                pct(row.saved,8),pct(row.estimate,8),fmt(row.delta,9),count(row.charged),count(row.formal),count(row.pilot),count(row.denominator)]]));
            if(shares.top.length){
              box.append(header("哪些样本对估计影响最大？"),
                hint("失效贡献为正的样本共 "+count(shares.positive)+" 条。最大一条占 "+pct(row.largest_share,3)+
                  "，前五条占 "+pct(shares.top5_share,3)+"，前 1% 占 "+pct(shares.top1pct_share,3)+"。"),
                hint("按正常规律抽取的样本贡献 "+pct(row.target_share,3)+"。贡献集中程度只能描述这轮估计的来源。"),
                table(["原始批次","行号","来源","权重","贡献 / 百分点","占比","数学响应 / V"],
                  shares.top.map(v=>[v.file,v.row,v.target?"正常抽样":"重点区",fmt(v.weight,6),fmt(v.contribution_pp,6),pct(v.share,4),fmt(v.observed_v,8)])));
            }else box.append(hint("总贡献为零，没有可定义的贡献份额。"));
            const raw=node("details","study-detail");
            raw.append(node("summary","","查看贡献点的输入、复算差与来源标记"),node("pre","",JSON.stringify(row,null,2)));
            box.append(raw);
          }
          box.append(hint("复算记录 "+result.receipt+" · "+result.version),saves("replay-"+row.id+"-"+row.seed,result));
          output.replaceChildren(box);
        }catch(error){if(token===revision)output.replaceChildren(node("p","feedback error",error.message))}
        finally{el.disabled=false}
      },"primary");
      run.disabled=!opt.ready;
      controls.append(select("原始批次",batches,batch,v=>change("batch",v)),
        select("数学题",opt.cases.map(v=>[v,v==="one_side"?"单侧失效":"双侧失效"]),options.case,v=>change("case",v)),
        select("复算方法",fields,options.method,v=>change("method",v)),
        select("选择种子",seeds,String(options.seed),v=>change("seed",v)),run);
      const box=node("section","card lab-panel");
      box.append(header("从已保存的输入和回答开始"),hint("按旧计划检查每个批次的失效判定、密度和抽样来源，再独立计算贡献和概率。只读取本机登记的数学实验，每次复算保存一份新回执。"),
        node("p",opt.ready?"study-note":"study-alert",opt.ready?"已发现该批次计划。点击复算后将检查原件是否完整。":opt.reason),
        link("返回改动前后报告",page("compare",{kind:"ais",group:options.case,candidate:options.method==="ais_width1"?"ais_width1":"ais_target60"})));
      output.append(box);
    });
  }
  function explain(params){
    const options=[...methods.slice(0,5),["efial","EFIAL · 累计版"]];
    const group=selectValue(groups,params.get("group"),"C"),method=selectValue(options,params.get("method"),"ais");
    begin("平均估计接近参考，为什么误差仍然较大？");
    controls.append(select("门槛组",groups,group,v=>open("explain",new URLSearchParams({group:v,method}))),
      select("分析方法",options,method,v=>open("explain",new URLSearchParams({group,method:v}))));
    setURL({group,method});
    load(url("model/explain",{group,method}),doc=>{
      const box=node("section","card lab-panel"),m=doc.metrics;
      box.append(header(name(method)+" · "+group+" 组 · 固定 v3 模型"),
        hint("参考 "+pct(doc.reference.model_p)+"。"+m.n+" 轮中有 "+doc.above+" 轮偏高、"+doc.below+" 轮偏低、"+doc.equal+" 轮与参考相同。"),
        table(["平均估计","先平均再算相对差","逐轮平均绝对相对误差","跨种子标准差 / 百分点"],
          [[pct(m.mean),fmt(doc.relative_of_mean_pct)+"%",fmt(m.mre_pct)+"%",fmt(m.sd_pp,6)]]),
        node("p","study-note",doc.above&&doc.below?"偏高与偏低的估计在均值里相互抵消。逐轮取绝对值后，两个方向的偏差都会计入误差。":"本组偏差没有正负抵消。"),
        hint(doc.limitations),header("按偏离程度查看全部种子"));
      const max=Math.max(...doc.rows.map(v=>v.absolute_pp),1e-15);
      const rows=doc.rows.map(r=>{
        const track=node("div","bias-track"),bar=node("span",r.bias_pp>=0?"bias-positive":"bias-negative");
        bar.style.width=(r.absolute_pp/max*50)+"%";track.append(bar);
        const el=node("div","bias-cell");el.append(track,node("span","",fmt(r.bias_pp,6)));
        return [r.seed,pct(r.estimate),el,fmt(r.relative_pct,3)+"%",count(r.queries),fmt(r.max_share_pct,4)+"%",r.locator.split(":").at(-1)];
      });
      box.append(table(["种子","估计值","偏差 / 百分点","相对误差","查询次数","单条最高贡献占比","原表行"],rows),
        hint("向左表示偏低，向右表示偏高。本页仅列有逐种子终值的方法。OPT 只有汇总，FUSIS 缺少同批结果。"),
        saves("diagnosis-"+group+"-"+method,doc));
      output.append(box);
    });
  }
  const views={compare,sensitivity,thresholds,cost,replay,explain};
  function leave(){clearTimeout(timer);++revision;++sequence}
  function open(view,params){
    leave();tab=view;
    views[view](params);
  }
  return {open,leave,supports:key=>Object.hasOwn(views,key)};
};
