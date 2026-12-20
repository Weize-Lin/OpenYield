# 统一扩展接口：当前可回退阶段

移植前接口基线e437a7a已推送，标签algorithm-interface-baseline-20261220。原五算法300项和三方法代码保留。

原调用链：Fusion静态五方法列表 → context/presets → normalize_experiment → child_configs → run_diagnostics多处列表 → run.py多构造分支 → 核心算法 → PaperRuntime/RecordedAccessTestbench → Xyce → 原结果分析。

现阶段：algorithm_registry统一可信模块注册；模块DEFAULT_PARAMETERS/PARAMETER_SCHEMA供目录API和控件读取；当前execution_settings、参数/预算校验钩子及算法构造移回核心文件；原有测量、预算和数学策略沿用。run.py支持可选summarize_records，避免以后强制所有算法使用同一估计公式。

before_hardcoding.csv记录111处名字引用、27个文件，包含数学/历史逻辑，不能把所有引用都当废代码。已处理注册、当前参数映射、构造及网页默认值复制；历史兼容、个别旧汇总分支、研究预测工厂尚未全部收口。不能宣称最终“一文件一注册”的全链路目标已验收。

独立测试示例：tests/fixtures/extension_example.py，仅在测试中临时注册；normalize/JSON往返/目录/公共运行/真实公共预算记录/估计与收敛生成已验证，正式目录无该示例。完整独立子进程调度、横向分析和浏览器操作仍待验证，不用同进程测试替代。

保留工作目录和分支；接口改动本地提交，后续集中验收后再推送。没有新电路或服务器任务。

当前定点结果：扩展2项、旧配置9项、新方法9项全部通过；Node两份前端脚本语法通过。首次构造移动漏传operation，公共运行测试立即失败；补齐后通过，未调整数学预期。模块原算法正文与接口前版本逐字比较，新增钩子单列。当前生产行数/文件数见before_size.json、after_size.json；新增文件以注册表为主，测试/文档单独计，不将新增声明元数据冒充删减。

旧e437a7a冻结但未执行的批量计划保留原身份，不能直接在本轮新接口字节上运行；资源阶段须重新冻结。
\n## 后续完整接入验收已完成\n\n先前未完成的独立子进程、横向分析及真实网页检查，现已由独立示例走通。详细结果和实际改动文件见ACCEPTANCE.md；上文保留为第一批历史状态，不作为当前未完成清单。仍不宣称全部历史分支已删除或任意新数学方法无需验证。\n