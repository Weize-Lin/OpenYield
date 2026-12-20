# 接入自己的良率算法（接口建设中的可运行示例）

独立示例的配置、子进程运行、自动保存、原分析器和真实网页链路已验收，详见docs/research/algorithm_extension/ACCEPTANCE.md。现阶段完整可运行软件示例位于tests/fixtures/extension_example.py；公共检查命令：

```bash
python -m yield_estimation.evaluation.check_algorithm_registry
```

1. 在model_lib添加自己的Python文件，数学流程留在这个文件。
2. 声明DEFAULT_PARAMETERS和PARAMETER_SCHEMA，提供normalize_parameters、execution_settings、create_algorithm。execution_settings只整理执行设置，不能暗改用户条件。
3. 在evaluation/algorithm_registry.py的ALGORITHMS中添加可信模块路径、runner与成本/贡献属性。没有任意上传执行功能。
4. create_algorithm接收统一上下文：target是实际目标工艺（sample/log_pdf/in_support、means、sigma），recorder是公共测量接口，options是本次电路/目标/操作，config是原实验条件。框架随后设置indicator为原判据。
5. 可复用PaperRuntime：physical/standardized转换、measure自动按参数条数计费、formal保存实际分布/输入/测量/贡献并计预算。示例直接使用目标提议，单位权重，属于软件示范，不加入正式算法。
6. 算法保留自己的start_estimate和停止逻辑。初始化/训练/搜索也要经公共测量计费，不能绕过预算。旧训练样本只用于更新，不重复加入估计分母。
7. 普通IS可复用现有权重汇总；特殊公式提供summarize_records(algorithm,records)并返回公共统计字段，其中log_domain_pfail必须来自自己的公式。不要伪装成普通IS。
8. 用当前JSON结构设置id、algorithm、configuration_name、parameters，支持同一方法多个配置。目录API将默认值送到网页；没有重复的前端默认参数表。

示例检查只替换电路答案，真实公共计费、结果保存和收敛输出保持。子进程和分析器已有公共回归；真实网页验收见ACCEPTANCE.md。作者新方法仍需核对其专属数学流程、参数说明与计算依赖。

## 一处生产注册示例

将示例核心放到model_lib后，在algorithm_registry.py增加一条映射：

    ALGORITHMS["my_method"] = {
        "module": "yield_estimation.model_lib.MY_METHOD",
        "runner": "importance",
        "learned": False,
        "pilot_contributes": False,
    }

测试注册在registry_bootstrap/sitecustomize.py，避免EXAMPLE进入日常列表。其余部分是禁止求解器的电路替身，正式接入不需要复制。类名可以自定；将PaperRuntime名称和方法说明改成真实方法，输入/判据/预算仍来自上下文。
