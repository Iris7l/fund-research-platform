#!/usr/bin/env python3
"""
初始化发展研究中心（DRC）多源数据治理与研究数据库 Schema、10大数据源目录、
12家全球头部资管机构主体及谱系别名库、20个核心研究指标语义字典与 68 条跨源字段映射规则。
"""
import json
import os
import sqlite3
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "drc_research.db")
SEED_EXPORT_PATH = os.path.join(BASE_DIR, "data", "catalog_seed.json")


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS data_sources (
    source_id TEXT PRIMARY KEY,
    source_name TEXT NOT NULL,
    vendor TEXT NOT NULL,
    source_category TEXT NOT NULL,          -- COMMERCIAL_TERMINAL | PUBLIC_REGULATORY | PUBLIC_MACRO
    access_status TEXT NOT NULL,            -- CONNECTED (已接入) | PENDING_AUTH (待授权) | CATALOGED_ONLY (仅盘点)
    coverage_scope TEXT NOT NULL,
    access_method TEXT NOT NULL,
    rate_and_quota_limits TEXT NOT NULL,
    license_and_ai_constraints TEXT NOT NULL,
    update_frequency TEXT NOT NULL,
    priority_rank INTEGER NOT NULL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS entities (
    entity_id TEXT PRIMARY KEY,
    ticker TEXT NOT NULL,
    name_cn TEXT NOT NULL,
    name_en TEXT NOT NULL,
    business_model TEXT NOT NULL,           -- TRADITIONAL_PASSIVE | TRADITIONAL_ACTIVE | ALTERNATIVE | CUSTODY_BANK_AM | MACRO_BENCHMARK
    business_model_cn TEXT NOT NULL,
    hq_country TEXT NOT NULL,
    primary_cik TEXT,
    predecessor_ciks TEXT,                  -- JSON array of legacy CIKs unified into this entity
    subsidiary_13f_cik TEXT,                -- SEC Form 13F RIA filer CIK if distinct from listed parent
    subsidiary_13f_name TEXT,
    fiscal_year_end TEXT NOT NULL,          -- e.g., 12-31 or 09-30
    listing_exchange TEXT,
    comparability_group TEXT NOT NULL,
    governance_note TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entity_aliases (
    alias_id INTEGER PRIMARY KEY AUTOINCREMENT,
    alias_text TEXT NOT NULL UNIQUE,
    entity_id TEXT NOT NULL,
    alias_type TEXT NOT NULL,               -- CN_NAME | EN_NAME | TICKER | FORMER_NAME | SUBSIDIARY | AMBIGUOUS_GUARD
    disambiguation_note TEXT,
    FOREIGN KEY (entity_id) REFERENCES entities(entity_id)
);

CREATE TABLE IF NOT EXISTS metric_dictionary (
    metric_code TEXT PRIMARY KEY,
    metric_name_cn TEXT NOT NULL,
    metric_name_en TEXT NOT NULL,
    domain_category TEXT NOT NULL,          -- AUM与资金流 | 营收与费率 | 盈利与回报 | 资产负债与现金流 | 机构持仓(13F) | 宏观市场基准
    standard_unit TEXT NOT NULL,
    standard_unit_cn TEXT NOT NULL,
    frequency TEXT NOT NULL,
    is_derived INTEGER NOT NULL DEFAULT 0,
    formula_expr TEXT,
    definition_cn TEXT NOT NULL,
    statistical_scope TEXT NOT NULL,
    comparability_level TEXT NOT NULL,      -- HIGH (直接可比) | CONDITIONAL (条件可比) | CAUTION_INCOMPARABLE (跨业态不可直接比)
    incomparability_warning TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'VERIFIED',
    reviewed_by TEXT
);

CREATE TABLE IF NOT EXISTS field_mappings (
    mapping_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    source_table_or_endpoint TEXT NOT NULL,
    source_field_name TEXT NOT NULL,
    source_field_label TEXT NOT NULL,
    metric_code TEXT NOT NULL,
    proposed_cn_name TEXT NOT NULL,
    source_unit TEXT NOT NULL,
    unit_multiplier_to_std REAL NOT NULL DEFAULT 1.0,
    match_confidence REAL NOT NULL,
    mapping_method TEXT NOT NULL,           -- AI_SEMANTIC + RULE_VERIFIED
    caliber_diff_note TEXT NOT NULL,
    sample_raw_value TEXT,
    review_status TEXT NOT NULL,            -- VERIFIED (规则核验) | PENDING_REVIEW (待人工审核) | CATALOG_ONLY (仅登记)
    reviewed_by TEXT,
    reviewed_at TEXT,
    FOREIGN KEY (source_id) REFERENCES data_sources(source_id),
    FOREIGN KEY (metric_code) REFERENCES metric_dictionary(metric_code),
    UNIQUE(source_id, source_field_name, metric_code)
);

CREATE TABLE IF NOT EXISTS fact_observations (
    obs_id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL,
    metric_code TEXT NOT NULL,
    period_year INTEGER NOT NULL,
    period_end_date TEXT NOT NULL,
    value_std REAL NOT NULL,
    unit_std TEXT NOT NULL,
    value_raw REAL,
    unit_raw TEXT,
    source_id TEXT NOT NULL,
    source_field TEXT NOT NULL,
    accession_no TEXT,
    filing_date TEXT,
    source_url TEXT,
    section_locator TEXT,
    evidence_snippet TEXT,
    extraction_method TEXT NOT NULL,        -- XBRL_API | XML_PARSER | LLM_JSON_TEMPLATE_10K | DERIVED_CALC | CSV_SERIES
    is_ai_inferred INTEGER NOT NULL DEFAULT 0,
    quality_flag TEXT NOT NULL DEFAULT 'PASS',
    record_hash TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    FOREIGN KEY (entity_id) REFERENCES entities(entity_id),
    FOREIGN KEY (metric_code) REFERENCES metric_dictionary(metric_code),
    FOREIGN KEY (source_id) REFERENCES data_sources(source_id),
    UNIQUE(entity_id, metric_code, period_year, source_id)
);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    trigger_mode TEXT NOT NULL,
    sources_processed TEXT NOT NULL,
    inserted_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    unchanged_count INTEGER NOT NULL DEFAULT 0,
    dq_issue_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    summary_note TEXT
);

CREATE TABLE IF NOT EXISTS dq_issues (
    issue_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    rule_code TEXT NOT NULL,
    rule_name_cn TEXT NOT NULL,
    severity TEXT NOT NULL,                 -- HIGH | MEDIUM | INFO
    entity_id TEXT,
    metric_code TEXT,
    period_year INTEGER,
    source_id TEXT,
    raw_value_desc TEXT NOT NULL,
    normalized_value_desc TEXT,
    programmatic_action TEXT NOT NULL,
    ai_explanation TEXT NOT NULL,
    source_reference TEXT,
    review_status TEXT NOT NULL DEFAULT 'OPEN_MONITORED',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_review_logs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_type TEXT NOT NULL,              -- FIELD_MAPPING | METRIC_DICT | DQ_ISSUE
    target_id TEXT NOT NULL,
    action TEXT NOT NULL,                   -- APPROVE | FLAG_CAUTION | UPDATE_NOTE | REJECT
    reviewer TEXT NOT NULL,
    comment TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS golden_qa_cases (
    case_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    difficulty TEXT NOT NULL,               -- EASY | MEDIUM | HARD | ADVERSARIAL
    question TEXT NOT NULL,
    expected_intent TEXT NOT NULL,
    expected_entities TEXT NOT NULL,        -- JSON list
    expected_metrics TEXT NOT NULL,         -- JSON list
    reference_sql TEXT,
    expected_answer_summary TEXT NOT NULL,
    expected_numeric_check TEXT,            -- JSON dict of key numbers to verify dynamically against DB
    requires_caliber_warning INTEGER NOT NULL DEFAULT 0,
    expected_caliber_keywords TEXT,         -- JSON list of required explanation concepts
    is_unanswerable_guard INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS eval_runs (
    eval_run_id TEXT PRIMARY KEY,
    executed_at TEXT NOT NULL,
    engine_mode TEXT NOT NULL,              -- BASELINE_V1_RAW_SCHEMA | ENHANCED_V2_GOVERNED
    total_cases INTEGER NOT NULL,
    sql_exec_pass INTEGER NOT NULL,
    numeric_exact_pass INTEGER NOT NULL,
    caliber_guard_pass INTEGER NOT NULL,
    hallucination_guard_pass INTEGER NOT NULL,
    overall_accuracy REAL NOT NULL,
    report_json TEXT NOT NULL
);
"""


DATA_SOURCES = [
    # === 4 个已接入真实公开权威数据源 (CONNECTED) ===
    {
        "source_id": "SEC_XBRL",
        "source_name": "SEC EDGAR XBRL CompanyFacts 官方结构化财报库",
        "vendor": "U.S. Securities and Exchange Commission (SEC)",
        "source_category": "PUBLIC_REGULATORY",
        "access_status": "CONNECTED",
        "coverage_scope": "美国及赴美上市全球资管机构 10-K/10-Q/20-F US-GAAP 标准化财务三表历史全量明细（营收、管理费、营业利润、税前利润、净利润、总资产、净资产、现金流、EPS）",
        "access_method": "REST JSON API (https://data.sec.gov/api/xbrl/companyfacts/CIK{10位CIK}.json)，免Key公开访问，需声明合规 User-Agent",
        "rate_and_quota_limits": "SEC Fair Access 限速 ≤ 10 请求/秒；无商业下载配额上限",
        "license_and_ai_constraints": "美国联邦政府公共领域数据（Public Domain），允许自由入库、衍生计算及传入内部/外部大模型上下文",
        "update_frequency": "季报/年报披露后实时同步（秒级至分钟级）",
        "priority_rank": 1,
        "notes": "已接入并完成 12 家全球头部上市资管机构 2020-2025 年报数据入库；需注意 US-GAAP 不含表外客户 AUM，且需处理 CIK 重组沿革（如贝莱德 2024 重组）。"
    },
    {
        "source_id": "SEC_10K_TEXT",
        "source_name": "SEC EDGAR Form 10-K 年报原文与 MD&A 经营表格抽取源",
        "vendor": "U.S. Securities and Exchange Commission (SEC)",
        "source_category": "PUBLIC_REGULATORY",
        "access_status": "CONNECTED",
        "coverage_scope": "上市资管机构 10-K 年报 Item 1 (Business) 与 Item 7 (MD&A) 中披露的表外核心经营指标：期末总 AUM、计费/平均 AUM、客户净流入(Net Flows)及分资产类别明细",
        "access_method": "SEC EDGAR Submissions API + Archives HTML 原文拉取 + 大模型结构化 JSON 模板抽取与程序校验",
        "rate_and_quota_limits": "SEC Fair Access 限速 ≤ 10 请求/秒；单份 10-K HTML 约 1.5MB-8MB，支持 HTTP Range 分段拉取",
        "license_and_ai_constraints": "公共领域披露文件，允许原文片段留存、向量化检索及大模型抽取；强制保留原文句段与章节表格位置以备复核",
        "update_frequency": "年度（通常财年结束后 45-60 天内披露）",
        "priority_rank": 2,
        "notes": "融合课题四核心能力：解决 US-GAAP XBRL 缺失资管最核心指标（AUM 与净流入）的痛点，处理千元(BX)/百万元(BLK,KKR)/十亿美元(IVZ,TROW)多单位异构问题。"
    },
    {
        "source_id": "SEC_13F_XML",
        "source_name": "SEC EDGAR Form 13F-HR 机构美股持仓季度申报库",
        "vendor": "U.S. Securities and Exchange Commission (SEC)",
        "source_category": "PUBLIC_REGULATORY",
        "access_status": "CONNECTED",
        "coverage_scope": "管理 Section 13(f) 美国交易所上市权益证券 ≥ 1亿美元的机构投资经理季度末美股/ETF/期权多头持仓市值与证券笔数",
        "access_method": "SEC EDGAR Archives XML 解析 (primary_doc.xml 封面汇总与 infotable.xml 明细)",
        "rate_and_quota_limits": "SEC Fair Access 限速 ≤ 10 请求/秒；季度结束后 45 天内披露",
        "license_and_ai_constraints": "公共领域监管申报数据，可自由入库与 AI 分析",
        "update_frequency": "季度（Q1-Q4 结束后 45 日内）",
        "priority_rank": 3,
        "notes": "关键治理点：① 子公司申报主体映射（如普信、KKR、阿波罗由旗下 RIA 子公司 CIK 申报 13F）；② 2023年1月起 XML schema X0202 由『千美元』改为『精确美元』，需程序自动纠偏 1000 倍单位跳变；③ 仅含美股多头，严禁等同于总 AUM。"
    },
    {
        "source_id": "FRED_MACRO",
        "source_name": "美联储经济数据库 (FRED Macro & Rates Benchmark)",
        "vendor": "Federal Reserve Bank of St. Louis",
        "source_category": "PUBLIC_MACRO",
        "access_status": "CONNECTED",
        "coverage_scope": "美国联邦基金有效利率 (DFF)、10年期美债收益率 (DGS10) 等宏观利率与流动性周期基准序列",
        "access_method": "FRED Graph CSV 直连端点 / REST API",
        "rate_and_quota_limits": "公开序列免鉴权 CSV 快速拉取；API Key 模式 120 请求/分钟",
        "license_and_ai_constraints": "美联储公开统计序列允许内部研究入库与模型上下文注入（部分第三方商业指数序列除外）",
        "update_frequency": "日度更新，按年度均值/期末值聚合入库",
        "priority_rank": 4,
        "notes": "用于支撑发展研究中心分析『加息/降息周期对货币基金(FHI)、传统主动权益(TROW)与另类私募信贷(BX/APO/ARES) AUM 及费率的差异化影响』。"
    },

    # === 2 个待授权核心商业终端数据源 (PENDING_AUTH) ===
    {
        "source_id": "WIND",
        "source_name": "万得金融终端与量化接口 (Wind Financial Terminal / WindPy)",
        "vendor": "万得信息技术股份有限公司 (Wind)",
        "source_category": "COMMERCIAL_TERMINAL",
        "access_status": "PENDING_AUTH",
        "coverage_scope": "中国公募基金管理人/产品全量规模与申赎净流入、国内资管行业统计、全球美股/港股上市公司财报转译指标(FA系列)及宏观EDB数据库",
        "access_method": "本地终端插件 Excel / Python WindPy 接口 (w.wsd, w.wss, w.edb) / 企业级 Wind API 落地库",
        "rate_and_quota_limits": "单终端账号通常受每周/每月函数提取单元格流量上限约束（如数百万指标点/周），且绑定本机硬件指纹或内网 IP",
        "license_and_ai_constraints": "严格商业授权：仅限持牌终端用户内部研究使用；未经万得书面许可，严禁将原始批量数据用于外部大模型训练或对外商业分发，调用公司内部私有部署大模型需经合规脱敏网关",
        "update_frequency": "日度/季报实时更新",
        "priority_rank": 5,
        "notes": "已完成核心美股资管财报字段(FA_TOT_REV 等)与国内对标字段预映射；待中心分配机构 API 账号或落地库只读视图权限后即可一键挂载。"
    },
    {
        "source_id": "MORNING_STAR",
        "source_name": "晨星全球基金与资管资金流数据库 (Morningstar Direct)",
        "vendor": "Morningstar, Inc.",
        "source_category": "COMMERCIAL_TERMINAL",
        "access_status": "PENDING_AUTH",
        "coverage_scope": "全球开放式共同基金、ETF、货币市场基金的产品级月度 AUM、有机净资金流(Organic Growth / Net Flows)、费率(Expense Ratio)及晨星星级评级",
        "access_method": "Morningstar Direct 桌面端导出 / Morningstar Direct Web Services Python SDK / 企业 Data Feed",
        "rate_and_quota_limits": "按并发席位计费；Excel 插件及 API 存在单次导出行数与月度配额限制",
        "license_and_ai_constraints": "禁止将晨星专有星级评价、分类体系与底层产品资金流批量缓存在非授权公共库，禁止向公有云外部 LLM 发送未脱敏底层明细；报告引用需加注『数据来源：Morningstar Direct』版权声明",
        "update_frequency": "净值日更，全球资金流月更（次月中旬）",
        "priority_rank": 6,
        "notes": "重要口径差异：Morningstar『Asset Manager Fund Family AUM』仅统计公开注册共同基金与 ETF，不包含机构专户(SMA)、养老金委托账户及私募另类基金，通常仅为贝莱德/景顺总 AUM 的 55%-75%。"
    },

    # === 4 个仅盘点商业数据源 (CATALOGED_ONLY) ===
    {
        "source_id": "BBG_DL",
        "source_name": "彭博数据许可与终端接口 (Bloomberg Data License / BQL)",
        "vendor": "Bloomberg L.P.",
        "source_category": "COMMERCIAL_TERMINAL",
        "access_status": "CATALOGED_ONLY",
        "coverage_scope": "全球上市资管公司标准化财报、另类资管行业专用 Non-GAAP 指标（Fee-Related Earnings FRE、Distributable Earnings DE、Fee-Earning AUM）、卖方一致预期与全球债券/衍生品定价",
        "access_method": "Bloomberg Terminal BLPAPI / BQL 查询语言 / 企业级 SFTP Data License 批量文件",
        "rate_and_quota_limits": "桌面端 Anywhere/Terminal 严控月度与日度证券下载条数上限；跨系统自动化入库必须单独采购企业级 Data License (DL)",
        "license_and_ai_constraints": "行业最严牌照边界：Bloomberg Terminal 桌面数据严禁入库共享（Non-Display / Derived Data 需专门牌照），严禁将原始彭博终端提取结果注入第三方公有大模型 API",
        "update_frequency": "实时行情 / 财报披露后数小时内完成 Non-GAAP 拆解",
        "priority_rank": 7,
        "notes": "在另类资管（BX/KKR/APO/ARES）研究中极具价值，因其提供经分析师标准化的可分配收益(DE)与费率相关收益(FRE)；当前本原型通过 SEC 10-K 原文抽取补充核心经营口径。"
    },
    {
        "source_id": "MSCI",
        "source_name": "MSCI 全球指数、风险因子与 ESG 研究数据库",
        "vendor": "MSCI Inc.",
        "source_category": "COMMERCIAL_TERMINAL",
        "access_status": "CATALOGED_ONLY",
        "coverage_scope": "ACWI/World/EM 全球权益基准指数表现、Barra 多因子风险暴露、全球资管机构及底层持仓 ESG 评级与碳排放强度指标",
        "access_method": "MSCI BarraOne / ESG Manager Web 平台 / SFTP 数据包与 REST API",
        "rate_and_quota_limits": "按采购模块（指数成分权重 / ESG Rating / Climate）分级授权",
        "license_and_ai_constraints": "指数点位与成分股权重外发报告受指数商标及衍生品授权严格限制；ESG 评级文本与打分不可用于外部模型微调训练",
        "update_frequency": "指数日更，ESG 评级月度/年度滚动重评",
        "priority_rank": 8,
        "notes": "主要用于测算被动 ETF 巨头（如贝莱德 iShares 对 MSCI 指数挂钩产品）的基准beta弹性与境外责任投资(ESG)专题对标。"
    },
    {
        "source_id": "REFINITIV",
        "source_name": "路孚特金融终端与理柏基金库 (LSEG Workspace / Lipper / Datastream)",
        "vendor": "London Stock Exchange Group (LSEG / Refinitiv)",
        "source_category": "COMMERCIAL_TERMINAL",
        "access_status": "CATALOGED_ONLY",
        "coverage_scope": "Lipper 理柏全球欧洲/亚太/北美基金分类规模与费率、Worldscope 全球上市公司标准化财务历史、I/B/E/S 卖方盈利预测及并购交易库",
        "access_method": "LSEG Data Library for Python / Eikon API / Datastream DSWs 接口",
        "rate_and_quota_limits": "桌面 API 限制约 10,000 数据点/请求、5 请求/秒及每日总流量上限",
        "license_and_ai_constraints": "桌面授权仅限单用户交互式研究，入库共享需升级 Enterprise Data Platform 许可；禁止将 I/B/E/S 分析师研报摘要送入外部公共大模型",
        "update_frequency": "日度/周度/季度",
        "priority_rank": 9,
        "notes": "欧洲资管机构（如 Amundi 东方汇理、Schroders 施罗德、DWS）财务与欧系 UCITS 基金跟踪首选数据源。"
    },
    {
        "source_id": "FACTSET",
        "source_name": "慧甚基本面、机构持仓穿透与行业拆分库 (FactSet Fundamentals & Ownership)",
        "vendor": "FactSet Research Systems Inc.",
        "source_category": "COMMERCIAL_TERMINAL",
        "access_status": "CATALOGED_ONLY",
        "coverage_scope": "FactSet Fundamentals (FF系列全球财报)、LionShares 全球机构持仓穿透（合并 13F + 全球基金季报持仓）、FactSet GeoRev 地区营收与 RBICS 细分业务收入拆分",
        "access_method": "FactSet Workstation插件 / FactSet Content API / Open:FactSet Data Feed (Snowflake/SQL)",
        "rate_and_quota_limits": "API 按订阅数据包及速率配额管控",
        "license_and_ai_constraints": "需遵守第三方底层交易所及数据供应商转授权协议；内部 AI 问数仅可在已获 Enterprise Feed 授权表上运行",
        "update_frequency": "日度/季度",
        "priority_rank": 10,
        "notes": "其 LionShares 机构持仓库较原始 SEC 13F 增加了非美市场（欧股、日股、港股）公开基金持仓合并，可弥补单一 13F 仅覆盖美股的局限。"
    },
]


ENTITIES = [
    {
        "entity_id": "BLK",
        "ticker": "BLK",
        "name_cn": "贝莱德",
        "name_en": "BlackRock, Inc.",
        "business_model": "TRADITIONAL_PASSIVE",
        "business_model_cn": "全球综合与被动ETF资管巨头",
        "hq_country": "US",
        "primary_cik": "0002012383",
        "predecessor_ciks": json.dumps(["0001364742"]),
        "subsidiary_13f_cik": "0002012383",
        "subsidiary_13f_name": "BlackRock, Inc. (2024Q3前为 CIK 0001364742 BlackRock Inc.)",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "TRADITIONAL_AM",
        "governance_note": "主体沿革重点：2024年10月收购 Global Infrastructure Partners (GIP) 完成控股架构重组，SEC 申报主体由 CIK 0001364742 切换为 CIK 0002012383；本库已自动合并两段 CIK 历史序列。注意中文切勿与黑石(Blackstone)混称为『黑岩』。"
    },
    {
        "entity_id": "BX",
        "ticker": "BX",
        "name_cn": "黑石集团",
        "name_en": "Blackstone Inc.",
        "business_model": "ALTERNATIVE",
        "business_model_cn": "全球另类资产管理龙头",
        "hq_country": "US",
        "primary_cik": "0001393818",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": "0001393818",
        "subsidiary_13f_name": "Blackstone Inc.",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "ALTERNATIVE_AM",
        "governance_note": "口径重点：① 10-K 中 AUM 表格以『千美元($ in thousands)』披露，本库已统一折算为十亿美元；② US-GAAP 总营收包含未实现业绩报酬(Unrealized Performance Allocations)与本金投资公允价值变动，跨年波动极大，不可与传统资管纯管理费营收直接简单对比利润率。"
    },
    {
        "entity_id": "KKR",
        "ticker": "KKR",
        "name_cn": "KKR集团",
        "name_en": "KKR & Co. Inc.",
        "business_model": "ALTERNATIVE",
        "business_model_cn": "另类资管与保险资管复合巨头",
        "hq_country": "US",
        "primary_cik": "0001404912",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": "0001399770",
        "subsidiary_13f_name": "Kohlberg Kravis Roberts & Co. L.P.",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "ALTERNATIVE_INSURANCE_AM",
        "governance_note": "口径高危警示：① KKR 收购并表保险公司 Global Atlantic 后，US-GAAP 总营收与总资产（超3000亿美元）包含庞大保险保费、投资收益及合并 VIE 基金资产，与轻资产资管机构完全不可直接对比总营收与总资产；② 13F 由子公司 CIK 0001399770 独立申报。"
    },
    {
        "entity_id": "APO",
        "ticker": "APO",
        "name_cn": "阿波罗全球管理",
        "name_en": "Apollo Global Management, Inc.",
        "business_model": "ALTERNATIVE",
        "business_model_cn": "另类信贷与退休年金服务巨头",
        "hq_country": "US",
        "primary_cik": "0001858681",
        "predecessor_ciks": json.dumps(["0001411494"]),
        "subsidiary_13f_cik": "0001449434",
        "subsidiary_13f_name": "Apollo Management Holdings, L.P.",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "ALTERNATIVE_INSURANCE_AM",
        "governance_note": "主体与口径双重治理：2022年1月与退休保险巨头 Athene 完成全资合并，上市主体由 CIK 0001411494 变更为 CIK 0001858681；合并后 GAAP 总营收超 260-320 亿美元（主体为 Athene 退休服务投资利差收入），直接计算『GAAP营收/AUM』会导致虚假超高费率假象！"
    },
    {
        "entity_id": "ARES",
        "ticker": "ARES",
        "name_cn": "阿瑞斯管理",
        "name_en": "Ares Management Corporation",
        "business_model": "ALTERNATIVE",
        "business_model_cn": "全球私募信贷与另类资管龙头",
        "hq_country": "US",
        "primary_cik": "0001176948",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": "0001259313",
        "subsidiary_13f_name": "ARES MANAGEMENT LLC",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "ALTERNATIVE_AM",
        "governance_note": "私募信贷占比极高，因此 SEC 13F 公开股票持仓市值仅占其总 AUM ($622.5B) 的极小比例；13F 申报主体为子公司 ARES MANAGEMENT LLC (CIK 0001259313)。"
    },
    {
        "entity_id": "TROW",
        "ticker": "TROW",
        "name_cn": "普信集团",
        "name_en": "T. Rowe Price Group, Inc.",
        "business_model": "TRADITIONAL_ACTIVE",
        "business_model_cn": "美国养老金与主动权益资管标杆",
        "hq_country": "US",
        "primary_cik": "0001113169",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": "0000080255",
        "subsidiary_13f_name": "PRICE T ROWE ASSOCIATES INC /MD/",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NASDAQ",
        "comparability_group": "TRADITIONAL_AM",
        "governance_note": "资产负债表极度轻资产且几乎零有息负债的纯正传统主动资管标杆；注意其 SEC 13F 持仓不在上市母公司 CIK 0001113169 名下，而由核心投顾子公司 CIK 0000080255 申报。"
    },
    {
        "entity_id": "BEN",
        "ticker": "BEN",
        "name_cn": "富兰克林邓普顿",
        "name_en": "Franklin Templeton Inc. (formerly Franklin Resources, Inc.)",
        "business_model": "TRADITIONAL_ACTIVE",
        "business_model_cn": "全球多资产与并购整合型传统资管",
        "hq_country": "US",
        "primary_cik": "0000038777",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": "0000038777",
        "subsidiary_13f_name": "Franklin Resources, Inc. / Franklin Templeton Inc.",
        "fiscal_year_end": "09-30",
        "listing_exchange": "NYSE",
        "comparability_group": "TRADITIONAL_AM",
        "governance_note": "财年口径警示：BEN 财年截止日为每年 9月30日（FYE 09-30），而非其余 11 家机构的 12月31日！横向对比年度 AUM 增速与营收时存在 1 个季度的市场窗口错位；此外公司法定英文名近期由 Franklin Resources, Inc. 更新为 Franklin Templeton Inc.。"
    },
    {
        "entity_id": "IVZ",
        "ticker": "IVZ",
        "name_cn": "景顺集团",
        "name_en": "Invesco Ltd.",
        "business_model": "TRADITIONAL_PASSIVE",
        "business_model_cn": "全球主动与特色ETF(QQQ)综合资管",
        "hq_country": "US",
        "primary_cik": "0000914208",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": "0000914208",
        "subsidiary_13f_name": "Invesco Ltd.",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "TRADITIONAL_AM",
        "governance_note": "同时具备大规模 ETF（如纳指 QQQ 联接体系）与全球主动管理产品（含中国合资景顺长城权益贡献），GAAP 营业收入含第三方分销服务费收入，研究净费率时需注意分销成本抵扣口径。"
    },
    {
        "entity_id": "AMG",
        "ticker": "AMG",
        "name_cn": "AMG资管控股",
        "name_en": "Affiliated Managers Group, Inc.",
        "business_model": "TRADITIONAL_ACTIVE",
        "business_model_cn": "多精品店股权合作型资管集团 (Multi-Boutique)",
        "hq_country": "US",
        "primary_cik": "0001004434",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": None,
        "subsidiary_13f_name": "无集团合并13F（由旗下 Pantheon、Parnassus、AQR 等精品店独立申报）",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "TRADITIONAL_AM",
        "governance_note": "商业模式特殊性：① AMG 对部分参股精品店采用权益法核算（不并表营收，但计入集团披露的 Aggregate AUM $813.3B），因此『并表 GAAP 营收 / 集团总 AUM』明显低于全资并表资管公司；② 母公司无合并 13F 申报，属结构性缺失而非采集漏报。"
    },
    {
        "entity_id": "FHI",
        "ticker": "FHI",
        "name_cn": "联邦爱马仕",
        "name_en": "Federated Hermes, Inc.",
        "business_model": "TRADITIONAL_ACTIVE",
        "business_model_cn": "货币市场基金与主动投资管理专家",
        "hq_country": "US",
        "primary_cik": "0001056288",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": "0001056288",
        "subsidiary_13f_name": "FEDERATED HERMES, INC.",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "TRADITIONAL_AM",
        "governance_note": "资产结构鲜明：货币市场基金（Money Market）占总 AUM ($902.6B) 约 75%，在美联储高利率周期（2022-2025）显著受益于资金流入与费率豁免恢复，但 13F 权益持仓占比很低。"
    },
    {
        "entity_id": "APAM",
        "ticker": "APAM",
        "name_cn": "雅迪森资管",
        "name_en": "Artisan Partners Asset Management Inc.",
        "business_model": "TRADITIONAL_ACTIVE",
        "business_model_cn": "高费率主动权益精品资管标杆",
        "hq_country": "US",
        "primary_cik": "0001517302",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": None,
        "subsidiary_13f_name": "Artisan Partners Limited Partnership (独立合伙层面申报)",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "TRADITIONAL_AM",
        "governance_note": "高主动管理附加值代表（10-K 披露加权平均费率约 69-70 bps，营业利润率超 30%）；注意其 10-K 表格以『百万美元($ in millions)』披露 AUM，入库时已除以 1000 统一转换为十亿美元。"
    },
    {
        "entity_id": "STT",
        "ticker": "STT",
        "name_cn": "道富集团",
        "name_en": "State Street Corporation (SSGA)",
        "business_model": "CUSTODY_BANK_AM",
        "business_model_cn": "全球托管银行兼ETF资管巨头 (SPDR)",
        "hq_country": "US",
        "primary_cik": "0000093751",
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": "0000093751",
        "subsidiary_13f_name": "STATE STREET CORP",
        "fiscal_year_end": "12-31",
        "listing_exchange": "NYSE",
        "comparability_group": "CUSTODY_BANK",
        "governance_note": "混业不可比重点：STT 集团层面是全球系统重要性托管银行（托管及行政管理资产 AUC/A 逾 40 万亿美元，旗下道富环球投资 SSGA 管理 AUM 约 $5.67 万亿美元），其集团 GAAP 总营收（含大量银行净利息收入与托管服务费）和表内总资产（超3000亿美元银行存款准备金/债券）严禁直接等同于纯资管业务收入与资产！"
    },
    {
        "entity_id": "MACRO_US",
        "ticker": "MACRO",
        "name_cn": "美国宏观与资本市场基准",
        "name_en": "U.S. Macro & Interest Rate Benchmarks (FRED)",
        "business_model": "MACRO_BENCHMARK",
        "business_model_cn": "宏观利率与市场周期基准",
        "hq_country": "US",
        "primary_cik": None,
        "predecessor_ciks": json.dumps([]),
        "subsidiary_13f_cik": None,
        "subsidiary_13f_name": None,
        "fiscal_year_end": "12-31",
        "listing_exchange": None,
        "comparability_group": "MACRO",
        "governance_note": "来源于美联储 FRED 官方公开序列，提供年度联邦基金有效利率与 10 年期美债收益率均值，辅助跨周期归因分析。"
    },
]


ALIASES = [
    # BLK
    ("贝莱德", "BLK", "CN_NAME", None),
    ("贝莱德集团", "BLK", "CN_NAME", None),
    ("BlackRock", "BLK", "EN_NAME", None),
    ("BlackRock Inc", "BLK", "FORMER_NAME", "2024年10月重组前主体 CIK 0001364742"),
    ("iShares", "BLK", "SUBSIDIARY", "贝莱德旗下核心 ETF 品牌安硕"),
    ("安硕", "BLK", "SUBSIDIARY", "贝莱德旗下核心 ETF 品牌 iShares"),
    ("BLK", "BLK", "TICKER", None),
    ("黑岩", "BLK", "AMBIGUOUS_GUARD", "【命名纠偏提示】中文研究报告严禁将 BlackRock 直译为『黑岩』，标准官方译名为『贝莱德』（且切勿与 Blackstone『黑石集团』混淆）！"),
    # BX
    ("黑石", "BX", "CN_NAME", None),
    ("黑石集团", "BX", "CN_NAME", None),
    ("Blackstone", "BX", "EN_NAME", None),
    ("The Blackstone Group", "BX", "FORMER_NAME", None),
    ("BX", "BX", "TICKER", None),
    # KKR
    ("KKR", "KKR", "TICKER", None),
    ("KKR集团", "KKR", "CN_NAME", None),
    ("Kohlberg Kravis Roberts", "KKR", "EN_NAME", None),
    # APO
    ("阿波罗", "APO", "CN_NAME", None),
    ("阿波罗全球管理", "APO", "CN_NAME", None),
    ("Apollo", "APO", "EN_NAME", None),
    ("Apollo Global Management", "APO", "EN_NAME", None),
    ("APO", "APO", "TICKER", None),
    ("Athene", "APO", "SUBSIDIARY", "阿波罗2022年全资合并的退休年金保险子公司"),
    # ARES
    ("阿瑞斯", "ARES", "CN_NAME", None),
    ("阿瑞斯管理", "ARES", "CN_NAME", None),
    ("Ares", "ARES", "EN_NAME", None),
    ("Ares Management", "ARES", "EN_NAME", None),
    ("ARES", "ARES", "TICKER", None),
    # TROW
    ("普信", "TROW", "CN_NAME", None),
    ("普信集团", "TROW", "CN_NAME", None),
    ("T. Rowe Price", "TROW", "EN_NAME", None),
    ("T Rowe Price", "TROW", "EN_NAME", None),
    ("TROW", "TROW", "TICKER", None),
    # BEN
    ("富兰克林邓普顿", "BEN", "CN_NAME", None),
    ("富兰克林", "BEN", "CN_NAME", None),
    ("Franklin Templeton", "BEN", "EN_NAME", None),
    ("Franklin Resources", "BEN", "FORMER_NAME", "BEN 曾用法定名称 Franklin Resources, Inc."),
    ("BEN", "BEN", "TICKER", None),
    # IVZ
    ("景顺", "IVZ", "CN_NAME", None),
    ("景顺集团", "IVZ", "CN_NAME", None),
    ("Invesco", "IVZ", "EN_NAME", None),
    ("IVZ", "IVZ", "TICKER", None),
    # AMG
    ("AMG", "AMG", "TICKER", None),
    ("AMG资管", "AMG", "CN_NAME", None),
    ("AMG资管控股", "AMG", "CN_NAME", None),
    ("Affiliated Managers Group", "AMG", "EN_NAME", None),
    # FHI
    ("联邦爱马仕", "FHI", "CN_NAME", None),
    ("Federated Hermes", "FHI", "EN_NAME", None),
    ("Federated Investors", "FHI", "FORMER_NAME", None),
    ("FHI", "FHI", "TICKER", None),
    # APAM
    ("雅迪森", "APAM", "CN_NAME", None),
    ("雅迪森资管", "APAM", "CN_NAME", None),
    ("Artisan Partners", "APAM", "EN_NAME", None),
    ("APAM", "APAM", "TICKER", None),
    # STT
    ("道富", "STT", "CN_NAME", None),
    ("道富集团", "STT", "CN_NAME", None),
    ("道富环球", "STT", "SUBSIDIARY", "State Street Global Advisors (SSGA)"),
    ("SSGA", "STT", "SUBSIDIARY", "道富旗下资管业务板块 State Street Global Advisors"),
    ("State Street", "STT", "EN_NAME", None),
    ("STT", "STT", "TICKER", None),
]


METRICS = [
    # --- 1. AUM与资金流 (3个) ---
    {
        "metric_code": "AUM_TOTAL",
        "metric_name_cn": "期末资产管理总规模",
        "metric_name_en": "Ending Total Assets Under Management (AUM)",
        "domain_category": "AUM与资金流",
        "standard_unit": "USD_B",
        "standard_unit_cn": "十亿美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "资管机构在报告期末受托管理或提供投资顾问服务的客户资产总规模（表外业务核心规模指标）。",
        "statistical_scope": "集团合并管理口径（来自 10-K Item 1/Item 7 MD&A 官方表格）",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "① 另类资管(BX/KKR/APO/ARES) Total AUM 包含未催缴承诺资本(Uncalled Commitments/Dry Powder)及杠杆资产，其实际收取管理费的基数为 Fee-Earning AUM（通常占 Total AUM 的 70%-82%）；② BEN 财年截至 9月30日；③ 切勿与 Morningstar 仅统计公开共同基金/ETF 的口径或 SEC 13F 仅统计美股多头的市值混为一谈。"
    },
    {
        "metric_code": "AUM_FEE_EARNING",
        "metric_name_cn": "计费/平均管理资产规模",
        "metric_name_en": "Fee-Earning AUM / Average Managed AUM",
        "domain_category": "AUM与资金流",
        "standard_unit": "USD_B",
        "standard_unit_cn": "十亿美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "另类资管机构实际据以计提管理费的资产规模（Fee-Earning/Fee-Paying AUM），或传统资管机构的年度日均/月均管理资产规模（Average AUM）。",
        "statistical_scope": "另类资管取期末 Fee-Earning AUM；传统资管取全年 Average AUM（来自 10-K MD&A）",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "另类资管的期末 Fee-Earning AUM（剔除尚未收费的干火药与免管理费份额）与传统资管的全年 Average AUM（平滑年内净值波动）在财务建模中均作为管理费收入的核心分母，但时点属性（期末时点值 vs 全年均值）不同，并表展示时需分别注明。"
    },
    {
        "metric_code": "NET_FLOWS",
        "metric_name_cn": "年度客户资金净流入",
        "metric_name_en": "Annual Net Client Cash Flows / Net Inflows",
        "domain_category": "AUM与资金流",
        "standard_unit": "USD_B",
        "standard_unit_cn": "十亿美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "报告期内新募集/申购资金流入减去客户赎回/流出后的净流量（不含市场涨跌、汇率变动及并购带入规模）。",
        "statistical_scope": "10-K MD&A AUM Rollforward 变动表披露口径",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "传统资管(如 TROW/APAM)统计开放式产品净申赎(Net Cash Flows)；另类资管(如 BX/APO/KKR)统计新基金承诺/募资流入(Inflows)扣除到期分配/赎回，在私募募资期与退出分配错配时口径含义不同于公募申赎。"
    },

    # --- 2. 机构持仓 13F (3个) ---
    {
        "metric_code": "HOLDINGS_13F_VAL",
        "metric_name_cn": "13F美股机构持仓总市值",
        "metric_name_en": "SEC Form 13F Equity Holdings Total Value",
        "domain_category": "机构持仓(13F)",
        "standard_unit": "USD_B",
        "standard_unit_cn": "十亿美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "机构向美国 SEC 提交的年末（Q4）Form 13F-HR 报告封面汇总的 Section 13(f) 合格美股、ETF 及期权多头持仓总市值。",
        "statistical_scope": "年末 Q4（12-31 报告期）Form 13F-HR XML tableValueTotal；已自动对齐母子公司 CIK 并修正 2023 年前后千美元/美元单位制改革",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "【高频误用警示】13F 仅涵盖美国交易所上市权益证券多头持仓，完全不含债券/固收、货币基金、非美本地股票、私募股权、不动产、私募信贷及空头头寸！因此私募信贷巨头(ARES/APO/BX)或货基巨头(FHI)的 13F 市值不到其总 AUM 的 5%-15%，绝不可用 13F 排名代替总 AUM 排名；AMG 控股母公司因精品店独立申报而无集团合并 13F。"
    },
    {
        "metric_code": "HOLDINGS_13F_COUNT",
        "metric_name_cn": "13F申报持仓证券笔数",
        "metric_name_en": "SEC Form 13F Information Table Entry Count",
        "domain_category": "机构持仓(13F)",
        "standard_unit": "COUNT",
        "standard_unit_cn": "笔",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "年末 Form 13F-HR 报告封面 tableEntryTotal 披露的持仓明细条目总数（含跨子管理人组合分列条目）。",
        "statistical_scope": "年末 Q4 Form 13F-HR XML tableEntryTotal",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "在 13F Combination Report（合并子投顾申报，如贝莱德、道富）中，同一只股票由多个子管理人持有时会分为多条记录，因此笔数反映组合分散度与子管理人架构复杂度，不等同于去重后的唯一股票只数。"
    },
    {
        "metric_code": "RATIO_13F_TO_AUM_PCT",
        "metric_name_cn": "13F美股持仓占总AUM比例",
        "metric_name_en": "13F Equity Value as % of Ending Total AUM",
        "domain_category": "机构持仓(13F)",
        "standard_unit": "PCT",
        "standard_unit_cn": "%",
        "frequency": "ANNUAL",
        "is_derived": 1,
        "formula_expr": "(HOLDINGS_13F_VAL / AUM_TOTAL) * 100",
        "definition_cn": "年末 13F 美股权益持仓市值与期末总 AUM 的比值，用于刻画各资管机构的『公开美股权益资产集中度』。",
        "statistical_scope": "衍生指标（跨 SEC_13F_XML 与 SEC_10K_TEXT 联合计算）",
        "comparability_level": "HIGH",
        "incomparability_warning": "该指标系模型跨源计算的辅助结构诊断指标（非年报原始披露指标）：传统美股权益/ETF大厂(TROW/BLK/STT)通常达 40%-65%，而另类私募/货基机构(APO/ARES/BX/FHI)通常低于 10%。"
    },

    # --- 3. 营收与费率 (3个) ---
    {
        "metric_code": "REV_TOTAL",
        "metric_name_cn": "营业总收入(GAAP)",
        "metric_name_en": "GAAP Consolidated Total Revenues",
        "domain_category": "营收与费率",
        "standard_unit": "USD_M",
        "standard_unit_cn": "百万美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "按美国通用会计准则(US-GAAP)合并利润表披露的全年营业总收入。",
        "statistical_scope": "10-K 合并利润表（整合 Revenues 与 RevenueFromContractWithCustomerExcludingAssessedTax 标准合并层级标签）",
        "comparability_level": "CAUTION_INCOMPARABLE",
        "incomparability_warning": "【核心跨业态不可比警示】① 传统资管(BLK/TROW/IVZ/BEN/AMG/FHI/APAM) GAAP 总营收主要由管理费、顾问费与分销服务费构成，可比性高；② 另类合并保险巨头(APO 合并 Athene、KKR 合并 Global Atlantic) GAAP 总营收包含巨额保险保费及表内固收投资利息；③ 黑石(BX)等另类机构 GAAP 营收含高波动未实现附带权益(Carried Interest)；④ 道富(STT)集团总营收含大量托管银行净利息收入与托管费。跨业态对比必须分组展示！"
    },
    {
        "metric_code": "REV_MGMT_FEE",
        "metric_name_cn": "投资管理与顾问费收入",
        "metric_name_en": "Investment Advisory & Asset Management Fees",
        "domain_category": "营收与费率",
        "standard_unit": "USD_M",
        "standard_unit_cn": "百万美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "XBRL 专项披露的投资顾问费与资产管理费收入（不含利息收入及部分非核心业务收入）。",
        "statistical_scope": "SEC XBRL InvestmentAdvisoryFees / AssetManagementFees / InvestmentAdvisoryManagementAndAdministrativeFees（仅对单独披露该标签的机构入库）",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "部分重组后主体（如 BLK 新 CIK 或 APO 合并报表）在 XBRL 主表中将基础管理费拆入细分维度标签而未单独汇总单一顶层 US-GAAP 管理费标签，本库遵循『宁缺毋滥、不以总营收冒充管理费』原则如实保留空缺并记录质量日志。"
    },
    {
        "metric_code": "IMPLIED_REV_YIELD_BPS",
        "metric_name_cn": "隐含综合营收费率(营收/期末AUM)",
        "metric_name_en": "Implied Total Revenue to Ending AUM Ratio (bps)",
        "domain_category": "营收与费率",
        "standard_unit": "BPS",
        "standard_unit_cn": "基点(bps)",
        "frequency": "ANNUAL",
        "is_derived": 1,
        "formula_expr": "(REV_TOTAL / (AUM_TOTAL * 1000.0)) * 10000.0",
        "definition_cn": "全年 GAAP 营业总收入除以期末总 AUM 折算的基点数（1 bps = 0.01%），反映单位受托规模创造综合账面收入的强度。",
        "statistical_scope": "衍生计算指标（仅对传统资管具备费率近似参考意义）",
        "comparability_level": "CAUTION_INCOMPARABLE",
        "incomparability_warning": "【AI推断/衍生指标警示】① 仅对纯传统资管(如 APAM ~67bps、TROW ~40bps、BLK ~17bps)能较好近似综合管理费率；② 对 APO/KKR(含保险并表收入，算得 >250bps)、BX(含业绩提成)、STT(含托管银行收入)绝不代表客户实际承担的管理费率，系统在展示时强制隔离说明！"
    },

    # --- 4. 盈利与回报 (5个) ---
    {
        "metric_code": "OP_INCOME",
        "metric_name_cn": "营业利润(GAAP)",
        "metric_name_en": "GAAP Operating Income (Loss)",
        "domain_category": "盈利与回报",
        "standard_unit": "USD_M",
        "standard_unit_cn": "百万美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "合并利润表中的营业利润（OperatingIncomeLoss），扣除薪酬福利、分销费用、技术行政及摊销费用后的经营溢利。",
        "statistical_scope": "仅适用于采用一般工商/传统资管利润表格式的 7 家传统资管机构",
        "comparability_level": "CAUTION_INCOMPARABLE",
        "incomparability_warning": "另类资管(BX/KKR/APO/ARES)与托管银行(STT)按美国金融机构/投资主体会计惯例，在 GAAP 利润表中不设『Operating Income(营业利润)』小计行，而直接列示税前利润(Pre-Tax Income)；本库严禁强行拿税前利润冒充营业利润，对比全行业盈利能力请使用『税前利润(PRETAX_INCOME)』或『归母净利润(NET_INCOME)』。"
    },
    {
        "metric_code": "PRETAX_INCOME",
        "metric_name_cn": "持续经营税前利润(GAAP)",
        "metric_name_en": "GAAP Income Before Income Taxes",
        "domain_category": "盈利与回报",
        "standard_unit": "USD_M",
        "standard_unit_cn": "百万美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "扣除所得税费用及少数股东损益调整前的持续经营税前利润总额（12家机构全覆盖通用利润口径）。",
        "statistical_scope": "10-K 合并利润表 IncomeLossFromContinuingOperationsBeforeIncomeTaxes",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "需要注意另类资管合并基金(Consolidated Funds/VIEs)属于基金外部LP的未实现损益也会计入合并税前利润，在归母净利润行才会通过非控制性权益(Noncontrolling Interests)予以扣除。"
    },
    {
        "metric_code": "NET_INCOME",
        "metric_name_cn": "归母净利润(GAAP)",
        "metric_name_en": "GAAP Net Income Attributable to Parent / Common",
        "domain_category": "盈利与回报",
        "standard_unit": "USD_M",
        "standard_unit_cn": "百万美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "扣除所得税及归属于少数股东/合并VIE外部持有人损益后，归属于上市公司母公司股东的净利润。",
        "statistical_scope": "10-K 合并利润表 NetIncomeLoss",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "2022年股债双杀期间，部分另类资管(如 KKR/APO/BX)或持有种子基金较多的传统资管因公允价值变动出现 GAAP 归母净利剧烈回撤甚至阶段性负值，研究其经常性派息能力时在二期接入 BBG_DL 后建议补充参考 Non-GAAP Fee-Related Earnings (FRE)。"
    },
    {
        "metric_code": "OP_MARGIN_PCT",
        "metric_name_cn": "GAAP营业利润率",
        "metric_name_en": "GAAP Operating Margin (%)",
        "domain_category": "盈利与回报",
        "standard_unit": "PCT",
        "standard_unit_cn": "%",
        "frequency": "ANNUAL",
        "is_derived": 1,
        "formula_expr": "(OP_INCOME / REV_TOTAL) * 100.0",
        "definition_cn": "GAAP 营业利润占营业总收入的百分比，衡量传统资管机构的经营杠杆与成本控制效率。",
        "statistical_scope": "衍生计算指标（覆盖披露标准 OP_INCOME 的传统资管机构）",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "仅覆盖传统资管同业组(BLK/TROW/BEN/IVZ/AMG/FHI/APAM)；注意 IVZ 与 BEN 因包含总额法确认的分销过手收入(Distribution Revenue)，其 GAAP 营业利润率天然低于净额法或直销占比高的 BLK/TROW/APAM。"
    },
    {
        "metric_code": "NET_MARGIN_PCT",
        "metric_name_cn": "归母净利率(GAAP)",
        "metric_name_en": "GAAP Net Profit Margin (%)",
        "domain_category": "盈利与回报",
        "standard_unit": "PCT",
        "standard_unit_cn": "%",
        "frequency": "ANNUAL",
        "is_derived": 1,
        "formula_expr": "(NET_INCOME / REV_TOTAL) * 100.0",
        "definition_cn": "归母净利润占 GAAP 营业总收入的百分比。",
        "statistical_scope": "衍生计算指标（12家机构全覆盖）",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "另类资管因分母含合并基金/保险收入或分子扣除大额 VIE 非控制性权益，净利率波动区间显著宽于传统资管。"
    },

    # --- 5. 资产负债、现金流与每股指标 (4个) ---
    {
        "metric_code": "ASSETS_TOTAL",
        "metric_name_cn": "合并表内总资产(GAAP)",
        "metric_name_en": "GAAP Consolidated Total Assets",
        "domain_category": "资产负债与现金流",
        "standard_unit": "USD_M",
        "standard_unit_cn": "百万美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "资产负债表期末合并总资产（公司自有资产 + 按会计准则需并表的种子基金/CLO/保险子公司资产，不含表外一般受托客户 AUM）。",
        "statistical_scope": "10-K 合并资产负债表 Assets",
        "comparability_level": "CAUTION_INCOMPARABLE",
        "incomparability_warning": "【严重不可比警示】① 切勿把表内总资产(Assets)当成资产管理规模(AUM)！② 纯资管(APAM ~$1.6B、TROW ~$14B)表内极轻，而 APO(并表 Athene 年金资产 >$350B)、KKR(并表 Global Atlantic 与 CLO >$350B)、STT(托管银行资产负债表 >$300B)、BLK(含商誉与并表独立账户 >$130B)表内规模巨大，跨模式完全不可比！"
    },
    {
        "metric_code": "EQUITY_TOTAL",
        "metric_name_cn": "归母股东权益(GAAP)",
        "metric_name_en": "GAAP Stockholders' Equity Attributable to Parent",
        "domain_category": "资产负债与现金流",
        "standard_unit": "USD_M",
        "standard_unit_cn": "百万美元",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "期末归属于母公司普通股/全体股东的账面净资产（不含合并 VIE 外部少数股东权益）。",
        "statistical_scope": "10-K 合并资产负债表 StockholdersEquity",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "频繁进行外延并购的机构（如 BLK 收购 GIP/Preqin、BEN 收购 Legg Mason/Putnam）账面净资产中含有巨额商誉与无形资产，导致账面 ROE 天然低于内生增长且高分红回购的轻资产机构（如 APAM、FHI）。"
    },
    {
        "metric_code": "ROE_PCT",
        "metric_name_cn": "期末净资产收益率(ROE)",
        "metric_name_en": "Return on Ending Stockholders' Equity (%)",
        "domain_category": "盈利与回报",
        "standard_unit": "PCT",
        "standard_unit_cn": "%",
        "frequency": "ANNUAL",
        "is_derived": 1,
        "formula_expr": "(NET_INCOME / EQUITY_TOTAL) * 100.0",
        "definition_cn": "全年归母净利润除以期末归母股东权益的百分比。",
        "statistical_scope": "衍生计算指标（当期末股东权益 > 0 时计算）",
        "comparability_level": "CONDITIONAL",
        "incomparability_warning": "本指标采用期末归母净资产作分母（统一跨期可算口径），与部分研报采用的期初期末平均净资产口径在大型股本增发并购年份（如 BLK 2024 年增发收购 GIP）存在约 1-3 个百分点的口径差异。"
    },
    {
        "metric_code": "EPS_DILUTED",
        "metric_name_cn": "稀释每股收益(GAAP)",
        "metric_name_en": "GAAP Diluted Earnings Per Share",
        "domain_category": "盈利与回报",
        "standard_unit": "USD_SH",
        "standard_unit_cn": "美元/股",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "按稀释后加权平均流通普通股股数计算的每股收益。",
        "statistical_scope": "10-K 合并利润表 EarningsPerShareDiluted",
        "comparability_level": "LOW_CROSS_FIRM_ABS",
        "incomparability_warning": "不同公司总股本与股价量级差异极大（如 BLK 单股近千美元、EPS 达 $30-$40+，而 IVZ/APAM 单股数十美元、EPS 约 $1-$4），EPS 绝对值严禁横向比大小，仅用于单机构纵向增速观察或结合股价计算 PE。"
    },

    # --- 6. 宏观利率周期基准 (2个，合计恰好 20 个标准指标) ---
    {
        "metric_code": "FED_FUNDS_RATE",
        "metric_name_cn": "美国联邦基金有效利率(年均)",
        "metric_name_en": "Effective Federal Funds Rate (Annual Average)",
        "domain_category": "宏观市场基准",
        "standard_unit": "PCT",
        "standard_unit_cn": "%",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "美联储 FRED DFF 日度有效联邦基金利率按日历年算术平均计算的年度基准短端政策利率。",
        "statistical_scope": "FRED Series ID: DFF (日历年度日均值)",
        "comparability_level": "HIGH",
        "incomparability_warning": "本指标为日历年均值（非年末时点目标利率区间上限），在急剧加息年份（如 2022 年末达 4.33%，但全年均值为 1.68%）需区分时点值与全年均值。"
    },
    {
        "metric_code": "UST_10Y_YIELD",
        "metric_name_cn": "美国10年期国债收益率(年均)",
        "metric_name_en": "10-Year U.S. Treasury Constant Maturity Yield (Annual Average)",
        "domain_category": "宏观市场基准",
        "standard_unit": "PCT",
        "standard_unit_cn": "%",
        "frequency": "ANNUAL",
        "is_derived": 0,
        "formula_expr": None,
        "definition_cn": "美联储 FRED DGS10 交易日序列按日历年算术平均计算的无风险长端定价基准收益率。",
        "statistical_scope": "FRED Series ID: DGS10 (剔除休市缺失值后的年度交易日均值)",
        "comparability_level": "HIGH",
        "incomparability_warning": "长端美债收益率上行直接压制固收存量资产久期市值（如 2022 年传统固收 AUM 缩水），但提升另类浮动利率私募信贷(ARES/APO/BX)票息吸引力。"
    },
]


FIELD_MAPPINGS = [
    # === AUM_TOTAL 跨 7 大源字段映射 ===
    ("SEC_10K_TEXT", "10-K Item 7 MD&A AUM Rollforward Table", "ending_total_aum", "Total Assets Under Management (Period End)", "AUM_TOTAL", "期末资产管理总规模", "VARIES(USD_K/USD_M/USD_B)", 1.0, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "官方年报管理层口径；注意 BX 原始表为千美元(×1e-6)、BLK/KKR/APO/FHI/APAM 为百万美元(×1e-3)、TROW/BEN/IVZ/AMG/STT 为十亿美元(×1.0)", "$14,041,518 (BLK, in millions)", "VERIFIED", None),
    ("WIND", "Wind美股深度资料 / 资管专题", "MGM_AUM_TOT", "管理资产总规模(AUM)", "AUM_TOTAL", "期末资产管理总规模", "USD_M", 0.001, 0.94, "AI_SEMANTIC+RULE_VERIFIED", "Wind 摘录年报总 AUM 统一以百万美元存储，部分另类资管历史年份可能漏更，需乘以 0.001 折算十亿美元", "11551251.00 (USD_M)", "VERIFIED", None),
    ("BBG_DL", "Bloomberg Fundamentals (BQL)", "ASSETS_UNDER_MANAGEMENT", "Total Assets Under Management", "AUM_TOTAL", "期末资产管理总规模", "USD_M", 0.001, 0.98, "AI_SEMANTIC+RULE_VERIFIED", "彭博标准字段，与 10-K Headline Total AUM 一致，单位默认百万美元；受商业牌照限制仅做目录映射", "14041518.0", "VERIFIED", None),
    ("MORNING_STAR", "Morningstar Direct Asset Flows", "BrandingName_NetAssets_USD", "Fund Family Total Net Assets", "AUM_TOTAL", "晨星公开基金家族规模(部分覆盖)", "USD_B", 1.0, 0.72, "AI_SEMANTIC+RULE_VERIFIED", "【重大口径差异】晨星仅统计全球开放式共同基金与 ETF 规模，完全不含机构专户(SMA)、养老金账户及私募基金！严禁直接覆盖集团总 AUM！", "$8,420.5B (仅公开基金)", "CAUTION_APPROVED", None),
    ("REFINITIV", "LSEG Lipper Global Fund Flows", "TNA_PROMOTER_USD", "Promoter Total Net Assets", "AUM_TOTAL", "理柏基金管理人公开规模(部分覆盖)", "USD_M", 0.001, 0.70, "AI_SEMANTIC+RULE_VERIFIED", "与晨星类似，仅覆盖公开注册基金(特别是欧洲 UCITS 与美国40法案基金)，不含机构委外专户", "7950200.0", "CAUTION_APPROVED", None),
    ("FACTSET", "FactSet Fundamentals", "FF_AUM", "Assets Under Management - Total", "AUM_TOTAL", "期末资产管理总规模", "USD_M", 0.001, 0.96, "AI_SEMANTIC+RULE_VERIFIED", "FactSet 行业特定基本面字段，与 10-K 期末总 AUM 口径对齐，单位百万美元", "14041518", "VERIFIED", None),

    # === AUM_FEE_EARNING 跨源映射 ===
    ("SEC_10K_TEXT", "10-K Item 7 MD&A AUM Table", "fee_earning_or_avg_aum", "Fee-Earning AUM / Average AUM", "AUM_FEE_EARNING", "计费/平均管理资产规模", "VARIES(USD_M/USD_B)", 1.0, 0.96, "AI_SEMANTIC+RULE_VERIFIED", "另类资管(BX/KKR/APO/ARES)提取期末 Fee-Earning/Fee-Paying AUM；传统资管(IVZ/AMG/APAM/BEN/FHI)提取全年 Average AUM", "$604,144M (KKR FPAUM)", "CAUTION_APPROVED", None),
    ("BBG_DL", "Bloomberg Alternative AM Supplement", "FEE_EARNING_AUM", "Fee-Earning Assets Under Management", "AUM_FEE_EARNING", "计费资产管理规模(另类专用)", "USD_M", 0.001, 0.97, "AI_SEMANTIC+RULE_VERIFIED", "彭博仅对另类资管覆盖该字段；传统资管在彭博中对应 AVERAGE_AUM 字段", "604144.0", "VERIFIED", None),
    ("WIND", "Wind全球企业库补充指标", "MGM_AVG_AUM", "平均管理资产规模", "AUM_FEE_EARNING", "平均管理资产规模", "USD_M", 0.001, 0.85, "AI_SEMANTIC+RULE_VERIFIED", "覆盖度较低，部分美股资管机构在 Wind 中该字段为空，待授权后需二次校验缺失率", "1712200.0", "PENDING_REVIEW", None),

    # === NET_FLOWS 跨源映射 ===
    ("SEC_10K_TEXT", "10-K Item 7 AUM Rollforward", "annual_net_flows", "Net Client Cash Flows / Net Inflows", "NET_FLOWS", "年度客户资金净流入", "VARIES(USD_K/USD_M/USD_B)", 1.0, 0.97, "AI_SEMANTIC+RULE_VERIFIED", "来自 10-K AUM 变动调节表；注意另类资管 Inflows-Outflows 包含新私募承诺与信贷账户流入，传统资管为净申赎", "-$56.9B (TROW 2025)", "VERIFIED", None),
    ("MORNING_STAR", "Morningstar Direct Asset Flows", "Estimated_Net_Flow_USD", "Estimated Annual Net Cash Flow", "NET_FLOWS", "晨星估算公开基金净流入", "USD_B", 1.0, 0.76, "AI_SEMANTIC+RULE_VERIFIED", "晨星基于月度前后期基金净资产与净值回报倒算估算净流入，且不含机构专户与私募基金", "$310.4B", "CAUTION_APPROVED", None),
    ("BBG_DL", "Bloomberg Fundamentals", "NET_FLOWS_AUM", "AUM Net Flows", "NET_FLOWS", "年度净流入规模", "USD_M", 0.001, 0.95, "AI_SEMANTIC+RULE_VERIFIED", "与年报披露净流入一致，但需注意 BEN 2026 财年起将未催缴承诺资本纳入长期流入的重分类调整", "-56900.0", "VERIFIED", None),

    # === HOLDINGS_13F_VAL & COUNT 跨源映射 ===
    ("SEC_13F_XML", "Form 13F-HR primary_doc.xml", "summaryPage/tableValueTotal", "Form 13F Information Table Value Total", "HOLDINGS_13F_VAL", "13F美股机构持仓总市值", "USD_EXACT_OR_USD_K", 1e-9, 1.00, "AI_SEMANTIC+RULE_VERIFIED", "【关键规则】schemaVersion=X0201(2022Q3及以前披露)单位为千美元(乘以1e-6得十亿美元)；X0202(2023年1月起披露)单位为精确美元(乘以1e-9得十亿美元)！", "4936421889120 (X0202 USD)", "VERIFIED", None),
    ("SEC_13F_XML", "Form 13F-HR primary_doc.xml", "summaryPage/tableEntryTotal", "Form 13F Information Table Entry Total", "HOLDINGS_13F_COUNT", "13F申报持仓证券笔数", "COUNT", 1.0, 1.00, "AI_SEMANTIC+RULE_VERIFIED", "封面汇总条目笔数，合并申报(13F Combination Report)含跨子管理人分列记录", "5892", "VERIFIED", None),
    ("FACTSET", "FactSet LionShares Ownership", "OS_MKT_VAL_13F", "13F Reported Equity Market Value", "HOLDINGS_13F_VAL", "13F美股持仓市值(FactSet归集)", "USD_M", 0.001, 0.97, "AI_SEMANTIC+RULE_VERIFIED", "FactSet 已自动将子公司 13F 归集至最终上市母公司(Ultimate Parent)，但对含期权名义市值的过滤口径偶有微差", "4936421.9", "VERIFIED", None),
    ("WIND", "Wind美股机构持仓库", "INST_13F_MV", "13F持仓总市值", "HOLDINGS_13F_VAL", "13F美股机构持仓总市值", "USD_M", 0.001, 0.91, "AI_SEMANTIC+RULE_VERIFIED", "待授权核查其对贝莱德 2024Q4 新旧 CIK 切换是否产生断档", "4936422.0", "PENDING_REVIEW", None),

    # === REV_TOTAL 跨 7 大源映射 ===
    ("SEC_XBRL", "companyfacts us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenue from Contract with Customer (Consolidated)", "REV_TOTAL", "营业总收入(GAAP)", "USD", 1e-6, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "【实测重要发现】BLK、ARES、TROW、BEN、IVZ、AMG、FHI 的合并总营收使用该标签（而 BLK 的 Revenues 标签仅代表美洲分部收入 $12.79B，严禁误取！）", "20407000000 (BLK FY2024)", "VERIFIED", None),
    ("SEC_XBRL", "companyfacts us-gaap", "Revenues", "Revenues (Consolidated Financial/Alt Format)", "REV_TOTAL", "营业总收入(GAAP)", "USD", 1e-6, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "BX、KKR、APO、STT、APAM 使用 Revenues 标签披露合并总营收；入库引擎对同时存在两标签的主体取合并全口径最大值并校验 10-K 利润表", "13230129000 (BX FY2024)", "VERIFIED", None),
    ("WIND", "Wind美股财务附注", "FA_TOT_REV", "营业总收入", "REV_TOTAL", "营业总收入(GAAP)", "USD", 1e-6, 0.96, "AI_SEMANTIC+RULE_VERIFIED", "Wind 美股标准化总收入，注意对银行系 STT 可能映射至净营业收入(扣除利息支出后)", "20407000000", "VERIFIED", None),
    ("BBG_DL", "Bloomberg Income Statement", "SALES_REV_TURN", "Revenue", "REV_TOTAL", "营业总收入", "USD_M", 1.0, 0.95, "AI_SEMANTIC+RULE_VERIFIED", "彭博默认展示 GAAP 总营收，但分析师终端模板常默认切换至 Adjusted/Segment Revenue(Non-GAAP)，取数时需锁定 EQY_FUND_CRNCY 与 GAAP 参数", "20407.0", "CAUTION_APPROVED", None),
    ("FACTSET", "FactSet Fundamentals", "FF_SALES", "Sales / Revenue", "REV_TOTAL", "营业总收入(FactSet标准化)", "USD_M", 1.0, 0.96, "AI_SEMANTIC+RULE_VERIFIED", "FactSet 对金融与保险并表公司(APO/KKR)按金融业模板归集总收入，与 GAAP 一致", "20407.0", "VERIFIED", None),
    ("REFINITIV", "LSEG Worldscope", "WC01001", "Net Sales or Revenues", "REV_TOTAL", "营业总收入(Worldscope)", "USD_K", 0.001, 0.95, "AI_SEMANTIC+RULE_VERIFIED", "Worldscope 原始货币单位常为千元(Thousands)，接入时务必核验单位乘数 0.001", "20407000", "PENDING_REVIEW", None),

    # === REV_MGMT_FEE 跨源映射 ===
    ("SEC_XBRL", "companyfacts us-gaap", "InvestmentAdvisoryFees | AssetManagementFees", "Investment Advisory & Asset Management Fees", "REV_MGMT_FEE", "投资管理与顾问费收入", "USD", 1e-6, 0.95, "AI_SEMANTIC+RULE_VERIFIED", "优先匹配 InvestmentAdvisoryFees，次选 AssetManagementFees 及 InvestmentAdvisoryManagementAndAdministrativeFees；未在主表无维度层披露者记为空缺", "6416200000 (TROW)", "VERIFIED", None),
    ("BBG_DL", "Bloomberg Industry Specific", "IS_MGMT_AND_ADVISORY_FEES", "Management and Advisory Fees", "REV_MGMT_FEE", "管理费与顾问费收入", "USD_M", 1.0, 0.94, "AI_SEMANTIC+RULE_VERIFIED", "彭博从财报附注人工拆解补全了部分 XBRL 主表未单列的管理费明细", "15632.0", "VERIFIED", None),
    ("WIND", "Wind美股金融专项指标", "FA_FEE_COMM_INC", "手续费及佣金收入", "REV_MGMT_FEE", "手续费及管理费收入(宽口径)", "USD", 1e-6, 0.78, "AI_SEMANTIC+RULE_VERIFIED", "Wind 金融业宽口径字段可能混入托管费、行政服务费及经纪佣金(如 STT)，需人工核查附注后再启用", "9850000000", "PENDING_REVIEW", None),

    # === OP_INCOME, PRETAX_INCOME, NET_INCOME 跨源映射 ===
    ("SEC_XBRL", "companyfacts us-gaap", "OperatingIncomeLoss", "Operating Income (Loss)", "OP_INCOME", "营业利润(GAAP)", "USD", 1e-6, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "传统资管 7 家机构标准披露；另类资管(BX/KKR/APO/ARES)与托管银行(STT)利润表无此小计行", "7554000000 (BLK FY2024)", "VERIFIED", None),
    ("WIND", "Wind美股利润表", "FA_OPER_PROFIT", "营业利润", "OP_INCOME", "营业利润", "USD", 1e-6, 0.88, "AI_SEMANTIC+RULE_VERIFIED", "警示：部分商业终端会将无营业利润行的金融机构税前利润自动填入营业利润字段，跨库比对时需严格拦截", "7554000000", "CAUTION_APPROVED", None),
    ("BBG_DL", "Bloomberg Income Statement", "IS_OPER_INC", "Operating Income", "OP_INCOME", "营业利润", "USD_M", 1.0, 0.96, "AI_SEMANTIC+RULE_VERIFIED", "彭博 GAAP 营业利润，注意与彭博终端常用的 ADJ_OPER_INC (Non-GAAP) 区分", "7554.0", "VERIFIED", None),
    ("SEC_XBRL", "companyfacts us-gaap", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "Income Before Income Taxes", "PRETAX_INCOME", "持续经营税前利润(GAAP)", "USD", 1e-6, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "全行业 12 家机构通用税前利润标签（回退兼容旧长标签 MinorityInterest 版本）", "8610000000", "VERIFIED", None),
    ("FACTSET", "FactSet Fundamentals", "FF_PTX_INC", "Pretax Income", "PRETAX_INCOME", "持续经营税前利润", "USD_M", 1.0, 0.98, "AI_SEMANTIC+RULE_VERIFIED", "与 SEC XBRL 税前利润完全一致", "8610.0", "VERIFIED", None),
    ("SEC_XBRL", "companyfacts us-gaap", "NetIncomeLoss", "Net Income (Loss) Attributable to Parent", "NET_INCOME", "归母净利润(GAAP)", "USD", 1e-6, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "扣除归属于合并 VIE/基金非控制性权益后的归母净利润，与股东回报直接对应", "6369000000 (BLK FY2024)", "VERIFIED", None),
    ("WIND", "Wind美股利润表", "FA_NET_PROFIT_IS", "归属于母公司股东净利润", "NET_INCOME", "归母净利润(GAAP)", "USD", 1e-6, 0.98, "AI_SEMANTIC+RULE_VERIFIED", "注意切勿误选含少数股东损益的 FA_PROFIT_TOT（否则另类资管并表基金损益会导致数倍偏差！）", "6369000000", "VERIFIED", None),
    ("BBG_DL", "Bloomberg Income Statement", "NET_INCOME", "Net Income (GAAP)", "NET_INCOME", "归母净利润(GAAP)", "USD_M", 1.0, 0.98, "AI_SEMANTIC+RULE_VERIFIED", "与 SEC XBRL NetIncomeLoss 完全对齐；另类资管研究常同步查看彭博 DISTRIBUTABLE_EARNINGS", "6369.0", "VERIFIED", None),
    ("REFINITIV", "LSEG Worldscope", "WC01751", "Net Income Available to Common", "NET_INCOME", "归属普通股股东净利润", "USD_K", 0.001, 0.94, "AI_SEMANTIC+RULE_VERIFIED", "扣除优先股股息（如 STT/APO/KKR 存在优先股股息），与归属母公司全体股东口径存在优先股股息微差", "6369000", "CAUTION_APPROVED", None),

    # === ASSETS_TOTAL, EQUITY_TOTAL, EPS_DILUTED 跨源映射 ===
    ("SEC_XBRL", "companyfacts us-gaap", "Assets", "Assets (Consolidated Balance Sheet)", "ASSETS_TOTAL", "合并表内总资产(GAAP)", "USD", 1e-6, 1.00, "AI_SEMANTIC+RULE_VERIFIED", "期末时点合并资产总计（CY20xxQ4I 或财年末时点帧）；绝不等同于表外 AUM", "138615000000 (BLK FY2024)", "VERIFIED", None),
    ("WIND", "Wind美股资产负债表", "FA_TOT_ASSETS", "资产总计", "ASSETS_TOTAL", "合并表内总资产(GAAP)", "USD", 1e-6, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "与 XBRL Assets 一致", "138615000000", "VERIFIED", None),
    ("FACTSET", "FactSet Fundamentals", "FF_ASSETS", "Total Assets", "ASSETS_TOTAL", "合并表内总资产", "USD_M", 1.0, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "与 XBRL Assets 一致", "138615.0", "VERIFIED", None),
    ("SEC_XBRL", "companyfacts us-gaap", "StockholdersEquity", "Stockholders' Equity Attributable to Parent", "EQUITY_TOTAL", "归母股东权益(GAAP)", "USD", 1e-6, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "不含非控制性权益(StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest)的归母净资产", "47496000000 (BLK FY2024)", "VERIFIED", None),
    ("BBG_DL", "Bloomberg Balance Sheet", "TOTAL_EQUITY", "Total Equity", "EQUITY_TOTAL", "股东权益合计(需剔除少数股东)", "USD_M", 1.0, 0.84, "AI_SEMANTIC+RULE_VERIFIED", "【口径踩坑预警】彭博 TOTAL_EQUITY 包含少数股东与并表基金LP权益！映射归母净资产应改用 TOT_COMMON_EQY！", "52100.0 (含少数股东)", "CAUTION_APPROVED", None),
    ("WIND", "Wind美股资产负债表", "FA_TOT_SHRHLP_EQY_EXCL_MIN_INT", "归属于母公司股东权益合计", "EQUITY_TOTAL", "归母股东权益(GAAP)", "USD", 1e-6, 0.98, "AI_SEMANTIC+RULE_VERIFIED", "与 XBRL StockholdersEquity 口径一致", "47496000000", "VERIFIED", None),
    ("SEC_XBRL", "companyfacts us-gaap", "EarningsPerShareDiluted", "Earnings Per Share, Diluted", "EPS_DILUTED", "稀释每股收益(GAAP)", "USD_SH", 1.0, 1.00, "AI_SEMANTIC+RULE_VERIFIED", "直接取 USD/shares 单位年报披露值", "42.01 (BLK FY2024)", "VERIFIED", None),
    ("REFINITIV", "LSEG I/B/E/S & Worldscope", "WC05202", "Earnings Per Share - Diluted", "EPS_DILUTED", "稀释每股收益", "USD_SH", 1.0, 0.97, "AI_SEMANTIC+RULE_VERIFIED", "注意区分 Worldscope 历史 GAAP EPS 与 I/B/E/S 卖方一致预期 Adjusted EPS", "42.01", "PENDING_REVIEW", None),

    # === 衍生比率与宏观基准跨源映射 ===
    ("MSCI", "MSCI ESG & Peer Analytics", "IMPLIED_MGMT_FEE_BPS", "Implied Asset Management Fee Yield", "IMPLIED_REV_YIELD_BPS", "隐含管理费率估算", "BPS", 1.0, 0.80, "AI_SEMANTIC+RULE_VERIFIED", "第三方研究库估算指标，待授权核查其对分销过手收入是否净额化处理", "18.5", "PENDING_REVIEW", None),
    ("WIND", "Wind美股财务比率", "FA_ROA_ROE / FA_OPMGN", "营业利润率(Wind计算)", "OP_MARGIN_PCT", "GAAP营业利润率", "PCT", 1.0, 0.92, "AI_SEMANTIC+RULE_VERIFIED", "与本库衍生公式 OP_INCOME / REV_TOTAL 一致", "37.02", "VERIFIED", None),
    ("FACTSET", "FactSet Ratios", "FF_ROE", "Return on Equity (%)", "ROE_PCT", "净资产收益率(FactSet均值分母)", "PCT", 1.0, 0.89, "AI_SEMANTIC+RULE_VERIFIED", "FactSet 采用期初期末平均股东权益为分母，本库统一采用期末归母权益为分母以保证起始年份(2020)完整性", "14.8", "CAUTION_APPROVED", None),
    ("FRED_MACRO", "FRED Graph CSV Series", "DFF", "Federal Funds Effective Rate", "FED_FUNDS_RATE", "美国联邦基金有效利率(年均)", "PCT", 1.0, 1.00, "AI_SEMANTIC+RULE_VERIFIED", "由日度序列按日历年算术均值聚合入库", "5.14 (2024均值)", "VERIFIED", None),
    ("WIND", "Wind宏观经济数据库(EDB)", "M0000015", "美国:联邦基金有效利率", "FED_FUNDS_RATE", "美国联邦基金有效利率", "PCT", 1.0, 0.99, "AI_SEMANTIC+RULE_VERIFIED", "底层同样源自美联储公开公布序列，日度原值一致", "5.14", "VERIFIED", None),
    ("FRED_MACRO", "FRED Graph CSV Series", "DGS10", "Market Yield on U.S. Treasury Securities at 10-Year Constant Maturity", "UST_10Y_YIELD", "美国10年期国债收益率(年均)", "PCT", 1.0, 1.00, "AI_SEMANTIC+RULE_VERIFIED", "过滤美联储节假日 '.' 缺失标记后按交易日算术平均聚合", "4.21 (2024均值)", "VERIFIED", None),
    ("BBG_DL", "Bloomberg Rates", "USGG10YR Index", "US Generic Govt 10 Yr", "UST_10Y_YIELD", "10年期美债活跃券收益率", "PCT", 1.0, 0.97, "AI_SEMANTIC+RULE_VERIFIED", "彭博活跃券(On-the-run)收益率与美联储恒定久期(Constant Maturity CMT)收益率存在 1-3 bps 曲线插值微差", "4.20", "VERIFIED", None),
]


def init_db() -> None:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA_SQL)

    with conn:
        for src in DATA_SOURCES:
            conn.execute(
                """
                INSERT INTO data_sources (
                    source_id, source_name, vendor, source_category, access_status,
                    coverage_scope, access_method, rate_and_quota_limits,
                    license_and_ai_constraints, update_frequency, priority_rank, notes
                ) VALUES (
                    :source_id, :source_name, :vendor, :source_category, :access_status,
                    :coverage_scope, :access_method, :rate_and_quota_limits,
                    :license_and_ai_constraints, :update_frequency, :priority_rank, :notes
                )
                ON CONFLICT(source_id) DO UPDATE SET
                    source_name=excluded.source_name,
                    vendor=excluded.vendor,
                    source_category=excluded.source_category,
                    access_status=excluded.access_status,
                    coverage_scope=excluded.coverage_scope,
                    access_method=excluded.access_method,
                    rate_and_quota_limits=excluded.rate_and_quota_limits,
                    license_and_ai_constraints=excluded.license_and_ai_constraints,
                    update_frequency=excluded.update_frequency,
                    priority_rank=excluded.priority_rank,
                    notes=excluded.notes
                """,
                src,
            )

        for ent in ENTITIES:
            conn.execute(
                """
                INSERT INTO entities (
                    entity_id, ticker, name_cn, name_en, business_model, business_model_cn,
                    hq_country, primary_cik, predecessor_ciks, subsidiary_13f_cik,
                    subsidiary_13f_name, fiscal_year_end, listing_exchange,
                    comparability_group, governance_note
                ) VALUES (
                    :entity_id, :ticker, :name_cn, :name_en, :business_model, :business_model_cn,
                    :hq_country, :primary_cik, :predecessor_ciks, :subsidiary_13f_cik,
                    :subsidiary_13f_name, :fiscal_year_end, :listing_exchange,
                    :comparability_group, :governance_note
                )
                ON CONFLICT(entity_id) DO UPDATE SET
                    name_cn=excluded.name_cn,
                    name_en=excluded.name_en,
                    business_model=excluded.business_model,
                    business_model_cn=excluded.business_model_cn,
                    primary_cik=excluded.primary_cik,
                    predecessor_ciks=excluded.predecessor_ciks,
                    subsidiary_13f_cik=excluded.subsidiary_13f_cik,
                    subsidiary_13f_name=excluded.subsidiary_13f_name,
                    fiscal_year_end=excluded.fiscal_year_end,
                    comparability_group=excluded.comparability_group,
                    governance_note=excluded.governance_note
                """,
                ent,
            )

        for alias_text, entity_id, alias_type, note in ALIASES:
            conn.execute(
                """
                INSERT INTO entity_aliases (alias_text, entity_id, alias_type, disambiguation_note)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(alias_text) DO UPDATE SET
                    entity_id=excluded.entity_id,
                    alias_type=excluded.alias_type,
                    disambiguation_note=excluded.disambiguation_note
                """,
                (alias_text, entity_id, alias_type, note),
            )

        for m in METRICS:
            conn.execute(
                """
                INSERT INTO metric_dictionary (
                    metric_code, metric_name_cn, metric_name_en, domain_category,
                    standard_unit, standard_unit_cn, frequency, is_derived,
                    formula_expr, definition_cn, statistical_scope,
                    comparability_level, incomparability_warning
                ) VALUES (
                    :metric_code, :metric_name_cn, :metric_name_en, :domain_category,
                    :standard_unit, :standard_unit_cn, :frequency, :is_derived,
                    :formula_expr, :definition_cn, :statistical_scope,
                    :comparability_level, :incomparability_warning
                )
                ON CONFLICT(metric_code) DO UPDATE SET
                    metric_name_cn=excluded.metric_name_cn,
                    metric_name_en=excluded.metric_name_en,
                    domain_category=excluded.domain_category,
                    standard_unit=excluded.standard_unit,
                    standard_unit_cn=excluded.standard_unit_cn,
                    is_derived=excluded.is_derived,
                    formula_expr=excluded.formula_expr,
                    definition_cn=excluded.definition_cn,
                    statistical_scope=excluded.statistical_scope,
                    comparability_level=excluded.comparability_level,
                    incomparability_warning=excluded.incomparability_warning
                """,
                m,
            )

        for row in FIELD_MAPPINGS:
            (
                source_id, endpoint, field_name, field_label, metric_code,
                proposed_cn, src_unit, mult, conf, method, diff_note,
                sample_val, rev_status, rev_by
            ) = row
            from app.governance_history import initial_mapping_status
            rev_status=initial_mapping_status(source_id,rev_status)
            rev_by=rev_at=None
            conn.execute(
                """
                INSERT INTO field_mappings (
                    source_id, source_table_or_endpoint, source_field_name, source_field_label,
                    metric_code, proposed_cn_name, source_unit, unit_multiplier_to_std,
                    match_confidence, mapping_method, caliber_diff_note, sample_raw_value,
                    review_status, reviewed_by, reviewed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id, source_field_name, metric_code) DO UPDATE SET
                    source_table_or_endpoint=excluded.source_table_or_endpoint,
                    source_field_label=excluded.source_field_label,
                    proposed_cn_name=excluded.proposed_cn_name,
                    source_unit=excluded.source_unit,
                    unit_multiplier_to_std=excluded.unit_multiplier_to_std,
                    match_confidence=excluded.match_confidence,
                    caliber_diff_note=excluded.caliber_diff_note,
                    sample_raw_value=excluded.sample_raw_value
                """,
                (
                    source_id, endpoint, field_name, field_label, metric_code,
                    proposed_cn, src_unit, mult, conf, method, diff_note,
                    sample_val, rev_status, rev_by, rev_at
                ),
            )

        from app.governance_history import clean_legacy
        clean_legacy(conn)

    # Export JSON snapshot for portability & documentation
    seed_payload = {
        "generated_at": now_iso,
        "data_sources": DATA_SOURCES,
        "entities": ENTITIES,
        "metrics": METRICS,
        "field_mappings_count": len(FIELD_MAPPINGS),
    }
    with open(SEED_EXPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(seed_payload, f, ensure_ascii=False, indent=2)

    counts = {
        "sources": conn.execute("SELECT COUNT(*) FROM data_sources").fetchone()[0],
        "entities": conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0],
        "aliases": conn.execute("SELECT COUNT(*) FROM entity_aliases").fetchone()[0],
        "metrics": conn.execute("SELECT COUNT(*) FROM metric_dictionary").fetchone()[0],
        "mappings": conn.execute("SELECT COUNT(*) FROM field_mappings").fetchone()[0],
    }
    conn.close()
    print(f"[OK] Governance schema initialized at {DB_PATH}: {counts}")


if __name__ == "__main__":
    init_db()
