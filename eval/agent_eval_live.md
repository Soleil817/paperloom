# PaperLoom Agent 评测报告（live 模式）

- 生成时间：2026-12-13 13:55:26
- 模型：`deepseek-chat`（`live`） | 向量：`hash`
- 用例数：10 | 通过：10 | 通过率：100%
- 平均引用覆盖率：0.46 | 工具成功率：100% | 平均耗时：5866 ms

## 汇总指标

| 指标 | 数值 | 说明 |
|---|---|---|
| 用例通过率 | 10/10 | 关键词/产物/拒答/工具四项全通过 |
| 平均引用覆盖率 | 0.46 | 回答中被原文支持的句子占比 |
| 工具调用成功率 | 100% | done / (done + error) |
| 可视化产物生成率 | 100% | 表格转 TikZ 等产物用例 |
| 无证据拒答准确率 | 100% | 超纲问题不得编造 |
| 平均端到端耗时 | 5866 ms | 规划 + 工具 + 回答 |

## 逐条结果

| 用例 | 问题 | 通过 | 引用覆盖 | 工具(成功/报错) | 耗时 | 说明 |
|---|---|---|---|---|---|---|
| `ms_defects4j` | What mutation score does MTP report on Defects4J? | 是 | 0.80 | 3/0 | 7520 ms | 数值证据 + 页码溯源 |
| `budget_ratio` | What percentage of the original test suite does MTP exec… | 是 | 0.67 | 2/0 | 4645 ms | 预算比例抽取 |
| `apfd_gain` | How much does APFD improve over coverage-based baselines… | 是 | 0.67 | 3/0 | 7123 ms | 对比结论抽取 |
| `mutation_tool` | Which tool is used to generate mutants in the method sec… | 是 | 0.67 | 2/0 | 4146 ms | 方法细节定位 |
| `three_stages` | What are the three stages of the MTP approach? | 是 | 0.75 | 3/0 | 5615 ms | 多要点覆盖 |
| `table_to_tikz` | Convert the table in this paper to TikZ. | 是 | 0.00 | 4/0 | 6579 ms | 工具调用 + 可视化产物 |
| `version_diff` | Are these submissions the same paper? What changed betwe… | 是 | 0.00 | 6/0 | 4886 ms | 语义去重与版本差异 |
| `future_work` | Extract and deduplicate the future work statements in th… | 是 | 1.00 | 1/0 | 9032 ms | Future Work 抽取聚类 |
| `graph_bridge` | Build the citation graph and tell me which reference is … | 是 | 0.00 | 1/0 | 4969 ms | 引用图谱三指标 |
| `refusal_unknown` | What is the stock price of Example University in 2026? | 是 | 0.00 | 2/0 | 4146 ms | 无证据必须拒答，不得编造 |
