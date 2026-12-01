# 一次补齐Hold曲线并全量核验

在Windows PowerShell粘贴这一条，不要把输出重定向到文件：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "D:\onedrive\文档\ChatGPT\Openyield\.sample_review\visible_hold_transfer_20261201\继续补齐并全量核验Hold.ps1"
```

命令执行顺序：

1. 本地检查51次运行清单、25848份补取文件和实际工具哈希。
2. 原生SCP上传约1.4MB的固定请求。密码由OpenSSH直接提示，不重定向，不保存；不同连接可能多次要求输入。输入密码时不显示字符是正常的。
3. 原生SSH运行固定只读打包脚本。服务器显示实际主机、当前剩余空间及打包文件数/字节进度。只为传输生成独立缓存，不改原实验，不调用Xyce。
4. 原生SCP下载压缩包和回执，显示百分比、速度、预计剩余时间。原始文件约2.145GB，压缩传输量此前估计约584MB，实际以这次回执为准。
5. Windows显示压缩包实际及预期SHA-256。通过后，WSL逐文件检查冻结的原始哈希，只添加原先缺失的文件；已有相同文件跳过，不同则停止，原包不覆盖。
6. 沿用tools/audit_saved_hold.py直接核验全部22800条，每约5秒显示实际已处理数、曲线数、缺材料数、边界数、错误数和耗时。不在几十条处停下，不更换样本或门限，不新增仿真。

最终统计保留原comparison，同时另列：缺材料未核验、材料齐全但边界无法确定、其他证据不足；不把缺材料算成电路失败。按算法、原标签、阶段统计，具体冲突/定义差异/程序错误单列CSV。

全过程请保持终端打开。按此前本机速度，全量曲线约需一小时，另加传输、校验与安装。实际进度和耗时在终端及回执中记录；不是对完成时间的保证。

结果自动保存两处：

- 日常项目：`/home/shammy/projects/OpenYield-fusion/outputs/hold_full_audit_20261201/complete_<本次编号>`。
- 本说明同目录：`transfer_<本次编号>/final_results`，可直接在Windows查看REPORT.md、samples.csv、grouped_counts.csv、conflicts_and_errors.csv、missing_material_records.csv、boundary_unresolved_records.csv。

同一transfer目录还保留下载包、服务器打包回执、PowerShell终端记录、workflow_receipt.json。日志按实际北京时间写到项目log，不保存密码。

若连接、校验或核验失败，原文显示在终端，已有材料和部分结果保留，脚本停止，不自动重试、不显示全部完成。

准备阶段已实际检查：PowerShell语法及本机CheckOnly入口、原生命令参数传递、5项离线文件夹测试、已有22800条记录的新分栏统计。尚未输入SSH密码、连接服务器、下载补包或执行补齐后的全量曲线核验，不能把准备通过说成最终结果。
