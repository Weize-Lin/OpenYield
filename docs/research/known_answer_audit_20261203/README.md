# 已知答案题与算法排查交接

本分支保存赖祺睿侧的无网页评测入口、AIS/ACS/HSCS审计、独立统计复算、结果反馈、证据打包及相关测试。原算法文件与原结果保留。

先读 [完整工作说明](WORKFLOW.md)。第七节给出HSCS盒内初始化、有方向搜索和种子0的逐步案例。三算法原72轮与后续候选分别记账，数学准确概率为15.865525%。

## 代码入口

- [核心说明与命令](../../../workbench/core/README.md)
- [AIS审计](../../../workbench/core/ais_audit.py)
- [ACS审计](../../../workbench/core/acs_audit.py)
- [HSCS审计](../../../workbench/core/hscs_audit.py)
- [电路核验调用适配](../../../workbench/core/saved_checks.py)
- [综合反馈与来源绑定](../../../workbench/core/campaign_feedback.py)

## 数据和范围

本目录包含72轮明细、九组汇总、原汇总报告和HSCS种子0完整核查案例。完整数学原始数据ZIP为122,739,423字节，另行传送，未写入Git历史。导出核对JSON中的archive_file记录的是该外部数据包。

本次整合已进入共同分支codex/benchmark-oct01，功能提交为e6fa28b，接在8212433之后。原历史执行版本和已封存版本保留在文档中；最终验收见[合并检查记录](MERGE_REVIEW.md)。

源码封存3b6fdf0对应的完整核心软件回归为149项通过，0失败、0错误、0跳过。本次发布整理没有新增数学回答或电路求解。
