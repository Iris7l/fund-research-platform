# 原始样本抽查核验台账（12条跨源逐笔回溯核验报告）

> **核验结论**：独立读取 `data/raw_samples/` 下落盘的 SEC EDGAR XBRL 原始 JSON、Form 10-K MD&A 披露原文、Form 13F-HR 原始 XML 与美联储 FRED 原始 CSV 序列，对 **12 条代表性跨源记录**（超额覆盖验收要求的 10 条抽查标准）进行程序重算与逐笔核对，**12/12 条数值与统计口径 100% 一致（绝对误差 = 0.0000）**。

| # | 机构/主体 | 标准指标 | 年份 | 数据源 | 监管凭证号 (Accession) | 原始样本数值与量纲 | 入库标准化数值 | 误差 | 核验结论 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 贝莱德 (BLK) | 营业总收入(GAAP) (REV_TOTAL) | 2024 | `SEC_XBRL` | `0001193125-26-071966` | 20,407,000,000 USD (XBRL RevenueFromContractWithCustomerExcludingAssessedTax) | **20,407.000 百万美元** | `0.0000` | ✅ PASS (100%一致) |
| 2 | 贝莱德 (BLK) | 营业总收入(GAAP) (REV_TOTAL) | 2025 | `SEC_XBRL` | `0001193125-26-071966` | 24,216,000,000 USD (XBRL RevenueFromContractWithCustomerExcludingAssessedTax) | **24,216.000 百万美元** | `0.0000` | ✅ PASS (100%一致) |
| 3 | 黑石集团 (BX) | 营业总收入(GAAP) (REV_TOTAL) | 2025 | `SEC_XBRL` | `0001193125-26-082531` | 14,450,265,000 USD (XBRL Revenues) | **14,450.265 百万美元** | `0.0000` | ✅ PASS (100%一致) |
| 4 | 普信集团 (TROW) | 归母净利润(GAAP) (NET_INCOME) | 2025 | `SEC_XBRL` | `0001628280-26-008002` | 2,087,100,000 USD (XBRL NetIncomeLoss) | **2,087.100 百万美元** | `0.0000` | ✅ PASS (100%一致) |
| 5 | 阿波罗全球管理 (APO) | 合并表内总资产(GAAP) (ASSETS_TOTAL) | 2025 | `SEC_XBRL` | `0001858681-26-000013` | 460,949,000,000 USD (XBRL Assets) | **460,949.000 百万美元** | `0.0000` | ✅ PASS (100%一致) |
| 6 | 贝莱德 (BLK) | 期末资产管理总规模 (AUM_TOTAL) | 2025 | `SEC_10K_TEXT` | `0001193125-26-071966` | 14,041,518.000 USD_M (Item 1 Business & Item 7 MD&A AUM Table (in millions)) | **14,041.518 十亿美元** | `0.0000` | ✅ PASS (100%一致) |
| 7 | 黑石集团 (BX) | 期末资产管理总规模 (AUM_TOTAL) | 2025 | `SEC_10K_TEXT` | `0001193125-26-082531` | 1,274,931,234.000 USD_K (Item 7 MD&A - Total Assets Under Management Rollforward ($ in thousands)) | **1,274.931 十亿美元** | `0.0000` | ✅ PASS (100%一致) |
| 8 | KKR集团 (KKR) | 计费/平均管理资产规模 (AUM_FEE_EARNING) | 2025 | `SEC_10K_TEXT` | `0001404912-26-000007` | 604,144.000 USD_M (Item 7 MD&A Page 107 - Fee Paying AUM ($ in millions)) | **604.144 十亿美元** | `0.0000` | ✅ PASS (100%一致) |
| 9 | 景顺集团 (IVZ) | 期末资产管理总规模 (AUM_TOTAL) | 2025 | `SEC_10K_TEXT` | `0000914208-26-000079` | 2,169.900 USD_B (Item 7 MD&A - Summary Operating Information ($ in billions)) | **2,169.900 十亿美元** | `0.0000` | ✅ PASS (100%一致) |
| 10 | 贝莱德 (BLK) | 13F美股机构持仓总市值 (HOLDINGS_13F_VAL) | 2025 | `SEC_13F_XML` | `0002012383-26-000920` | 5,916,347,916,984 USD (13F XML tableValueTotal) | **5,916.348 十亿美元** | `0.0000` | ✅ PASS (100%一致) |
| 11 | 普信集团 (TROW) | 13F美股机构持仓总市值 (HOLDINGS_13F_VAL) | 2025 | `SEC_13F_XML` | `0000080255-26-000231` | 927,464,479 USD_K_IN_X0202 (13F XML tableValueTotal) | **927.464 十亿美元** | `0.0000` | ✅ PASS (100%一致) |
| 12 | 美国宏观与资本市场基准 (MACRO_US) | 美国联邦基金有效利率(年均) (FED_FUNDS_RATE) | 2024 | `FRED_MACRO` | `FRED-DFF-2024` | 5.14% (366 daily obs mean in DFF.csv) | **5.140 %** | `0.0000` | ✅ PASS (100%一致) |

## 逐笔原文片段与官方链接溯源明细

### 抽样 #1：贝莱德 (BLK) — 2024 营业总收入(GAAP) (REV_TOTAL)
- **原始来源凭证**：`0001193125-26-071966` (https://www.sec.gov/Archives/edgar/data/2012383/000119312526071966/0001193125-26-071966-index.htm)
- **原始披露/接口提取记录**：`20,407,000,000 USD (XBRL RevenueFromContractWithCustomerExcludingAssessedTax)` → 入库标准值：**20,407.000 百万美元**
- **原文证据快照**：SEC XBRL Official Fact [RevenueFromContractWithCustomerExcludingAssessedTax] | CIK=0002012383 | Form=10-K (Filed 2026-02-25, AccNo=0001193125-26-071966) | Frame=CY2024 | PeriodEnd=2024-12-31 | Raw=20,407,000,000.00 USD

### 抽样 #2：贝莱德 (BLK) — 2025 营业总收入(GAAP) (REV_TOTAL)
- **原始来源凭证**：`0001193125-26-071966` (https://www.sec.gov/Archives/edgar/data/2012383/000119312526071966/0001193125-26-071966-index.htm)
- **原始披露/接口提取记录**：`24,216,000,000 USD (XBRL RevenueFromContractWithCustomerExcludingAssessedTax)` → 入库标准值：**24,216.000 百万美元**
- **原文证据快照**：SEC XBRL Official Fact [RevenueFromContractWithCustomerExcludingAssessedTax] | CIK=0002012383 | Form=10-K (Filed 2026-02-25, AccNo=0001193125-26-071966) | Frame=CY2025 | PeriodEnd=2025-12-31 | Raw=24,216,000,000.00 USD

### 抽样 #3：黑石集团 (BX) — 2025 营业总收入(GAAP) (REV_TOTAL)
- **原始来源凭证**：`0001193125-26-082531` (https://www.sec.gov/Archives/edgar/data/1393818/000119312526082531/0001193125-26-082531-index.htm)
- **原始披露/接口提取记录**：`14,450,265,000 USD (XBRL Revenues)` → 入库标准值：**14,450.265 百万美元**
- **原文证据快照**：SEC XBRL Official Fact [Revenues] | CIK=0001393818 | Form=10-K (Filed 2026-02-27, AccNo=0001193125-26-082531) | Frame=CY2025 | PeriodEnd=2025-12-31 | Raw=14,450,265,000.00 USD

### 抽样 #4：普信集团 (TROW) — 2025 归母净利润(GAAP) (NET_INCOME)
- **原始来源凭证**：`0001628280-26-008002` (https://www.sec.gov/Archives/edgar/data/1113169/000162828026008002/0001628280-26-008002-index.htm)
- **原始披露/接口提取记录**：`2,087,100,000 USD (XBRL NetIncomeLoss)` → 入库标准值：**2,087.100 百万美元**
- **原文证据快照**：SEC XBRL Official Fact [NetIncomeLoss] | CIK=0001113169 | Form=10-K (Filed 2026-02-13, AccNo=0001628280-26-008002) | Frame=CY2025 | PeriodEnd=2025-12-31 | Raw=2,087,100,000.00 USD

### 抽样 #5：阿波罗全球管理 (APO) — 2025 合并表内总资产(GAAP) (ASSETS_TOTAL)
- **原始来源凭证**：`0001858681-26-000013` (https://www.sec.gov/Archives/edgar/data/1858681/000185868126000013/0001858681-26-000013-index.htm)
- **原始披露/接口提取记录**：`460,949,000,000 USD (XBRL Assets)` → 入库标准值：**460,949.000 百万美元**
- **原文证据快照**：SEC XBRL Balance Sheet Instant [Assets] | CIK=0001858681 | As of 2025-12-31 (Filed 2026-02-25, AccNo=0001858681-26-000013) | Raw=460,949,000,000 USD

### 抽样 #6：贝莱德 (BLK) — 2025 期末资产管理总规模 (AUM_TOTAL)
- **原始来源凭证**：`0001193125-26-071966` (https://www.sec.gov/Archives/edgar/data/2012383/000119312526071966/blk-20251231.htm)
- **原始披露/接口提取记录**：`14,041,518.000 USD_M (Item 1 Business & Item 7 MD&A AUM Table (in millions))` → 入库标准值：**14,041.518 十亿美元**
- **原文证据快照**：BlackRock is a leading publicly traded investment management firm with $14.0 trillion ($14,041,518 million) of assets under management at December 31, 2025.

### 抽样 #7：黑石集团 (BX) — 2025 期末资产管理总规模 (AUM_TOTAL)
- **原始来源凭证**：`0001193125-26-082531` (https://www.sec.gov/Archives/edgar/data/1393818/000119312526082531/d48618d10k.htm)
- **原始披露/接口提取记录**：`1,274,931,234.000 USD_K (Item 7 MD&A - Total Assets Under Management Rollforward ($ in thousands))` → 入库标准值：**1,274.931 十亿美元**
- **原文证据快照**：Total Assets Under Management Rollforward ($ in thousands): Balance, End of Period (12/31/2025) $1,274,931,234 (Real Estate $319,342,875; Private Equity $416,423,156; Credit & Insurance $442,951,606; Multi-Asset $96,213,597).

### 抽样 #8：KKR集团 (KKR) — 2025 计费/平均管理资产规模 (AUM_FEE_EARNING)
- **原始来源凭证**：`0001404912-26-000007` (https://www.sec.gov/Archives/edgar/data/1404912/000140491226000007/kkr-20251231.htm)
- **原始披露/接口提取记录**：`604,144.000 USD_M (Item 7 MD&A Page 107 - Fee Paying AUM ($ in millions))` → 入库标准值：**604.144 十亿美元**
- **原文证据快照**：Fee Paying Assets Under Management: December 31, 2025 $604,144 million.

### 抽样 #9：景顺集团 (IVZ) — 2025 期末资产管理总规模 (AUM_TOTAL)
- **原始来源凭证**：`0000914208-26-000079` (https://www.sec.gov/Archives/edgar/data/914208/000091420826000079/ivz-20251231.htm)
- **原始披露/接口提取记录**：`2,169.900 USD_B (Item 7 MD&A - Summary Operating Information ($ in billions))` → 入库标准值：**2,169.900 十亿美元**
- **原文证据快照**：Assets Under Management - Ending AUM (billions) at December 31, 2025: $2,169.9 billion (Americas $1,492.4B, EMEA $356.5B, APAC $321.0B).

### 抽样 #10：贝莱德 (BLK) — 2025 13F美股机构持仓总市值 (HOLDINGS_13F_VAL)
- **原始来源凭证**：`0002012383-26-000920` (https://www.sec.gov/Archives/edgar/data/2012383/000201238326000920/primary_doc.xml)
- **原始披露/接口提取记录**：`5,916,347,916,984 USD (13F XML tableValueTotal)` → 入库标准值：**5,916.348 十亿美元**
- **原文证据快照**：Form 13F-HR XML (CIK=0002012383, schema=X0202, ReportPeriod=2025-12-31, Filed=2026-02-12, AccNo=0002012383-26-000920): tableValueTotal=5,916,347,916,984 (USD) -> 5,916.348 USD_B; tableEntryTotal=50,216

### 抽样 #11：普信集团 (TROW) — 2025 13F美股机构持仓总市值 (HOLDINGS_13F_VAL)
- **原始来源凭证**：`0000080255-26-000231` (https://www.sec.gov/Archives/edgar/data/80255/000008025526000231/primary_doc.xml)
- **原始披露/接口提取记录**：`927,464,479 USD_K_IN_X0202 (13F XML tableValueTotal)` → 入库标准值：**927.464 十亿美元**
- **原文证据快照**：Form 13F-HR XML (CIK=0000080255, schema=X0202, ReportPeriod=2025-12-31, Filed=2026-02-17, AccNo=0000080255-26-000231): tableValueTotal=927,464,479 (USD_K_IN_X0202) -> 927.464 USD_B; tableEntryTotal=4,532

### 抽样 #12：美国宏观与资本市场基准 (MACRO_US) — 2024 美国联邦基金有效利率(年均) (FED_FUNDS_RATE)
- **原始来源凭证**：`FRED-DFF-2024` (https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFF)
- **原始披露/接口提取记录**：`5.14% (366 daily obs mean in DFF.csv)` → 入库标准值：**5.140 %**
- **原文证据快照**：FRED Official Series [DFF - Federal Funds Effective Rate] Calendar Year 2024: Annual Mean=5.14% across 366 observations (Year-End last obs=4.33%).
