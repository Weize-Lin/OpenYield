# 五算法三门限冻结基准

固定v3响应函数，20种子（2026112801—2026112820），每项总查询上限100000。全部300项有估计；共29953683次查询。[结果与成本](RESULTS.md)。SVG包括3张五算法均值、5张跨门限误差、15张全部20种子图。CSV保留逐种子、四预算位置、同误差成本与旧四种子对照；完整批次收敛点无损gzip保存。

这是一份公开的结果证据包，不包含模型、十万真实数据或约6GiB原始查询。它们目前独立保存在项目材料归档，不能声称已公开。执行时基线45454f7；原始研究脚本由561815a归档，plan/delivery中的哈希标识真实执行内容。后续路径整理不改写旧实验身份。完整执行源码在本地实验execution_source下，Git历史561815a可恢复。

## 复跑

完整重新执行需要自行提供同一模型和原始材料，不能只凭本目录启动。数据目录须含data_export/dataset及model_v3/fixed_response_method_checks；模型SHA见plan.json。新用户不具备材料时可直接读取CSV和SVG。

```bash
export OPENYIELD_SURROGATE_DATA=/path/to/existing/dataset
export OPENYIELD_STUDY_OUTPUT=/path/to/existing/threshold_study_v3_20261217
export OPENYIELD_EXPANDED_OUTPUT=/path/to/threshold_expanded_v3_20261217
# 新实验目录只准备一次；已有计划使用run接续。
python -m research.surrogate.threshold_expanded prepare
python -m research.surrogate.threshold_expanded run
python -m research.surrogate.threshold_expanded_analysis
```

已有原始记录只重新分析时省略prepare/run。旧原始执行脚本的execution_source快照用于校验原身份。中文绘图可设OPENYIELD_PLOT_FONT，或安装Noto Sans CJK SC/Microsoft YaHei等中文字体；高清PNG与SVG原图也保留在本地实验归档。正式平台仍只调用Xyce；v3仅位于research/surrogate内部研究入口。
