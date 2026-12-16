# 统一运行框架与保存方式

当前正式入口仍是Fusion工作台和`python -m yield_estimation.evaluation.experiment`。五算法的核心文件、当前默认参数和数学流程保持不变。回退基线为a9aff94；第一份功能提交90c2315，后续收敛导出和文档提交见Git历史。

## 实际调用和目录

```text
Fusion/server.py
  → experiment.run_experiment（唯一正常调度/全任务计划/全局及单任务限时）
    → run.main → MC 或 run_importance（MNIS/AIS/ACS/HSCS）
      → backends.prepare → Xyce电路 或 已注册冻结模型
      → 同一RecordedAccessTestbench、预算记录、样本保存及分析
```

正常调度不再借run_diagnostics构造命令，不再分派三种运行器。mnis_run/adaptive_run各16行，只保留旧命令与嵌入调用的转接，统一逻辑不在其中复制。run_diagnostics保留历史专题CLI；旧网页为历史入口，当前指南只推荐Fusion，不再扩展旧页面。

当前模板设置`layout=runs_v2`，新实验结构：

```text
<实验目录>/
  experiment.json / analysis_plan.json / analysis_manifest.json
  trials.csv / experiment_summary.json / convergence.csv
  runs/<配置ID>/<算法>/seed_<种子>/
    config.json / command.json / process.log / execution.json（有限时）
    data/
      run_config.json / run_summary.json / report.md / convergence.csv
      samples.csv / estimation_*.npz / paper_request_*.npz
      recorded_conditions.json / storage_index.json
      batch_*/ （实际输入、原生测量、网表、尝试记录、波形或.prn.gz）
  analysis/ （工作台或离线分析生成）
```

配置名称用于展示，安全ID用于路径。完整计划先保存，未启动/取消/超时不会消失。缺少layout的旧冻结配置继续使用原路径，旧分析清单不被改写。

`convergence.csv`保存真实已发布估计对应的总查询数、正式样本数、贡献分母和估计；总目录另汇总所有任务曲线点。初始化和搜索包含在总成本内。MNIS固定目标/高斯配额全部结束才发布，其曲线可能只有终点，不插值伪造前缀。无估计任务留在trials.csv，不能因为没有曲线而漏统计。

## 完整保存与精简保存

当前模板默认：

```json
"storage": {"mode": "full", "compress_waveforms": true}
```

完整保存保留每条原始波形的全部字节。只对新任务、求解和记录关闭后的.prn生成gzip，核对解压SHA-256和原文件未变化后才用.gz保存；storage_index.json保留原名、原哈希、原大小、压缩大小和异常。已有.gz冲突时保留原文件并明显告警。核验器直接读取解压流，不向任务目录释放临时波形。CSV标签、原要求、网表、参数表和每次求解记录不删。

如果需要普通未压缩文件，设`compress_waveforms=false`。历史实验没有storage块，按原方式保存；本轮没有转换历史数据。

显式精简选项：

```json
"storage": {"mode": "compact", "compress_waveforms": true, "boundary_fraction": 0.01}
```

所有参数、标签、测量、条件、密度和过程记录仍保留；波形按批次保留首批、含任意非pass/未知记录的批次，以及原测量距原门限1%以内的批次。这个比例只选择保存材料，不是新失效判据或数值精度。批次内含多个样本时保留整批，不拆错样本。标签/条件缺失时回退为全保留，不能猜测。被省略的波形记录原哈希与具体原因，网页说明“精简保存未保留”，对应样本不能宣称通过独立波形核验。

相同运行条件在任务内只保存一份，批次通过普通硬链接保留原路径和哈希（文件系统不支持时复制）；不同条件立即拒绝混用。PaperRuntime已写paper_request，不再额外导出重复request；历史算法仍保留自己的请求文件。数值输出使用压缩NPZ，float64和样本顺序不变。不预生成新图片。

这轮主要落地波形无损压缩、重复请求/条件减少，尚未将全部历史JSONL和日志改成压缩流；不能把盘点估计2.11GB写成已经释放空间。

## 两类求值来源

默认是Xyce。配置可显式写`"backend":{"kind":"xyce"}`。真实源保留模型、求解器指纹及尝试；算法流程不依赖网页实现。

固定模型使用`"backend":{"kind":"predicted_snm","model_id":"v3"}`。模型必须由本机负责人提前登记到`OPENYIELD_MODEL_REGISTRY`指向的JSON，网页不接收任意模型文件路径或代码上传。登记表形如`{"models":{"v3":{...}}}`；每项必须包含：

- `artifact`（相对登记表目录的可信模型路径）、`sha256`、`output_unit`（V/mV）；
- `means`（18个物理参数）、`parameter_order`、numpy/sklearn/scipy的`dependencies`版本；
- `experiment`：corner、vdd、temperature_c、relative_std、u0_positive及完整规范化circuit；
- 冻结训练/数据工况的driver_sizes、timing、interconnect、equivalent来源信息。

只有与登记条件一致的1×1、6T、custom、Hold [0,0]可用，不能用改JSON扩大模型适用范围。配置校验冻结登记内容哈希，每项执行前重查登记、依赖、工况及模型文件哈希；变更即停止，不换模型。登记只绑定来源，不替代科学验收。

模型查询走相同样本、原判断和记录路径，但摘要明确backend=predicted_snm、模型ID、模型/登记哈希、实际查询/返回、依赖，Xyce进程和提交/返回均为0。模型与真实电路比较组按目标来源分开；同一权重文件、不同输出单位/登记条件也不能混在同一目标组。模型有限原始输出不裁剪（负SNM另计），不拿最近数据库样本替代。预测任务没有真实波形，网页明确不能作电路核验。缓存未启用，初始化/复查/搜索和正式查询全计预算。

当前公开源码不附带私人v3文件或登记表；完整Xyce入口无需模型登记。

## 研究代码分离与兼容

建库、训练、模型验收、历史四种子脚本实际迁到`research/surrogate/`。正式运行只用`evaluation/backends.py`加载冻结模型，不导入训练模块。新研究命令为`python -m research.surrogate.<模块>`；原evaluation.surrogate命名空间仅有短路径转接，旧命令仍可用。打包脚本已改为封存新路径，旧已发布pyz和提交身份保持原样。五算法内部历史执行分支未借重构删除。

## 使用

```bash
cd /home/shammy/projects/OpenYield-fusion
conda activate openyield
bash workbench/fusion/start.sh
```

打开http://127.0.0.1:8766，配置实验→选择五算法当前默认模板→按需求改预算/参数/保存方式→校验→运行。完成后在同一任务查看结果和样本核验。完整保存的压缩波形可直接核验和按需显示，精简未保存或预测数据则说明原因。旧任务从已有结果入口查看。

命令行与网页使用同一实验调度：

```bash
python -m yield_estimation.evaluation.experiment --config docs/research/algorithm_configuration/comparison.json --output-dir outputs/my_experiment
python -m yield_estimation.evaluation.analyze_results --manifest outputs/my_experiment/analysis_manifest.json --output-dir outputs/my_experiment/analysis --plot-convergence
```

默认模板是每算法每种子一万预算，正式使用前修改预算。此处是使用命令，不是本轮启动实验记录。

## 实际验证和代码量

核心离线90项、工作台113项通过。模型上限/计划及分析器13项、最后统一收敛表与调度29项属于前述测试中的定点复查，不相加成更多独立测试。包括真实取消/超时转发的替代子进程；没有电路求解。模型路径使用明确的常量回归软件夹具覆盖五算法真实循环，没有以其数值作算法精度成绩。

已有真实Hold曲线临时副本的4样本段/5684点，压缩前后逐值与原SHA-256一致，341132→95556字节；原件未变。网页夹具还核对压缩后五条结果不变、选择第三波形段正确、核验不改证据，以及精简缺失说明。五算法核心文件与a9aff94逐字相同。

实际三运行器物理行统计如下（迁移不算删除；保留必要的旧命令转接）：

```json
{
  "yield_estimation/evaluation/run.py": {
    "before": 192,
    "after": 457
  },
  "yield_estimation/evaluation/mnis_run.py": {
    "before": 245,
    "after": 16
  },
  "yield_estimation/evaluation/adaptive_run.py": {
    "before": 240,
    "after": 16
  }
}
```

此前估计净减427～537行没有全部实现：实际保留MC与IS不同统计语义和旧调用约定，另新增双后端和无损存储功能。功能提交90c2315为35文件、771增/545删（净增226，含测试和新功能）；不能将迁移1253行或新增接口包装成纯代码减少。收益是正常调度路径统一、重复生命周期收拢、来源和存储行为可检查。

旧网页和历史专题CLI未整批删除；避免用“精简”破坏原结果读取。后续若退休这些入口，按已有调用清单处理，不再新增一套平台。

加--plot-convergence才生成analysis/convergence.png；同配置不同种子在同一轴，各配置分面，未得到估计的种子仍在图例注明。图中只用已保存的真实估计点，不新增样本或制造前缀。


## 多配置同种子定点检查

正常平台入口允许同一算法登记不同的配置ID。例如ais-a和ais-b均运行同一组四个种子，新目录分别写入`runs/ais-a/ais/seed_<seed>/data`与`runs/ais-b/ais/seed_<seed>/data`。测试通过公共experiment入口实际执行8项常量模型软件任务，核对配置参数、种子、逐任务结果、总成本收敛CSV，再从保存清单重新分析为两种方法，8项均与冻结目标和计划一致。每项896次查询（128初始化＋128复查＋640正式），不足下一完整批次时停止。该夹具不是v3模型精度实验。

这项检查曾发现：模型IS摘要缺少顶层目标单元字段，导致8项重分析均报目标偏离；共享模型后端已补齐实际目标与阵列尺寸。没有降低计划检查要求，算法、预测值和抽样规则未改。未提交源码运行仍会如实标记来源不完整，不能以目标一致替代源码可恢复性。

`research/surrogate/predict.py`及其历史分析命令保留原实验目录约定，供旧配置复跑；新的同算法多配置比较应从上述公共experiment入口运行。不能把研究脚本的历史目录当作新平台多配置入口。
