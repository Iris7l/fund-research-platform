---
name: drc-asset-mgmt-data-governance
description: 发展研究中心（DRC）多源资管数据治理、增量采集质检与口径感知型智能问数标准技能。当需要新增境外资管公开数据源、挂载商业终端字段映射、执行增量入库质检或审核研报取数口径时调用。
---

# DRC 多源资管数据治理与智能问数标准技能 (Agent Skill)

## 核心职责
围绕资产管理行业研究报告的数据底座建设，规范化执行 **「数据源盘点 → 语义指标定义 → 跨源字段映射与人工复核 → 幂等增量入库与程序质检 → 带口径护栏的对话问数」** 五步闭环。

## 标准操作规程 (SOP)

### 1. 新增数据源或挂载已授权商业终端
1. 先在 `scripts/init_governance_schema.py` 的 `DATA_SOURCES` 中核验授权状态（`CONNECTED` / `PENDING_AUTH` / `CATALOGED_ONLY`）与**大模型合规约束**（严禁将 Bloomberg / Wind / Morningstar 未授权原始明细外发公有云 API）。
2. 使用 `prompts/01_cross_source_field_mapping.md` 对新增源字段生成映射草案，重点检查：
   - 量纲乘数（`USD` / `USD_K` / `USD_M` / `USD_B`）；
   - 并表与权益口径（归母股东 vs 含合并基金少数股东）；
   - 覆盖范围（集团总 AUM vs 晨星公开基金 AUM vs SEC 13F 美股多头市值）。
3. 所有新增映射默认置为 `PENDING_REVIEW`，必须经研究员在工作台人工点击复核后方可作为主口径参与合并计算。

### 2. 执行增量入库与质量校验
```bash
python3 scripts/ingest_public_sources.py           # 幂等增量入库（支持 --refresh 在线拉取最新 SEC/FRED 披露）
python3 scripts/run_dq_checks.py                   # 运行 8 类程序化质量与口径偏离校验
python3 scripts/verify_10_samples.py               # 自动抽查 12 条跨源样本并更新核验台账
```

### 3. 研究报告取数与口径核查铁律
- **跨业态对比铁律**：当同时检索传统资管（BLK/TROW/IVZ/BEN/AMG/FHI/APAM）与另类资管（BX/KKR/APO/ARES）或托管银行（STT）的 `REV_TOTAL`、`OP_INCOME`、`ASSETS_TOTAL`、`IMPLIED_REV_YIELD_BPS` 时，必须在输出表格中**按同业组单独分列展示**，严禁混算平均值。
- **事实与推断隔离铁律**：凡来自 `fact_observations` 的数字必须附带 `source_id + accession_no`；凡同比增速、CAGR 或周期解读必须置于【AI辅助研究推断】区块。

### 4. 回归测试门禁
每次修改语义字典或问数引擎后，必须执行 220+ 黄金案例回归验证，确保综合准确率 ≥ 98% 且口径警示召回率 = 100%：
```bash
python3 scripts/generate_golden_qa.py
python3 scripts/run_eval_benchmark.py
```
