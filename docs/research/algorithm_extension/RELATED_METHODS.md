# 相关方法的一手资料及缺口

HOLMES：[原文](https://arxiv.org/pdf/2608.26758)，ICCAD2026，DOI10.1145/3831252.3834224；作者Wei W. Xing、Xixi Zhou、Kaiqi Huang、Jiaye Pan、Hong Qiu、Xin Wang、Shan Shen。第3节：保留失效的上下文、TabPFN评分、重要性加权特征选择、SVD各向异性提议、命中率混合更新。论文模型并非现有v3响应模型。给定GitHub地址和组织API本轮浏览工具不可访问，不能把工具失败直接说成仓库确定不存在。

需要课题组提供：可访问源码或固定提交归档、依赖锁文件、TabPFN版本/权重及使用许可、论文运行配置、初始数据/预算停止与重试约定、最小可复跑例子。拿到后按原方法接，不用普通分类器冒充。

OPTIMIS：[DAC2023原文](https://yf0812.github.io/_pages/paper/DAC2023.pdf)，作者Yanfang Liu、Guohao Dai、Wei W. Xing。最优流形/Onion及神经样条流用于固定设计良率估计；现有OPT来自ICCAD2023的提议迁移/优化论文，当前代码仅MAF固定设计工程适配。两者论文目标、初始化与流结构不同，不能按名称直接去重或称已接入OPTIMIS。当前已取得原文，作者实现/许可与精确工程配置仍需获取。

CrossTopo来源链保持原PROVENANCE记录；尚未独立取得IceLab捐赠库完整源码，不把师兄封装等同官方实现。Breaking the Tuning Barrier是跨角问题，当前单TT不能把不同门限冒充PVT。其余作者/阵列协同优化资料调查尚未完成。

本次验收后再查公开材料：HOLMES仓库和组织的GitHub公共API均实际返回HTTP403，不能解释成确定404或确定私有。OPTIMIS检索取得原论文，未找到可核验的作者源码地址。当前阻塞是源码、权重、版本及许可未取得，不将已有OPT重命名替代。

用户方向更新：HOLMES、OPTIMIS均标记暂缓，源码查找不再阻塞当前八算法。下一阶段优先三方法服务器性能预检和180项计划，不继续尝试重写作者缺失部分。
