# 八算法使用与交付入口

当前可选MC、MNIS、AIS、ACS、HSCS、EFIAL、FUSIS、OPT。网页目录和运行配置从同一注册表读取；当前默认值与参数键已经离线核对一致。同算法不同方案使用不同id和configuration_name，JSON parameters保留实际参数。

当前七算法成绩见[更新总表](algorithm_extension/SEVEN_METHOD_RESULTS_CURRENT.md)。EFIAL默认累计全部失效点max_anchor_history=0；旧256点设置显式填写256，原记录不改写。FUSIS训练频率方案见[执行决策](algorithm_extension/FUSIS_TRAINING_DECISION.md)，60项待资源确认。算法论文适配差异见[new_estimators/PROVENANCE.md](new_estimators/PROVENANCE.md)，不将工程适配标为完整论文复现。

日常代码目录/home/shammy/projects/OpenYield-fusion，分支codex/benchmark-oct01。WSL启动：

```bash
cd /home/shammy/projects/OpenYield-fusion
OPENYIELD_PYTHON=/home/shammy/miniconda3/envs/openyield/bin/python bash workbench/fusion/start.sh --port 8787
```

浏览器打开http://127.0.0.1:8787。配置页选择电路、工况及算法，展开算法参数或导入JSON，先校验再运行；结果页进入比较或样本核验。固定v3模型是独立研究后端，网页正式电路任务仍调用Xyce。研究目录中的七算法图表不会自动冒充网页新执行任务，本轮没有新增浏览器交互验收。
