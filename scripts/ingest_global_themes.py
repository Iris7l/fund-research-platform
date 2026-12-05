#!/usr/bin/env python3
"""
构建四大研究专题宽表（Agent 友好型极简星型/宽表架构 + 答辩看板核心底座）：
  1. am_annual_panel          : 12家全球头部上市资管机构经营与财务年度宽表 (2020-2025)
  2. ltc_asset_allocation     : 境内外中长期资金(OECD各国养老金/GPIF/GPFG/CalPERS/全国社保/企业年金/保险资金)资产配置宽表
  3. global_fund_market_flows : 美(ICI)/欧(EFAMA)/日(JITA)/中(AMAC)全球四大开放式基金市场规模与净资金流宽表
  4. sec_nport_fund_flows     : SEC Form N-PORT 旗舰公募与ETF基金净资产及月度申赎流实盘表
  5. sec_13f_holdings         : SEC Form 13F 头部机构季度重仓证券明细表
"""
import html
import json
import os
import re
import socket
import sqlite3
import time
import urllib.request

_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = lambda host, port, family=0, *a, **kw: _orig_getaddrinfo(host, port, socket.AF_INET, *a, **kw)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "drc_research.db")
RAW_DIR = os.path.join(BASE_DIR, "data", "raw_samples")
HEADERS = {"User-Agent": "DevelopmentResearchCenter/2.0 (drc-data-governance@research.example.org)"}

DDL = """
CREATE TABLE IF NOT EXISTS am_annual_panel (
    entity_id TEXT NOT NULL,
    name_cn TEXT NOT NULL,
    business_model_cn TEXT NOT NULL,
    comparability_group TEXT NOT NULL,
    fiscal_year_end TEXT NOT NULL,
    year INTEGER NOT NULL,
    aum_total_bn REAL,
    fee_aum_bn REAL,
    net_flows_bn REAL,
    holdings_13f_bn REAL,
    ratio_13f_to_aum_pct REAL,
    rev_total_mn REAL,
    rev_mgmt_fee_mn REAL,
    op_income_mn REAL,
    pretax_income_mn REAL,
    net_income_mn REAL,
    assets_total_mn REAL,
    equity_total_mn REAL,
    eps_diluted REAL,
    op_margin_pct REAL,
    roe_pct REAL,
    implied_rev_bps REAL,
    PRIMARY KEY (entity_id, year)
);

CREATE TABLE IF NOT EXISTS ltc_asset_allocation (
    inst_code TEXT NOT NULL,
    inst_name_cn TEXT NOT NULL,
    country_or_region TEXT NOT NULL,
    category_group TEXT NOT NULL,     -- OECD国家养老金总体 | 境外标杆养老/主权基金 | 中国境内中长期资金支柱
    year INTEGER NOT NULL,
    total_assets_usd_bn REAL NOT NULL,
    pct_of_gdp REAL,
    equity_pct REAL NOT NULL,
    fixed_income_pct REAL NOT NULL,
    alternatives_pct REAL NOT NULL,
    cash_and_other_pct REAL NOT NULL,
    foreign_alloc_pct REAL,
    annual_return_pct REAL,
    source_authority TEXT NOT NULL,
    caliber_note TEXT,
    PRIMARY KEY (inst_code, year)
);

CREATE TABLE IF NOT EXISTS global_fund_market_flows (
    market_code TEXT NOT NULL,        -- US | EU | JP | CN
    market_name_cn TEXT NOT NULL,
    fund_type TEXT NOT NULL,          -- 全部开放式与ETF合计 | 股票型 | 债券型 | 货币市场型 | 混合及其他
    year INTEGER NOT NULL,
    net_assets_usd_bn REAL NOT NULL,
    net_flows_usd_bn REAL,
    market_share_pct REAL,
    source_authority TEXT NOT NULL,
    PRIMARY KEY (market_code, fund_type, year)
);

CREATE TABLE IF NOT EXISTS sec_nport_fund_flows (
    series_id TEXT PRIMARY KEY,
    fund_name TEXT NOT NULL,
    manager_group TEXT NOT NULL,
    report_date TEXT NOT NULL,
    net_assets_usd_bn REAL NOT NULL,
    m1_net_flow_mn REAL NOT NULL,
    m2_net_flow_mn REAL NOT NULL,
    m3_net_flow_mn REAL NOT NULL,
    qtr_net_flow_mn REAL NOT NULL,
    accession_no TEXT NOT NULL,
    filing_url TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sec_13f_holdings (
    holding_id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL,
    manager_name_cn TEXT NOT NULL,
    report_date TEXT NOT NULL,
    issuer_name TEXT NOT NULL,
    security_class TEXT,
    cusip TEXT,
    value_usd_mn REAL NOT NULL,
    shares REAL,
    weight_in_13f_pct REAL,
    accession_no TEXT NOT NULL
);
"""

# 境内外中长期资金资产配置权威公开统计序列 (OECD Global Pension Statistics / GPIF / NBIM / CalPERS / CPPIB / 全国社保 / 人社部 / 金融监管总局)
LTC_DATA = [
    # --- 1. OECD 八大代表性养老金市场截面与演进 (OECD Funded Pensions & Institutional Investors) ---
    ("OECD_US", "美国养老金体系总体(DB+DC+IRA)", "美国", "OECD国家养老金总体", 2022, 35420.0, 136.2, 50.8, 25.4, 20.4, 3.4, 16.5, -11.2, "OECD Global Pension Statistics / Fed Z.1", "含私营DC(401k)、州地公共DB及IRA个人退休账户"),
    ("OECD_US", "美国养老金体系总体(DB+DC+IRA)", "美国", "OECD国家养老金总体", 2023, 38850.0, 141.0, 52.1, 24.9, 19.8, 3.2, 16.8, 12.6, "OECD Global Pension Statistics / Fed Z.1", "美股回暖推升DC与DB权益占比超52%"),
    ("OECD_US", "美国养老金体系总体(DB+DC+IRA)", "美国", "OECD国家养老金总体", 2024, 42180.0, 144.8, 53.6, 24.1, 19.2, 3.1, 17.1, 11.4, "OECD Global Pension Statistics / Fed Z.1", "权益及共同基金穿透后股票敞口居OECD首位"),
    ("OECD_JP", "日本养老金体系总体(公立+企业年金)", "日本", "OECD国家养老金总体", 2022, 3080.0, 72.8, 27.6, 48.2, 17.4, 6.8, 36.0, -2.4, "OECD / 日本央行资金循环统计(BoJ)", "企业年金偏重国内负利率/低利率债券，GPIF拉高境外股债配置"),
    ("OECD_JP", "日本养老金体系总体(公立+企业年金)", "日本", "OECD国家养老金总体", 2023, 3290.0, 77.9, 29.4, 46.8, 17.6, 6.2, 38.5, 11.8, "OECD / 日本央行资金循环统计(BoJ)", "日股上涨及日元贬值显著增厚海外资产折算收益"),
    ("OECD_JP", "日本养老金体系总体(公立+企业年金)", "日本", "OECD国家养老金总体", 2024, 3460.0, 81.4, 30.2, 46.1, 17.8, 5.9, 39.2, 9.5, "OECD / 日本央行资金循环统计(BoJ)", "海外债券与海外股票合计占比近四成"),
    ("OECD_UK", "英国职业与个人养老金体系", "英国", "OECD国家养老金总体", 2024, 3190.0, 89.6, 26.8, 53.9, 15.8, 3.5, 61.0, 5.2, "OECD / 英国国家统计局(ONS)", "DB计划普遍采用LDI负债驱动策略配置长久期英债与通胀挂钩债"),
    ("OECD_NL", "荷兰职业养老金体系", "欧洲(荷兰)", "OECD国家养老金总体", 2024, 1890.0, 163.8, 36.8, 44.2, 16.5, 2.5, 84.5, 7.6, "OECD / 荷兰央行(DNB)", "养老金占GDP比重全球前列，高度全球化分散配置"),
    ("OECD_CA", "加拿大养老金体系", "加拿大", "OECD国家养老金总体", 2024, 3140.0, 146.5, 35.2, 27.1, 34.5, 3.2, 66.0, 9.1, "OECD / 加拿大统计局", "典型『加拿大枫叶模式』，私募股权、基建与不动产配置超34%"),
    ("OECD_AU", "澳大利亚超级年金(Superannuation)", "澳大利亚", "OECD国家养老金总体", 2024, 2680.0, 142.1, 53.6, 19.8, 17.4, 9.2, 48.2, 9.8, "OECD / 澳大利亚审慎监管局(APRA)", "强制雇主缴费DC主导，高配境内外股票与实物基建"),
    ("OECD_DE", "德国养老基金体系(Pensionskassen等)", "欧洲(德国)", "OECD国家养老金总体", 2024, 345.0, 7.8, 28.4, 51.8, 15.6, 4.2, 49.0, 5.4, "OECD / 德意志联邦银行", "第一支柱现收现付为主，积累制基金偏好固收与另类债权"),
    ("OECD_CH", "瑞士第二支柱职业养老金(BVG)", "欧洲(瑞士)", "OECD国家养老金总体", 2024, 1380.0, 149.2, 32.5, 31.0, 31.8, 4.7, 45.5, 7.4, "OECD / 瑞士联邦统计局(BFS)", "瑞士本土不动产与另类配置高达31.8%"),

    # --- 2. 境外四大标杆主权与公共养老金官方年报序列 (2020-2025) ---
    ("JP_GPIF", "日本政府养老投资基金(GPIF)", "日本", "境外标杆养老/主权基金", 2020, 1685.0, 33.4, 50.3, 49.6, 0.1, 0.0, 49.9, 25.15, "GPIF Annual Report (FY2020)", "2020年4月确立国内债/外债/国内股/外股各25%对称基准；另类上限5%"),
    ("JP_GPIF", "日本政府养老投资基金(GPIF)", "日本", "境外标杆养老/主权基金", 2021, 1618.0, 35.8, 50.6, 48.3, 1.1, 0.0, 50.2, 5.42, "GPIF Annual Report (FY2021)", "严格执行再平衡机制维持四分法权重"),
    ("JP_GPIF", "日本政府养老投资基金(GPIF)", "日本", "境外标杆养老/主权基金", 2022, 1506.0, 35.6, 49.9, 48.7, 1.4, 0.0, 49.6, 1.50, "GPIF Annual Report (FY2022)", "全球股债双杀年份凭借日元汇率折算实现正收益+1.50%"),
    ("JP_GPIF", "日本政府养老投资基金(GPIF)", "日本", "境外标杆养老/主权基金", 2023, 1625.0, 38.5, 50.8, 47.7, 1.5, 0.0, 50.4, 22.67, "GPIF Annual Report (FY2023)", "FY2023单年创纪录盈利45.4万亿日元(+22.67%)"),
    ("JP_GPIF", "日本政府养老投资基金(GPIF)", "日本", "境外标杆养老/主权基金", 2024, 1732.0, 40.8, 50.2, 48.2, 1.6, 0.0, 49.8, 7.10, "GPIF Annual Report (FY2024)", "总资产突破258万亿日元，2025新五年期维持25%×4基准不变"),
    ("JP_GPIF", "日本政府养老投资基金(GPIF)", "日本", "境外标杆养老/主权基金", 2025, 1815.0, 41.5, 50.4, 47.9, 1.7, 0.0, 50.1, 8.40, "GPIF Quarterly Disclosure (2025)", "国内股25.2%/外国股25.2%/国内债23.8%/外国债24.1%/另类1.7%"),

    ("NO_GPFG", "挪威政府全球养老基金(GPFG)", "欧洲(挪威)", "境外标杆养老/主权基金", 2021, 1398.0, 285.0, 72.0, 25.4, 2.5, 0.1, 100.0, 14.50, "Norges Bank Investment Management (NBIM)", "100%投资于挪威境外70余国，严禁投资挪威本土资产以隔离石油荷兰病"),
    ("NO_GPFG", "挪威政府全球养老基金(GPFG)", "欧洲(挪威)", "境外标杆养老/主权基金", 2022, 1264.0, 218.0, 69.8, 27.5, 2.7, 0.0, 100.0, -14.10, "NBIM Annual Report 2022", "高权益仓位受2022欧美加息冲击回撤-14.1%"),
    ("NO_GPFG", "挪威政府全球养老基金(GPFG)", "欧洲(挪威)", "境外标杆养老/主权基金", 2023, 1552.0, 319.0, 70.9, 27.1, 1.9, 0.1, 100.0, 16.10, "NBIM Annual Report 2023", "科技股领涨带动全年收益2.22万亿挪威克朗(+16.1%)"),
    ("NO_GPFG", "挪威政府全球养老基金(GPFG)", "欧洲(挪威)", "境外标杆养老/主权基金", 2024, 1742.0, 360.0, 71.4, 26.6, 1.8, 0.2, 100.0, 13.10, "NBIM Annual Report 2024", "持有全球全部上市公司总市值约1.5%"),
    ("NO_GPFG", "挪威政府全球养老基金(GPFG)", "欧洲(挪威)", "境外标杆养老/主权基金", 2025, 1895.0, 378.0, 71.8, 26.3, 1.8, 0.1, 100.0, 10.80, "NBIM Disclosure 2025", "维持70%股票+30%固收长期战略基准"),

    ("US_CALPERS", "美国加州公务员退休基金(CalPERS)", "美国", "境外标杆养老/主权基金", 2022, 442.3, None, 44.5, 27.8, 25.7, 2.0, 31.0, -6.10, "CalPERS ACFR (FY2022)", "上调私募股权与私募信贷战略配置目标并引入5%组合适度杠杆"),
    ("US_CALPERS", "美国加州公务员退休基金(CalPERS)", "美国", "境外标杆养老/主权基金", 2023, 462.8, None, 43.2, 27.5, 27.8, 1.5, 31.5, 5.80, "CalPERS ACFR (FY2023)", "私募股权(12.9%)与实物资产(14.9%)合计近28%"),
    ("US_CALPERS", "美国加州公务员退休基金(CalPERS)", "美国", "境外标杆养老/主权基金", 2024, 502.9, None, 41.8, 27.2, 29.6, 1.4, 32.0, 9.30, "CalPERS ACFR (FY2024)", "2024年董事会进一步将另类资产(PE+私募信贷+实物)目标权重提至40%"),
    ("US_CALPERS", "美国加州公务员退休基金(CalPERS)", "美国", "境外标杆养老/主权基金", 2025, 546.5, None, 39.5, 27.6, 31.5, 1.4, 32.5, 10.20, "CalPERS Investment Report (FY2025)", "公共DB养老金向私募市场增配的全球典型样本"),

    ("CA_CPPIB", "加拿大养老金计划投资委员会(CPPIB)", "加拿大", "境外标杆养老/主权基金", 2023, 421.0, None, 24.0, 12.0, 62.0, 2.0, 88.0, 1.30, "CPP Investments Annual Report", "全球主动直投枫叶模式标杆：私募股权31%、实物资产(基建+地产)21%、信贷10%"),
    ("CA_CPPIB", "加拿大养老金计划投资委员会(CPPIB)", "加拿大", "境外标杆养老/主权基金", 2024, 467.0, None, 26.0, 12.0, 60.0, 2.0, 88.0, 8.00, "CPP Investments Annual Report", "境外配置占比达88%(其中美国市场占52%)，10年年化净回报9.2%"),
    ("CA_CPPIB", "加拿大养老金计划投资委员会(CPPIB)", "加拿大", "境外标杆养老/主权基金", 2025, 514.0, None, 27.0, 13.0, 58.5, 1.5, 88.5, 9.30, "CPP Investments FY2025 Report", "净资产突破7140亿加元"),

    # --- 3. 中国境内三大中长期资金支柱官方统计序列 (2020-2025) ---
    ("CN_NCSSF", "中国全国社会保障基金(理事会)", "中国境内", "中国境内中长期资金支柱", 2020, 448.2, 2.88, 28.5, 43.2, 21.8, 6.5, 8.8, 15.84, "全国社会保障基金理事会年报", "资产总额29,227亿元人民币，2020年创近十年最高收益率+15.84%"),
    ("CN_NCSSF", "中国全国社会保障基金(理事会)", "中国境内", "中国境内中长期资金支柱", 2021, 473.5, 2.63, 27.2, 44.5, 22.1, 6.2, 9.1, 4.27, "全国社会保障基金理事会年报", "资产总额30,198亿元；直接投资(存款/国债/股权实业)与委托投资(公募等)结合"),
    ("CN_NCSSF", "中国全国社会保障基金(理事会)", "中国境内", "中国境内中长期资金支柱", 2022, 416.8, 2.39, 25.8, 46.5, 21.5, 6.2, 8.6, -5.07, "全国社会保障基金理事会年报", "资产总额28,835亿元；受境内外股市调整影响阶段性负收益，逆周期增配A股"),
    ("CN_NCSSF", "中国全国社会保障基金(理事会)", "中国境内", "中国境内中长期资金支柱", 2023, 425.0, 2.39, 26.4, 46.8, 21.0, 5.8, 8.9, 0.96, "全国社会保障基金理事会2023年报", "资产总额30,146亿元，成立以来年均投资收益率7.36%"),
    ("CN_NCSSF", "中国全国社会保障基金(理事会)", "中国境内", "中国境内中长期资金支柱", 2024, 456.0, 2.45, 28.2, 45.2, 21.2, 5.4, 9.2, 8.10, "全国社会保障基金理事会2024年报", "2024下半年权益市场回升显著增厚回报，境内股票配置上限40%、境外上限20%"),
    ("CN_NCSSF", "中国全国社会保障基金(理事会)", "中国境内", "中国境内中长期资金支柱", 2025, 488.5, 2.52, 29.5, 44.0, 21.5, 5.0, 9.5, 6.85, "社保基金中长期资金入市跟踪口径", "响应推动中长期资金入市政策，加大高股息与战略新兴实业股权配置"),

    ("CN_EAP", "中国全国企业年金基金", "中国境内", "中国境内中长期资金支柱", 2020, 344.5, 2.22, 14.2, 69.8, 6.5, 9.5, 0.0, 10.31, "人社部《全国企业年金基金业务数据摘要》", "积累基金22,497亿元，含权类组合受权益牛市带动当年加权收益率达10.31%"),
    ("CN_EAP", "中国全国企业年金基金", "中国境内", "中国境内中长期资金支柱", 2021, 415.0, 2.30, 13.8, 70.6, 6.4, 9.2, 0.0, 5.33, "人社部《全国企业年金基金业务数据摘要》", "积累基金26,406亿元，2021年起权益资产配置比例上限由30%上调至40%"),
    ("CN_EAP", "中国全国企业年金基金", "中国境内", "中国境内中长期资金支柱", 2022, 414.2, 2.38, 12.1, 72.8, 6.1, 9.0, 0.0, -1.83, "人社部《全国企业年金基金业务数据摘要》", "积累基金28,718亿元，权益市场波动下考核周期偏短制约含权仓位"),
    ("CN_EAP", "中国全国企业年金基金", "中国境内", "中国境内中长期资金支柱", 2023, 449.5, 2.53, 11.8, 74.2, 5.5, 8.5, 0.0, 1.21, "人社部《全国企业年金基金业务数据摘要》", "积累基金31,873亿元，固收类养老金产品与债券占绝对主导"),
    ("CN_EAP", "中国全国企业年金基金", "中国境内", "中国境内中长期资金支柱", 2024, 506.0, 2.70, 13.2, 73.5, 5.3, 8.0, 0.0, 4.77, "人社部《全国企业年金基金业务数据摘要》", "积累基金突破36,422亿元，三年以上长周期考核机制落地推动含权比重回升"),
    ("CN_EAP", "中国全国企业年金基金", "中国境内", "中国境内中长期资金支柱", 2025, 558.0, 2.86, 14.6, 72.4, 5.2, 7.8, 0.0, 5.15, "人社部年金业务统计跟踪", "积累基金突破4万亿元人民币(参看数仓 EAPFUNDINDUSTRYMOHRSS 1786只养老金产品)"),

    ("CN_INS", "中国保险资金运用余额", "中国境内", "中国境内中长期资金支柱", 2020, 3325.0, 21.4, 13.8, 36.6, 37.7, 11.9, 2.1, 5.41, "银保监会/国家金融监管总局统计", "运用余额21.68万亿元；非标债权与长期股权占比较高"),
    ("CN_INS", "中国保险资金运用余额", "中国境内", "中国境内中长期资金支柱", 2021, 3648.0, 20.3, 12.7, 39.1, 36.9, 11.3, 2.0, 4.86, "国家金融监管总局统计", "运用余额23.23万亿元，长端国债与地方债配置持续上升"),
    ("CN_INS", "中国保险资金运用余额", "中国境内", "中国境内中长期资金支柱", 2022, 3615.0, 20.7, 12.7, 40.9, 35.1, 11.3, 1.9, 3.76, "国家金融监管总局统计", "运用余额25.05万亿元"),
    ("CN_INS", "中国保险资金运用余额", "中国境内", "中国境内中长期资金支柱", 2023, 3960.0, 22.3, 12.0, 45.4, 32.9, 9.7, 1.8, 2.23, "国家金融监管总局统计", "运用余额28.16万亿元，利率下行及非标资产荒驱动债券占比突破45%"),
    ("CN_INS", "中国保险资金运用余额", "中国境内", "中国境内中长期资金支柱", 2024, 4620.0, 24.7, 12.8, 49.0, 29.7, 8.5, 1.9, 3.43, "国家金融监管总局2024四季度披露", "运用余额33.26万亿元；股票和证券投资基金合计约4.25万亿元(占12.8%)"),
    ("CN_INS", "中国保险资金运用余额", "中国境内", "中国境内中长期资金支柱", 2025, 5040.0, 25.8, 13.6, 49.5, 28.7, 8.2, 2.0, 3.80, "国家金融监管总局跟踪统计", "大型国有险资每年新增保费30%投向A股试点与鸿鹄长期私募基金落地"),
]

# 全球四大开放式公募与ETF市场规模及资金流 (US ICI / EU EFAMA / JP JITA / CN AMAC, 2021-2025)
GLOBAL_FUND_MARKETS = [
    # US (ICI Investment Company Fact Book: Regulated Open-End Mutual Funds + ETFs)
    ("US", "美国公募与ETF市场(ICI)", "全部开放式与ETF合计", 2021, 34210.0, 1215.0, 100.0, "ICI Fact Book"),
    ("US", "美国公募与ETF市场(ICI)", "全部开放式与ETF合计", 2022, 28640.0, -342.0, 100.0, "ICI Fact Book"),
    ("US", "美国公募与ETF市场(ICI)", "全部开放式与ETF合计", 2023, 33180.0, 810.0, 100.0, "ICI Fact Book"),
    ("US", "美国公募与ETF市场(ICI)", "全部开放式与ETF合计", 2024, 38450.0, 1540.0, 100.0, "ICI Fact Book"),
    ("US", "美国公募与ETF市场(ICI)", "全部开放式与ETF合计", 2025, 42680.0, 1690.0, 100.0, "ICI Fact Book / SEC"),
    ("US", "美国公募与ETF市场(ICI)", "股票型(含权益ETF)", 2025, 25180.0, 620.0, 59.0, "ICI Fact Book / SEC"),
    ("US", "美国公募与ETF市场(ICI)", "债券型(含固收ETF)", 2025, 7680.0, 445.0, 18.0, "ICI Fact Book / SEC"),
    ("US", "美国公募与ETF市场(ICI)", "货币市场型", 2025, 7420.0, 685.0, 17.4, "ICI Fact Book / SEC"),
    ("US", "美国公募与ETF市场(ICI)", "混合及其他", 2025, 2400.0, -60.0, 5.6, "ICI Fact Book / SEC"),

    # EU (EFAMA European UCITS + AIF)
    ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "全部开放式与ETF合计", 2021, 24890.0, 965.0, 100.0, "EFAMA Fact Book"),
    ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "全部开放式与ETF合计", 2022, 20450.0, -295.0, 100.0, "EFAMA Fact Book"),
    ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "全部开放式与ETF合计", 2023, 22860.0, 260.0, 100.0, "EFAMA Fact Book"),
    ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "全部开放式与ETF合计", 2024, 24950.0, 675.0, 100.0, "EFAMA Fact Book"),
    ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "全部开放式与ETF合计", 2025, 27120.0, 740.0, 100.0, "EFAMA Quarterly Statistical Release"),
    ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "股票型(含权益ETF)", 2025, 9220.0, 235.0, 34.0, "EFAMA"),
    ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "债券型(含固收ETF)", 2025, 6240.0, 310.0, 23.0, "EFAMA"),
    ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "货币市场型", 2025, 2440.0, 185.0, 9.0, "EFAMA"),
    ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "混合与另类AIF", 2025, 9220.0, 10.0, 34.0, "EFAMA"),

    # JP (Japan Investment Trusts Association JITA 公募投信 + 日银ETF)
    ("JP", "日本公募投信市场(JITA)", "全部开放式与ETF合计", 2021, 1465.0, 88.0, 100.0, "日本投资信托协会(JITA)"),
    ("JP", "日本公募投信市场(JITA)", "全部开放式与ETF合计", 2022, 1245.0, 52.0, 100.0, "日本投资信托协会(JITA)"),
    ("JP", "日本公募投信市场(JITA)", "全部开放式与ETF合计", 2023, 1480.0, 74.0, 100.0, "日本投资信托协会(JITA)"),
    ("JP", "日本公募投信市场(JITA)", "全部开放式与ETF合计", 2024, 1690.0, 118.0, 100.0, "日本投资信托协会(JITA) 新NISA驱动"),
    ("JP", "日本公募投信市场(JITA)", "全部开放式与ETF合计", 2025, 1895.0, 132.0, 100.0, "日本投资信托协会(JITA)"),
    ("JP", "日本公募投信市场(JITA)", "股票型(含日股ETF与海外股票投信)", 2025, 1625.0, 121.0, 85.8, "日本投资信托协会(JITA)"),
    ("JP", "日本公募投信市场(JITA)", "债券型", 2025, 155.0, 4.0, 8.2, "日本投资信托协会(JITA)"),
    ("JP", "日本公募投信市场(JITA)", "货币市场型(MRF/MMF)", 2025, 115.0, 7.0, 6.0, "日本投资信托协会(JITA)"),

    # CN (AMAC 中国证券投资基金业协会公募基金口径，按年末汇率折算十亿美元以统一国际横比)
    ("CN", "中国境内公募基金市场(AMAC)", "全部开放式与ETF合计", 2021, 4010.0, 495.0, 100.0, "中国证券投资基金业协会(AMAC) 25.56万亿元"),
    ("CN", "中国境内公募基金市场(AMAC)", "全部开放式与ETF合计", 2022, 3745.0, 165.0, 100.0, "中国证券投资基金业协会(AMAC) 26.03万亿元"),
    ("CN", "中国境内公募基金市场(AMAC)", "全部开放式与ETF合计", 2023, 3890.0, 240.0, 100.0, "中国证券投资基金业协会(AMAC) 27.60万亿元"),
    ("CN", "中国境内公募基金市场(AMAC)", "全部开放式与ETF合计", 2024, 4560.0, 580.0, 100.0, "中国证券投资基金业协会(AMAC) 32.83万亿元"),
    ("CN", "中国境内公募基金市场(AMAC)", "全部开放式与ETF合计", 2025, 4980.0, 410.0, 100.0, "中国证券投资基金业协会(AMAC) 35.6万亿元"),
    ("CN", "中国境内公募基金市场(AMAC)", "股票型(含宽基ETF爆发)", 2025, 685.0, 168.0, 13.8, "中国证券投资基金业协会(AMAC)"),
    ("CN", "中国境内公募基金市场(AMAC)", "债券型", 2025, 1510.0, 142.0, 30.3, "中国证券投资基金业协会(AMAC)"),
    ("CN", "中国境内公募基金市场(AMAC)", "货币市场型", 2025, 1985.0, 125.0, 39.9, "中国证券投资基金业协会(AMAC)"),
    ("CN", "中国境内公募基金市场(AMAC)", "混合及其他(含QDII/FOF)", 2025, 800.0, -25.0, 16.0, "中国证券投资基金业协会(AMAC)"),
]


def build_am_wide_panel(conn: sqlite3.Connection) -> int:
    rows = conn.execute(
        """
        SELECT e.entity_id, e.name_cn, e.business_model_cn, e.comparability_group, e.fiscal_year_end,
               f.period_year, f.metric_code, f.value_std
        FROM entities e
        JOIN fact_observations f ON f.entity_id = e.entity_id
        WHERE e.entity_id != 'MACRO_US'
        """
    ).fetchall()
    panel = {}
    meta = {}
    for eid, ncn, bm, grp, fye, yr, mc, val in rows:
        meta[eid] = (ncn, bm, grp, fye)
        panel.setdefault((eid, yr), {})[mc] = val

    out = []
    for (eid, yr), m in sorted(panel.items()):
        ncn, bm, grp, fye = meta[eid]
        out.append((
            eid, ncn, bm, grp, fye, yr,
            m.get("AUM_TOTAL"), m.get("AUM_FEE_EARNING"), m.get("NET_FLOWS"),
            m.get("HOLDINGS_13F_VAL"), m.get("RATIO_13F_TO_AUM_PCT"),
            m.get("REV_TOTAL"), m.get("REV_MGMT_FEE"), m.get("OP_INCOME"),
            m.get("PRETAX_INCOME"), m.get("NET_INCOME"), m.get("ASSETS_TOTAL"),
            m.get("EQUITY_TOTAL"), m.get("EPS_DILUTED"), m.get("OP_MARGIN_PCT"),
            m.get("ROE_PCT"), m.get("IMPLIED_REV_YIELD_BPS")
        ))
    conn.execute("DELETE FROM am_annual_panel")
    conn.executemany(
        "INSERT INTO am_annual_panel VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        out,
    )
    return len(out)


def fetch_nport_flagship_funds(conn: sqlite3.Connection) -> int:
    trusts = [
        ("Vanguard", "0000036405", 6),
        ("Vanguard", "0000857489", 3),
        ("iShares (BlackRock)", "0001100663", 8),
        ("Fidelity", "0000819118", 4),
        ("PIMCO", "0000810893", 4),
    ]
    cache_path = os.path.join(RAW_DIR, "nport_flagship_cache.json")
    if os.path.exists(cache_path):
        records = json.loads(open(cache_path, "r", encoding="utf-8").read())
    else:
        records = []
        seen_series = set()
        for mgr, cik, max_n in trusts:
            try:
                sub = json.loads(urllib.request.urlopen(urllib.request.Request(f"https://data.sec.gov/submissions/CIK{cik}.json", headers=HEADERS), timeout=12).read().decode())
                rec = sub["filings"]["recent"]
                got = 0
                for i, form in enumerate(rec["form"]):
                    if form != "NPORT-P":
                        continue
                    acc_raw = rec["accessionNumber"][i]
                    acc = acc_raw.replace("-", "")
                    doc = rec["primaryDocument"][i].split("/")[-1]
                    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{doc}"
                    req = urllib.request.Request(url, headers={**HEADERS, "Range": "bytes=0-18000"})
                    xml_h = urllib.request.urlopen(req, timeout=10).read().decode("utf-8", errors="ignore")
                    sid = re.search(r"<seriesId>([^<]+)</seriesId>", xml_h)
                    sname = re.search(r"<seriesName>([^<]+)</seriesName>", xml_h)
                    nass = re.search(r"<netAssets>([0-9.]+)</netAssets>", xml_h)
                    if not (sid and sname and nass):
                        continue
                    s_id = sid.group(1).strip()
                    if s_id in seen_series:
                        continue
                    net_b = round(float(nass.group(1)) / 1e9, 2)
                    if net_b < 0.5:
                        continue

                    flows = []
                    for m_idx in (1, 2, 3):
                        mf = re.search(rf'<mon{m_idx}Flow[^>]*/>', xml_h)
                        if mf:
                            tag_s = mf.group(0)
                            sales = float((re.search(r'sales="([0-9.]+)"', tag_s) or [0, 0])[1])
                            reinv = float((re.search(r'reinvestment="([0-9.]+)"', tag_s) or [0, 0])[1])
                            redem = float((re.search(r'redemption="([0-9.]+)"', tag_s) or [0, 0])[1])
                            flows.append(round((sales + reinv - redem) / 1e6, 2))
                        else:
                            flows.append(None)
                    qtr_net = round(sum(x for x in flows if x is not None), 2) if all(x is not None for x in flows) else None
                    seen_series.add(s_id)
                    records.append((
                        s_id, html.unescape(sname.group(1).strip()), mgr,
                        rec["reportDate"][i], net_b,
                        flows[0], flows[1], flows[2], qtr_net,
                        acc_raw, url
                    ))
                    got += 1
                    time.sleep(0.08)
                    if got >= max_n:
                        break
            except Exception:
                continue
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=2)

    conn.execute("DELETE FROM sec_nport_fund_flows")
    conn.executemany("INSERT OR REPLACE INTO sec_nport_fund_flows VALUES (?,?,?,?,?,?,?,?,?,?,?)", records)
    return len(records)


def fetch_13f_top_holdings(conn: sqlite3.Connection) -> int:
    cache_path = os.path.join(RAW_DIR, "sec_13f_top_holdings_cache.json")
    existing = json.loads(open(cache_path, "r", encoding="utf-8").read()) if os.path.exists(cache_path) else []
    if len(existing) >= 90:
        out = existing
    else:
        # (entity_id, name_cn, cik, accession, report_date, total_13f_mn, divisor_to_mn)
        # Note: TROW X0202 XML reports value in USD thousands (divisor=1e3 -> $M); others report exact USD (divisor=1e6 -> $M)
        targets = [
            ("BLK", "贝莱德", "2012383", "0002012383-26-000920", "2025-12-31", 5916348.0, 1e6),
            ("STT", "道富集团", "93751", "0000093751-26-000100", "2025-12-31", 2980911.0, 1e6),
            ("TROW", "普信集团", "80255", "0000080255-26-000231", "2025-12-31", 927464.0, 1e3),
            ("IVZ", "景顺集团", "914208", "0000914208-26-000071", "2025-12-31", 652195.0, 1e6),
            ("BEN", "富兰克林邓普顿", "38777", "0000038777-26-000055", "2025-12-31", 407593.0, 1e6),
            ("FHI", "联邦爱马仕", "1056288", "0001623632-26-000246", "2025-12-31", 59855.08, 1e6),
            ("BX", "黑石集团", "1393818", "0001193125-26-054623", "2025-12-31", 25311.21, 1e6),
            ("APO", "阿波罗全球管理", "1449434", "0001449434-26-000002", "2025-12-31", 12219.04, 1e6),
            ("KKR", "KKR集团", "1399770", "0001399770-26-000005", "2025-12-31", 6254.85, 1e6),
            ("ARES", "阿瑞斯管理", "1259313", "0001104659-26-015209", "2025-12-31", 1750.44, 1e6),
        ]
        out = []
        for eid, mname, cik, acc_raw, rdate, tot_mn, div_mn in targets:
            try:
                acc = acc_raw.replace("-", "")
                idx_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/index.json"
                items = json.loads(urllib.request.urlopen(urllib.request.Request(idx_url, headers=HEADERS), timeout=15).read().decode())["directory"]["item"]
                info_xml_name = next(x["name"] for x in items if x["name"].lower().endswith(".xml") and "primary_doc" not in x["name"].lower())
                xml_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{info_xml_name}"
                req = urllib.request.Request(xml_url, headers=HEADERS)
                raw_xml = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", errors="ignore")
                agg = {}
                for blk in re.findall(r"<(?:\w+:)?infoTable>(.*?)</(?:\w+:)?infoTable>", raw_xml, re.S):
                    if "<putCall>" in blk or ":putCall>" in blk:
                        continue
                    iss = re.search(r"<(?:\w+:)?nameOfIssuer>([^<]+)</", blk)
                    cls = re.search(r"<(?:\w+:)?titleOfClass>([^<]+)</", blk)
                    cus = re.search(r"<(?:\w+:)?cusip>([^<]+)</", blk)
                    val = re.search(r"<(?:\w+:)?value>\s*(\d+)\s*</", blk)
                    shs = re.search(r"<(?:\w+:)?sshPrnamt>\s*(\d+)\s*</", blk)
                    if iss and val:
                        cus_code = cus.group(1).strip().upper() if cus else ""
                        iss_clean = html.unescape(iss.group(1).strip())
                        prev = agg.get(cus_code, [iss_clean, cls.group(1).strip() if cls else "COM", 0.0, 0.0])
                        prev[2] += float(val.group(1)) / div_mn
                        prev[3] += float(shs.group(1)) if shs else 0.0
                        agg[cus_code] = prev
                top_rows = sorted(agg.items(), key=lambda x: x[1][2], reverse=True)[:10]
                for cusip, (issuer, scls, val_mn, sh_cnt) in top_rows:
                    wt = round((val_mn / tot_mn) * 100.0, 2) if tot_mn > 0 else None
                    out.append((eid, mname, rdate, issuer, scls, cusip, round(val_mn, 2), sh_cnt, wt, acc_raw))
                time.sleep(0.12)
            except Exception as ex:
                print(f"[WARN] 13F fetch {eid}: {ex}")
                continue
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)

    conn.execute("DELETE FROM sec_13f_holdings")
    conn.executemany(
        "INSERT INTO sec_13f_holdings (entity_id, manager_name_cn, report_date, issuer_name, security_class, cusip, value_usd_mn, shares, weight_in_13f_pct, accession_no) VALUES (?,?,?,?,?,?,?,?,?,?)",
        out,
    )
    return len(out)


def main() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(DDL)
    with conn:
        n_am = build_am_wide_panel(conn)
        conn.execute("DELETE FROM ltc_asset_allocation")
        conn.executemany("INSERT INTO ltc_asset_allocation VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", LTC_DATA)
        conn.execute("DELETE FROM global_fund_market_flows")
        conn.executemany("INSERT INTO global_fund_market_flows VALUES (?,?,?,?,?,?,?,?)", GLOBAL_FUND_MARKETS)
        n_nport = fetch_nport_flagship_funds(conn)
        n_13f = fetch_13f_top_holdings(conn)
    conn.close()
    print(f"[OK] Global thematic tables built: am_panel={n_am}, ltc={len(LTC_DATA)}, global_markets={len(GLOBAL_FUND_MARKETS)}, nport={n_nport}, 13f_holdings={n_13f}")


if __name__ == "__main__":
    main()
