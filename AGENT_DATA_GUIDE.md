# Agent 直连取数规范与标准宽表字典 (AGENT_DATA_GUIDE.md)

> **设计目标**：面向研究人员日常使用的 Coding Agent（Claude Code / Cursor / Antigravity / Python 脚本）提供**零歧义、免复杂关联（Flat Wide-Table First）**的只读取数底座。Agent 无需理解底层异构 XML/XBRL 或数仓原始代码表名，直接查询以下 6 张标准化主题宽表与 2 张数仓元数据索引表即可完成研报取数。

---

## 一、 数据库直连方式

- **SQLite 文件路径**：`data/drc_research.db`（建议只读模式挂载：`file:data/drc_research.db?mode=ro`）
- **HTTP 只读 SQL 接口**：`POST /api/sql`（请求体：`{"sql": "SELECT ..."}`，仅开放单条 `SELECT/WITH`）
- **Schema 自动发现接口**：`GET /api/schema`（返回全部业务宽表字段名、单位注释及样例行）

---

## 二、 核心主题宽表清单（Agent 优先查询层）

### 1. `ltc_asset_allocation` — 境内外中长期资金（养老金/主权/保险）资产配置宽表
一行代表「一个国家养老金体系或标杆长钱机构 × 一个年度」：
- 主键：`(inst_code, year)`
- 维度列：`inst_code` (`JP_GPIF`/`NO_GPFG`/`US_CALPERS`/`CA_CPPIB`/`CN_NCSSF`/`CN_EAP`/`CN_INS`/`OECD_US`等), `inst_name_cn`, `country_or_region`, `category_group` (`OECD国家养老金总体` | `境外标杆养老/主权基金` | `中国境内中长期资金支柱`), `year`
- 指标列（统一单位）：`total_assets_usd_bn` (十亿美元), `pct_of_gdp` (%), `equity_pct` (权益%), `fixed_income_pct` (固收%), `alternatives_pct` (另类/实物%), `cash_and_other_pct` (现金及其他%), `foreign_alloc_pct` (境外配置%), `annual_return_pct` (当年投资收益率%)
- 溯源列：`source_authority`, `caliber_note`

### 2. `global_fund_market_flows` — 美/欧/日/中 四大公募与ETF市场规模及资金流宽表
- 主键：`(market_code, fund_type, year)`（`market_code`: `US` ICI / `EU` EFAMA / `JP` JITA / `CN` AMAC）
- 指标列：`net_assets_usd_bn` (期末净资产, 十亿美元), `net_flows_usd_bn` (年度净资金流, 十亿美元), `market_share_pct` (结构占比%), `source_authority`

### 3. `sec_nport_fund_flows` — 美国 SEC Form N-PORT 旗舰基金规模与月度申赎流实盘表
- 主键：`series_id`（覆盖 Vanguard、iShares、Fidelity、PIMCO 等旗舰公募/ETF）
- 指标列：`fund_name`, `manager_group`, `report_date`, `net_assets_usd_bn` (十亿美元), `m1_net_flow_mn`, `m2_net_flow_mn`, `m3_net_flow_mn`, `qtr_net_flow_mn` (季度合计净申赎, 百万美元), `accession_no`, `filing_url`

### 4. `am_annual_panel` — 12家全球头部上市资管机构经营与财务年度宽表
- 主键：`(entity_id, year)`（`BLK`/`BX`/`KKR`/`APO`/`ARES`/`TROW`/`BEN`/`IVZ`/`AMG`/`FHI`/`APAM`/`STT`，`2020-2025`）
- 指标列：`aum_total_bn` (十亿美元), `fee_aum_bn`, `net_flows_bn`, `holdings_13f_bn`, `ratio_13f_to_aum_pct`, `rev_total_mn` (百万美元), `rev_mgmt_fee_mn`, `op_income_mn`, `pretax_income_mn`, `net_income_mn`, `assets_total_mn`, `equity_total_mn`, `eps_diluted`, `op_margin_pct`, `roe_pct`, `implied_rev_bps`
- 口径护栏列：`comparability_group` (`TRADITIONAL_AM` / `ALTERNATIVE_AM` / `ALTERNATIVE_INSURANCE_AM` / `CUSTODY_BANK`), `fiscal_year_end` (`BEN` 为 `09-30`)

### 5. `sec_13f_holdings` — 海外资管机构 SEC 13F 季度重仓股与ETF明细表
- 字段：`entity_id`, `manager_name_cn`, `report_date`, `issuer_name`, `security_class`, `cusip`, `value_usd_mn` (百万美元), `shares`, `weight_in_13f_pct` (占该机构13F总市值%), `accession_no`

### 6. `warehouse_product_master` & `warehouse_holder_stats` — 内部投研数仓多源产品标准主表
- 清洗整合内部数仓样例中的 **晨星全球基金、晨星中国公募风险评级、彭博全球ETF、港交所ETF、人社部备案企业年金养老金产品、保险资管产品** 共 5,000+ 只产品记录，及公募基金机构/个人持有人结构序列。

---

## 三、 内部投研数仓（288张原始表）检索索引层

当需要查找尚未加工进宽表的底层原始字段时，Agent 可直接检索：
- `dw_raw_table_catalog`：包含 `MORNING_STAR`（晨星）、`BBG_DL`（彭博）、`TYDW_FILESYNC`（Wind）全部原始表名、中文表注释、业务域分类（`domain_group`）及 5 行真实样本 JSON。
- `dw_raw_column_dictionary`：包含全部 6,500+ 个原始字段名、推断类型与真实样本值。

```sql
-- 示例：Agent 查找内部数仓中所有与“养老金”或“持有人结构”相关的底层表
SELECT vendor, schema_name, table_name, table_comment_cn, column_count
FROM dw_raw_table_catalog
WHERE table_comment_cn LIKE '%养老%' OR table_comment_cn LIKE '%持有人%';
```
