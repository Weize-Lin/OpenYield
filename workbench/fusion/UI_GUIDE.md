# 工作台页面使用

在项目根目录启动：

```bash
conda run --no-capture-output -n openyield bash workbench/fusion/start.sh --port 8766
```

打开 <http://127.0.0.1:8766>。已有实验和输出目录继续沿用。

## 配置实验

工作台默认勾选 MC、MNIS、AIS、ACS 和 HSCS。算法清单也提供 EFIAL、FUSIS 和 OPT。

1. 在“配置实验”里设置电路、门限、算法和预算。阵列图会标出目标单元。种子之间可以用中文或英文逗号分隔。
2. 点击“校验当前配置”后，页面会同步表单并请求后端列出任务。点击“查看计划”就能核对每个配置的种子和预算。例如，每轮 10,000 次、八份配置、两个种子合计最多 160,000 次查询。
3. 如果页面提示缺少运行依赖，可以取消对应算法并重新校验。FUSIS 和 OPT 使用的可选依赖见[环境清单](../../research/learning_estimators/requirements.txt)。页面只检查 Python 能否找到这些包，版本兼容性和求解器运行情况需要另行测试。
4. 校验通过后，点击“运行已校验配置”才会提交任务。修改参数会使上一次校验失效。

高级设置保留完整 JSON 的导入、导出和多电路套件。直接编辑 JSON 后可以直接校验。要继续使用表单时，请先点击“JSON 同步到表单”，否则两处改动会冲突。主动点击“将表单写入 JSON”可在校验前检查准备导出的配置。取消某种算法会移除它的全部配置。

## 研究结果

“研究结果”展示已经保存的三组材料，独立于当前服务里的任务列表。切换分组后可下载本组 JSON。

- 模型评测按保持裕量门限显示[七种算法的统计值](../../docs/research/algorithm_extension/seven_current_summary.csv)和[各组参考值](../../docs/research/threshold_study/references.json)。每个门限下有 140 项记录。FUSIS 暂无同批成绩。
- 数学复算包含首批 96 轮和候选复测 128 轮。展开各轮明细可以核对种子、估计值和查询次数。每轮绝对误差为估计概率与理论概率之差的绝对值乘以 100，单位为百分点。
- 电路接入显示两场 Xyce 任务的请求、提交、返回和正式样本数。上传方法保留抽样密度待核对的告警。

[独立复算和电路记录](../../docs/research/independent_checks_20261217.json)按批次和题型保存数学数据。每条 runs 记录依次为种子、估计概率和实际查询数。电路记录只提取任务编号、方法、种子、估计、告警及计数。已在本机部署旧研究版的用户可在启动新版前设置 `OPENYIELD_LEGACY_8773=1`，从研究结果页打开本机 8773 端口的历史实验、上传和候选复测。

## 在新版读取原有实验

工作台默认读取当前输出目录。旧实验保存在其他目录时，可以在原启动命令后加 `--history-root` 和旧目录的绝对路径，也可以设置环境变量 `OPENYIELD_HISTORY_ROOT`。例如，旧实验保存在 `/data/fusion_history/jobs/<任务编号>/`，同级证据保存在 `/data/fusion_history/bench_web_*/`，就可以这样启动。

```bash
bash workbench/fusion/start.sh --port 8766 --history-root /data/fusion_history
```

历史目录应包含任务子目录或存放这些任务的 jobs 目录。工作台按任务编号读取 job.json 和 analysis/analysis.json。打开“算法比较”可筛选标有“历史”的任务，点击方法名称后可查看各轮样本。点击“刷新历史”可发现新结束的实验。原记录使用绝对路径时，要保留对应的证据目录，才能打开样本和电路文件。

历史任务只供读取。工作台会跳过运行中的旧任务，遇到重复编号时会优先保留当前目录中的实验。新实验继续写入本次指定的输出目录。仓库不包含个人电脑的完整任务目录。

## 算法比较

先在总览载入已有证据，或打开已完成任务；进入“算法比较”选择实验范围。

- **单种子**：选择一个种子，在同图查看各方法实际保存的轨迹。
- **全部种子均值**：同一目标、策略、预算层级内，在各种子共同的已保存成本区间按阶梯对齐后计算算术平均，不外推未完成部分。缺少种子曲线时明确提示，该方法不悄悄改成成功种子均值。
- **跨种子波动**：同样的均值加减一个样本标准差。它表示种子间波动，不是置信区间；单种子没有可计算的样本标准差。
- 勾选图例控制曲线显示，使用放大/重置、滚轮缩放及拖动平移，悬停查看数值。隐藏曲线不会改变下方原表、成本或误差顺序。
- 导出当前图为3200像素PNG或矢量SVG。导出保留当前方法、种子/均值模式、坐标范围和参考信息。

表格继续使用原分析器的统计值。图上的动态均值不会重新排名。误差顺序只属于该工况、策略、成本协议与参考，不是通用算法名次。对数轴不绘制零/非正值，原数据仍保留。

## 电路核验

在独立的“电路核验”页选择已有任务与种子，或者从原任务详情的“样本核验”进入。两处调用同一个核验程序。

检查全部或指定样本后，可筛选结论、查看原要求与来源、冲突类别、实际参数及证据文件位置。原标签保留；材料不足、条件冲突、未完成不会显示成核验通过。

打开样本时才读取自己的波形段。中文节点图例可开关；时间范围可放大/恢复，指针显示实际保存点的电压，支持主动PNG/SVG导出。长节点名在图上缩写，悬停查看完整名称；详细记录保留来源。画面保留极值的抽稀不参与核验计算。没有可确认的节点或波形段会显示具体错误。

支持范围沿用现有核验器，不因页面改版扩大。缺原材料的历史任务仍需按原缺口处理。

## 本次改版验证

配置编辑、JSON往返、五算法三种展示、隐藏、缩放及PNG/SVG下载已实际操作。比较使用旧`fc73909`下保存的五方法各三个种子，不代表当前默认配置的表现。核验页面复用保存的冲突记录，以及明确标注的软件回归夹具波形；改版没有生成新电路样本。

## 改动前后与独立复算

从“实验总览”打开“看一份完整案例”，或进入“研究结果 → 改动前后”。研究报告只读取保存记录。“重新评测”会重算配对统计，不会提交仿真。点击图里的种子柱或编号即可展开相应记录。分享本机链接时保留 #research 后的选项，其他电脑可在自己的服务地址后附上同一段选项。个人目录不进入链接。

| 操作 | 范围与证据 |
| --- | --- |
| EFIAL 旧 256 点与累计版 | 在 A、B、C 三档分别对照。每档 20 对，每轮上限十万次。保存表能核对终值和配对依据，不能从终值恢复全部权重。 |
| AIS 默认配置与两种候选 | 单侧及双侧各 16 个复测种子。去掉一组的计算只用于诊断，主统计保留该组。 |
| 有限参考实验 | 固定这 16 对终值，把解析概率作为总体概率，枚举有限次独立二值抽样得到各种参考值的概率。错选与暂缓共同报告。 |
| 参考敏感性 | 在固定模型参考区间两端、中心和所有转折点分段检查。只有逐种子终值完整的方法可选。 |
| 达标成本 | 以保存检查点中的实际估计计算，不插值。先看覆盖率和连续点数，再查最早达标位置。 |
| 误差诊断 | 分开显示均值的偏差和逐轮平均绝对误差，点击相关资料可复查原表。 |
| 独立复算 | 只对登记的两批解析题使用保存的参数、抽样密度和响应。没有原件时保留汇总报告，说明缺项。 |

### 命令行

Windows PowerShell 在仓库根目录可直接运行下列命令。第一项生成七份对照，各有 HTML、Markdown、JSON、CSV 和 SVG。第二项导出有限参考实验的每个计数及判定。输出目录必须是新目录。两项只需要 Python 标准库。

```powershell
python -B -m workbench.fusion.studies --output outputs/review_01
python -B -m workbench.fusion.studies.decision_probe --output outputs/reference_01
python -B workbench/fusion/server.py --demo workbench/fusion/demo_data --port 8767
```

第三条命令会启动只读演示服务。使用终端显示的地址，打开“研究结果”。协作者不必取得私人的任务目录就可以看保存案例。“独立复算”页需要额外的数组和项目环境，演示模式不创建复算回执。

在 WSL 的项目环境下，可为完整工作台指定本机原始材料目录。目录按 base、confirm 两批组织。模型文件、私有标签和真实电路波形均不从网页上传。复算使用 NumPy、SciPy，启动服务器时可以照常使用 --history-root。只有明确点击“复算这一轮”才会生成新回执，存放在 outputs/fusion_study_reviews 下。

```bash
python -B -m workbench.core five-check replay --input /data/analytic/confirm --output outputs/replay_01
python -B workbench/fusion/server.py --replay-root /data/analytic --port 8766
```

复算命令可加 `--case two_sides --method ais_target60 --seed 2026121707` 限定单轮。它按保存的 plan.json 内容、题型和方法选择核对规则，不使用当前默认算法重新求解。回执的文件行号从 1 开始，输入数组中的 index 从 0 开始。若最后一批预算放不下，保留此前已按协议得到的估计并记录停止原因。

### 后端接入

- `GET /api/studies` 提供案例索引。`GET /api/studies/efial/comparison?group=C` 与 `GET /api/studies/ais/comparison?group=two_sides&candidate=ais_target60` 返回完整报告。将 comparison 换成 evidence/种子编号可读单对记录，换成 export 并加 format=html、json、csv、svg 或 md 可下载报告。
- `GET /api/studies/model/table` 汇总三档门槛。`/api/studies/model/sensitivity` 接收 group、baseline、candidate 和可选 point（概率小数）。`/api/studies/model/cost` 接收 group、target 和 coverage（均按百分数输入）及 consecutive。误差分解使用 `/api/studies/model/explain?group=C&method=ais`。
- `GET /api/replay/options` 列出允许的批次。受本机来源及请求令牌保护的 `POST /api/replay` 只接受 batch、case、method、seed。保留原始数据，回执提供核对差、计数、贡献点与文件标记。
- 单场和套件都应先校验。第三方客户端请把名称、限时、参考和配置同时交给 `/api/validate` 或 `/api/suite/validate`。提交时向对应的 run 接口发送相同请求内容，并附上校验返回的 plan_id 和 request_id。旧客户端若遗漏这两个字段会收到重新校验提示。传输失败时请使用原编号重试。希望有意重复相同实验时重新校验即可获得新编号。
- 算法比较先显示多方法且有参考的分析组。“全部分析组”保留原记录。历史任务若在磁盘上变化，工作台会提示并暂停旧快照的文件读取。核对文件后重启服务即可重新建立快照。

### 证据边界

研究结果的资料版本是 openyield-e6cb9eb-20261224。原表清单位于 docs/research/study_manifest_v1.json，SHA-256 在将 CRLF 转为 LF 后计算。独立数学诊断的补充数据保存在 independent_diagnostics_20261217.json。每个数值行按 fields 给定的字段顺序存储，原始复算报告和计划的内容标记一并保存。

离线盲测评分使用 `python -B -m research.surrogate.blind_score predictions.json --truth /private/truth.json --out new-score.json`。只在持有答案的评测端执行。训练输入重叠未知时只能描述观察结果。九区域记录按验收政策逐项检查，缺少、重复或不合格的区域会列在 query_region_issues 中。
