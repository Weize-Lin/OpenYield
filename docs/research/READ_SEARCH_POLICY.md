# 读测评只测读，独立写测评继续保留

本次按用户要求移除HSCS读测评里的辅助写。不是隐藏一个勾选框，也不是跳过搜索后继续使用旧中心。真实三项验收已在0cd9e8d完成并保留；本修改没有再启动电路仿真，不能把此前MC/名义读验收当作新版HSCS的真实验证。

## 实际改动

此前HSCS.find_min_norm在operation=read时，硬切成末行末列的write请求，并用读门限给辅助写找位置。现在搜索仍按原半径缩小、聚类、抽样与预算流程进行，但测量的是用户所选操作和所选目标：

```python
search_operation = self.operation
search_row, search_col = self.read_target
```

读测评从初始化、复测、失效区域搜索到正式估计都调用read、同一个目标单元及读判据。搜索阶段改名failure_region_search，照常占用预算；正式估计分母仍只计完成的估算样本。没有改目标工艺分布、门限、重要性权重、提议协方差、预算上限、MC或电路初始状态。独立选择write时，同样在用户所选目标执行write，未被禁止。

## 入口与兼容性

- 正常Fusion页面移除“启用HSCS历史辅助写搜索”和说明；JavaScript不再读取/写入该开关。
- 两个命令行入口不再接受--allow-hscs-mixed-search，实验规划也不会生成该参数。
- 自适应运行器只用RecordedAccessTestbench，不再导入混合写包装；mixed_search.py从当前执行源码删除，原源码仍在Git历史0cd9e8d中。
- 导入旧配置的allow_hscs_mixed_search=true会明确拒绝，不能悄悄把旧混合策略改成新读策略。旧保持案例里false只作无操作兼容，规范化后删除该字段，不保留可启用选项；其他算法不能使用它。
- 旧结果的辅助写成本字段和分析能力保留，原记录不改成0；新运行实际不提交写，兼容摘要字段显示0。历史只读演示及已发布固定案例不改。

## 算法身份与范围

这是对历史HSCS读搜索测量策略的明确改变，不宣称原论文一致或未经修改的历史HSCS。输出algorithm_settings和summary.settings记录search_measurement_policy=configured_operation_and_target_no_auxiliary_write以及真实failure_region_search的操作、目标和判据。使用新旧结果时必须披露此差异，不能因都叫HSCS就直接混算策略效果。

没有取消合理的读前状态。电路生成器及其初始条件代码未改；本次真实保存波形中的读前Q/QB仍是0/供电。独立写操作、其数据输入与成功/失败规则也未改。

## 实际离线验证

5项生产路径/参数测试通过，包括AIS原有两轮密度核对、HSCS实际混合抽样与密度、只读搜索/预算记账、预算在搜索阶段耗尽、旧开关拒绝及false兼容、独立写搜索保留。解析测量替换了电路，不能作为SRAM有效性证据。

固定例子中HSCS执行初始化2条、复测1条、5次读搜索、正式估计4条：12条全在读目标[0,0]，辅助写为0；搜索未进入4条正式估计分母。预算12刚好用完、13放不下下一整批、双预算口径拒绝下一批都保留。没有使用某次历史“5写2读”作为通用预期；当前5次由本测试5%区间停止规则推得。独立写测试实际执行5次write搜索并保持所选目标[0,1]。

另29项Fusion共享服务/套件分析回归通过。Edge实际导入HSCS读配置，确认无辅助写选项、无需启用额外开关即校验成功；切换独立write后仍校验成功。只发出两次validate请求，未创建实验；服务禁止启动非元数据子进程，Xyce为0。

```bash
CUDA_VISIBLE_DEVICES='' OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONPATH="$PWD" \
  python -m unittest discover -s tests -p test_adaptive_production_contract.py -v
```

第二阶段的代码和必要离线检查到此完成。没有新版HSCS真实电路运行或算法精度结论；需要时另行申请明确资源，不自动追加仿真。原三项验收暴露的核验衔接缺口和旧结果见[sample_verification/CLOSEOUT_RESULT.md](sample_verification/CLOSEOUT_RESULT.md)；随后已完成[具体修复及限定补证](sample_verification/TARGET_PROBE_RESULT.md)，没有靠辅助写移除掩盖缺口。此次新MC补证仍不属于新版HSCS真实验证。师兄分支尚未合并。
