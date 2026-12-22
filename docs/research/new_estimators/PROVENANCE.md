# 新方法来源与实现差异

这次移植沿用公共仿真、预算和记录，不合并第二套 unified 运行器。MC、MNIS、AIS、ACS、HSCS 核心及默认值保持移植前版本。新入口均标为工程适配版，不是严格论文复现认证。

## 代码及许可

固定参考：[ShenShan123/OpenYield 8b3fe9b41f14d4e60754a20771bdb8f06e7c1b86](https://github.com/ShenShan123/OpenYield/tree/8b3fe9b41f14d4e60754a20771bdb8f06e7c1b86/yield_estimation)。本轮实时查询仍为该提交。参考仓库及本仓库 LICENSE 均为 Apache-2.0；保留来源说明。只移植三个算法的构造和模型组件，没有复制其运行器、缓存、目录变更或网络服务。

参考 PROVENANCE 指向 IceLab-JCIE/EDA26-Yield-Array-Transfer-Nanlin@88b54f2 和 CrossTopo；前者本轮访问返回 Repository not found，未获得可独立核对的原始作者代码。不能将师兄归一化实现称为已经核对的官方算法源码。原论文由作者网页取得，用于核对方法，不将论文 PDF 加入 Git。

依赖：NumPy/SciPy、scikit-learn(BSD-3-Clause)、PyTorch(BSD-style)、nflows 0.14(MIT)。本次只新安装 nflows 0.14，没有升级现有 Torch 或 sklearn。nflows 是流密度工具，不是 OPT 原论文的官方完整实现。

## EFIAL

累计集合修正的60项结果与保留差异：[对照报告](../algorithm_extension/EFIAL_CUMULATIVE_20261222.md)。

当前恢复累计全部失效点，max_anchor_history=0为新默认；正数256保留旧窗口复跑。核密度分块计算，中心只保存一份、各轮引用前缀。40%先导、10%目标混合、固定预算仍保持单因素协议，因此只恢复论文累计核心，不声称完整复现原实验。下表保留9c14207历史适配行为。

原文：[Every Failure Is A Lesson: Utilizing All Failure Samples To Deliver Tuning-Free Efficient Yield Estimation](https://yf0812.github.io/_pages/paper/DAC2024.pdf)，Wei W. Xing、Yanfang Liu、Weijian Fan、Lei He，DAC2024，DOI 10.1145/3649329.3657381。

| 环节 | 论文及位置 | 师兄固定源码 | 本次代码与判断 |
|---|---|---|---|
| 坐标及目标 | 第3–4页，标准概率空间 | 支持一般高斯物理坐标 | EFIAL.py；按配置 σ 变换 z，正 u0 目标及 Jacobian 保留；适配 |
| 初始化 | 第4页 Algorithm1 需要初始失效集；第3.7节讨论 onion | estimators.py:223–250、675–697，40%目标先导；没失败则最差已测点 | `_learning_support.pilot`、EFIAL.start_estimate；沿用工程规则，非论文固定40% |
| 核及权重 | 第4页 Eq8，权重正比 f(x_i)，单位核尺度 | :698–711 | `_ScaledQuota`；相同构造，logsumexp归一化；符合该公式 |
| 正式样本 | Eq8 多核混合 | :291–312，90%核混合＋10%目标 | 固定配额；每核按真实概率选择，全部用实际完整混合密度；额外目标分量是适配 |
| 更新 | Algorithm1 累积所有失效 | :716–719，追加后最多256点 | 相同上限；历史贡献不重计。有限历史偏离论文无限累计 |
| 估计 | 第3页 IS 公式 | 先导0/1和正式f/g共同平均；_result还裁剪终值 | 共同分母，先导只计一次；不移植概率裁剪/非有限贡献过滤 |
| 停止 | Algorithm1 FOM达到0.1 | 总预算停止，尾批可缩小 | 固定预算保持；不是论文精度停止实验 |

9c14207历史默认参数：先导0.4、先导分批1000、正式100、目标份额0.1、proposal_scale=1（方差因子）、历史256。均来自固定源码或平台分批管理，不能写成论文统一默认值。无需分类模型，依赖与移植难度低。

## FUSIS

原文：[FUSIS: Fusing Surrogate Models and Importance Sampling for Efficient Yield Estimation](https://yf0812.github.io/_pages/paper/DATE2025.pdf)，Yanfang Liu、Wei W. Xing，DATE2025。

| 环节 | 论文及位置 | 师兄固定源码 | 本次代码与判断 |
|---|---|---|---|
| 初始数据 | 第3–4页和Algorithm1，建立分类数据 | estimators.py:947–961，40%目标MC | 同目标先导；新增10%先导独立留出，不参加拟合，但其0/1贡献仍计一次 |
| 分类器 | 第3页 Deep Kernel SVM | :731–893，DNN＋RBF SVC概率；20轮DNN、lr=.001、C=10、gamma=.1 | FUSIS.py 的同名组件；输入z；DNN首次训练，后续SVM重拟合；实际backend记录，缺依赖报错，不自动降级 |
| 提议 | 第3–4页 Eq4–10，用预测指示函数约束目标 | :895–1022，soft h(x)>0，目标正比 f h | soft 概率为显式师兄适配，非论文硬指示函数原样实现 |
| 归一化 | 论文预测失效概率 | 每轮2000个内部目标样本估计Z=E_f[h] | 内部预测单独计数，不当作2000次电路查询；Z带MC误差 |
| MCMC | Algorithm1 MH | :900–940，标准化随机步长.2，burn>=批量；burn内调步长 | 按z等价执行，snapshot记录名义稳态目标和实际burn；有限链实际分布并非精确iid名义密度 |
| 修正 | 论文用真实测量修正分类误差 | :991–1009，Z I/h | 按logf−logg计算同式；一类训练时直接采f，应使用1权重，修复源码仍除h的问题 |
| 更新 | Algorithm1迭代训练 | :1010–1013，旧＋新真实答案训练 | 保留累计；留出重复输入禁止进入拟合。旧贡献不重算 |
| 终值与预算 | 精度/迭代协议 | 总查询预算 | 不裁剪估计；训练失败正式estimate为空，已获得贡献仅为partial_estimate |

默认：先导0.4、先导分批1000、正式100、内部Z样本2000、burn100且实际max(count,100)、步长.2、probability_floor=1e-6、验证留出0.1。概率下限是分类提议定义，不是重要性权重裁剪；有限MH链、估计Z与自适应依赖仍限制理论解释，不能据逐项密度对齐宣称无偏或CI有效。

本次计划将正式batch_size显式设1000，减少到60次模型重拟合；这是计划参数变更，不冒称源码默认100。计算成本中高。

## OPT

原文：[OPT: Optimal Proposal Transfer for Efficient Yield Optimization for Analog and SRAM Circuits](https://yf0812.github.io/_pages/paper/ICCAD2023.pdf)，Yanfang Liu、Guohao Dai、Yuanqing Cheng、Wang Kang、Wei W. Xing，ICCAD2023。

| 环节 | 论文及位置 | 师兄固定源码 | 本次代码与判断 |
|---|---|---|---|
| 任务 | 第1页及第III节，设计空间良率优化/提议迁移 | estimators.py:1076–1172，固定设计失效估计 | 仅固定设计IS子问题；未实现外层尺寸优化，按本轮要求不修改尺寸模块 |
| 模型 | 第III.C节 Eq16–17，条件神经样条流 q(v\|设计x) | :1024–1075，非条件MAF | OPT.py保持MAF，明确标fixed-design engineering adaptation；不能冒充完整OPT |
| 训练 | 使用已获失效样本学习提议并迁移 | 40%先导、失败历史最多512、每轮重建流 | 保持实际失效训练池、20epoch、lr1e-4、4层流、隐藏36、每层2块 |
| 初始化问题 | 论文未规定该库默认参数 | nflows随机初值可生成极远尾点 | 18D固定案例生成1.16824e11σ、次轮训练非有限；证据保留。默认改单位scale/零shift初始化，library选项保留原行为 |
| 正式提议 | 第III节可计算密度的flow | 80%真实目标＋20%flow；允许高斯降级 | 显式同配额，缺nflows失败，不降级；physical密度补−Σlogσ |
| 估计及更新 | IS公式与新数据更新 | 批100、追加实际失败；终值还经公共clip | 同完整混合f/g；不clip；训练失败只保留部分诊断 |
| 应用边界 | 条件迁移和不确定性/优化流程 | 未接入 | 本轮不补造；排名名称为OPT固定设计MAF适配版 |

高斯/目标目标支持范围不裁剪，不将极远样本删除后继续凑结果。梯度范数clip=1是训练优化设置，区别于禁止的样本权重裁剪。该方法依赖Torch+nflows，移植难度中，完整论文复现另需设计条件与样条流/迁移优化；本轮不扩尺寸研究。

## BI-BD：当前比较不适用

原论文：Multi-Corner Parametric Yield Estimation via Bayesian Inference on Bernoulli Distribution with Conjugate Prior，Jiahe Shi、Zhengqi Gao、Jun Tao、Yangfeng Su、Dian Zhou、Xuan Zeng，ISCAS2020。[DOI](https://doi.org/10.1109/ISCAS45731.2020.9180517)、[作者说明](https://github.com/Coone21/JiaheShi.github.io/blob/main/index.html)、[作者CV](https://coone21.github.io/JiaheShi.github.io/data/CV_jhshi_Apr23.pdf)、[合作者讲义第19–26页](https://zhengqigao.github.io/articles/bayes-zhengqi.pdf)。原会议全文本轮未取得。讲义还介绍较早的高斯先验/IRLS/Laplace/EM版本，不将它替代为2020共轭先验原文。

该方法利用多个PVT工况的相关二元结果和先验推断各角良率，不是平衡不完全区组实验设计。当前固定TT/单电压温度模型没有跨角标签和先验数据，因此不具备原方法所需信息；不能把另两档门限假称三个PVT角。

师兄estimators.py:1173–1231只是将预算分给多个工况分别MC。按用户决定不移植。也不写一个普通Beta-Bernoulli计数器冒充完整BI-BD。当前60个预定槽位标not_applicable，不算初始化失败，更不填零；有效计划为原300＋新180=480项、八种方法。取得原论文完整流程且另有多工况数据后，才可单独接入原方法。
