# 研究人员使用指南

## 从安装到第一次使用

Linux/WSL下取得日常分支，按仓库环境清单安装。Xyce需在当前环境PATH中，环境安装细节和既有复现证据见[YIELD_QUICKSTART](YIELD_QUICKSTART.md)。以下是操作说明，不会在打开页面时自动运行实验。

```bash
git clone --branch codex/benchmark-oct01 https://github.com/Weize-Lin/OpenYield.git
cd OpenYield
conda env create -f environment.yml
conda activate openyield
Xyce -v
bash workbench/fusion/start.sh
```

打开http://127.0.0.1:8766。新建任务→载入当前默认配置→选电路、原要求、预算、种子和算法→将表单写入JSON→校验→查看解析后的参数→确认后运行。首次先使用小预算MC理解流程，不直接启动完整比较模板。当前完整模板为5算法×4种子×10000预算上限，共20任务、200000条首次查询上限，数值重试另计。

只检查配置而不求解：

```bash
python -c "from yield_estimation.evaluation.experiment import normalize_experiment; import json; print(json.dumps(normalize_experiment('docs/research/algorithm_configuration/comparison.json'),ensure_ascii=False,indent=2))"
```

正式平台只用Xyce，内部预测程序在research/surrogate，不能作为网页后端选择。检查配置有效不代表电路成功或预算足够。

## 配置怎样生效

每个estimators条目有唯一id、algorithm、configuration_name和parameters。同算法可以有多个条目，必须用不同id；名称只作显示，改变名称不会改变算法。parameters为空则从各算法PY顶部DEFAULT_PARAMETERS读取，后端校验将全部默认值展开并冻结。未知字段或冲突设置拒绝，不会静默忽略。

表单修改公共电路/预算，算法细参数在JSON内的parameters修改；不存在的表单控件不代表不可配置。导入JSON后点“同步到表单”；表单写回会保留所选算法的全部策略。改参数后应重新校验，再导出配置。run_config.json记录每任务最终输入，summary的resolved_parameters及paper_settings记录实际解析值；不要用界面截图代替运行配置。

### 五算法当前方法

| 算法 | 实际流程 | 估计分母 |
|---|---|---|
| MC | 原目标工艺直接抽样，正u0遵守原截断规则 | 实际完成直接样本 |
| MNIS | 目标工艺先导→选中心并缩放偏移→高斯/目标混合 | 当前实现先导与完整正式配额各计一次 |
| AIS | 球面找失效中心并复查→逐核高斯与目标混合→按本轮贡献系统重采样 | 完成的正式新样本 |
| ACS | 球面初始化→方向分簇→簇间等份/簇内按目标密度→历史点加新失效重建 | 完成的正式新样本；历史中心不重复计贡献 |
| HSCS | 球面采样→方向聚类与搜索→混合正式估计 | 完成的正式新样本 |

当前方法包含工程选择，并非统一声称严格论文复现。原理/依据/改动见[算法配置](algorithm_configuration/README.md)、[AIS改进](ais_r_mixture/README.md)、[ACS改进](acs_balanced_mixture/README.md)、[读搜索策略](READ_SEARCH_POLICY.md)。独立写操作保留，读测评没有辅助写。初始化、复查、搜索都计预算；不同方法正式分母可以不同。

### 所有允许覆盖的参数及当前默认值

#### MC

| JSON字段 | 默认值 | 含义 |
|---|---|---|
| `batch_size` | `64` | 一次求值/MC批次的参数条数 |

#### MNIS

| JSON字段 | 默认值 | 含义 |
|---|---|---|
| `pilot_fraction` | `0.4` | MNIS总预算中目标工艺先导比例；这些贡献按当前实现计入最终估计 |
| `center_blend` | `0.4` | MNIS选中先导点相对工艺中心保留的偏移比例 |
| `target_fraction` | `0.2` | 正式分布的目标工艺混合比例 |
| `gaussian_std_scale` | `1.0` | 高斯标准差相对原工艺标准差的倍数；方差为该倍数平方 |
| `batch_size` | `1000` | 一次求值/MC批次的参数条数 |

#### AIS

| JSON字段 | 默认值 | 含义 |
|---|---|---|
| `centers` | `128` | 初始失效中心数量 |
| `sphere_batch` | `128` | 每层球面候选数 |
| `radii` | `[1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0]` | 标准化坐标下依次搜索的球面半径 |
| `gaussian_std_scale` | `0.5` | 高斯标准差相对原工艺标准差的倍数；方差为该倍数平方 |
| `gaussian_per_center` | `4` | 每个中心每轮高斯条数 |
| `target_per_round` | `128` | 每轮直接目标工艺样本数 |

#### ACS

| JSON字段 | 默认值 | 含义 |
|---|---|---|
| `centers` | `128` | 初始失效中心数量 |
| `sphere_batch` | `128` | 每层球面候选数 |
| `radii` | `[1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0]` | 标准化坐标下依次搜索的球面半径 |
| `cluster_starts` | `5` | 方向聚类起点数 |
| `max_clusters` | `8` | 最多非空方向簇数 |
| `per_cluster` | `16` | 每簇最多保留实际中心数 |
| `gaussian_per_round` | `512` | 每轮加权高斯混合样本数 |
| `target_per_round` | `128` | 每轮直接目标工艺样本数 |

#### HSCS

| JSON字段 | 默认值 | 含义 |
|---|---|---|
| `centers` | `32` | 初始失效中心数量 |
| `sphere_batch` | `128` | 每层球面候选数 |
| `radii` | `[1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0]` | 标准化坐标下依次搜索的球面半径 |
| `formal_batch` | `64` | 正式估计整批条数 |
| `cluster_starts` | `5` | 方向聚类起点数 |
| `search_batch` | `20` | 每轮方向搜索候选条数 |
| `search_relative_tolerance` | `0.05` | 方向搜索相对停止尺度 |
| `sphere_failure_fraction` | `0.05` | 球面搜索失效比例设置，具体阶段见HSCS/paper_common |
| `target_fraction` | `0.1` | 正式分布的目标工艺混合比例 |

整数必须为正，数值必须有限；混合比例与先导比例有范围限制，球面、聚类和批量组合由现有paper_settings校验。AIS默认每轮128×4＋128=640；ACS默认512＋128=640。剩余预算放不下一整批时可正常结束，报告实际成本，不能把预算上限当实际样本数。

## 查看结果、参考与排名

同一任务查看比较矩阵，点击方法展开种子及已保存的总成本收敛曲线，进一步查看样本证据。旧分析需重新生成，才有新增统计字段和曲线数据；原分析仍按原样保留。支持范围内可点击样本核验；缺波形或精简省略时说明原因，不显示核验通过。旧任务通过已有结果/证据入口只读查看；[公开固定案例](https://github.com/Weize-Lin/OpenYield/releases/tag/hold-snm-workflow-bd09101)保留原版本和原策略，不等于当前默认方法的成绩。

trials.csv是所有计划任务的状态表；analysis/runs.csv是逐运行分析；methods.csv为按目标/预算/策略分组的误差、标准差、可用率、成本及error_rank；references.csv保留独立参考和区间；convergence.csv使用累计总参数成本，包含初始化和搜索。原失败、无估计、超1和低权重结果全部保留。

误差顺序只比较同目标、同预算档、同计划种子、至少两种方法且每方法至少两次完整估计，独立参考和源码来源完整。缺估计不填0；若因此无法排序，说明原因而不是丢掉差种子。顺序按平均绝对误差，属于本案例的描述，不是显著性结论或普遍算法优劣。实际成本和耗时仍分别展示，预算相同不代表实耗相同。

没有独立参考就显示估计、波动和成本，不制造准确性评分。参考本身带区间，不能当精确真值。保存结果可重新分析和画图：

```bash
python -m yield_estimation.evaluation.analyze_results --manifest outputs/my_experiment/analysis_manifest.json --output-dir outputs/my_experiment/analysis_new --plot-convergence
```

新任务自动保存总成本曲线；只有实际保存的点才画图，MNIS完整配额结束才估计时可能只有终点。参考可用时画参考线和区间；缺曲线的旧任务不能凭最终值补造轨迹。

## 给平台添加自己的算法

本轮不增加新算法。后续开发者按当前五算法接入方式：

1. 在model_lib新增核心文件，内部承担该方法的初始化、抽样、搜索和更新；定义DEFAULT_PARAMETERS。不要复制Xyce运行器或判定函数。
2. 在algorithm_config.py与research_settings.py登记名称、允许参数及参数到实际执行设置的转换；研究方法不能为统一接口删减必要步骤。
3. 在run.py的算法构造处接入，复用RecordedAccessTestbench和ResearchRun预算；把实际生成参数、阶段、log_f/log_g、贡献和分布快照保存。抽样方法必须与密度一致，历史点不能重复计入正式分母。
4. 配置默认模板及网页算法选项，检查参数JSON往返、候选不足/预算耗尽、完整与部分批次；使用独立已知答案核对生产路径，再另行申请真实电路验证。
5. 保存算法来源、实现差异、复跑配置；统一比较仍须独立参考和相同成本协议。网页上传采样器已有单独受限协议，不等同于注册完整自适应算法，不在本轮扩展。

## 这轮检查覆盖

参数规范化与JSON往返、五算法默认值到子任务及执行设置一致，中文名称、多配置保留、MC批量参数保护已做软件检查。结果统计、预算分组、无估计/低权重/超1保留和严格误差排序有回归。此轮复用既有真实电路材料，不新增仿真，也不将软件测试称为各配置全部真实验证。
