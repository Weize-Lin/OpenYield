# 运行框架与存储使用说明

正式平台只使用Xyce。预测模型、建库和训练位于research/surrogate，不是网页或正式实验JSON的后端选项。旧预测结果可只读分析，仍标为预测，不冒充电路求解。

## 正常使用

在项目根目录运行`bash workbench/fusion/start.sh`，打开http://127.0.0.1:8766。
选择电路与操作、算法及配置ID、种子和预算，校验后运行；同一任务查看结果、证据和样本核验。旧网页已停用，旧命令给出Fusion使用提示，不保留第二套服务器和界面。

```bash
python -m yield_estimation.evaluation.experiment --config docs/research/algorithm_configuration/comparison.json --output-dir outputs/my_experiment
python -m yield_estimation.evaluation.analyze_results --manifest outputs/my_experiment/analysis_manifest.json --output-dir outputs/my_experiment/analysis --plot-convergence
```

默认模板每算法每种子一万预算，执行前自行修改预算。新目录为runs/<配置ID>/<算法>/seed_<种子>/data。配置ID区分同算法不同参数；历史冻结目录照原计划读取，不改历史身份。收敛CSV只保存实际产生的估计点，图按需生成。

## 保存

完整模式默认保留全部数据，以gzip级别6压缩波形，逐字校验后原名/哈希/压缩位置写入索引。核验和详情直接读取压缩波形。精简模式需显式选择：保留首批、非成功或未知批次、原门限附近批次；其余只省波形，不省参数、标签、测量、密度或成本。缺依据时全留。未保存的波形不能用于独立核验。

数值保持原精度；同一新任务相同条件文件硬链接复用，不支持时复制。旧实验未批量修改。十万MC真实材料的统计、压缩成本与读取耗时见[实际存储报告](STORAGE_100K.md)。

## 结构与历史入口

完整跟踪目录树见TREE.txt，逐文件用途见FILES.csv；[代码变化分类](CODE_SIZE.md)分别统计生产、研究、测试、文档和静态页面，迁移不算删除。

- workbench/fusion：唯一维护的网页与任务管理。
- yield_estimation/evaluation：实验调度、Xyce运行、成本、证据、分析；run为统一任务入口。
- yield_estimation/model_lib：五算法核心与分布组件；本轮未调整策略。
- sram_compiler：电路、网表和仿真测量。
- tools：独立样本核验及保存文件读取。
- research/surrogate：内部建库、模型开发和预测实验；原脚本继续可复跑。
- research/legacy_dev：旧实验脚本及原判据说明，非正式算法入口。
- tests与workbench/fusion/tests：公开软件回归，夹具不当作电路样本。
- outputs：原始实验与派生结果，不入Git。

run_diagnostics/collect_diagnostics/compare_diagnostics/hold_snm_study仍供旧冻结记录复跑；公共调度已不依赖它们，尚有历史调用，未按文件名盲删。mnis_run/adaptive_run仅16行转接；旧surrogate命名空间仅路径转接，不复制训练实现。当前清理前源码固定在c278c8b，供回退和查阅旧双后端实现。

## 实际检查

当前正式路径与研究隔离、Xyce调用替代、存储/独立核验、预算/超时及研究读取准备共63项离线检查通过。此前90/113检查属于清理前版本，不能冒称清理后全部重跑。当前只读分析保留预测来源字段，是读取历史结果，不是允许启动模型任务。
