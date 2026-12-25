"""All five formats use the same full-precision comparison, including excluded cases."""
import csv
import io
import json
import math
from html import escape
from pathlib import Path

FORMATS = {'html':'text/html', 'csv':'text/csv', 'json':'application/json',
           'md':'text/markdown', 'svg':'image/svg+xml'}


def dump(x):
    return json.dumps(x, indent=2, ensure_ascii=False, allow_nan=False)


def esc(x):
    return escape(str(x), quote=True)


def fmt(x, n=3, suffix='', signed=False):
    if x is None:
        return '未记录'
    spec = ('+' if signed else '') + ('.3e' if x and abs(x)<.5*10**(-n) else ',.'+str(n)+'f')
    return format(x,spec)+suffix


def pct(x, n=6):
    return fmt(x*100,n,'%')


def primary(r):
    if r['comparison']['primary']=='relative_pct':
        return '平均绝对相对误差','mre_pct','%'
    return '平均绝对误差','mae_pp',' 个百分点'


def gain(x, n=3):
    return fmt(x,n,'',True)


def chart(r):
    pairs = r['comparison']['pairs']
    width,height = 880,282
    dx = (width-84)/len(pairs)
    limit = max([abs(p['gain']) for p in pairs] + [1e-13])
    mid = 136
    caption = '逐种子误差改善量（百分点）'
    buf = [f'<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{caption}" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
           '<rect width="100%" height="100%" fill="#fff"/>',
           '<g font-family="Segoe UI,Microsoft YaHei,sans-serif" fill="#465169" font-size="13">',
           f'<text x="10" y="19" font-weight="bold">{esc(r["title"])} · {caption}</text>',
           '<text x="870" y="19" text-anchor="end">上方为改善，下方为退化</text>']
    for v in (1,.5,0,-.5,-1):
        y = mid-v*96
        buf += [f'<path d="M70 {y}H869" stroke="{"#c1c6d8" if v==0 else "#e9eaf1"}"/>',
                f'<text x="63" y="{y+4}" text-anchor="end">{fmt(limit*v,2) if v else "0"}</text>']
    for i, row in enumerate(pairs):
        v = row['gain']
        x = 70+(i+.5)*dx
        size = max(1,96*abs(v)/limit)
        y = mid-size if v>=0 else mid
        color = {'improved':'#098366','worse':'#c15735','tie':'#afb2bd'}[row['outcome']]
        title = f"种子 {row['seed']} · {gain(v,6)} 个百分点"
        buf += [f'<a href="#seed-{row["seed"]}"><title>{title}</title>',
                f'<rect x="{x-dx*.48:.2f}" y="34" width="{dx*.96:.2f}" height="222" fill="transparent" pointer-events="all"/>',
                f'<rect x="{x-dx*.31:.2f}" y="{y:.2f}" width="{dx*.62:.2f}" height="{size:.2f}" rx="2" fill="{color}"/>',
                f'<text x="{x:.2f}" y="251" text-anchor="middle" fill="{color}">{row["index"]:02d}</text></a>']
    buf += [f'<text x="70" y="276" font-size="12">按计划种子顺序 · {r["baseline_label"]} 误差减去 {r["candidate_label"]} 误差</text>',
            f'<text x="869" y="276" text-anchor="end" font-size="12">{esc(r["dataset"])} · v{esc(r["analyzer"])}</text>',
            '</g></svg>']
    return ''.join(buf)


def table(headers, rows):
    return ('<div class="oy-scroll"><table><thead><tr>'+
            ''.join(f'<th scope="col">{esc(x)}</th>' for x in headers)+'</tr></thead><tbody>'+
            ''.join('<tr>'+''.join(f'<td>{c}</td>' for c in row)+'</tr>' for row in rows)+
            '</tbody></table></div>')


def pair_csv(r):
    buf = io.StringIO(newline='')
    writer=csv.writer(buf)
    writer.writerow(['dataset','analyzer','study','group','baseline','candidate','primary','gain_unit',
                     'reference_probability','budget_cap','planned_pairs','valid_pairs','index','seed',
                     'baseline_probability','candidate_probability','baseline_error','candidate_error',
                     'gain_old_minus_new','outcome','mean_gain_without_pair','baseline_queries','candidate_queries',
                     'baseline_formal','candidate_formal','baseline_seconds','candidate_seconds','baseline_locator',
                     'candidate_locator','pairing_locator'])
    c=r['comparison']
    for row in c['pairs']:
        a,b=row['baseline'],row['candidate']
        writer.writerow([r['dataset'],r['analyzer'],r['kind'],r['group'],r['baseline'],r['candidate'],
                         c['primary'],c['unit'],r['p'],r['conditions']['budget'],c['planned'],c['valid'],
                         row['index'],row['seed'],a['estimate'],b['estimate'],a[c['primary']],b[c['primary']],
                         row['gain'],row['outcome'],row['without'],a['queries'],b['queries'],a['formal'],b['formal'],
                         a.get('seconds'),b.get('seconds'),a['locator'],b['locator'],a.get('pairing',{}).get('locator')])
    return '\ufeff'+buf.getvalue()


def prose(r):
    c = r['comparison']
    label,key,unit = primary(r)
    a,b = (fmt(c[k][key],3,unit) for k in ('baseline','candidate'))
    q = r['costs']
    delta = q['query_change']
    scope = ('固定 v3 预测模型' if r['kind']=='efial' else '已知答案数学题')
    text = (f'{label}从 {a} 变为 {b}。{c["valid"]} 对记录中，'
            f'{c["improved"]} 对改善，{c["tied"]} 对持平，{c["worse"]} 对变差。')
    cost = (f'两版每轮最多查询 {r["conditions"]["budget"]:,} 次，各自累计实际查询 {q["baseline"]["queries"]:,} 次。'
            if not delta else f'每轮查询上限为 {r["conditions"]["budget"]:,} 次，候选在全部配对中合计'
            f'{"多用" if delta>0 else "少用"} {abs(delta):,} 次查询。')
    if r['sensitivity']:
        a1,b1 = r['sensitivity']['bounds']
        stability = (f'在模型 MC 的 95% 参考区间 {pct(a1)} 至 {pct(b1)} 内，'
                     +('两版的误差顺序发生翻转。' if r['sensitivity']['reverses'] else '两版的平均绝对误差顺序没有翻转。'))
    elif c['influential']:
        row = next(p for p in c['pairs'] if p['flips'])
        stability = (f'第 {row["index"]:02d} 组的误差改善量为 {gain(row["gain"])} 个百分点。'
                     f'临时排除这一组，平均改善量会从 {gain(c["mean_gain"])} 变为 {gain(row["without"])} 个百分点。'
                     '正式汇总保留了全部配对。')
    else:
        stability = '逐次临时去掉一对后，平均改善量没有变号。该检查仅反映这组种子对均值的影响。'
    return scope,text,cost,stability


def probe_panel(r):
    """Report the cost of abstention with each conditional decision error."""
    summaries=r['finite_reference']['summaries']
    rules={'point':'仅比较均值','majority':'均值与多数配对同向','interval':'参考区间全段同向'}
    entries=[]
    for result in summaries:
        for rule,values in result['policies'].items():
            def display(key):
                v=values[key]
                return pct(v,3) if v is not None else '不适用'
            entries.append([fmt(result['n'],0),rules[rule],display('coverage'),display('wrong'),
                            display('defer'),display('conditional_wrong'),display('point_wrong_at_equal_coverage'),
                            display('missed_better_candidate')])
    last=summaries[-1]
    one,full=(last['policies'][k] for k in ('point','interval'))
    correct=r['candidate_label'] if last['true_order']=='candidate' else r['baseline_label']
    text=(f'按解析答案评分，这批终值中 {correct} 的平均误差较小。假设只用 {last["n"]:,} 个独立样本估计参考，'
          f'单点比较选错的概率为 {pct(one["wrong"],2)}。要求整个参考区间都同向时，'
          f'选错的概率为 {pct(full["wrong"],2)}，作出选择的概率为 {pct(full["coverage"],2)}。')
    rows=table(['参考样本数','判断规则','作出选择','选错','暂缓','已选中的错选率','同覆盖率单点错选','错过较优候选'],entries)
    return ('''<section class="oy-box" id="finite-reference"><div class="oy-kicker">探索实验 · 有限参考</div>
<h3>如果参考也来自有限次抽样，会选错多少次？</h3>'''
            f'<p>{text}</p><p class="sub">本实验固定已有终值，按二项分布枚举参考失效数。'
            '这里仅改变参考样本量，研究对象仍是同一组配对记录。</p>'+rows+
            '''<details><summary>怎样理解错选和暂缓？</summary>
<p>原方案与候选使用同一个参考。单点规则按平均绝对误差选择。多数规则另要求超过半数种子的差值同向。区间规则要求 Wilson 95% 区间内每个参考都严格支持同一选择。并列时暂缓。</p>
<p>“选错”用全部可能情形作分母。“已选中的错选率”只在作出选择时计算。表中同覆盖率基准按比例随机保留单点判断，再计算总体错选概率。候选按解析答案较优时，“错过”包括暂缓和误选原方案。</p>
<p>三个参考规模均为假设，不增加模型查询或电路求解。95% 区间描述参考概率的不确定性。表中的错选概率来自二项分布加权，不按区间长度计算。</p></details></section>''')


def fragments(r):
    c = r['comparison']
    label,key,unit = primary(r)
    metric = c['primary']
    model = r['kind']=='efial'
    q = r['costs']
    policy = r['recommendation']
    scope,text,cost,stability = prose(r)
    cond = r['conditions']
    task = (f'1×1 6T SRAM · 保持裕量 < {cond["threshold"]:.12g} mV · {esc(cond["corner"])} · '
            f'{cond["vdd"]} V · {cond["temperature_c"]} ℃' if model else '六个标准正态数之和除以 √6，按选定尾部判失效')
    ref = ('百万次模型抽样参考' if model else '数学题理论概率') + ' '+pct(r['p'],4)
    suffix = '%' if model else ''
    kpis = [(label if model else label+'（百分点）',fmt(c['baseline'][key],3,suffix)+' → '+fmt(c['candidate'][key],3,suffix)),
            ('改善配对',f'{c["improved"]} / {c["planned"]}'),('平均改善量（百分点）',gain(c['mean_gain']))]
    out = ['<article class="oy-report">',
           f'<header class="oy-hero"><div class="oy-kicker">{scope} · 读取保存记录</div>',
           f'<h2>{esc(r["title"])}　{policy["label"]}</h2><p>{task} · {ref}</p>',
           '<div class="oy-kpis">'+''.join(f'<div><small>{k}</small><b>{v}</b></div>' for k,v in kpis)+'</div>',
           f'<p>{text}{cost}</p><p>{esc(r["description"])}</p></header>',
           '<section class="oy-box"><h3>哪些轮次支持改动？</h3>',
           '<p class="sub">改善量为原方案误差减去候选误差。零线上方为改善，零线下方为退化。点击柱子或种子编号查看原始记录。</p>',
           '<figure class="oy-plot">'+chart(r)+'</figure>',
           f'<p class="oy-note">{stability}</p>']
    boot=c['bootstrap']
    if boot:
        a,b = boot['interval']
        out.append(f'<p>改善量中位数为 {gain(c["median_gain"])} 个百分点。按种子整对重抽 {boot["replicates"]:,} 次，'
                   f'平均改善量的探索性 95% 区间为 [{gain(a)}, {gain(b)}] 个百分点。参考值固定，计算种子为 {boot["seed"]}。</p>')
    for p in c['pairs']:
        if p['flips'] or p['seed']==c['worst_seed']:
            out.append(f'<p><a href="#seed-{p["seed"]}">第 {p["index"]:02d} 组 · 种子 {p["seed"]}</a>　'
                       +('单独去掉这一对，平均改善量会变号。' if p['flips'] else '该组改善量最小。')+'</p>')
    out += ['</section><section class="oy-box"><h3>可比条件与实际成本</h3>', f'<p>{esc(r["basis"])}</p>']
    rows = []
    for name in ('baseline','candidate'):
        x,y=c[name],q[name]
        rows.append([esc(r[name+'_label']),fmt(x['mean']*100,6,'%'),fmt(x['mae_pp'],6),fmt(x['mre_pct'],4,'%'),
                     fmt(x['bias_pp'],6),fmt(x['sd_pp'],6),f'{y["min"]:,}–{y["max"]:,}',fmt(y['formal_mean'],1),
                     fmt(y['seconds'],2)])
    out.append(table(['配置','平均估计','绝对误差 / 百分点','相对误差','有向偏差 / 百分点','样本标准差 / 百分点',
                      '每轮查询范围','平均正式样本','记录秒数之和'],rows))
    out.append(f'<p class="sub">{q["limits"]} 原件未分列求解尝试或训练时间。</p>')
    if r['stages']:
        out.append(table(['查询检查点','估计阶段','旧版平均相对误差','累计版平均相对误差','可用配对'],
                         [[f'{p["cost"]:,}',p['phase'],fmt(p['bounded256']['mre_pct'],3,'%'),
                           fmt(p['cumulative']['mre_pct'],3,'%'),str(p['bounded256']['n'])] for p in r['stages']]))
        out.append('<p>各轮最大单样本贡献份额的最高值从 '+fmt(q['baseline']['max_share_pct'],4,'%')+
                   ' 变为 '+fmt(q['candidate']['max_share_pct'],4,'%')+'。该比例描述单点对估计的影响。</p>')
        out.append('<p class="sub">'+esc(r['reference']['threshold_origin'])+'。三档共享部分输入，不能视作三项独立验证。</p>')
    else:
        out.append('<p>按正常规律抽取的样本平均贡献份额从 '+fmt(q['baseline']['target_share_pct'],2,'%')+
                   ' 变为 '+fmt(q['candidate']['target_share_pct'],2,'%')+'。各轮实际查询可能低于上限，因为剩余额度放不下完整的一批。</p>')
    out += ['</section><section class="oy-box"><h3>证据与下一步</h3>',
            f'<p>{esc(r["status"])}</p><p>{esc(r["caveat"])}</p><p>{policy["next_step"]}{policy["scope"]}</p>',
            '<details><summary>核对参数、版本、参考和计费协议</summary><pre>'+
            esc(dump({k:r[k] for k in ('variants','conditions','reference','verification','costs','stages')}))+'</pre></details>']
    if r['sensitivity']:
        s=r['sensitivity']
        out.append('<details><summary>参考区间内全部转折点与误差</summary><p class="sub">在每个估计值、参考值和区间端点重新评分，并在线性区间内求出交点。表中差值为候选绝对误差减去原方案绝对误差。</p>'+
                   table(['参考概率','原方案平均相对误差','候选平均相对误差','差值 / 百分点'],
                         [[pct(v['reference']),fmt(v['baseline']['mre_pct'],5,'%'),fmt(v['candidate']['mre_pct'],5,'%'),gain(v['difference_pp'],7)]
                          for v in s['knots']])+'</details>')
    if 'finite_reference' in r:
        out.extend(['</section>',probe_panel(r),'<section class="oy-box"><h3>逐种子复查</h3>'])
    else:
        out.append('</section><section class="oy-box"><h3>逐种子复查</h3>')
    out += [
            '<p class="sub">各轮先取估计与参考之差的绝对值'+('，再除以参考并乘 100，单位为 %。' if model else '，再乘 100，单位为百分点。')+
            '最后一列仅用于检查单个种子的影响。</p>']
    rows=[]
    for p in c['pairs']:
        a,b=p['baseline'],p['candidate']
        color='gain' if p['gain']>0 else 'loss' if p['gain']<0 else ''
        rows.append([f'<a href="#seed-{p["seed"]}">{p["index"]:02d} · {p["seed"]}</a>',
                     pct(a['estimate']),pct(b['estimate']),fmt(a[metric],5),fmt(b[metric],5),
                     f'<b class="{color}">{gain(p["gain"],5)}</b>',gain(p['without'],5)])
    out.append(table(['编号 · 种子','原估计','候选估计','原误差','候选误差','改善 / 百分点','去掉本对后的平均改善'],rows))
    for p in c['pairs']:
        a,b=p['baseline'],p['candidate']
        out.append(f'<details class="oy-pair" id="seed-{p["seed"]}"><summary>第 {p["index"]:02d} 组 · {p["seed"]}　'
                   f'{gain(p["gain"],5)} 个百分点</summary><p>原方案与候选的查询数分别为 {a["queries"]:,}、{b["queries"]:,}。'
                   f'改善量为 {fmt(a[metric],7)} − {fmt(b[metric],7)} = {gain(p["gain"],7)} 个百分点（显示值已舍入）。</p>'
                   f'<p class="sub">{esc(a["locator"])}<br>{esc(b["locator"])}</p><pre>{esc(dump(p))}</pre></details>')
    out += ['</section><footer class="oy-source"><details><summary>来源清单与文件标记</summary><pre>'+
            esc(dump({k:r[k] for k in ('dataset','source_commit','analyzer','generated_utc','sources','digest_rule','units','calls')}))+'</pre></details>',
            f'<p class="sub">数据 {r["dataset"]} · 分析器 {r["analyzer"]} · {r["generated_utc"]}</p></footer></article>']
    return ''.join(out)


def markdown(r):
    scope,text,cost,stability=prose(r)
    c=r['comparison']
    parts=['# '+r['title']+' · '+r['recommendation']['label'],scope+' · 参考 '+pct(r['p']),r['description'],
           text,cost,stability,r['basis'],r['caveat'],r['status'],r['recommendation']['next_step'],
           '## 逐种子结果', '原方案误差减去候选误差为改善量，单位为百分点。',
           '| 种子 | 原估计 | 候选估计 | 改善量 | 原始位置 |\n|---|---:|---:|---:|---|\n'+'\n'.join(
               f'| {x["seed"]} | {pct(x["baseline"]["estimate"])} | {pct(x["candidate"]["estimate"])} | '
               f'{gain(x["gain"],6)} | {x["baseline"]["locator"]} · {x["candidate"]["locator"]} |' for x in c['pairs']),
           '## 分析来源',f'{r["dataset"]} · v{r["analyzer"]} · {r["generated_utc"]}',
           '~~~json\n'+dump(dict(conditions=r['conditions'],variants=r['variants'],sources=r['sources']))+'\n~~~']
    return '\n\n'.join(parts)+'\n'


def render(r, format_name):
    if format_name=='json':return dump(r)+'\n'
    if format_name=='csv':return pair_csv(r)
    if format_name=='svg':return chart(r)
    if format_name=='md':return markdown(r)
    if format_name!='html':raise ValueError('未登记的导出格式')
    css=Path(__file__).with_name('report.css').read_text(encoding='utf8')
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>'+esc(r['title'])+' · 改动前后</title><style>body{max-width:1100px;margin:24px auto;padding:0 14px}'+css+
            '</style><body>'+fragments(r)+
            """<script>function locate(){const t=document.getElementById(location.hash.slice(1));
if(t?.matches('details.oy-pair')){t.open=true;t.scrollIntoView()}}window.addEventListener('hashchange',locate);
document.addEventListener('click',e=>{const a=e.target.closest('a');if(a?.getAttribute('href')===location.hash)setTimeout(locate,0)});locate();</script></body></html>""")
