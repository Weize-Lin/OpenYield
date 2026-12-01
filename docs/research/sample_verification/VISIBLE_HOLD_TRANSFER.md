# Hold固定材料的可见传输、补齐和恢复

## 当前状态

本次冻结工作流已补齐25,848份文件，并完成全部22,800条原记录核验：22,794支持、6条材料齐全但边界无法确定，缺材料及明确冲突为0。[完整统计及边界含义](HOLD_FULL_OFFLINE.md)中保留原要求、执行源码和耗时。后续规则指纹/日志目录收尾没有重新传输或全量核验。

源码提供`tools/Complete-SavedHoldAudit.ps1`、`tools/complete_hold_transfer.py`与`tools/pack_saved_hold_transfer.py`。它们是这次51次运行、25,848份补取文件的冻结运维入口，不是任意实验的通用下载器。运行还需外置`workflow.json`、`transfer_request.pyz`及其中固定的计划/文件哈希；这些含私人材料的文件没有提交，clone后不能直接取得作者实验数据。

## 日志位置与调用

将PowerShell入口副本放在已准备的冻结工作流目录，使其与workflow.json、transfer_request.pyz同目录。在该目录执行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Complete-SavedHoldAudit.ps1 -Resume
```

日志默认写到该工作流目录的`logs`，自动创建；不依赖本机用户名或私人笔记目录。需要指定位置时：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Complete-SavedHoldAudit.ps1 -Resume -LogDirectory .\operator-logs
```

也可在外置workflow.json填写`log_directory_windows`。优先级为命令行参数、该配置字段、工作流目录/logs。终端回执仍另存在本次transfer目录；密码不保存。`-CheckOnly`只进行已有离线检查，不传输、不核验曲线。

本机只测试日志路径时，在Windows可访问的仓库路径执行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\workbench\fusion\tests\test_hold_log_directory.ps1
```

该软件测试替换WSL、SCP、SSH执行器，实际检查默认、显式参数和配置路径的日志创建与停止记录，不连接服务器或调用求解器。

## 处理和恢复约定

1. 本地核对冻结清单、请求及工具哈希；原生OpenSSH提示密码，终端不重定向。
2. 服务器只读原实验，核对主机、当前磁盘空间、大小、mtime及逐文件哈希；仅另写传输缓存和进度回执。不修改原文件，不启动Xyce。
3. 打包进程脱离SSH会话，网络中断后`-Resume`接回同一任务。完整包复用，旧半包保留，确已中断才重新打包；gzip半包不能直接追加为完整包。
4. 原生SCP显示下载进度。下载不提供字节级续传；中断后复用服务器完整包，另存下载缓存。已有完整本地包可直接复用，无需重新上传或下载。
5. 校验压缩包SHA-256及包内全部成员后，仅安装缺失原文件；已有相同文件跳过，不同则停止，不覆盖。实际本次补包596,001,361字节，SHA-256为`92609555b5964bf07b207cf1eb83610a313dc393e7cfd538c4e1a408fde9ee13`。
6. 批量结果按算法、原标签和阶段统计。缺材料、材料齐全但边界无法确定、其他不足分开；冲突和程序错误保留。失败不会写成全部完成。

默认结果在外置配置指定的results_parent_wsl及本次Windows缓存目录中，含REPORT.md、samples.csv、grouped_counts.csv、冲突、缺材料和边界明细。大波形和材料包与源码分开保存，不提交Git。

## 保留的实际历史阶段

- 初次包只有16个曲线批次、36条完整记录：35支持、1边界不足，其余缺材料。当时仅完成准备检查，没有把它写成全量曲线已经完成。
- 服务器打包在24.7%时SSH中断。随后新增脱离会话的打包、缓存身份核对与显式恢复；8项当时的离线检查覆盖SIGHUP和缓存复用。原实验和旧半包保留。
- 补包下载并校验安装完成后，本地曲线核验中断在13,048条；CSV缓冲仅落盘13,037条，完整JSONL保留13,048条。从JSONL恢复，没有丢弃额外11条。
- 接续对旧核心依赖与来源哈希核对后复用13,048条，新计算9,752条。原逐条耗时没有保存的部分继续留空；前后已记录耗时分开，没有用复用读取时间冒充原计算时间。最终结果见页首链接。

独立批量恢复使用`--resume-records`和`--resume-config`，只读取本地材料。旧依赖变化时停止，不改旧配置来冒称同版本。详细证据流式保存、波形缓存按批次清理；旧输出和partial保留，不因重新运行覆盖。
