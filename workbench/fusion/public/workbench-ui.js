"use strict";
window.OpenYieldUI = (() => {
  const NS="http://www.w3.org/2000/svg", colors=["#606577","#6252f9","#00a5e4","#a464f6","#c58a19","#b65076","#078573","#bb551f"];
  const chartStates=new Map();
  const el=(tag,text,cls)=>{const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e;};
  const svgEl=(tag,attrs={},text)=>{const e=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));if(text!=null)e.textContent=text;return e;};
  const button=(text,fn)=>{const b=el("button",text,"secondary");b.type="button";b.addEventListener("click",fn);return b;};
  const pct=v=>Number.isFinite(v)?`${(100*v).toPrecision(5)}%`:"—";
  function at(points,cost){let lo=0,hi=points.length;while(lo<hi){const mid=(lo+hi)>>>1;if(points[mid].cost<=cost)lo=mid+1;else hi=mid;}return lo?points[lo-1].pfail:undefined;}
  function extent(values,lo,hi){for(const v of values){if(v<lo)lo=v;if(v>hi)hi=v;}return [lo,hi];}
  function aggregate(curves){
    if(!curves.length || curves.some(c=>!c.length))return [];
    const lo=Math.max(...curves.map(c=>c[0].cost)),hi=Math.min(...curves.map(c=>c.at(-1).cost));
    return [...new Set(curves.flatMap(c=>c.map(p=>p.cost)))].filter(c=>c>=lo&&c<=hi).sort((a,b)=>a-b).map(cost=>{
      const v=curves.map(c=>at(c,cost)),mean=v.reduce((a,b)=>a+b,0)/v.length;
      const sd=v.length>1?Math.sqrt(v.reduce((a,b)=>a+(b-mean)**2,0)/(v.length-1)):null;
      return {cost,pfail:mean,sd,n:v.length};
    });
  }
  function series(rows,mode,seed){
    const identity=r=>r.chart_key||r.estimator;
    const methods=[...new Set(rows.map(identity))];
    return methods.map((method,i)=>{
      const group=rows.filter(r=>identity(r)===method),selected=mode==="single"?group.filter(r=>String(r.seed)===String(seed)):group;
      const curves=selected.map(r=>r.convergence?.status==="saved"?r.convergence.points:[]);
      const points=mode==="single"?(curves[0]||[]):aggregate(curves);
      const missing=selected.filter((r,j)=>!curves[j]?.length).map(r=>r.seed);
      return {name:group[0].chart_label||group[0].estimator,key:method,color:colors[i%colors.length],points,n:selected.length,missing,
        partial:group.some(r=>!['complete','budget_stopped','stopped'].includes(r.status))};
    });
  }
  function download(blob,name){const a=el("a");a.href=URL.createObjectURL(blob);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
  function chart(rows,group,key){
    const seeds=[...new Set(rows.map(r=>r.seed))].sort((a,b)=>a-b);
    key=key||`${group.id}:${rows.map(r=>r.estimator+':'+r.seed).join(',')}`;
    if(!chartStates.has(key))chartStates.set(key,{mode:"single",seed:seeds[0],log:false,hidden:new Set(),range:null});
    const state=chartStates.get(key),root=el("section",null,"research-chart"),bar=el("div",null,"chart-toolbar");
    const mode=el("select"),seed=el("select"),scale=el("select");
    mode.setAttribute("aria-label","收敛展示方式");seed.setAttribute("aria-label","比较种子");scale.setAttribute("aria-label","纵轴刻度");
    for(const [v,t] of [["single","单种子"],["mean","全部种子均值"],["spread","跨种子波动"]]){const o=el("option",t);o.value=v;mode.append(o);}
    for(const v of seeds){const o=el("option",`种子 ${v}`);o.value=v;seed.append(o);}
    for(const [v,t] of [["linear","线性"],["log","对数"]]){const o=el("option",t);o.value=v;scale.append(o);}
    mode.value=state.mode;seed.value=String(state.seed);scale.value=state.log?"log":"linear";seed.disabled=state.mode!=="single";
    const legend=el("div",null,"chart-legend"),host=el("div",null,"chart-host"),tooltip=el("div",null,"chart-tooltip"),note=el("p",null,"hint");tooltip.hidden=true;
    let currentSvg;
    async function exportImage(kind){
      if(!currentSvg)return;
      const copy=currentSvg.cloneNode(true);copy.querySelectorAll('[data-transient]').forEach(n=>n.remove());
      const text=new XMLSerializer().serializeToString(copy),blob=new Blob([text],{type:"image/svg+xml;charset=utf-8"});
      if(kind==="svg"){download(blob,'OpenYield-convergence.svg');return;}
      const b=png; b.disabled=true;
      try{const url=URL.createObjectURL(blob),image=new Image();
        try{await new Promise((resolve,reject)=>{image.onload=resolve;image.onerror=()=>reject(new Error('SVG转PNG失败'));image.src=url;});
          const canvas=document.createElement('canvas');canvas.width=3200;canvas.height=Math.round(3200*Number(copy.viewBox.baseVal.height)/Number(copy.viewBox.baseVal.width));
          const ctx=canvas.getContext('2d');ctx.fillStyle='#ffffff';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.drawImage(image,0,0,canvas.width,canvas.height);
          const output=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));if(!output)throw new Error('PNG生成失败');download(output,'OpenYield-convergence-3200.png');
        }finally{URL.revokeObjectURL(url);}
      }catch(e){note.textContent=`导出失败：${e.message}`;}finally{b.disabled=false;}
    }
    const png=button("PNG · 3200px",()=>exportImage('png')),svgButton=button("SVG",()=>exportImage('svg'));
    bar.append(mode,seed,scale,button("放大",()=>zoom(.7)),button("重置视图",()=>{state.range=null;draw();}),png,svgButton);
    root.append(bar,legend,host,note);host.append(tooltip);
    let full=[0,1];
    function zoom(factor,anchor){const [l,h]=state.range||full,a=anchor??(l+h)/2;const span=Math.min(full[1]-full[0],Math.max((full[1]-full[0])/100,(h-l)*factor));
      const x=Math.min(full[1]-span,Math.max(full[0],a-span/2));state.range=[x,x+span];draw();}
    function draw(){
      const all=series(rows,state.mode,state.seed),visible=all.filter(s=>!state.hidden.has(s.key));
      legend.replaceChildren();all.forEach(s=>{const label=el("label",null,"legend-toggle"),check=el("input");check.type='checkbox';check.checked=!state.hidden.has(s.key);check.setAttribute('aria-label',`显示算法 ${s.name}`);
        check.addEventListener('change',()=>{check.checked?state.hidden.delete(s.key):state.hidden.add(s.key);draw();});label.style.setProperty('--series-color',s.color);label.append(check,el('span',s.name.toUpperCase()));legend.append(label);});
      const raw=all.flatMap(s=>s.points);full=extent(raw.map(p=>p.cost),0,1);
      const range=state.range||full,points=visible.flatMap(s=>s.points.filter(p=>p.cost>=range[0]&&p.cost<=range[1]));
      png.disabled=svgButton.disabled=!raw.length;
      if(!raw.length){host.querySelector('svg')?.remove();currentSvg=null;note.textContent='没有完整可用的保存曲线；缺失种子不会从均值中悄悄剔除。';return;}
      const ref=group.reference?.status==='available'?group.reference:null;
      const bands=state.mode==='spread';let ys=points.flatMap(p=>bands&&p.sd!=null?[p.pfail-p.sd,p.pfail+p.sd]:[p.pfail]);
      if(ref)ys.push(ref.estimate,...(ref.interval||[]));
      ys=ys.filter(v=>Number.isFinite(v)&&(!state.log||v>0));
      const [vmin,vmax]=extent(ys,state.log?1:0,.00001);
      const ymin=state.log?Math.floor(Math.log10(vmin)):vmin, ymax=state.log?Math.ceil(Math.log10(vmax))+0.1:vmax*1.08;
      const yvalue=v=>state.log?Math.log10(v):v,span=(ymax-ymin)||1;
      const W=Math.max(300,Math.min(1040,host.clientWidth||1040)),mobile=W<600,H=mobile?500:520,left=mobile?52:76,right=W-(mobile?16:64),top=mobile?160:85,bottom=mobile?390:410,pw=right-left,ph=bottom-top,ticks=mobile?3:5;
      const x=v=>left+(v-range[0])/(range[1]-range[0]||1)*pw,y=v=>bottom-(yvalue(v)-ymin)/span*ph;
      const svg=svgEl('svg',{viewBox:`0 0 ${W} ${H}`,xmlns:NS,role:'img','aria-label':'算法实际保存数据收敛图',style:'background:white;font-family:Segoe UI,Microsoft YaHei,sans-serif'});
      svg.append(svgEl('rect',{x:0,y:0,width:W,height:H,fill:'#fff'}),svgEl('text',{x:left,y:28,fill:'#20232b','font-size':mobile?15:18,'font-weight':600},'OpenYield · 算法收敛对照'));
      visible.forEach((s,i)=>{const xx=left+(mobile?i%2*(pw/2):i*175),yy=53+(mobile?Math.floor(i/2)*19:0);svg.append(svgEl('line',{x1:xx,x2:xx+18,y1:yy,y2:yy,stroke:s.color,'stroke-width':3}),svgEl('text',{x:xx+24,y:yy+5,fill:'#394153','font-size':12},s.name.toUpperCase()));});
      svg.append(svgEl('text',{x:left,y:mobile?125:77,fill:'#626977','font-size':11},state.mode==='single'?`单种子 ${state.seed}`:(mobile?(bands?'均值 ± 样本标准差':'全部种子均值'):`${bands?'跨种子均值±1样本标准差（非置信区间）':'全部种子均值'} · 共同成本区间`)));
      for(let i=0;i<=ticks;i++){
        const val=ymin+span*i/ticks,yy=bottom-i*ph/ticks;
        svg.append(svgEl('line',{x1:left,x2:right,y1:yy,y2:yy,stroke:'#e9ebf1'}),svgEl('text',{x:left-8,y:yy+4,'text-anchor':'end',fill:'#515b70','font-size':12},state.log?`${(100*10**val).toExponential(1)}`:Number((100*val).toPrecision(4)).toString()));
        const cost=range[0]+(range[1]-range[0])*i/ticks,xx=x(cost);svg.append(svgEl('text',{x:xx,y:bottom+24,'text-anchor':'middle',fill:'#515b70','font-size':12},Math.round(cost).toLocaleString()));
      }
      svg.append(svgEl('text',{x:(left+right)/2,y:bottom+53,'text-anchor':'middle',fill:'#394153','font-size':14},mobile?'累计总查询次数':'累计总参数查询次数（含初始化、复查与搜索）'),svgEl('text',{x:mobile?left:14,y:mobile?top-13:(top+bottom)/2,transform:mobile?'':`rotate(-90 14 ${(top+bottom)/2})`,'text-anchor':mobile?'start':'middle',fill:'#394153','font-size':mobile?12:14},'失效概率 / %'));
      const clipid='plot-'+Math.random().toString(36).slice(2),defs=svgEl('defs'),clip=svgEl('clipPath',{id:clipid});clip.append(svgEl('rect',{x:left,y:top,width:pw,height:ph}));defs.append(clip);svg.append(defs);const plot=svgEl('g',{'clip-path':`url(#${clipid})`});svg.append(plot);
      if(ref&&(!state.log||ref.estimate>0)){
        if(ref.interval&&(!state.log||ref.interval[0]>0))plot.append(svgEl('rect',{x:left,y:y(ref.interval[1]),width:pw,height:y(ref.interval[0])-y(ref.interval[1]),fill:'#e7e9f0',opacity:.7}));
        plot.append(svgEl('path',{d:`M${left} ${y(ref.estimate)} H${right}`,stroke:'#555d70','stroke-dasharray':'6 4',fill:'none'}));
        svg.append(svgEl('text',{x:left,y:H-25,fill:'#515b70','font-size':12},mobile?`MC参考 ${pct(ref.estimate)}`:`独立MC参考 ${pct(ref.estimate)}；阴影为其原区间`));
      }
      const path=(data,key='pfail')=>{let d='',started=false;for(const p of data){if(state.log&&p[key]<=0){started=false;continue;}d+=`${started?'H':'M'}${x(p.cost)}${started?' V':' '}${y(p[key])} `;started=true;}return d;};
      visible.forEach(s=>{
        if(bands&&s.points.length&&s.points.every(p=>p.sd!=null&&(!state.log||p.pfail-p.sd>0))){
          const a=s.points.map(p=>({...p,pfail:p.pfail+p.sd})),b=s.points.map(p=>({...p,pfail:p.pfail-p.sd})).reverse();
          plot.append(svgEl('path',{d:path(a)+' L'+x(b[0].cost)+' '+y(b[0].pfail)+' '+path(b).replace(/^M[^ ]+ [^ ]+ /,'')+' Z',fill:s.color,opacity:.1,stroke:'none'}));
        }
        plot.append(svgEl('path',{d:path(s.points),stroke:s.color,'stroke-width':2.2,fill:'none'}));
        if(s.points.length===1&&(!state.log||s.points[0].pfail>0))plot.append(svgEl('circle',{cx:x(s.points[0].cost),cy:y(s.points[0].pfail),r:3,fill:s.color}));
      });
      const cross=svgEl('line',{x1:0,x2:0,y1:top,y2:bottom,stroke:'#8a8ea0','stroke-dasharray':'3 3','data-transient':'true',visibility:'hidden'});svg.append(cross);
      let drag=null;
      svg.addEventListener('pointerdown',e=>{if(e.pointerType==='touch')return;drag={x:e.clientX,range:[...range]};svg.setPointerCapture(e.pointerId);});
      svg.addEventListener('pointerup',e=>{if(drag&&Math.abs(e.clientX-drag.x)>8){const rect=svg.getBoundingClientRect(),delta=(e.clientX-drag.x)/rect.width*W/pw*(drag.range[1]-drag.range[0]);const width=drag.range[1]-drag.range[0],start=Math.max(full[0],Math.min(full[1]-width,drag.range[0]-delta));state.range=[start,start+width];draw();}drag=null;});
      svg.addEventListener('pointermove',e=>{const rect=svg.getBoundingClientRect(),px=(e.clientX-rect.left)/rect.width*W;if(px<left||px>right)return;const cost=range[0]+(px-left)/pw*(range[1]-range[0]);cross.setAttribute('x1',px);cross.setAttribute('x2',px);cross.setAttribute('visibility','visible');tooltip.hidden=false;
        tooltip.textContent=`总查询 ${Math.round(cost).toLocaleString()}\n`+visible.map(s=>{const p=cost<=s.points.at(-1)?.cost?s.points.findLast(p=>p.cost<=cost):null;return `${s.name.toUpperCase()}  ${pct(p?.pfail)}${state.mode!=='single'?`  n=${s.n}`:''}`;}).join('\n');tooltip.style.left=`${Math.min(e.clientX-rect.left+14,Math.max(0,rect.width-225))}px`;tooltip.style.top='60px';});
      svg.addEventListener('pointerleave',()=>{tooltip.hidden=true;cross.setAttribute('visibility','hidden');});
      svg.addEventListener('wheel',e=>{e.preventDefault();const rect=svg.getBoundingClientRect(),ratio=(e.clientX-rect.left)/rect.width;zoom(e.deltaY<0?.8:1.25,range[0]+ratio*(range[1]-range[0]));},{passive:false});
      host.querySelector('svg')?.remove();host.prepend(svg);currentSvg=svg;
      const gaps=all.filter(s=>s.missing.length).map(s=>`${s.name}缺种子${s.missing.join(',')}`);
      note.textContent=(state.mode==='single'?'单种子实际保存轨迹。':'所有种子按前值阶梯对齐，仅显示共同成本区间，无外推。')+(all.some(s=>s.partial)?' 含未完整结束运行的保存前缀，终值统计仍以原表为准。':'')+(bands?'阴影=均值±1个样本标准差，不是置信区间。':'')+(state.log?'对数轴不绘非正值，不填造极小数。':'')+(gaps.length?' '+gaps.join('；'):'')+' 滚轮缩放，拖动平移；隐藏曲线不改变原表。';
    }
    mode.addEventListener('change',()=>{state.mode=mode.value;seed.disabled=state.mode!=='single';state.range=null;draw();});
    seed.addEventListener('change',()=>{state.seed=seed.value;draw();});scale.addEventListener('change',()=>{state.log=scale.value==='log';draw();});draw();if(typeof ResizeObserver!=='undefined'){let width=0;const ro=new ResizeObserver(entries=>{const w=Math.round(entries[0].contentRect.width);if(w!==width){width=w;draw();}if(!root.isConnected)ro.disconnect();});ro.observe(host);}return root;
  }
  // The server supplies the registered algorithms and their parameter schemas.
  const DEFAULTS = {}, SCHEMAS = {};
  function configureAlgorithms(catalog){for(const key of Object.keys(DEFAULTS))delete DEFAULTS[key];for(const a of catalog){DEFAULTS[a.id]=a.defaults;SCHEMAS[a.id]=a.parameters||{};}}
  const labels={batch_size:'求值批量',pilot_fraction:'目标工艺先导比例',center_blend:'中心偏移保留比例',target_fraction:'目标工艺混合比例',gaussian_std_scale:'高斯标准差 / σ',centers:'初始失效中心数',sphere_batch:'每层球面候选数',radii:'球面半径 / σ',gaussian_per_center:'每中心高斯条数',target_per_round:'每轮目标条数',cluster_starts:'聚类起点数',max_clusters:'最多簇数',per_cluster:'每簇保留上限',gaussian_per_round:'每轮高斯条数',formal_batch:'正式批量',search_batch:'搜索批量',search_relative_tolerance:'搜索相对容差',sphere_failure_fraction:'球面失效比例设置'};
  function parameters(container,config,change,duplicate){container.replaceChildren();for(const p of config.estimators){
    const d=el('details',null,'algorithm-editor'),summary=el('summary',`${p.algorithm.toUpperCase()} · ${p.configuration_name||p.id}`);d.append(summary);
    if(!p.parameters){d.append(el('p','历史配置保留原策略，查看或编辑高级JSON。','hint'));container.append(d);continue;}
    const grid=el('div',null,'fields'),nameLabel=el('label','配置名称'),name=el('input');name.value=p.configuration_name||p.id;name.maxLength=120;name.setAttribute('aria-label',`${p.id}配置名称`);nameLabel.append(name);grid.append(nameLabel);
    name.addEventListener('change',()=>change(p.id,'configuration_name',name.value));
    for(const [key,def] of Object.entries(DEFAULTS[p.algorithm]||p.parameters)){
      const spec=SCHEMAS[p.algorithm]?.[key]||{},label=el('label',labels[key]||spec.description||key),input=el(spec.enum?'select':'input');if(spec.enum)for(const value of spec.enum){const option=el('option',value);option.value=value;input.append(option);}input.title=[spec.description,spec.unit].filter(Boolean).join(' · ');if(!spec.enum)input.type=Array.isArray(def)||typeof def==='string'?'text':'number';if(spec.minimum!==undefined)input.min=spec.minimum;if(spec.maximum!==undefined)input.max=spec.maximum;if(input.type==='number')input.step=spec.type==='integer'?'1':'any';input.value=Array.isArray(p.parameters[key]??def)?JSON.stringify(p.parameters[key]??def):p.parameters[key]??def;
      input.setAttribute('aria-label',`${p.id}.${key}`);label.append(input);grid.append(label);
      input.addEventListener('change',()=>{try{const v=Array.isArray(def)?JSON.parse(input.value):typeof def==='string'?input.value:input.value.trim()===''?null:Number(input.value);if(v===null||(typeof def==='number'&&!Number.isFinite(v)))throw new Error('请输入有效数值');input.setCustomValidity('');change(p.id,key,v);}catch(e){input.setCustomValidity(e.message);input.reportValidity();}});
    }
    d.append(grid);
    if(duplicate){
      const btn=button("复制为候选",()=>duplicate(p.id));
      btn.classList.add("copy-profile");
      btn.setAttribute("aria-label","复制 "+p.id+" 为候选");
      d.append(btn);
    }
    container.append(d);
  }}
  function arrayDiagram({rows,cols,target,cell}){
    const [r,c]=target,nr=Math.min(rows,6),nc=Math.min(cols,6),rs=Math.max(0,Math.min(rows-nr,r-2)),cs=Math.max(0,Math.min(cols-nc,c-2)),H=130+nr*75;
    const svg=svgEl('svg',{viewBox:`0 0 560 ${H}`,role:'img','aria-label':`${rows}行${cols}列，目标单元[${r},${c}]，示意图非网表`});
    for(let j=0;j<nc;j++){const xx=100+j*350/nc,w=Math.min(72,260/nc);for(const dx of [0,18])svg.append(svgEl('line',{x1:xx+dx,y1:50,x2:xx+dx,y2:H-35,stroke:'#606373','stroke-width':1.5}));svg.append(svgEl('text',{x:xx+9,y:32,'text-anchor':'middle',fill:'#252936','font-size':nc>3?11:15},`BL/BLB${cs+j}`));}
    for(let i=0;i<nr;i++){const yy=80+i*75;svg.append(svgEl('line',{x1:60,x2:440,y1:yy,y2:yy,stroke:'#606373','stroke-width':1.5}),svgEl('text',{x:12,y:yy+4,fill:'#343948','font-size':14},`WL${rs+i}`));
      for(let j=0;j<nc;j++){const xx=100+j*350/nc,w=Math.min(72,260/nc),selected=rs+i===r&&cs+j===c;svg.append(svgEl('circle',{cx:xx,cy:yy,r:3,fill:'#606373'}),svgEl('rect',{x:xx+9,y:yy+8,width:w,height:42,rx:2,fill:selected?'#eeebff':'white',stroke:selected?'#594dfe':'#606373','stroke-width':selected?2:1.3}),svgEl('text',{x:xx+9+w/2,y:yy+34,'text-anchor':'middle',fill:'#252936','font-size':14},cell));if(selected){svg.append(svgEl('path',{d:`M${xx+w+20} ${yy+25} L470 ${yy-5}`,stroke:'#594dfe',fill:'none','stroke-width':1.5}),svgEl('text',{x:455,y:yy-14,'text-anchor':'middle',fill:'#594dfe','font-size':14},`目标[${r},${c}]`));}}
    }
    svg.append(svgEl('text',{x:280,y:H-8,'text-anchor':'middle',fill:'#626977','font-size':12},rows>6||cols>6?`显示行${rs}–${rs+nr-1}、列${cs}–${cs+nc-1}的窗口`:'行列编号从0开始'));return svg;
  }
  function preview(resolved){
    const get=id=>document.getElementById(id),panel=get('array-preview');if(!panel)return;
    const rows=Number(get('rows').value),cols=Number(get('cols').value),r=Number(get('target-row').value),c=Number(get('target-col').value);
    panel.replaceChildren(el('h3','SRAM阵列预览'),el('p',`${get('cell').value.toUpperCase()} · ${rows} × ${cols} · 目标 [${r},${c}]`,'hint'));
    const budget=get('budget-preview');
    budget.replaceChildren();
    const enabled=Object.keys(DEFAULTS).filter(n=>get('alg-'+n)?.checked);
    get('selection-count').textContent=enabled.length+' / '+Object.keys(DEFAULTS).length+' 已选';
    if(![rows,cols,r,c].every(Number.isInteger)||rows<1||cols<1||r<0||c<0||r>=rows||c>=cols){panel.append(el('p','目标位置或阵列尺寸无效，请校验配置。','notice'));return;}
    panel.append(arrayDiagram({rows,cols,target:[r,c],cell:get('cell').value.toUpperCase()}));
    if(budget){let cfg;try{cfg=resolved || JSON.parse(get('json').value);}catch{budget.textContent='JSON尚未解析';return;}
      const profiles=resolved ? cfg.estimators.length : enabled.reduce((n,a)=>n+Math.max(1,cfg.estimators.filter(p=>p.algorithm===a).length),0);
      const seeds=get('seeds').value.split(/[,，]/).map(x=>x.trim()), cap=Number(get('budget').value);
      let error;
      if(!profiles) error='请至少选择一种算法。';
      else if(!Number.isSafeInteger(cap)||cap<1) error='每方法每种子预算须为正整数。';
      else if(seeds.some(s=>!s||!Number.isSafeInteger(Number(s))||Number(s)<0)) error='请填写非负整数种子，用逗号分隔。';
      else if(new Set(seeds.map(Number)).size!==seeds.length) error='种子重复，请检查种子列表。';
      if(error){budget.append(el('h3','查询预算上限'),el('p',error,'feedback error'));return;}
      budget.replaceChildren(el('h3','查询预算上限'),el('p',`${cap.toLocaleString()} 每任务 × ${profiles} 配置 × ${seeds.length} 种子`,'hint'),el('strong',(cap*profiles*seeds.length).toLocaleString(),'budget-number'),el('p','初始化 · 复查 · 搜索 · 正式估计','budget-phases'),el('p','按实际阶段记账，数值重试另计；以校验计划为准。','hint'));
    }
  }
  function waveform(data,id){
    const root=el('section',null,'waveform-viewer'),bar=el('div',null,'chart-toolbar'),legend=el('div',null,'chart-legend'),host=el('div',null,'chart-host'),readout=el('p','移动指针查看当前节点电压。','wave-readout');
    const full=[data.time[0],data.time.at(-1)];let range=[...full],visible=new Set(data.signals.map((s,i)=>i)),svg;
    const fit=()=>{range=[...full];draw();};
    function zoom(){const mid=(range[0]+range[1])/2,span=(range[1]-range[0])/2;range=[mid-span/2,mid+span/2];draw();}
    async function save(kind){if(!svg)return;const copy=svg.cloneNode(true);copy.querySelectorAll('[data-transient]').forEach(x=>x.remove());const blob=new Blob([new XMLSerializer().serializeToString(copy)],{type:'image/svg+xml;charset=utf-8'});
      if(kind==='svg'){download(blob,`sample-${id}.svg`);return;}
      const url=URL.createObjectURL(blob),image=new Image();try{await new Promise((resolve,reject)=>{image.onload=resolve;image.onerror=reject;image.src=url;});const c=document.createElement('canvas');c.width=2400;c.height=Math.round(Number(svg.getAttribute('data-height'))*2400/1040);const ctx=c.getContext('2d');ctx.fillStyle='white';ctx.fillRect(0,0,c.width,c.height);ctx.drawImage(image,0,0,c.width,c.height);const output=await new Promise(resolve=>c.toBlob(resolve));if(!output)throw Error('PNG生成失败');download(output,`sample-${id}.png`);}catch(e){readout.textContent='波形图片导出失败，原始证据未改变。';}finally{URL.revokeObjectURL(url);}}
    bar.append(button('放大时间范围',zoom),button('完整范围',fit),button('PNG · 2400px',()=>save('png')),button('SVG',()=>save('svg')));
    data.signals.forEach((s,i)=>{const label=el('label',null,'legend-toggle'),check=el('input');check.type='checkbox';check.checked=true;label.style.setProperty('--series-color',colors[i%colors.length]);label.append(check,el('span',s.label));check.addEventListener('change',()=>{check.checked?visible.add(i):visible.delete(i);draw();});legend.append(label);});
    root.append(bar,legend,host,readout);
    function draw(){const signals=data.signals.map((s,i)=>({...s,index:i})).filter(s=>visible.has(s.index)),height=signals.length*140+50;
      svg=svgEl('svg',{viewBox:`0 0 1040 ${height}`,xmlns:NS,role:'img','aria-label':`样本${id}自己的波形段${data.segment+1}，${data.axis_label||'时间'}单位${data.time_unit}，电压V`,'data-height':height,style:'background:white;font-family:Segoe UI,Microsoft YaHei,sans-serif'});
      svg.append(svgEl('rect',{x:0,y:0,width:1040,height,fill:'white'}));
      const X=t=>200+(t-range[0])/(range[1]-range[0]||1)*800;
      signals.forEach((s,i)=>{const top=i*140+20,[lo,hi]=extent(s.values,0,1),Y=v=>top+88-(v-lo)/(hi-lo||1)*68;
        const nodeLabel=svgEl('text',{x:10,y:top+38,fill:'#646c7b','font-size':11},s.node.length>27?'…'+s.node.slice(-26):s.node);nodeLabel.append(svgEl('title',{},s.node));
        svg.append(svgEl('text',{x:10,y:top+15,fill:'#343948','font-size':14},s.label),nodeLabel,svgEl('text',{x:10,y:top+60,fill:'#646c7b','font-size':12},'电压 / V'));
        for(let k=0;k<=2;k++){const v=lo+(hi-lo)*k/2;svg.append(svgEl('line',{x1:200,x2:1000,y1:Y(v),y2:Y(v),stroke:'#ececf3'}),svgEl('text',{x:190,y:Y(v)+4,'text-anchor':'end',fill:'#626977','font-size':12},v.toFixed(2)));}
        // Include the preceding/following saved points so clipping preserves boundary segments.
        let first=data.time.findIndex(t=>t>=range[0]);first=Math.max(0,first-1);let last=data.time.findIndex(t=>t>range[1]);if(last<0)last=data.time.length-1;
        const clipid='wave-'+s.index+'-'+Math.random().toString(36).slice(2),defs=svgEl('defs'),clip=svgEl('clipPath',{id:clipid});clip.append(svgEl('rect',{x:200,y:top,width:800,height:100}));defs.append(clip);svg.append(defs);
        const points=data.time.slice(first,last+1).map((t,j)=>`${X(t)},${Y(s.values[first+j])}`).join(' ');
        svg.append(svgEl('polyline',{points,fill:'none',stroke:colors[s.index%colors.length],'stroke-width':1.8,'clip-path':`url(#${clipid})`}));
        for(let k=0;k<=4;k++){const t=range[0]+(range[1]-range[0])*k/4;svg.append(svgEl('text',{x:X(t),y:top+112,'text-anchor':'middle',fill:'#626977','font-size':12},Number(t.toPrecision(5))));}
      });svg.append(svgEl('text',{x:600,y:height-8,'text-anchor':'middle',fill:'#515969','font-size':13},`${data.axis_label||'时间'} / ${data.time_unit}`));
      const cursor=svgEl('line',{x1:200,x2:200,y1:15,y2:height-35,stroke:'#8b82b7','stroke-dasharray':'4 4',visibility:'hidden','data-transient':'true'});svg.append(cursor);
      svg.addEventListener('pointermove',e=>{const rect=svg.getBoundingClientRect(),px=(e.clientX-rect.left)/rect.width*1040;if(px<200||px>1000)return;const t=range[0]+(px-200)/800*(range[1]-range[0]);let j=0;while(j<data.time.length-1&&data.time[j+1]<=t)j++;cursor.setAttribute('x1',X(data.time[j]));cursor.setAttribute('x2',X(data.time[j]));cursor.setAttribute('visibility','visible');readout.textContent=`保存点 ${data.time[j]} ${data.time_unit} · `+signals.map(s=>`${s.label} ${Number(s.values[j]).toPrecision(5)} V`).join(' · ');});
      svg.addEventListener('pointerleave',()=>cursor.setAttribute('visibility','hidden'));host.replaceChildren(svg);
    }draw();return root;
  }
  function mount(){preview();}
  return {chart,aggregate,series,extent,parameters,preview,mount,waveform,arrayDiagram,configureAlgorithms,defaults:DEFAULTS};
})();
