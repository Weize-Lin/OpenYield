# 五算法配置与代码入口

当前入口选择算法、填写配置名称，并覆盖允许的参数。每个算法仍只有一份实现文件。

| 算法文件 | 当前默认流程 | 可填写的参数 |
|---|---|---|
| `model_lib/MC.py` | 按目标工艺直接抽样，每批64条 | `batch_size` |
| `model_lib/MNIS.py` | 40%预算按目标工艺找点；选择标准化距离最近的失效点；中心保留40%偏移；剩余样本按80%中心高斯、20%目标工艺生成 | `pilot_fraction`、`center_blend`、`target_fraction`、`gaussian_std_scale`、`batch_size` |
| `model_lib/AIS.py` | 球面寻找128个失效中心；高斯标准差0.5σ；每轮每中心4条高斯样本，加128条目标工艺样本；按本轮贡献系统重采样中心 | `centers`、`sphere_batch`、`radii`、`gaussian_std_scale`、`gaussian_per_center`、`target_per_round` |
| `model_lib/ACS.py` | 球面寻找128个失效点；最多8个方向簇，每簇最多保留16个历史与新失效点；每轮512条加权核高斯、128条目标工艺样本 | `centers`、`sphere_batch`、`radii`、`cluster_starts`、`max_clusters`、`per_cluster`、`gaussian_per_round`、`target_per_round` |
| `model_lib/HSCS.py` | 球面寻找失效点，方向聚类和锥内边界搜索；正式抽样混入10%目标工艺；每批64条 | `centers`、`sphere_batch`、`radii`、`formal_batch`、`cluster_starts`、`search_batch`、`search_relative_tolerance`、`sphere_failure_fraction`、`target_fraction` |

默认值写在相应文件顶部的 `DEFAULT_PARAMETERS`。MNIS的JSON不能改成球面初始化，AIS的JSON不能改成ACS的聚类更新。

## 一份配置怎么写

[comparison.json](comparison.json) 是五算法的完整输入示例：1×1 6T、保持裕量、TT、1 V、27℃、327.65 mV门限；四个种子，每算法每种子一万总预算。

其中一个算法的配置写法：

```json
{
  "id": "mnis-center30",
  "algorithm": "mnis",
  "configuration_name": "中心保留三成",
  "parameters": {
    "center_blend": 0.3
  }
}
```

`id` 用于文件目录，只使用英文、数字、下划线和短横线。`configuration_name` 是页面显示名称，可以填写中文。`parameters` 中没填的项使用算法默认值。填写 `{}` 就是当前默认配置。

MNIS的 `center_blend=0.4` 表示从名义工艺朝选中点移动40%；`gaussian_std_scale=1` 表示高斯标准差等于工艺标准差。先导样本贡献也计入MNIS估计，完整正式配额结束后输出结果。若先导没有失效点，沿用此前验证配置的规则，选择观察到的最差点，并在选点记录中明确写出原因。

## 网页使用

在仓库根目录启动：

```bash
conda activate openyield
bash workbench/fusion/start.sh
```

打开 `http://127.0.0.1:8766`，进入“配置实验”。默认模板使用上表配置。每项可以填写配置名称，详细参数可在JSON中修改。校验后查看展开的实际设置，再按实验所需预算运行。该示例完整运行是20项、最多200000条首次参数请求。

分析页按“算法 · 配置名称”显示，并说明先导比例、中心偏移、高斯尺度、每轮配额和聚类设置。保留同一算法多份配置时，使用不同的 `id` 和名称。

## 只检查配置

在仓库根目录运行：

```bash
python -c "from pathlib import Path; from yield_estimation.evaluation.experiment import normalize_experiment; import json; print(json.dumps(normalize_experiment(Path('docs/research/algorithm_configuration/comparison.json')), ensure_ascii=False, indent=2))"
```

输出包含所有补齐后的实际参数，不调用电路求解器。

## 正式执行命令

```bash
python -m yield_estimation.evaluation.experiment \
  --config docs/research/algorithm_configuration/comparison.json \
  --output-dir outputs/my_comparison
```

运行前按本次实验修改预算和种子。`my_comparison` 使用新的实验目录名称。每个任务实际调用Xyce；预测模型调试记录保留各自的后端和模型身份。

## 文件从哪里调用到哪里

```text
Fusion网页 或 experiment.py
  ├─ algorithm_config.py：读取各算法默认值，检查允许参数
  ├─ common.py：电路、工艺分布、判据、测量与批次证据
  └─ run.py → MC.py / MNIS.py / AIS.py / ACS.py / HSCS.py
                         └─ paper_common.py：高斯分布、几何、预算与逐轮记录
诊断与分析共用 diagnostics.py、analyze_results.py
```

`run.py` 是统一任务入口；公共电路代码从 `common.py` 获取。mnis_run.py和adaptive_run.py仅为旧命令的短转接，正常调度不经过它们。旧实验脚本从run.py导入已有函数的方式继续可用。

## 结果放在哪里

```text
outputs/my_comparison/
  experiment.json                 补齐默认值后的完整实验配置
  analysis_manifest.json          执行前的任务和参考清单
  <算法配置ID>/seed_<种子>/
    config.json                   该任务冻结输入
    process.log                   运行输出
    <算法>/
      run_config.json             本次实际读取的完整设置
      run_summary.json            配置名、实际参数、估计和阶段成本
      samples.csv                实际送入电路的样本及原判定
      estimation_*.npz           参数、阶段、测量、失效指示和密度
      paper_trace.jsonl          初始化、选点、聚类及更新过程
  experiment_summary.json         全部任务状态
  trials.csv                      逐任务结果表
```

MNIS摘要分别记录先导数、正式数和最终贡献分母；默认一万预算对应4000、6000和10000。AIS、ACS、HSCS的初始化与搜索只计成本，正式样本用于估计。

已有显式历史配置继续按其原设置读取，历史文件保留原名和原参数。新配置从本目录示例开始；直接在原历史清单中补当前默认值会改变实验定义。

## 检查

```bash
PYTHONPATH=.:tests:tools:workbench/fusion python -m unittest discover -s tests -q
PYTHONPATH=.:tests:tools:workbench/fusion python -m unittest discover -s workbench/fusion/tests -p 'test_*.py' -q
```

此次另使用已保存的四算法、各四种子记录逐批重放；只返回原测量，逐项核对生成的输入和最终估计。一致性数据见 [saved_replay.json](saved_replay.json)。

## 统一框架更新

新实验调度直接调用evaluation.run，mnis_run/adaptive_run仅为旧命令转接。新目录、总成本收敛CSV、完整/精简保存与模型登记见[当前指南](../framework_refactor/README.md)。
