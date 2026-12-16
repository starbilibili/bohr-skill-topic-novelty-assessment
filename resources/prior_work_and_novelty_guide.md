# 近邻比较工作表

从问题、数据条件、机制、基线指标、结果方向、局限六列开始。先逐格找句，再概括 value。
对未报告的条件，说明缺漏如何限制比较。不能用另一篇论文、引用目录或评审意见补齐。
比较前统一误差方向、样本单位和评测切分。不能换算时并列展示，解释不合并的原因。
支持和反例都要交代对象和适用条件。按直接性、偏倚、样本独立性权衡，避免把同研究的不同版本计为多票。
对检索碰巧匹配的否定词，在反例处理栏明确说明与假设无关的理由，不把误命中当作实证反驳。

## 每个创新点单独裁决

先去掉新术语，用输入、操作、输出复述机制。优先找同机制同终点记录，再找相邻应用与最强反例。
在两侧分别圈出重合操作和发生变化的一步，写出仍未解决的限制。
若两侧各一处引句足以同时支撑重合与差异，可复用。分散证据加 prior_delta_anchor 和 proposal_delta_anchor 及各自 quote。
每条配对使用下表。结论尺度不能超出所列近邻。

|配对|解释|
|---|---|
|not_covered_true_delta|原步骤缺少可定位的新变量或操作|
|partially_covered|已有部分机制，明确限定剩余差异|
|fully_covered|同一机制已覆盖，本点不计方法增量|
|domain_transfer_only|应用对象改变，机制未变|
|terminology_repackaging_only|删去新名字后没有技术变化|
|indeterminate_missing_prior_detail|前作缺少判断该点的必要细节|

裁决取 supported_incremental_delta、supported_method_breakthrough、domain_transfer_only、repackaged_or_covered 或 unverified_beyond_local_corpus。
若最相近记录没有足够细节，优先保留未知，明确需要补看何种材料。新数据需说明许可、覆盖和质量增量。
