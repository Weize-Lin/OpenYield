# EFIAL、FUSIS、OPT接入与BI-BD适用性

三种方法已接入现有生产运行层和研究用固定模型后端；默认五算法及读测评辅助写移除保持原状。新增方法均是公开固定源码的工程适配，不宣称严格论文复现。方法、参数、许可和差异见[逐项对照](PROVENANCE.md)。

## 先看当前交付

- 移植前版本：`5a46e39809c1415c5f88106e7730ec1ee9c3f3be`；保留标签 `five-algorithm-baseline-20261217`，远程日常分支已推送到该版本。
- 旧五算法300项、图、逐种子表、冻结配置及复算入口：[完整精简证据](../threshold_study/README.md)。模型和原始大数据不在Git。
- 新算法：`yield_estimation/model_lib/EFIAL.py`、`FUSIS.py`、`OPT.py`。小型 `_learning_support.py` 仅共用目标先导及训练记录；没有复制一套runner。调度仍走 `evaluation.experiment → run_diagnostics → run.run_importance → algorithm → RecordedAccessTestbench`。
- v3响应工具仍隔离在research/surrogate；生产平台不新增预测后端。FUSIS自己的分类器、OPT自己的flow是方法内部组件，与v3分开计费。
- BI-BD原法当前不适用于单TT对照；没有复制师兄MC包装，也没有注册伪第九算法。
- 网页扩展到新算法留在后续阶段；本轮入口为Python/JSON统一调度，不把后台接入写成网页已经验收。

## 软件和数学证据

```bash
python -m pip install -r research/learning_estimators/requirements.txt
python -m yield_estimation.evaluation.check_learning_estimators
```

9项集中检查：真实运行入口及报表、独立密度/正u0/flow Jacobian/MH实际burn记录、单类FUSIS修正、12次18维生产路径解析任务、JSON多配置、原五核心不变、旧源码哈希验证、取消/超时/训练失败及接续记录。

[已知答案表](known_answers.json)包含单侧、多失效区、非线性、0.1%真值；每种算法各4题，每题2000预算。实际复用生产初始化/训练/抽样/更新/估计，只替换电路回答。有限预算误差如实保留，不以小误差阈值凑通过；这12次不是12次电路仿真。

[源码一致性结果](source_parity.json)：EFIAL和FUSIS各1000条所有阶段参数、贡献；最大标准化参数差6.89e-15/2.97e-14，最大贡献差2.48e-15/5.56e-15。FUSIS比较时validation_fraction=0，新增默认10%留出是明确差异。OPT兼容library初值24条样本及密度逐项相同；默认单位初值修复另列。源码公共终值裁剪未作为正确答案，独立数学密度另查。

源码比较需要固定Git对象，普通clone未必包含：

```bash
git fetch https://github.com/ShenShan123/OpenYield.git feat/unified-yield-estimation
python -m research.learning_estimators.check_source_parity --output outputs/learning_source_parity
```

只读提取固定8b3fe9b的五个文件到临时目录，不切换或合并分支。不依赖本机私人outputs；解析数据由程序生成。

## JSON与实际执行

示例[新增方法配置](configurations.json)可交给现有统一入口。每种算法可多套id/configuration_name/parameters。参数解析在algorithm_config中一次完成，run_config.json保存展开值，paper_trace保存本轮分布/模型状态哈希。新算法模型失败时estimate留空，partial_estimate另存；不会把部分先导结果算作正式成功。

原先导0/1与已完成正式贡献按实际总数共同估计，这是新三方法继承的工程协议。初始化、内部训练、模型内部预测、电路/固定v3查询分别记录；训练重复使用旧点不重新增加估计分母。

## 正式批量准备（尚待资源确认）

参见[资源与任务清单](BENCHMARK_PLAN.md)。当前为八方法、480项：复用300，新增180；BI-BD60槽位不适用。已有五方法按旧执行源码核验，不因当前配置注册文件变更重写历史身份。

原五算法配置与历史兼容定点回归另外9项通过；没有重新执行300项历史评测。新方法集中检查的12题均使用当前源码指纹，不能仅凭配置相同复用旧测试结果。
