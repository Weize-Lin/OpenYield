# 五算法的方法与实际代码

MC没有修改。四种IS增加明确文献依据的执行路径，通过现有实验入口调用；旧接口和历史实现保留。配置必须显式使用 `paper_settings`，不会把旧实验自动换成新算法。

下面每张表只讲一个算法。左边是方法步骤，右边是代码实际做的事。代码位置均相对仓库根目录。

## MC

| 环节 | 原方法思路 | 实际代码 |
|---|---|---|
| 输入 | 按研究对象的工艺分布直接抽样 | 原 `evaluation/run.py:IndependentProcess`；18个独立参数，u0正值截断 |
| 判断 | 每条样本按同一实验要求判定 | 原 `MeasurementRule`，Hold SNM小于327.65 mV为失效 |
| 估计 | 失效数除以完成的样本数 | 原 `model_lib/MC.py`，本轮不修改 |
| 历史身份 | 原数据保持原来源 | 不改一万点参考、旧摘要、标签或门限 |

## MNIS

依据：[Dolecek等，ICCAD 2008，第三节、式(4)–(6)、第325页脚注2](https://websrv.cecs.uci.edu/~papers/iccad08/PDFs/Papers/04B.2.pdf)。本文恢复正文的偏移校准路线；不是另加梯度算法。

| 环节 | 原方法思路 | 实际代码 |
|---|---|---|
| 参数尺度 | 按各参数标准差计算范数 | `MNIS._start_calibrated_paper` 使用 `z=(x-mu)/sigma`，不比较不同单位的裸参数 |
| 候选偏移 | 均匀产生偏移，再校准合理集合 | 默认32个偏移，每维±4 sigma。数量和范围是显式实验选择 |
| 偏移校准 | 偏移后的失效比例约为一半 | 每个偏移实际生成100条高斯试抽样；冻结接纳区间[0.4,0.6]。论文举例100次，没有规定这个数值区间 |
| 最小范数 | 在校准集合中最小化式(6) | 完整评估32个偏移后选 `argmin(sum(z*z))`；不声称找到连续空间的全局最优 |
| 复测 | 中心附近对应失效边界 | 平台另计1次中心复测，保存真实标签；均值本身通过也不改标签、不重选 |
| 正式分布 | 选定均值平移，保持协方差 | `GaussianProposal` 物理协方差为 `diag(sigma**2)`；不加目标混合 |
| 估计 | 用实际生成密度算f/g | 只用完成的正式批次；校准及复测不进分母 |
| 停止 | 原文有FOM及继续扩充偏移的机制 | 本平台固定总预算，不启用FOM提前收敛或轮流重启搜索；属于公开的预算协议差异 |

此前有限失效候选选点保留为显式 `search_rule="failed_candidates"`，对应第四节的候选路线及旧离线证据；不得称为执行了正文的概率校准。

## AIS

依据：[原作者肖石2020博士论文，第二章Algorithm 1及2.4.1重采样](https://escholarship.org/content/qt58f61961/qt58f61961_noSplash_5af6b5baafcfcae77097c91fc3fa01ea.pdf#page=25)。使用R-AIS；2018会议全文尚未取得，不写成已逐字复现会议版。

| 环节 | 原方法思路 | 实际代码 |
|---|---|---|
| 初始化 | 超球面逐层寻找初始失效集合 | `AIS._start_paper`，实际生成单位方向；半径逐层增加，收齐配置的N个失效点 |
| 提议 | N个等权高斯分量 | 每个中心一个核，方差随工艺尺度；不再固定所有物理参数为1e-5 |
| 每轮抽样 | 每个核生成一个新点 | `per_component=True`，批量必须等于N |
| 加权 | 用本轮混合密度计算贡献 | 记录本轮全部中心及f、g、标签，旧贡献不重复加入 |
| 更新 | 按归一化权重概率重采样 | `update_rng.choice(...,replace=True,p=...)`；不再按排序取前N个 |
| 无法更新 | 零贡献时归一化权重不存在 | 保存已有估计和停止原因；不填默认中心、重抽或冒称收敛 |

N和每球样本数由配置指定；作者实验给过N=128、每球1000，本模块通用默认N=32、每球128是公开的工程设置，并非作者实验值。没有实现作者另一个MH分支。

## ACS

依据：[同一作者博士论文，第三章Algorithm 3/4，第32–38页](https://escholarship.org/content/qt58f61961/qt58f61961_noSplash_5af6b5baafcfcae77097c91fc3fa01ea.pdf#page=46)及[作者ISPD会议报告](https://ispd.cc/slides/2019/25_PD_Adaptive.pdf)。按Algorithm 3明列的beta=fI实施；后文按fI/g叙述适应，与算法框不完全一致，保留这一来源差异。

| 环节 | 原方法思路 | 实际代码 |
|---|---|---|
| 初始化 | 球面预采样获取失效集合 | `ACS._start_paper`；不使用所有算法共用的盒式搜索 |
| 方向分组 | 单位方向、多起点、余弦距离 | `spherical_clusters` 实际执行5组起点并比较；不是只留一个未使用参数 |
| 核系数 | Algorithm 3写beta=fI | 在本轮失效点计算目标密度并归一化；与正式f/g权重分开 |
| 全局分布 | 各簇局部分布按簇质量混合 | 精确展开为扁平混合计算g，保留真实分簇和簇质量记录 |
| 更新 | Algorithm 3步骤3重新分组本轮新失效点 | 下一轮只用当前新批次；不把全部历史中心无限累积 |
| 估计 | 平均各轮正式贡献 | 旧样本贡献只计一次；当前批没有失效点时保留结果并停止 |

本轮曾写成累计旧中心，复查原算法框后已改正。修正前表现较好的结果没有当作修正后的成绩。会议全文未取得，不能断言已消除论文所有表述歧义。

## HSCS

依据：[Wu等，ISPD 2016，第3节、Algorithm 1/2、式(7)–(11)](https://scispace.com/pdf/hyperspherical-clustering-and-sampling-for-rare-event-1r8apbe816.pdf)。

| 环节 | 原方法思路 | 实际代码 |
|---|---|---|
| 初始化 | 逐层球面预采样 | `HSCS._start_paper`，同时保留内外层失效点；本例按原任务失效门限，不把要求换成1%分位线 |
| 方向分组 | 加权单位方向k-means、多起点 | 实际归一化、按目标密度加权，并执行5组起点 |
| 二分上界 | 当前簇的最小失效半径 | 每簇独立取成员最小半径；不用全体样本的共同最小值 |
| 径向搜索 | 在该簇锥域、固定半径上试样本 | `cone_directions` 生成球面帽；半径正确、夹角受限；每次20条 |
| 最终中心 | 单位方向乘搜索半径 | 使用搜索上侧半径近似；另计复测并保留通过或失效标签 |
| 正式分布 | 原分布与多中心分布混合 | alpha=0.1保留实际正u0目标；其余为工艺尺度高斯核。簇质量作为beta，是本实现的显式选择 |
| 密度 | 用整个混合分布作分母 | `GaussianProposal.log_pdf` 同时计算目标和全部核，f/g不超过1/alpha |
| 操作 | 搜索针对用户要求的操作 | 不恢复读测评辅助写；独立写仍可使用 |

正u0目标不同于论文完整高斯；本实现保留真实目标成分，平移核使用完整高斯，目标外点为零贡献。这项适配、固定预算及额外复测都在运行摘要中披露。

## 共同记账与入口

`paper_common.py`只共用几何数值、实际测量调用、预算和记录；初始化与更新留在各算法。入口仍是 `python -m yield_estimation.evaluation.run_diagnostics`。配置使用现有 `mode="variant"` 配上 `paper_settings`，不改变reference的含义，不把四种算法注册成已验证参考算法。

每次运行保留：`run_config.json`、`run_summary.json`、`initialization.json`、`paper_trace.jsonl`、`paper_request_*.npz`、`estimation_*.npz`、`estimation_draws.csv`、`paper_estimates.csv`，以及原有输入、网表、测量和求解尝试记录。未完成批次不进正式分母；目标外点没有虚构的电路标签。

## 本轮离线检查

```bash
cd /home/shammy/projects/OpenYield-fusion
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  /home/shammy/miniconda3/envs/openyield/bin/python -B -m unittest discover \
  -s tests -p test_paper_methods.py -v
```

只替换电路测量，保留生产初始化、分组、更新、抽样、密度及分母；子进程被禁止，没有Xyce和GPU调用。SciPy独立复算密度；另有真实公开配置、工厂、记录器到算法的接入检查。

测试通过表示列出的执行约定成立，不是精度认证。18维已知答案双区域题及逐种子结果见 `cpu_two_regions.csv`。它们仍出现明显低估、超1和贡献集中，全部保留，不能宣称恢复后已经稳定或胜过MC。`cpu_early_implementations.csv`保留修正前MNIS候选路线和ACS累计中心的结果，明确不能替代当前实现。

复跑双区域诊断（不调用求解器）：

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  python tests/check_paper_methods_18d.py --output-dir outputs/paper_18d_diagnostic
```

18维均值沿用6T的vth0/u0/voff顺序，sigma=abs(mu)*0.05。事件是 `abs(z[0])>1.5`，真值 `2*normal.sf(1.5)=0.13361440253771614`。正u0截断不影响这个独立vth0事件。每方法5种子，每项总预算4096，不提供好中心、不额外给MNIS/AIS/ACS混合。

## 真实电路执行状态

本轮没有启动真实电路仿真，没有登录服务器成功，没有推送或修改旧实验。旧初始化分布实验不自动恢复。源码提交与实际服务器预检尚须一起冻结；不能拿旧服务器7eaf30f冒充本轮执行源码。

## MNIS已知答案题中的具体原因

`mnis_conditional_variance.csv`保存五个冻结高斯的独立二阶矩计算。题目只与z[0]有关，但32个均匀偏移选出的中心，在其余17维的平方范数仍为59.92–75.05。这会把正式样本移到题目不需要的方向。相应估计器的条件标准差上界约为1.15e12–1.71e15，832条正式样本远不足以稳定呈现其期望。

这解释了这个解析反例为什么能在权重和分母算术一致的同时严重低估；不把它推广为SRAM的唯一原因。没有因此删除结果、调整方差或给MNIS添加目标混合。

首批CPU记录是在未提交开发源码上产生；后续冻结代码复跑会另记实际提交。不能把本页后来的提交号倒填为首批运行身份。
