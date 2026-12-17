日常配置、五算法参数及结果分析见[研究人员指南](../../docs/research/RESEARCHER_GUIDE.md)。

> 当前读测评已移除HSCS辅助写选项和实际调用，保留同操作/同目标的搜索及独立写测评。见[读搜索策略变更与离线证据](../../docs/research/READ_SEARCH_POLICY.md)。三项真实电路验收及未通过的核验范围见[有限验收结果](../../docs/research/sample_verification/CLOSEOUT_RESULT.md)。下文历史整合与固定案例说明保留，不代表本次新版HSCS已做真实仿真。

## 当前五算法配置

算法默认值、可调参数和调用路径见[配置指南](../../docs/research/algorithm_configuration/README.md)。当前模板使用算法名、配置名称和parameters，不需要选择算法版本。


# OpenYield Fusion 良率评测工作台

页面操作见[新版页面使用说明](UI_GUIDE.md)：分组配置、五算法交互比较与独立电路核验。

Fusion 把现有 OpenYield 实验和分析入口接成跨电路工作台。算法、工艺与失效判定仍由
`yield_estimation/evaluation` 执行；网页负责配置、套件编排、证据查看和下载。
本次整合保留双方 Git 历史，没有把算法退回 Fusion 最初使用的旧版本。

## 研究者应该选择哪个版本

完整工作台入口是 **`Weize-Lin/OpenYield` 的 `codex/benchmark-oct01` 开发分支**。
PR #1 已以普通 merge 合入，合并提交为 `2b0c4038e4b98f731a670935a5efe2c43ba09d2b`，保留双方历史。
`codex/integrate-fusion` 与同学的 `fusion-workbench` 分支继续保留；`main` 未改动。
新用户可以在新目录取得开发分支，保留现有目录：

```bash
git clone --branch codex/benchmark-oct01 https://github.com/Weize-Lin/OpenYield.git OpenYield-fusion
cd OpenYield-fusion
```

依赖安装见根目录环境说明及 [首次使用指南](../../docs/research/YIELD_QUICKSTART.md)。
下面的启动命令只启动页面，不自动提交电路。这就是合并后的实际入口。旧工作目录有未提交文件时，不需要覆盖、清理或重置它；可以另取新目录。

当前证据分成两个阶段：

| 阶段 | 实际源码/证据 | 已完成的事 |
|---|---|---|
| 离线整合 | `fe35746`、`d948267`、`330527d` 的留存记录 | 64 项后端与 29 项 Fusion Python 检查、只读演示和配置校验；该阶段没有新 Xyce 电路仿真 |
| 后续真实闭环 | 实际源码 `80f3df7`，证据提交 `f159e3e` | 从页面提交一次套件，两个 MC 任务，8 条提交/8 条返回，四表下载和离线复算通过 |

后续真实验收不会改写此前离线阶段的事实。当前本轮收尾只修改文档和 PR 状态，
没有追加仿真或更改生产代码。完整边界见 [交付清单](REVIEW_CHECKLIST.md)。

## 在 WSL 启动

在仓库根目录，先激活已经安装好依赖的 OpenYield 环境：

```bash
conda activate openyield
bash workbench/fusion/start.sh
```

打开 **http://127.0.0.1:8766**。启动页面不会自动仿真；点击运行才提交任务。
Ctrl+C 停止服务。默认结果在本仓库 `outputs/fusion_workbench/`。
旧重复网页已停用；命令行入口和历史结果读取保留。
如果 8766 已被占用，可以用 `bash workbench/fusion/start.sh --port 8770` 并打开 http://127.0.0.1:8770。

`start.sh` 从脚本所在位置定位仓库，不依赖用户名和当前目录。可以显式指定：

```bash
OPENYIELD_PYTHON=/path/to/env/bin/python \
OPENYIELD_REPOSITORY=/path/to/integrated-checkout \
  bash workbench/fusion/start.sh --port 8766 --output-root /path/to/results
```

仓库必须包含本次整合的软件接口；外接旧版会报错，不能自动降级。
完整模式需要正常的 OpenYield Python 依赖，真实运行还需要 Xyce，见根目录环境说明。
依赖安装、工况科学性、算法论文一致性，不由页面校验通过来证明。

Windows 也可以在 PowerShell 启动，路径使用自己的 WSL Linux 路径：

```powershell
.\workbench\fusion\start.ps1 -Distribution Ubuntu-22.04 `
  -Repository /home/shammy/projects/OpenYield-integrate-fusion `
  -Python /home/shammy/miniconda3/envs/openyield/bin/python -NoBrowser
```

这里的用户路径只是本机示例，不是程序默认值。发行版留空使用 WSL 默认发行版。
`Start-OpenYield-Fusion.cmd` 继续调用这个可配置脚本；没有隐藏的私人依赖目录。
服务器在当前窗口运行；也可用 `stop.ps1 -Port 8766` 请求停止。

## 只看已有证据

只查看随仓库的 Fusion 历史演示，不需要 NumPy、Conda 或 Xyce：

```bash
python3 workbench/fusion/server.py --demo workbench/fusion/demo_data --port 8767
```

打开 **http://127.0.0.1:8767**。也可以直接打开 `demo_site/index.html` 静态演示。
随仓库的演示包保留原始数据、旧源码版本和告警，是历史案例，不能当成当前源码重新运行的结果。
`MILESTONES.md`、原图文手册和 PDF 同样保留为历史说明；当前启动与复算方式以本页为准。

## 查看固定版本的公开案例

- **既有五算法保持裕量流程案例**：使用 [GitHub Release：hold-snm-workflow-bd09101](https://github.com/Weize-Lin/OpenYield/releases/tag/hold-snm-workflow-bd09101)。标签固定到 `bd09101003e654bd41b090949b5afdc2a6cd2fc2`；按 [首次使用指南](../../docs/research/YIELD_QUICKSTART.md) 在对应源码上离线复算。不要将当前分支当成旧案例的原始运行源码。
- **本次 Fusion 两电路 MC 闭环案例**：查看 [报告、四表与精简证据包](docs/acceptance-80f3df7/README.md)。实际运行源码固定为 `80f3df7ff83d2c8e7eae751ed10d5111d485ab1f`，原始证据保存在提交 `f159e3e`；按报告中的命令解压后复算，不启动 Xyce。
- **随仓库只读演示**：使用上面的 `--demo` 或静态页面。它保留同学原来的 `312f137` 来源，不能当成当前分支的重新仿真结果。

这三类材料用途不同，不混用源码、参考或精度结论。本轮没有移动旧标签、替换 Release 附件或修改历史演示数据。

## 正常运行时怎样核对来源

不再把后端钉死在某个提交号。工作台检查共享 API 版本和入口，并确保实际导入的模块来自配置仓库。
启动真实任务要求已跟踪源码干净；服务启动后改变提交，需要重启，避免内存代码和子进程代码不同。
未跟踪文件不自动删除，其状态会记录。

每个新任务的 `job.json` 和 `launch*.json` 保存真实提交、修改状态、仓库路径和软件接口版本。
后端继续保存每次实验的源码、器件模型哈希、Xyce 版本和可执行文件哈希；共享分析器继续检查这些来源。
软件接口兼容不代表算法科学有效，也不会把历史演示改标为新版本。

## 多电路套件的限时与复算

30 秒表示整轮子进程执行时间上限：第一个电路花 20 秒，第二个最多只剩 10 秒。
取消、超时和启动错误都保留全部计划。终止宽限最多 **30 秒**，用于清理进程；最终离线分析另计。
不承诺“含分析的总墙钟时间”严格等于运行限时。

开始前会写入：

- `suite_manifest.json`：完整电路列表、每个冻结清单的 SHA-256、实际输出位置。
- `plans/<编号>/`：冻结配置、单电路计划和参考摘要哈希。
- `suite_status.json`：各电路已完成、报错、超时、取消或未启动状态。

查看 `analysis/runs.csv` 的每条原始估计、状态、成本、告警和来源；
`methods.csv` 展示各电路内按策略与预算分组的汇总；`groups.csv` 核对条件；
`references.csv` 展示参考及区间。跨电路按列展示，不把不同电路混成一个准确率或权威排名。
没有估计的运行仍计入分母；低权重、超 1 的差结果不会因不好看而被删除。

保存后用同一个共享分析入口重新生成表格，输出必须是新目录：

```bash
python -m yield_estimation.evaluation.analyze_results \
  --manifest outputs/fusion_workbench/<任务ID>/suite_manifest.json \
  --output-dir outputs/reanalysis-<新名字>
```

网页“导入已有分析清单”也接受这个套件清单。旧的单电路 `groups` 清单继续兼容。
Fusion 旧版只含 `suite: [路径]` 的不完整清单不自动升级：它没有冻结的未启动计划，不能补造历史证据。

## 公开离线检查

在根目录、已激活依赖环境执行，不调用 Xyce 或 GPU：

```bash
CUDA_VISIBLE_DEVICES='' OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONPATH="$PWD/tests:$PWD" \
python -m unittest test_evaluation_weight_contract test_research_experiment \
  test_estimation_contract test_adaptive_production_contract test_result_analysis \
  test_local_web test_acs_initialization_study test_sphere_connection test_execution_limits -v

CUDA_VISIBLE_DEVICES='' OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONPATH="$PWD" \
python -m unittest discover -s workbench/fusion/tests -p 'test_*.py' -v

node tests/test_local_form.cjs
node workbench/fusion/tests/test_suite_form.cjs
```

Fusion 的固定数据在临时目录生成，明确标为模拟数据；不需要任何人的私人 `outputs/`。
限时逻辑用替代执行器和模拟时钟检查；受控取消使用可立即终止的 Python 子进程，没有真实电路等待。
可选浏览器检查先安装 `npm --prefix workbench/fusion install`、`npx playwright install chromium`，
启动上面的只读演示，再执行 `node workbench/fusion/tests/browser.mjs`。
已有浏览器可通过 `OPENYIELD_BROWSER_EXECUTABLE` 指定；测试地址用 `OPENYIELD_TEST_URL` 指定。
浏览器检查只允许连接演示模式，避免意外启动仿真。

## 导出新的只读演示

```bash
python workbench/fusion/tools/build_demo.py --job <任务ID> \
  --destination outputs/fusion-export-<新名字>
```

导出新目录，存在则拒绝，不覆盖仓库公开演示。每轮保留首个批次的电路附件，
样本、配置、报告、日志和参数测量表按实际可用证据导出。

## 归属与范围

OpenYield 原项目及双方协作贡献继续按 Apache-2.0 保留，见 `NOTICE`、Git 历史及原有说明。
Fusion最初整合时没有改变 MC/MNIS/AIS/ACS/HSCS 的算法策略、模型或门限；后续HSCS读搜索变更见本页顶部说明，没有接入 TabPFN/GPU、代码上传或服务器部署。
离线接入检查和后续真实验收分别留档；新工作台已完成上述两个 MC 任务的 Xyce 闭环。
这不覆盖所有配置、其他四种算法或真实异常分支，也不构成算法精度认证。

## 样本核验（日常开发版）

核验器已合入`codex/benchmark-oct01`。在任务详情“查看证据 → 样本核验”检查保存数据，不启动Xyce、不回写原标签或良率。保持裕量与批量入口共用精细折线几何，已完成22,800条保存记录的离线核验。见[全量结果、规则指纹与回归命令](../../docs/research/sample_verification/HOLD_FULL_OFFLINE.md)、[启动和使用方式](SAMPLE_VERIFICATION.md)及[操作支持范围](../../docs/research/sample_verification/OPERATIONS.md)。旧检查仍保留其原版本；缺少新几何指纹的旧Hold记录不能冒称同版本复算。历史研发说明见[整合记录](../../docs/research/sample_verification/INTEGRATION.md)。

## 当前运行和材料保存

当前默认模板采用统一任务入口和按配置/算法/种子组织的新目录。完整保存的.prn.gz可直接核验和绘图；精简未保留的材料会显示具体原因；预测研究不从正式工作台启动。见[统一运行与保存指南](../../docs/research/framework_refactor/README.md)。

五算法三门限20种子冻结基准与收敛图见[实验结果](../../docs/research/threshold_study/README.md)。
