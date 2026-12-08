# 真实MC建库与SNM预测后端：准备结果

已确认可复用12,660条真实目标MC，需新增87,340条。尚未启动新Xyce、上传采集包或训练真实预测模型。旧初始化分布实验不恢复。

## 数据与资源

| 内容 | 已核实结果／冻结方案 |
|---|---|
| 旧1万次MC | 10,000条，1422失效 |
| 旧100条试跑 | 100条，17失效；条件与1万MC一致 |
| 十组同预算MC | 10×256＝2560条，409失效 |
| 可复用合计 | 12,660个不同输入；全部实际参数表与samples.npy逐项相同，原SNM与测量表相同；无重复、冲突或缺测量；最终求解原生退出均0，完成行数字段未知仍留空 |
| 不混入目标MC | 旧MNIS/AIS/ACS/HSCS等偏置抽样；不同电路、读实验、重复传输副本 |
| 新增 | 87,340条，683批；682×128＋44 |
| 原始工况 | 1×1 6T，[0,0] Hold SNM，TT/1V/27℃，完整模式、分布式RC、18维独立5%波动，u0正截断，门限327.65mV |
| 随机生成 | 固定种子2026120801，按128条批次调用原IndependentProcess.sample，先完整冻结实际输入数组，恢复只读数组不重抽 |
| 采集并发 | 1个CPU求解进程，线程上限1，nice 10，不用GPU |
| 求解上限 | 初次87,340行；含DC数值重试174,680行，最多1366个Xyce求解进程；版本查询上限1（当前准备未调用） |
| 数值重试 | 仅DC Operating Point Failed触发同参数一次重试，加入.OPTIONS NONLIN SEARCHMETHOD=2；Hold DC没有瞬态步长重试 |
| 时间 | 预计4～8小时；每批180秒＋10秒终止宽限；整轮12小时＋60秒终止宽限，单批同时服从整轮剩余时间 |
| 空间 | 实测外推新原始文件8.04GiB，不画PNG；原件＋已核对压缩包正常预计11～16GiB；输出停止阈值32GiB，启动空闲至少44GiB，运行保留10GiB；监控停止阈值不是文件系统硬配额 |
| 实时资源 | 服务器2026-12-08核对空闲65,800,155,136字节＝61.28GiB，内存可用约363GiB；可见192逻辑CPU但负载约296，不据此增加并发；本地D盘约77.18GiB空闲 |

旧数据的电路配置、18参数顺序、模型、求解器、驱动、时序、RC及源码身份均一致。原源码7eaf30f，模型SHA为40fbaa38…cc0，求解器13971579…e0e。新程序来源单独冻结，绝不改写旧数据的源码身份。

旧1万条每条的求解进程平均约0.161秒；合并12660条约0.157秒。仅求解外推约3.81小时，4～8小时预测另计Python、写盘、压缩、共享负载；不是承诺。原始曲线与网表保留，不删除旧材料。

## 数据划分与保存

名单已固定为70000训练、10000验证、20000最终测试，seed=2026120802。旧12660条全部放训练，新数据补57340训练＋10000验证＋20000测试。相同输入按18维实际float64内容哈希分组；重复、复测、重试不能跨集合。新计划87340条没有与旧输入或彼此重复。

因此原1422/10000＝14.22%继续作为历史电路参考，但进入训练后不再称为独立模型验收。最终新20000条真实测试提供独立电路比较及区间；全部100000条的失效比例仅作该批真实MC描述。固定模型另用独立seed2026120803的百万MC作为算法误差参考，不调用Xyce。

`frozen_plan/`保存配置、实际输入、split名单及哈希；`collection/batches/xxxxx/`保存逐批状态、逐点记录、完整raw目录、压缩包及逐文件内容清单；紧凑数据使用参数/SNM数组、split CSV、逐点JSONL。原标签、输入、原生测量、曲线、网表、重试及日志全部保留。未知状态留空，不把错误写成SNM=0。

终止或异常保留所有计划槽位。完成或已启动批次不会自动重跑；未启动批次安全接续。中断中的批次标明需要检查，不擅自补跑。未完成数据集不能直接跳过缺行训练。

## 两个模型与验收

只比较HistGradientBoosting和小型MLP(64,32)。训练种子0/1/2，每类一组固定设置；验证集平均MAE选模型家族，固定seed0发布，不挑最好训练种子。MLP缩放仅从训练集学习。预测输入连续18维物理参数，输出SNM；没有最近样本替代或输入裁剪。

先冻结验收标准，再读取最终测试：目标是初轮区分约2个百分点的算法误差，把模型失效比例偏差95%区间控制在±0.5个百分点内；MAE≤0.5mV、P95≤1.5mV、P99≤3mV；漏报失效比例上95%界≤2%、误报失效上95%界≤0.5%；标签不一致比例上界≤0.75%；训练种子在验证集上的预测失效比例极差≤0.25个百分点。±1mV和±5mV门限邻域另报所有翻转。这些是本阶段发布准则，不是Xyce或电路精度声明。

程序同时输出错误分位数、最差点、漏报/误报、真实和预测比例、配对差值区间。总体准确率或R²不作为发布依据。若未达标，保留失败结果，不临时放宽阈值。门限来自原实验，预测学习的是原生产SNM定义，不更改独立几何定义或原标签。

第七项区域验收仍是明确缺口：已定位旧40次IS运行的10240条真实记录（初始化160、复测40、搜索50、正式9990，含重复需分组）。它们可先检验保存位置；不能代替新恢复的MNIS概率校准、球面和锥域搜索的覆盖。计划用2801～2806作区域开发检查，保留2807～2810作区域验收，并核对与训练参数是否重叠。按阶段比较真实样本和探索查询的位置范围与实际误差；缺少适当区域记录时，正式模型发布闸门保持未通过，集中提出最小真实补证，不靠模型置信度放行。

## 四算法预测配置

已生成`algorithm_queries.json`：MNIS/AIS/ACS/HSCS，各2026112801～2804，10000总参数查询，16项上限160000。初始化、搜索、复测与正式估计同收费；批量N行算N，不启缓存。目标密度为零的形式样本仍计算法预算，实际模型计算另计。预测结果明确标source=prediction、模型哈希和Xyce次数0。

采用现有13656ed/92ded77来源说明下的paper_settings实现，保留各自流程，不宣称严格会议原文复现。MNIS32偏移×100校准＋1复测，正常可留6784正式样本，总9985；AIS/ACS每球128，半径1至8，32失效点与32复测，正式每轮32；HSCS相同球面上限，按簇锥域搜索、中心复测、正式64，保留论文中的10%真实目标成分。HSCS最保守1920初始化、至多44簇×100搜索＋44复测，仍有正式预算；找不到候选或异常时如实无估计。没有给MNIS/AIS/ACS新增目标混合，也没有恢复读辅助写。

四面板图的横轴是包含所有阶段的查询数；同种子同色，保留0、跃升、无估计及超过1的原估计。模型MC与真实电路MC参考分别画，误差分别统计。汇总均值只在有真实共同记录的成本区间计算，不把缺估计填零。

## 程序与命令

现有项目：`/home/shammy/projects/OpenYield-fusion`。模块：`yield_estimation.evaluation.surrogate`。所有采集命令目前是准备状态，尚未执行。

Windows PowerShell（脚本在同目录，上传/预检不启动采集）：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "D:\onedrive\文档\ChatGPT\Openyield\.sample_review\snm_surrogate_20261208\MC建库操作.ps1" -Action Preflight
```

资源确认后才使用`-Action Start -ApprovalSha <本次服务器预检SHA>`。`Status`看进度；`Stop`停止本次控制器；中断后在核对状态下再次Start只接续未启动批次；`Download`打包、显示传输进度并核对SHA。当前没有Start授权。

WSL Bash（将DATA、DEV、MODEL、RUNS替换为本次材料目录）：

```bash
cd /home/shammy/projects/OpenYield-fusion
python -m unittest discover -s tests -p test_surrogate_preparation.py -v
python -m yield_estimation.evaluation.surrogate.dataset assemble --plan PLAN --collection COLLECTION --output DATA
python -m yield_estimation.evaluation.surrogate.model train --data DATA --policy POLICY --output DEV
python -m yield_estimation.evaluation.surrogate.analysis audit --artifact DEV/tree_0.joblib --regions REGIONS.npz --region-manifest REGIONS.json --data DATA --policy POLICY --output region_audit.json
python -m yield_estimation.evaluation.surrogate.model accept --data DATA --development DEV --policy POLICY --query-audit region_audit.json --output ACCEPT
python -m yield_estimation.evaluation.surrogate.predict freeze --artifact DEV/SELECTED.joblib --acceptance ACCEPT/acceptance.json --policy POLICY --output MODEL
python -m yield_estimation.evaluation.surrogate.predict reference --model MODEL --output model_reference.json
python -m yield_estimation.evaluation.surrogate.predict run --model MODEL --config algorithm_queries.json --output RUNS
python -m yield_estimation.evaluation.surrogate.analysis summarize --runs RUNS --model-reference model_reference.json --real-reference real_reference.json --config algorithm_queries.json --output ANALYSIS
```

训练后按development.json的selected选择实际模型文件，不固定使用tree。区域NPZ必须有parameters、snm_v、algorithm、phase；其来源JSON需有NPZ哈希、真实源文件哈希和开发/独立用途，不把预测值填成真实值。

## 已执行与未执行

实际完成：旧12660条输入/测量/标签/来源核对；新输入及split冻结；服务器只读资源与进程检查；新增软件与合成训练检查。没有重新做22800条几何核验，没有新真实Xyce，没有真实模型训练，没有模型通过验收或16项正式成绩。采集运行器与后台操作在本轮只做软件检查，不能冒称已在服务器完成真实采集闭环。

补充离线衔接检查：旧100条试跑首批4条曲线经新采集器和生产SNM解析回放，实际输入及SNM与原值一致。未启动求解器、未生成PNG。刻意没有新求解尝试记录，结果保留原标签及原SNM，标记measurement_error，训练可用值留空，不编造退出码或求解次数。这4条是旧材料重复软件回放，不是新增真实样本。
