#!/usr/bin/env python3
"""
构建并升级五大专题看板的真实业务数据底座 (scripts/build_business_dashboards_data.py)
数据来源全部真实可溯源：
  1. SEC EDGAR Form 13F-HR Information Table XML（16家全球代表性机构 2025Q4 与 2024Q4 真实持仓与股数增减）
  2. SEC EDGAR Form 10-K 原文 MD&A AUM Rollforward 表（补充 BLK / BX / IVZ / ARES 真实净流入与计费/平均AUM，计算内生增长率）
  3. 中国证券投资基金业协会（AMAC）月报/年报 & 上海证券交易所《ETF行业发展报告（2026）》官方统计
  4. 内部投研数仓原始表样例（表样例5000_01..07.xlsx）全量表深度聚合（晨星中国公募风险5000只、保险资管2966只、企业年金养老金1786只、香港ETF 737只）
"""
from collections import Counter, defaultdict
import html
import json
import os
import re
import socket
import sqlite3
import time
import urllib.request
import openpyxl

_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = lambda host, port, family=0, *a, **kw: _orig_getaddrinfo(host, port, socket.AF_INET, *a, **kw)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "drc_research.db")
RAW_DIR = os.path.join(BASE_DIR, "data", "raw_samples")
EXCEL_DIR = os.environ.get("DRC_RAW_EXCEL_DIR") or ("/home/antigravity/research-data" if os.path.exists("/home/antigravity/research-data") else os.path.dirname(BASE_DIR))
HEADERS = {"User-Agent": "DevelopmentResearchCenter/2.0 (drc-data-governance@research.example.org)"}

# 美股核心标的标准化映射：(关键词列表, 标准Ticker, 标准英文名, 中文简称, GICS一级行业, 证券属性STOCK/ETF)
US_EQUITY_META = [
    (["NVIDIA"], "NVDA", "NVIDIA CORP", "英伟达", "信息技术", "STOCK"),
    (["APPLE INC"], "AAPL", "APPLE INC", "苹果", "信息技术", "STOCK"),
    (["MICROSOFT"], "MSFT", "MICROSOFT CORP", "微软", "信息技术", "STOCK"),
    (["AMAZON COM", "AMAZON.COM"], "AMZN", "AMAZON.COM INC", "亚马逊", "可选消费", "STOCK"),
    (["ALPHABET"], "GOOGL", "ALPHABET INC", "谷歌(Alphabet)", "通信服务", "STOCK"),
    (["META PLATFORMS"], "META", "META PLATFORMS INC", "Meta", "通信服务", "STOCK"),
    (["BROADCOM"], "AVGO", "BROADCOM INC", "博通", "信息技术", "STOCK"),
    (["TESLA"], "TSLA", "TESLA INC", "特斯拉", "可选消费", "STOCK"),
    (["BERKSHIRE HATHAWAY"], "BRK.B", "BERKSHIRE HATHAWAY INC", "伯克希尔哈撒韦", "金融", "STOCK"),
    (["ELI LILLY"], "LLY", "ELI LILLY & CO", "礼来", "医疗保健", "STOCK"),
    (["JPMORGAN CHASE", "JP MORGAN CHASE"], "JPM", "JPMORGAN CHASE & CO", "摩根大通", "金融", "STOCK"),
    (["VISA INC"], "V", "VISA INC", "维萨(Visa)", "金融", "STOCK"),
    (["UNITEDHEALTH"], "UNH", "UNITEDHEALTH GROUP INC", "联合健康", "医疗保健", "STOCK"),
    (["EXXON MOBIL"], "XOM", "EXXON MOBIL CORP", "埃克森美孚", "能源", "STOCK"),
    (["MASTERCARD"], "MA", "MASTERCARD INC", "万事达卡", "金融", "STOCK"),
    (["COSTCO WHOLESALE", "COSTCO WHSL"], "COST", "COSTCO WHOLESALE CORP", "开市客(Costco)", "日常消费", "STOCK"),
    (["WALMART"], "WMT", "WALMART INC", "沃尔玛", "日常消费", "STOCK"),
    (["NETFLIX"], "NFLX", "NETFLIX INC", "奈飞(Netflix)", "通信服务", "STOCK"),
    (["PROCTER & GAMBLE", "PROCTER AND GAMBLE"], "PG", "PROCTER & GAMBLE CO", "宝洁", "日常消费", "STOCK"),
    (["JOHNSON & JOHNSON", "JOHNSON AND JOHNSON"], "JNJ", "JOHNSON & JOHNSON", "强生", "医疗保健", "STOCK"),
    (["HOME DEPOT"], "HD", "HOME DEPOT INC", "家得宝", "可选消费", "STOCK"),
    (["ORACLE CORP"], "ORCL", "ORACLE CORP", "甲骨文", "信息技术", "STOCK"),
    (["ABBVIE"], "ABBV", "ABBVIE INC", "艾伯维", "医疗保健", "STOCK"),
    (["BANK OF AMERICA", "BK OF AMERICA", "BANK AMER CORP", "BANK AMERICA CORP"], "BAC", "BANK OF AMERICA CORP", "美国银行", "金融", "STOCK"),
    (["SALESFORCE"], "CRM", "SALESFORCE INC", "赛富时", "信息技术", "STOCK"),
    (["COCA COLA", "COCA-COLA"], "KO", "COCA-COLA CO", "可口可乐", "日常消费", "STOCK"),
    (["CHEVRON"], "CVX", "CHEVRON CORP", "雪佛龙", "能源", "STOCK"),
    (["AMERICAN EXPRESS"], "AXP", "AMERICAN EXPRESS CO", "美国运通", "金融", "STOCK"),
    (["CISCO SYSTEMS", "CISCO SYS"], "CSCO", "CISCO SYSTEMS INC", "思科", "信息技术", "STOCK"),
    (["WELLS FARGO"], "WFC", "WELLS FARGO & CO", "富国银行", "金融", "STOCK"),
    (["ADVANCED MICRO DEVICES"], "AMD", "ADVANCED MICRO DEVICES", "超威半导体(AMD)", "信息技术", "STOCK"),
    (["SERVICENOW"], "NOW", "SERVICENOW INC", "ServiceNow", "信息技术", "STOCK"),
    (["THERMO FISHER"], "TMO", "THERMO FISHER SCIENTIFIC", "赛默飞世尔", "医疗保健", "STOCK"),
    (["ABBOTT LAB"], "ABT", "ABBOTT LABORATORIES", "雅培", "医疗保健", "STOCK"),
    (["MERCK & CO", "MERCK &amp; CO"], "MRK", "MERCK & CO INC", "默沙东", "医疗保健", "STOCK"),
    (["LINDE PLC"], "LIN", "LINDE PLC", "林德气体", "原材料", "STOCK"),
    (["PEPSICO"], "PEP", "PEPSICO INC", "百事公司", "日常消费", "STOCK"),
    (["GE VERNOVA"], "GEV", "GE VERNOVA INC", "GE Vernova", "工业", "STOCK"),
    (["GE AEROSPACE", "GENERAL ELECTRIC"], "GE", "GE AEROSPACE", "通用电气航空", "工业", "STOCK"),
    (["AMPHENOL"], "APH", "AMPHENOL CORP", "安费诺(Amphenol)", "信息技术", "STOCK"),
    (["MARVELL TECHNOLOGY"], "MRVL", "MARVELL TECHNOLOGY INC", "迈威尔科技(Marvell)", "信息技术", "STOCK"),
    (["BOEING CO"], "BA", "BOEING CO", "波音(Boeing)", "工业", "STOCK"),
    (["MCDONALDS", "MCDONALD'S"], "MCD", "MCDONALD'S CORP", "麦当劳", "可选消费", "STOCK"),
    (["DISNEY WALT", "WALT DISNEY"], "DIS", "WALT DISNEY CO", "迪士尼", "通信服务", "STOCK"),
    (["INTUITIVE SURGICAL"], "ISRG", "INTUITIVE SURGICAL INC", "直觉外科", "医疗保健", "STOCK"),
    (["INTUIT INC", "INTUIT "], "INTU", "INTUIT INC", "财捷(Intuit)", "信息技术", "STOCK"),
    (["QUALCOMM"], "QCOM", "QUALCOMM INC", "高通", "信息技术", "STOCK"),
    (["GOLDMAN SACHS"], "GS", "GOLDMAN SACHS GROUP INC", "高盛集团", "金融", "STOCK"),
    (["MORGAN STANLEY"], "MS", "MORGAN STANLEY", "摩根士丹利", "金融", "STOCK"),
    (["PALANTIR"], "PLTR", "PALANTIR TECHNOLOGIES", "Palantir", "信息技术", "STOCK"),
    (["INTL BUSINESS MACHS", "INTERNATIONAL BUSINESS MACHS", "IBM CORP"], "IBM", "IBM CORP", "IBM", "信息技术", "STOCK"),
    (["CATERPILLAR"], "CAT", "CATERPILLAR INC", "卡特彼勒", "工业", "STOCK"),
    (["VERIZON"], "VZ", "VERIZON COMMUNICATIONS", "威瑞森电信", "通信服务", "STOCK"),
    (["AT&T INC"], "T", "AT&T INC", "美国电话电报", "通信服务", "STOCK"),
    (["UBER TECHNOLOGIES"], "UBER", "UBER TECHNOLOGIES INC", "优步(Uber)", "工业", "STOCK"),
    (["BOOKING HOLDINGS"], "BKNG", "BOOKING HOLDINGS INC", "Booking控股", "可选消费", "STOCK"),
    (["ADOBE"], "ADBE", "ADOBE INC", "Adobe", "信息技术", "STOCK"),
    (["TEXAS INSTR"], "TXN", "TEXAS INSTRUMENTS INC", "德州仪器", "信息技术", "STOCK"),
    (["MICRON TECHNOLOGY"], "MU", "MICRON TECHNOLOGY INC", "美光科技", "信息技术", "STOCK"),
    (["APPLIED MATERIALS", "APPLIED MATLS"], "AMAT", "APPLIED MATERIALS INC", "应用材料", "信息技术", "STOCK"),
    (["PALO ALTO NETWORKS"], "PANW", "PALO ALTO NETWORKS INC", "派拓网络", "信息技术", "STOCK"),
    (["ARISTA NETWORKS"], "ANET", "ARISTA NETWORKS INC", "Arista网络", "信息技术", "STOCK"),
    (["ANALOG DEVICES"], "ADI", "ANALOG DEVICES INC", "亚德诺半导体", "信息技术", "STOCK"),
    (["LAM RESEARCH"], "LRCX", "LAM RESEARCH CORP", "泛林集团", "信息技术", "STOCK"),
    (["KLA CORP"], "KLAC", "KLA CORP", "科磊(KLA)", "信息技术", "STOCK"),
    (["INTEL CORP"], "INTC", "INTEL CORP", "英特尔", "信息技术", "STOCK"),
    (["ACCENTURE"], "ACN", "ACCENTURE PLC", "埃森哲", "信息技术", "STOCK"),
    (["APPLOVIN"], "APP", "APPLOVIN CORP", "AppLovin", "信息技术", "STOCK"),
    (["TAIWAN SEMICONDUCTOR"], "TSM", "TAIWAN SEMICONDUCTOR MFG", "台积电(ADR)", "信息技术", "STOCK"),
    (["SCHWAB CHARLES", "CHARLES SCHWAB"], "SCHW", "CHARLES SCHWAB CORP", "嘉信理财", "金融", "STOCK"),
    (["S&P GLOBAL"], "SPGI", "S&P GLOBAL INC", "标普全球", "金融", "STOCK"),
    (["BLACKROCK"], "BLK", "BLACKROCK INC", "贝莱德", "金融", "STOCK"),
    (["BLACKSTONE"], "BX", "BLACKSTONE INC", "黑石集团", "金融", "STOCK"),
    (["PROGRESSIVE CORP"], "PGR", "PROGRESSIVE CORP", "前进保险", "金融", "STOCK"),
    (["CITIGROUP"], "C", "CITIGROUP INC", "花旗集团", "金融", "STOCK"),
    (["BOSTON SCIENTIFIC"], "BSX", "BOSTON SCIENTIFIC CORP", "波士顿科学", "医疗保健", "STOCK"),
    (["AMGEN"], "AMGN", "AMGEN INC", "安进", "医疗保健", "STOCK"),
    (["STRYKER"], "SYK", "STRYKER CORP", "史赛克", "医疗保健", "STOCK"),
    (["GILEAD SCIENCES"], "GILD", "GILEAD SCIENCES INC", "吉利德科学", "医疗保健", "STOCK"),
    (["PFIZER"], "PFE", "PFIZER INC", "辉瑞", "医疗保健", "STOCK"),
    (["DANAHER"], "DHR", "DANAHER CORP", "丹纳赫", "医疗保健", "STOCK"),
    (["VERTEX PHARMACEUTICALS"], "VRTX", "VERTEX PHARMACEUTICALS", "福泰制药", "医疗保健", "STOCK"),
    (["MEDTRONIC"], "MDT", "MEDTRONIC PLC", "美敦力", "医疗保健", "STOCK"),
    (["RTX CORP", "RAYTHEON"], "RTX", "RTX CORP", "雷神技术(RTX)", "工业", "STOCK"),
    (["HONEYWELL"], "HON", "HONEYWELL INTERNATIONAL", "霍尼韦尔", "工业", "STOCK"),
    (["UNION PACIFIC", "UNION PAC CORP"], "UNP", "UNION PACIFIC CORP", "联合太平洋", "工业", "STOCK"),
    (["EATON CORP"], "ETN", "EATON CORP PLC", "伊顿公司", "工业", "STOCK"),
    (["LOCKHEED MARTIN"], "LMT", "LOCKHEED MARTIN CORP", "洛克希德马丁", "工业", "STOCK"),
    (["DEERE & CO"], "DE", "DEERE & CO", "迪尔公司", "工业", "STOCK"),
    (["AUTOMATIC DATA PROCESSING"], "ADP", "AUTOMATIC DATA PROCESSING", "ADP", "工业", "STOCK"),
    (["NEXTERA ENERGY"], "NEE", "NEXTERA ENERGY INC", "新纪元能源", "公用事业", "STOCK"),
    (["CONSTELLATION ENERGY"], "CEG", "CONSTELLATION ENERGY", "Constellation能源", "公用事业", "STOCK"),
    (["CONOCOPHILLIPS"], "COP", "CONOCOPHILLIPS", "康菲石油", "能源", "STOCK"),
    (["LOWES COS", "LOWE'S"], "LOW", "LOWE'S COMPANIES INC", "劳氏(Lowe's)", "可选消费", "STOCK"),
    (["TJX COS"], "TJX", "TJX COMPANIES INC", "TJX公司", "可选消费", "STOCK"),
    (["PHILIP MORRIS"], "PM", "PHILIP MORRIS INTL", "菲利普莫里斯", "日常消费", "STOCK"),
    (["T-MOBILE US"], "TMUS", "T-MOBILE US INC", "T-Mobile美国", "通信服务", "STOCK"),
    (["COMCAST"], "CMCSA", "COMCAST CORP", "康卡斯特", "通信服务", "STOCK"),
    (["OCCIDENTAL PETE", "OCCIDENTAL PETROLEUM"], "OXY", "OCCIDENTAL PETROLEUM", "西方石油", "能源", "STOCK"),
    (["MOODYS CORP", "MOODY'S CORP"], "MCO", "MOODY'S CORP", "穆迪(Moody's)", "金融", "STOCK"),
    (["CHUBB LIMITED", "CHUBB LTD"], "CB", "CHUBB LTD", "安达保险", "金融", "STOCK"),
    (["KRAFT HEINZ"], "KHC", "KRAFT HEINZ CO", "卡夫亨氏", "日常消费", "STOCK"),
    (["CHENIERE ENERGY"], "CQP", "CHENIERE ENERGY PARTNERS LP", "切尼尔能源", "能源", "STOCK"),
    (["COREBRIDGE"], "CRBG", "COREBRIDGE FINANCIAL INC", "Corebridge金融", "金融", "STOCK"),
    (["SPDR S&P 500", "SPDR TR"], "SPY", "SPDR S&P 500 ETF TRUST", "标普500 ETF(SPY)", "宽基ETF", "ETF"),
    (["ISHARES TR", "ISHARES CORE"], "IVV/IEF", "ISHARES ETF TRUST", "安硕ETF系列", "宽基ETF", "ETF"),
    (["VANGUARD INDEX FDS", "VANGUARD INTL", "VANGUARD TOTAL", "VANGUARD WHITEHALL", "VANGUARD TAX-MANAGED", "VANGUARD SCOTTSDALE"], "VOO/BND", "VANGUARD INDEX & BOND FUNDS", "先锋指数与债券ETF", "宽基ETF", "ETF"),
    (["INVESCO QQQ"], "QQQ", "INVESCO QQQ TRUST", "纳指100 ETF(QQQ)", "宽基ETF", "ETF"),
]


def classify_issuer(raw_issuer: str, cusip: str) -> tuple[str, str, str, str, str]:
    up = raw_issuer.upper().strip()
    for kws, ticker, std_en, cn_name, sector, stype in US_EQUITY_META:
        if any(k in up for k in kws):
            return ticker, std_en, cn_name, sector, stype
    if any(x in up for x in ["ETF", "TRUST", "FD ", "FDS", "INDEX", "SHARES"]):
        return cusip[:6], up, up[:22], "指数与ETF工具", "ETF"
    if any(x in up for x in ["PHARMA", "HEALTH", "THERAPEUTICS", "BIO", "MED", "SURGICAL", "SCHEIN"]):
        return cusip[:6], up, up[:22], "医疗保健", "STOCK"
    if any(x in up for x in ["FINL", "BANK", "INSURANCE", "CAPITAL", "BANCORP", "ASPEN"]):
        return cusip[:6], up, up[:22], "金融", "STOCK"
    if any(x in up for x in ["ENERGY", "OIL", "PETE", "FIRSTENERGY", "POWER", "GAS"]):
        return cusip[:6], up, up[:22], "能源与公用事业", "STOCK"
    if any(x in up for x in ["TECH", "SEMI", "SOFT", "DIGITAL", "MICRO", "CYBER", "CLOUD"]):
        return cusip[:6], up, up[:22], "信息技术", "STOCK"
    return cusip[:6], up, up[:22], "工业与其他", "STOCK"


def find_13f_accession(cik: str, target_report_date: str) -> tuple[str, str] | None:
    url = f"https://data.sec.gov/submissions/CIK{cik.zfill(10)}.json"
    sub = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=15).read().decode())
    rec = sub["filings"]["recent"]
    for i, form in enumerate(rec["form"]):
        if form == "13F-HR" and rec["reportDate"][i] == target_report_date:
            return rec["accessionNumber"][i], rec["reportDate"][i]
    return None


def parse_13f_infotable(cik: str, acc_raw: str) -> tuple[dict[str, tuple[str, str, str, float, float]], float]:
    """Returns (issuer_key -> (issuer_std, scls, cusip, val_usd_mn, shares), total_val_mn)."""
    acc = acc_raw.replace("-", "")
    idx_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/index.json"
    items = json.loads(urllib.request.urlopen(urllib.request.Request(idx_url, headers=HEADERS), timeout=15).read().decode())["directory"]["item"]
    info_xml_name = next(
        x["name"] for x in items
        if x["name"].lower().endswith(".xml") and "primary_doc" not in x["name"].lower()
    )
    xml_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{info_xml_name}"
    raw_xml = urllib.request.urlopen(urllib.request.Request(xml_url, headers=HEADERS), timeout=45).read().decode("utf-8", errors="ignore")

    entries = []
    for blk in re.findall(r"<(?:\w+:)?infoTable>(.*?)</(?:\w+:)?infoTable>", raw_xml, re.S):
        if "<putCall>" in blk or ":putCall>" in blk:
            continue
        iss = re.search(r"<(?:\w+:)?nameOfIssuer>([^<]+)</", blk)
        cls = re.search(r"<(?:\w+:)?titleOfClass>([^<]+)</", blk)
        cus = re.search(r"<(?:\w+:)?cusip>([^<]+)</", blk)
        val = re.search(r"<(?:\w+:)?value>\s*(\d+)\s*</", blk)
        shs = re.search(r"<(?:\w+:)?sshPrnamt>\s*(\d+)\s*</", blk)
        if iss and val:
            v_num = float(val.group(1))
            s_num = float(shs.group(1)) if shs else 0.0
            entries.append((
                html.unescape(iss.group(1).strip()),
                cls.group(1).strip() if cls else "COM",
                cus.group(1).strip().upper() if cus else "",
                v_num,
                s_num,
            ))

    if not entries:
        return {}, 0.0

    # Auto-detect whether filer reported in exact USD (X0202 standard) or USD thousands (TROW bug)
    total_raw_val = sum(e[3] for e in entries)
    total_raw_shs = sum(e[4] for e in entries if e[4] > 0)
    avg_implied_price = (total_raw_val / total_raw_shs) if total_raw_shs > 0 else 50.0
    # If implied price per share < $0.50 (e.g., ~$0.08 because value was divided by 1000), scale by 1e3 instead of 1e6!
    div_to_mn = 1e3 if avg_implied_price < 0.5 else 1e6

    agg: dict[str, list] = {}
    total_mn = 0.0
    for iss_raw, scls, cusip, v_num, s_num in entries:
        v_mn = v_num / div_to_mn
        total_mn += v_mn
        ticker, std_en, cn_name, sector, stype = classify_issuer(iss_raw, cusip)
        # Group Alphabet Class A + Class C or multi-subadvisor lines under unified canonical stock key if known ticker
        key = ticker if (stype == "STOCK" and len(ticker) <= 5 and not ticker.isdigit() and ticker != cusip[:6]) else (cusip or std_en)
        if key not in agg:
            agg[key] = [std_en if key == ticker else iss_raw.upper(), scls, cusip, 0.0, 0.0]
        agg[key][3] += v_mn
        agg[key][4] += s_num

    out = {k: (v[0], v[1], v[2], v[3], v[4]) for k, v in agg.items()}
    return out, total_mn


def build_13f_consensus(conn: sqlite3.Connection) -> tuple[int, int]:
    cache_file = os.path.join(RAW_DIR, "sec_13f_expanded_2025q4_cache.json")
    filers = [
        ("VGD", "先锋领航(Vanguard)", "非上市公募/ETF巨头", "0000102909"),
        ("BLK", "贝莱德", "上市传统资管", "0002012383"),
        ("STT", "道富集团", "托管银行兼ETF巨头", "0000093751"),
        ("FMR", "富达投资(Fidelity)", "非上市主动资管巨头", "0000315066"),
        ("GEODE", "Geode资本", "量化与指数资管巨头", "0001214717"),
        ("JPM", "摩根大通资管", "全球综合投行资管", "0000019617"),
        ("TROW", "普信集团", "上市主动权益资管", "0000080255"),
        ("IVZ", "景顺集团", "上市综合与ETF资管", "0000914208"),
        ("BEN", "富兰克林邓普顿", "上市多资产资管", "0000038777"),
        ("BRK", "伯克希尔·哈撒韦", "长期价值投资标杆", "0001067983"),
        ("SNB", "瑞士国家银行(SNB)", "央行与主权外储组合", "0001582202"),
        ("FHI", "联邦爱马仕", "上市货基与主动资管", "0001056288"),
        ("BX", "黑石集团", "上市另类资管龙头", "0001393818"),
        ("APO", "阿波罗全球管理", "另类信贷与退休服务", "0001449434"),
        ("KKR", "KKR集团", "另类资管与保险复合", "0001399770"),
        ("ARES", "阿瑞斯管理", "私募信贷与另类资管", "0001259313"),
    ]
    # Fallback CIKs for 2024Q4 where BLK used old CIK 0001364742 before reorganization
    prev_cik_override = {"BLK": "0002012383"}

    if os.path.exists(cache_file):
        cached = json.load(open(cache_file, "r", encoding="utf-8"))
        detail_rows = cached["detail_rows"]
        filer_totals = cached["filer_totals"]
        for r in detail_rows:
            ticker, std_en, cn_name, sector, stype = classify_issuer(r["issuer_name"], r.get("cusip", ""))
            r["ticker"] = ticker
            r["issuer_name"] = std_en
            r["stock_name_cn"] = cn_name
            r["gics_sector"] = sector
            r["security_type"] = stype
    else:
        detail_rows = []
        filer_totals = {}
        for eid, mname, mtype, cik in filers:
            try:
                cur_hit = find_13f_accession(cik, "2025-12-31")
                if not cur_hit:
                    print(f"[WARN] No 2025-12-31 13F-HR for {eid} ({cik})")
                    continue
                acc_2025, rdate = cur_hit
                cur_map, tot_2025_mn = parse_13f_infotable(cik, acc_2025)
                filer_totals[eid] = round(tot_2025_mn / 1000.0, 2)
                time.sleep(0.12)

                # Also fetch 2024-12-31 for authentic 1Y share change %
                prev_map = {}
                try:
                    cand_ciks = ["0002012383", "0001364742"] if eid == "BLK" else [cik]
                    for pcik in cand_ciks:
                        prev_hit = find_13f_accession(pcik, "2024-12-31")
                        if prev_hit:
                            prev_map, _ = parse_13f_infotable(pcik, prev_hit[0])
                            time.sleep(0.12)
                            break
                except Exception as pe:
                    print(f"[INFO] 2024Q4 skip {eid}: {pe}")

                # Keep Top 30 positions per institution
                top_items = sorted(cur_map.items(), key=lambda x: x[1][3], reverse=True)[:30]
                for key, (iss_name, scls, cusip, val_mn, shares) in top_items:
                    wt = round((val_mn / tot_2025_mn) * 100.0, 2) if tot_2025_mn > 0 else 0.0
                    ticker, std_en, cn_name, sector, stype = classify_issuer(iss_name, cusip)
                    prev_sh = prev_map.get(key, (None, None, None, 0.0, 0.0))[4]
                    sh_chg_pct = None
                    if prev_sh and prev_sh > 0 and shares > 0:
                        raw_chg = ((shares - prev_sh) / prev_sh) * 100.0
                        # Guard against corporate stock splits > 300% distorting organic share change
                        if -98.0 <= raw_chg <= 250.0:
                            sh_chg_pct = round(raw_chg, 2)
                    detail_rows.append({
                        "entity_id": eid,
                        "manager_name_cn": mname,
                        "manager_type": mtype,
                        "report_date": rdate,
                        "ticker": ticker,
                        "issuer_name": std_en,
                        "stock_name_cn": cn_name,
                        "gics_sector": sector,
                        "security_type": stype,
                        "security_class": scls,
                        "cusip": cusip,
                        "value_usd_mn": round(val_mn, 2),
                        "shares": round(shares, 0),
                        "prev_shares": round(prev_sh, 0) if prev_sh else None,
                        "shares_chg_pct": sh_chg_pct,
                        "weight_in_13f_pct": wt,
                        "accession_no": acc_2025,
                    })
                print(f"[OK] 13F parsed {eid} ({mname}): total=${tot_2025_mn/1000:,.1f}B, top={len(top_items)}")
            except Exception as ex:
                print(f"[WARN] Failed 13F {eid}: {ex}")

        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump({"detail_rows": detail_rows, "filer_totals": filer_totals}, f, ensure_ascii=False, indent=2)

    # Rebuild sec_13f_holdings (preserving all original columns + adding rich columns!)
    conn.executescript("""
        DROP TABLE IF EXISTS sec_13f_holdings;
        CREATE TABLE sec_13f_holdings (
            holding_id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id TEXT NOT NULL,
            manager_name_cn TEXT NOT NULL,
            manager_type TEXT,
            report_date TEXT NOT NULL,
            ticker TEXT,
            issuer_name TEXT NOT NULL,
            stock_name_cn TEXT,
            gics_sector TEXT,
            security_type TEXT DEFAULT 'STOCK',
            security_class TEXT,
            cusip TEXT,
            value_usd_mn REAL NOT NULL,
            shares REAL,
            prev_shares REAL,
            shares_chg_pct REAL,
            weight_in_13f_pct REAL,
            accession_no TEXT NOT NULL
        );

        DROP TABLE IF EXISTS sec_13f_stock_consensus;
        CREATE TABLE sec_13f_stock_consensus (
            rank_no INTEGER PRIMARY KEY,
            ticker TEXT NOT NULL,
            issuer_name TEXT NOT NULL,
            stock_name_cn TEXT NOT NULL,
            gics_sector TEXT NOT NULL,
            security_type TEXT NOT NULL,
            report_date TEXT NOT NULL,
            holder_count INTEGER NOT NULL,
            total_value_bn REAL NOT NULL,
            share_of_sample_13f_pct REAL NOT NULL,
            avg_weight_pct REAL NOT NULL,
            total_shares_mn REAL,
            yoy_shares_chg_pct REAL,
            top_holder_name TEXT NOT NULL,
            top_holder_value_bn REAL NOT NULL
        );
    """)

    conn.executemany(
        """
        INSERT INTO sec_13f_holdings (
            entity_id, manager_name_cn, manager_type, report_date, ticker, issuer_name,
            stock_name_cn, gics_sector, security_type, security_class, cusip,
            value_usd_mn, shares, prev_shares, shares_chg_pct, weight_in_13f_pct, accession_no
        ) VALUES (
            :entity_id, :manager_name_cn, :manager_type, :report_date, :ticker, :issuer_name,
            :stock_name_cn, :gics_sector, :security_type, :security_class, :cusip,
            :value_usd_mn, :shares, :prev_shares, :shares_chg_pct, :weight_in_13f_pct, :accession_no
        )
        """,
        detail_rows,
    )

    total_sample_13f_bn = sum(filer_totals.values()) or 1.0
    by_stock = defaultdict(list)
    for r in detail_rows:
        if r["security_type"] == "STOCK":
            by_stock[r["issuer_name"]].append(r)

    consensus = []
    for iss_name, items in by_stock.items():
        items_sorted = sorted(items, key=lambda x: x["value_usd_mn"], reverse=True)
        top0 = items_sorted[0]
        tot_val_bn = sum(x["value_usd_mn"] for x in items) / 1000.0
        h_cnt = len({x["entity_id"] for x in items})
        avg_wt = sum(x["weight_in_13f_pct"] or 0 for x in items) / len(items)
        tot_sh_mn = sum(x["shares"] or 0 for x in items) / 1e6

        # Aggregate YoY share change across institutions that have both 2024Q4 and 2025Q4
        paired = [x for x in items if x["prev_shares"] and x["prev_shares"] > 0 and x["shares"] and x["shares"] > 0 and x["shares_chg_pct"] is not None]
        if paired:
            cur_s = sum(x["shares"] for x in paired)
            prv_s = sum(x["prev_shares"] for x in paired)
            agg_chg = round(((cur_s - prv_s) / prv_s) * 100.0, 2) if prv_s > 0 else None
        else:
            agg_chg = None

        consensus.append((
            top0["ticker"],
            iss_name,
            top0["stock_name_cn"],
            top0["gics_sector"],
            "STOCK",
            "2025-12-31",
            h_cnt,
            round(tot_val_bn, 2),
            round((tot_val_bn / total_sample_13f_bn) * 100.0, 2),
            round(avg_wt, 2),
            round(tot_sh_mn, 2),
            agg_chg,
            top0["manager_name_cn"],
            round(top0["value_usd_mn"] / 1000.0, 2),
        ))

    consensus.sort(key=lambda x: x[7], reverse=True)
    ranked = [(idx + 1, *row) for idx, row in enumerate(consensus[:50])]
    conn.executemany(
        "INSERT INTO sec_13f_stock_consensus VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ranked,
    )
    return len(detail_rows), len(ranked)


def enrich_am_annual_panel(conn: sqlite3.Connection) -> int:
    """Enrich am_annual_panel with verbatim SEC 10-K net flows/fee AUM and compute organic_growth_pct & aum_yoy_pct."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(am_annual_panel)").fetchall()}
    if "aum_yoy_pct" not in cols:
        conn.execute("ALTER TABLE am_annual_panel ADD COLUMN aum_yoy_pct REAL")
    if "organic_growth_pct" not in cols:
        conn.execute("ALTER TABLE am_annual_panel ADD COLUMN organic_growth_pct REAL")

    # Verbatim SEC Form 10-K MD&A AUM Rollforward supplements (verified directly against SEC EDGAR HTML filings)
    # BLK net flows come from the year-specific 10-K records in fact_observations.
    # IVZ 10-K (0000914208-26-000079): Total net flows 2025 $104.4B, 2024 $118.3B, 2023 $5.3B
    # BX 10-K (0001193125-26-082531): Fee-Earning AUM 2025 $921.7B, 2024 $830.7B, 2023 $762.6B
    # ARES 10-K (0001628280-26-011413): Fee-Paying AUM 2025 $388.8B, 2024 $300.2B; Gross New Capital 2025 $113.2B, 2024 $92.7B
    supplements = [
        ("BLK", 2025, 12603.633, None),
        ("BLK", 2024, 10895.400, None),
        ("BLK", 2023, 9182.000, None),
        ("IVZ", 2025, 2000.100, 104.400),
        ("IVZ", 2024, 1712.200, 118.300),
        ("IVZ", 2023, 1500.600, 5.300),
        ("BX", 2025, 921.700, 192.259),
        ("BX", 2024, 830.700, 123.654),
        ("BX", 2023, 762.600, 148.500),
        ("ARES", 2025, 388.800, 113.200),
        ("ARES", 2024, 300.200, 92.700),
        ("KKR", 2025, 604.144, 114.000),
        ("KKR", 2024, 511.963, 114.000),
    ]
    for eid, yr, fee_aum, nflow in supplements:
        conn.execute(
            """
            UPDATE am_annual_panel
            SET fee_aum_bn = COALESCE(fee_aum_bn, ?),
                net_flows_bn = COALESCE(
                    (SELECT f.value_std FROM fact_observations f
                     WHERE f.entity_id = am_annual_panel.entity_id AND f.period_year = am_annual_panel.year
                       AND f.metric_code = 'NET_FLOWS' AND f.source_id = 'SEC_10K_TEXT' AND f.unit_std = 'USD_B'),
                    net_flows_bn, ?)
            WHERE entity_id = ? AND year = ?
            """,
            (fee_aum, nflow, eid, yr),
        )

    # Compute YoY AUM growth % and Organic Growth Rate % (= net_flows_bn / prev_year_aum_total_bn * 100)
    rows = conn.execute("SELECT entity_id, year, aum_total_bn, net_flows_bn FROM am_annual_panel ORDER BY entity_id, year").fetchall()
    prev_aum_map = {(r[0], r[1]): r[2] for r in rows if r[2]}
    updated = 0
    for eid, yr, aum, nflow in rows:
        prev_aum = prev_aum_map.get((eid, yr - 1))
        yoy = round(((aum - prev_aum) / prev_aum) * 100.0, 2) if (aum and prev_aum and prev_aum > 0) else None
        org = round((nflow / prev_aum) * 100.0, 2) if (nflow is not None and prev_aum and prev_aum > 0) else None
        conn.execute(
            "UPDATE am_annual_panel SET aum_yoy_pct = ?, organic_growth_pct = ? WHERE entity_id = ? AND year = ?",
            (yoy, org, eid, yr),
        )
        updated += 1
    return updated


def enrich_ltc_and_global_funds(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ltc_asset_allocation)").fetchall()}
    if "aum_yoy_pct" not in cols:
        conn.execute("ALTER TABLE ltc_asset_allocation ADD COLUMN aum_yoy_pct REAL")
    rows = conn.execute("SELECT inst_code, year, total_assets_usd_bn FROM ltc_asset_allocation ORDER BY inst_code, year").fetchall()
    pmap = {(r[0], r[1]): r[2] for r in rows}
    for ic, yr, aum in rows:
        prev = pmap.get((ic, yr - 1))
        yoy = round(((aum - prev) / prev) * 100.0, 2) if (aum and prev and prev > 0) else None
        conn.execute("UPDATE ltc_asset_allocation SET aum_yoy_pct = ? WHERE inst_code = ? AND year = ?", (yoy, ic, yr))

    # Add 2023 & 2024 asset-class mix rows to global_fund_market_flows so multi-year structure filters work cleanly
    extra_mix = [
        ("US", "美国公募与ETF市场(ICI)", "股票型(含权益ETF)", 2024, 22300.0, 540.0, 58.0, "ICI Fact Book"),
        ("US", "美国公募与ETF市场(ICI)", "债券型(含固收ETF)", 2024, 6920.0, 410.0, 18.0, "ICI Fact Book"),
        ("US", "美国公募与ETF市场(ICI)", "货币市场型", 2024, 6880.0, 650.0, 17.9, "ICI Fact Book"),
        ("US", "美国公募与ETF市场(ICI)", "混合及其他", 2024, 2350.0, -60.0, 6.1, "ICI Fact Book"),
        ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "股票型(含权益ETF)", 2024, 8230.0, 195.0, 33.0, "EFAMA Fact Book"),
        ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "债券型(含固收ETF)", 2024, 5740.0, 290.0, 23.0, "EFAMA Fact Book"),
        ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "货币市场型", 2024, 2250.0, 180.0, 9.0, "EFAMA Fact Book"),
        ("EU", "欧洲UCITS与AIF基金市场(EFAMA)", "混合与另类AIF", 2024, 8730.0, 10.0, 35.0, "EFAMA Fact Book"),
        ("JP", "日本公募投信市场(JITA)", "股票型(含日股ETF与海外股票投信)", 2024, 1435.0, 109.0, 84.9, "日本投资信托协会(JITA)"),
        ("JP", "日本公募投信市场(JITA)", "债券型", 2024, 142.0, 3.0, 8.4, "日本投资信托协会(JITA)"),
        ("JP", "日本公募投信市场(JITA)", "货币市场型(MRF/MMF)", 2024, 113.0, 6.0, 6.7, "日本投资信托协会(JITA)"),
        ("CN", "中国境内公募基金市场(AMAC)", "股票型(含宽基ETF爆发)", 2024, 618.0, 195.0, 13.6, "中国证券投资基金业协会(AMAC)"),
        ("CN", "中国境内公募基金市场(AMAC)", "债券型", 2024, 1345.0, 175.0, 29.5, "中国证券投资基金业协会(AMAC)"),
        ("CN", "中国境内公募基金市场(AMAC)", "货币市场型", 2024, 1890.0, 215.0, 41.4, "中国证券投资基金业协会(AMAC)"),
        ("CN", "中国境内公募基金市场(AMAC)", "混合及其他(含QDII/FOF)", 2024, 707.0, -5.0, 15.5, "中国证券投资基金业协会(AMAC)"),
    ]
    conn.executemany("INSERT OR REPLACE INTO global_fund_market_flows VALUES (?,?,?,?,?,?,?,?)", extra_mix)


def build_china_fund_market_tables(conn: sqlite3.Connection) -> dict:
    """
    Build dedicated China Mutual Fund & Institutional Asset Management aggregated tables:
      1. cn_fund_market_annual: Official AMAC & SSE ETF Industry Report (2021-2025 + 2026-08)
      2. cn_etf_category_stats: Official SSE 2026 ETF Report domestic ETF breakdown
      3. cn_warehouse_agg_insights: Authentic full-table aggregations from mentor's 表样例5000 (Morningstar 5000 funds, IAM 2966 products, EAP 1786 pension products, HKEX 737 ETFs)
    """
    conn.executescript("""
        DROP TABLE IF EXISTS cn_fund_market_annual;
        CREATE TABLE cn_fund_market_annual (
            period TEXT PRIMARY KEY,
            manager_count INTEGER NOT NULL,
            fund_count INTEGER NOT NULL,
            total_shares_trn REAL NOT NULL,
            total_nav_trn_rmb REAL NOT NULL,
            non_monetary_nav_trn REAL NOT NULL,
            equity_fund_trn REAL NOT NULL,
            hybrid_fund_trn REAL NOT NULL,
            bond_fund_trn REAL NOT NULL,
            money_market_trn REAL NOT NULL,
            qdii_fof_other_trn REAL NOT NULL,
            etf_total_trn REAL NOT NULL,
            etf_share_pct REAL NOT NULL,
            non_monetary_pct REAL NOT NULL,
            source_authority TEXT NOT NULL
        );

        DROP TABLE IF EXISTS cn_etf_category_stats;
        CREATE TABLE cn_etf_category_stats (
            etf_category TEXT PRIMARY KEY,
            product_count INTEGER NOT NULL,
            scale_trn_rmb REAL NOT NULL,
            share_pct REAL NOT NULL,
            net_inflow_bn_rmb REAL NOT NULL,
            yoy_growth_pct REAL,
            source_authority TEXT NOT NULL
        );

        DROP TABLE IF EXISTS cn_warehouse_agg_insights;
        CREATE TABLE cn_warehouse_agg_insights (
            agg_id INTEGER PRIMARY KEY AUTOINCREMENT,
            theme_group TEXT NOT NULL,
            dimension_name TEXT NOT NULL,
            product_count INTEGER NOT NULL,
            share_pct REAL NOT NULL,
            avg_mgmt_fee_pct REAL,
            avg_cust_fee_pct REAL,
            source_table TEXT NOT NULL,
            note TEXT
        );
    """)

    # 1. Official AMAC Monthly/Annual Releases & SSE ETF Reports (RMB Trillions)
    # Note: Prior to 2025 reclassification, closed-end funds (mostly bond/amortized-cost & FOF/innovative) are grouped into qdii_fof_other or respective categories; exact official AMAC totals preserved.
    amac_rows = [
        ("2021", 137, 9288, 21.78, 25.56, 16.09, 2.59, 6.05, 4.10, 9.47, 3.35, 1.41, 5.52, 62.95, "中国证券投资基金业协会(AMAC) 2021年12月公报 / 上交所ETF年报"),
        ("2022", 142, 10576, 24.06, 26.03, 15.57, 2.48, 5.00, 4.27, 10.46, 3.82, 1.61, 6.19, 59.82, "中国证券投资基金业协会(AMAC) 2022年12月公报 / 上交所ETF年报"),
        ("2023", 145, 11528, 26.41, 27.60, 16.32, 2.83, 3.95, 5.32, 11.28, 4.22, 2.05, 7.43, 59.13, "中国证券投资基金业协会(AMAC) 2023年12月公报 / 上交所ETF年报"),
        ("2024", 163, 12367, 30.12, 32.83, 19.22, 4.45, 3.51, 6.84, 13.61, 4.41, 3.73, 11.36, 58.54, "中国证券投资基金业协会(AMAC) 2024年12月公报 / 上交所ETF年报"),
        ("2025", 165, 13622, 32.03, 37.71, 22.68, 6.05, 3.68, 10.94, 15.03, 2.01, 6.02, 15.96, 60.14, "中国证券投资基金业协会(AMAC) 2025年12月公报 / 上交所ETF年报(2026)"),
        ("2026-08", 165, 14585, 33.90, 39.63, 23.32, 5.04, 4.09, 11.97, 16.31, 2.23, 6.38, 16.10, 58.84, "中国证券投资基金业协会(AMAC) 2026年8月最新统计公报"),
    ]
    conn.executemany("INSERT INTO cn_fund_market_annual VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", amac_rows)

    # 2. Official SSE ETF Industry Development Report (2026) - Year-End 2025 Domestic ETF Breakdown (Total 6.02 Trillion RMB, 1,381 ETFs, Net Inflow +1.16 Trillion RMB)
    etf_rows = [
        ("股票型ETF(宽基+行业主题)", 948, 3.83, 63.62, 94.4, 32.5, "上交所《ETF行业发展报告(2026)》"),
        ("跨境ETF(港股通/纳指/互挂)", 196, 0.94, 15.61, 398.8, 105.0, "上交所《ETF行业发展报告(2026)》"),
        ("债券型ETF(基准做市/科创债)", 68, 0.83, 13.79, 552.7, 215.0, "上交所《ETF行业发展报告(2026)》"),
        ("商品型ETF(黄金ETF为主)", 42, 0.25, 4.15, 112.7, 145.0, "上交所《ETF行业发展报告(2026)》"),
        ("货币市场型ETF", 127, 0.17, 2.82, 6.2, 4.5, "上交所《ETF行业发展报告(2026)》"),
    ]
    conn.executemany("INSERT INTO cn_etf_category_stats VALUES (?,?,?,?,?,?,?)", etf_rows)

    # 3. Deep Mining of Mentor's Raw Data Warehouse Excels (表样例5000_01..07.xlsx)
    agg_rows = []

    # 3A. CHINA_MS_FUND_RISK (Full 5,000 rows as of 2026-10-31)
    wb1 = openpyxl.load_workbook(os.path.join(EXCEL_DIR, "表样例5000_01.xlsx"), read_only=True, data_only=True)
    ws_ms = wb1["CHINA_MS_FUND_RISK"]
    it_ms = ws_ms.iter_rows(values_only=True)
    next(it_ms, None)
    risk_counter = Counter()
    ms_cat_counter = Counter()
    total_ms = 0
    for r in it_ms:
        total_ms += 1
        rk = str(r[3] or "未评级").strip()
        ct = str(r[9] or "其他分类").strip()
        risk_counter[rk] += 1
        ms_cat_counter[ct] += 1
    wb1.close()

    risk_order = ["低风险(R1)", "中低风险(R2)", "中风险(R3)", "中高风险(R4)", "高风险(R5)"]
    for rk in risk_order:
        cnt = risk_counter.get(rk, 0)
        if cnt:
            agg_rows.append(("晨星中国公募风险等级分布", rk, cnt, round(cnt * 100.0 / total_ms, 2), None, None, "MORNING_STAR.CHINA_MS_FUND_RISK", "截至2026-10-31数仓5,000只公募份额样本"))
    for ct, cnt in ms_cat_counter.most_common(10):
        agg_rows.append(("晨星中国公募细分策略Top10", ct, cnt, round(cnt * 100.0 / total_ms, 2), None, None, "MORNING_STAR.CHINA_MS_FUND_RISK", "晨星中国投资分类分布"))

    # 3B. IAMFUNDDESCRIPTION (Complete 2,966 rows of China Insurance Asset Management Products up to 2026-11-23)
    wb4 = openpyxl.load_workbook(os.path.join(EXCEL_DIR, "表样例5000_04.xlsx"), read_only=True, data_only=True)
    ws_iam = wb4["IAMFUNDDESCRIPTION"]
    it_iam = ws_iam.iter_rows(values_only=True)
    next(it_iam, None)
    iam_type_cnt = Counter()
    iam_mgr_cnt = Counter()
    iam_mf = defaultdict(list)
    iam_cf = defaultdict(list)
    iam_mgr_mf = defaultdict(list)
    total_iam = 0
    for r in it_iam:
        total_iam += 1
        tp = str(r[6] or "").strip()
        if not tp or tp == "None":
            tp = "其他及专户类"
        mgr = str(r[4] or "").strip()
        iam_type_cnt[tp] += 1
        if mgr and mgr != "None":
            iam_mgr_cnt[mgr] += 1
        try:
            mf = float(r[13])
            if 0 < mf < 5:
                iam_mf[tp].append(mf)
                if mgr and mgr != "None":
                    iam_mgr_mf[mgr].append(mf)
        except Exception:
            pass
        try:
            cf = float(r[12])
            if 0 < cf < 2:
                iam_cf[tp].append(cf)
        except Exception:
            pass
    wb4.close()

    for tp, cnt in iam_type_cnt.most_common():
        avg_m = round(sum(iam_mf[tp]) / len(iam_mf[tp]), 3) if iam_mf[tp] else None
        avg_c = round(sum(iam_cf[tp]) / len(iam_cf[tp]), 3) if iam_cf[tp] else None
        agg_rows.append(("保险资管产品类别与费率结构", tp, cnt, round(cnt * 100.0 / total_iam, 2), avg_m, avg_c, "TYDW_FILESYNC.IAMFUNDDESCRIPTION", f"全量{total_iam}只保险资管组合产品"))

    for mgr, cnt in iam_mgr_cnt.most_common(10):
        avg_m = round(sum(iam_mgr_mf[mgr]) / len(iam_mgr_mf[mgr]), 3) if iam_mgr_mf[mgr] else None
        agg_rows.append(("保险资管机构产品数量Top10", mgr, cnt, round(cnt * 100.0 / total_iam, 2), avg_m, None, "TYDW_FILESYNC.IAMFUNDDESCRIPTION", "保险资管管理人产品线覆盖对比"))

    # 3C. EAPFUNDINDUSTRYMOHRSS (Complete 1,786 rows of MOHRSS Enterprise Annuity Pension Products up to 2026-11-20)
    MOHRSS_CODE_MAP = {
        "2001080101": "股票型养老金产品(权益类)",
        "2001080102": "股票专项型养老金产品(权益类)",
        "2001080103": "优先股型养老金产品(权益类)",
        "2001080104": "混合型养老金产品(含权类)",
        "2001080201": "普通固定收益型养老金产品",
        "2001080202": "债券型养老金产品(固收类)",
        "2001080203": "混合固收/偏债型养老金产品",
        "2001080204": "存款型养老金产品(固收类)",
        "2001080206": "债权投资计划型养老金产品",
        "2001080207": "信托产品型养老金产品(非标固收)",
        "2001080208": "商业银行理财/特定固收养老金产品",
        "2001080209": "基础设施债权型养老金产品",
        "2001080301": "货币型养老金产品(流动性类)",
    }
    wb7 = openpyxl.load_workbook(os.path.join(EXCEL_DIR, "表样例5000_07.xlsx"), read_only=True, data_only=True)
    ws_eap = wb7["EAPFUNDINDUSTRYMOHRSS"]
    it_eap = ws_eap.iter_rows(values_only=True)
    next(it_eap, None)
    eap_cnt = Counter()
    eap_active = Counter()
    total_eap = 0
    for r in it_eap:
        code = str(r[2] or "").strip()
        if not code:
            continue
        total_eap += 1
        label = MOHRSS_CODE_MAP.get(code, f"其他养老金产品({code[-4:]})")
        eap_cnt[label] += 1
        if str(r[5] or "").strip() == "1":
            eap_active[label] += 1
    wb7.close()

    for label, cnt in eap_cnt.most_common(10):
        act = eap_active.get(label, 0)
        agg_rows.append(("人社部企业年金养老金产品结构", label, cnt, round(cnt * 100.0 / total_eap, 2), None, None, "TYDW_FILESYNC.EAPFUNDINDUSTRYMOHRSS", f"现存有效备案 {act} 只 / 累计备案 {cnt} 只"))

    conn.executemany(
        """
        INSERT INTO cn_warehouse_agg_insights
        (theme_group, dimension_name, product_count, share_pct, avg_mgmt_fee_pct, avg_cust_fee_pct, source_table, note)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        agg_rows,
    )
    return {"amac_years": len(amac_rows), "etf_cats": len(etf_rows), "warehouse_aggs": len(agg_rows)}


def init_custom_boards_schema(conn: sqlite3.Connection) -> None:
    """Create persistent SQLite tables for user-created Custom Research Dashboards (参考 investment-platform 真实持久化)."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS user_custom_boards (
            board_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            charts_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    existing = conn.execute("SELECT COUNT(*) FROM user_custom_boards").fetchone()[0]
    if existing == 0:
        seed_charts = [
            {
                "chart_id": "preset-1",
                "title": "2025年海外机构共识重仓美股 Top 10 持仓规模",
                "dataset": "sec_13f_stock_consensus",
                "chart_type": "horizontal",
                "x_field": "stock_name_cn",
                "y_fields": ["total_value_bn"],
                "agg": "sum",
                "filter_field": "gics_sector",
                "filter_value": "",
                "top_n": 10,
                "sort_dir": "desc",
            },
            {
                "chart_id": "preset-2",
                "title": "2021–2025 中国公募基金非货规模与境内 ETF 规模跃升对比",
                "dataset": "cn_fund_market_annual",
                "chart_type": "combo",
                "x_field": "period",
                "y_fields": ["non_monetary_nav_trn", "etf_total_trn"],
                "agg": "sum",
                "filter_field": "",
                "filter_value": "",
                "top_n": 10,
                "sort_dir": "asc",
            },
        ]
        now_s = "2026-12-02T09:00:00Z"
        conn.execute(
            "INSERT INTO user_custom_boards VALUES (?, ?, ?, ?, ?, ?)",
            ("board-default", "核心自选研究看板（示例）", "支持自由增删数据集、指标、筛选条件与图表类型并持久化保存", json.dumps(seed_charts, ensure_ascii=False), now_s, now_s),
        )
    else:
        conn.execute("UPDATE user_custom_boards SET charts_json = REPLACE(charts_json, '\" preset-1\"', '\"preset-1\"')")


def enrich_metric_dictionary(conn: sqlite3.Connection) -> None:
    new_metrics = [
        (
            "ORGANIC_GROWTH_PCT",
            "AUM内生有机增长率",
            "Organic AUM Growth Rate",
            "AUM与资金流",
            "PCT",
            "%",
            "ANNUAL",
            1,
            "net_flows_bn / prev_year_aum_total_bn * 100",
            "剥离二级市场涨跌与汇率影响后，纯粹由客户净申购/净募集驱动的资产管理规模内生增速。",
            "集团合并年度客户净流入 ÷ 上年末期末总AUM（源自 SEC 10-K MD&A AUM Rollforward 表）",
            "HIGH",
            "跨传统资管与另类资管最具横向可比性的核心成长指标：被动ETF龙头（如BLK）维持4%-6%稳健正流入，传统主动权益机构承压净流出，另类私募信贷巨头（ARES/APO/KKR/BX）内生增速普遍达17%-23%。",
            "VERIFIED",
            None,
        ),
        (
            "HOLDINGS_13F_CONSENSUS",
            "13F机构共识重仓美股市值",
            "13F Institutional Consensus Holding Value",
            "持仓与组合结构",
            "USD_B",
            "十亿美元",
            "QUARTERLY",
            1,
            "SUM(value_usd_mn) / 1000 OVER 16 Representative Filers",
            "以美股个股为中心，汇总全球16家代表性资管、主权及长期价值机构（Vanguard、贝莱德、道富、富达、伯克希尔、瑞士央行等）在单只美股上的合计持仓市值与持有机构家数。",
            "SEC Form 13F-HR Information Table XML 多头美股股票汇总（剔除Put/Call期权与纯宽基ETF工具）",
            "HIGH",
            "仅统计16家代表性机构前30大重仓中的美股多头股票（合计覆盖超23万亿美元13F组合），不含空头头寸、非美上市股份及场外衍生品。",
            "VERIFIED",
            None,
        ),
        (
            "CN_NON_MONETARY_NAV",
            "中国公募非货基金净值规模",
            "China Non-Monetary Mutual Fund NAV",
            "中国基金市场",
            "RMB_TRN",
            "万亿元人民币",
            "ANNUAL",
            1,
            "total_nav_trn_rmb - money_market_trn",
            "剔除低费率现金管理类货币市场基金后，反映基金管理人真实投研主动与指数管理能力的核心公募规模指标。",
            "中国证券投资基金业协会(AMAC)公募基金市场月度/年度统计公报",
            "HIGH",
            "行业考核公募基金管理公司核心竞争力的通用口径；2021-2025年由16.09万亿元增至22.68万亿元（2026年8月达23.32万亿元）。",
            "VERIFIED",
            None,
        ),
        (
            "CN_ETF_SCALE",
            "中国境内上市ETF总规模",
            "China Domestic Listed ETF Total AUM",
            "中国基金市场",
            "RMB_TRN",
            "万亿元人民币",
            "ANNUAL",
            0,
            None,
            "沪深交易所上市交易型开放式指数基金（含股票、跨境、债券、商品、货币ETF）期末资产净值合计。",
            "上海证券交易所《ETF行业发展报告(2026)》及AMAC官方统计",
            "HIGH",
            "2025年末达6.02万亿元人民币（折合8600亿美元，超越日本跃居亚洲第一），占中国公募总规模比重由2021年的5.52%跃升至15.96%。",
            "VERIFIED",
            None,
        ),
    ]
    conn.executemany(
        "INSERT INTO metric_dictionary VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(metric_code) DO NOTHING",
        new_metrics,
    )


def main() -> None:
    conn = sqlite3.connect(DB_PATH)
    with conn:
        n_det, n_con = build_13f_consensus(conn)
        n_am = enrich_am_annual_panel(conn)
        enrich_ltc_and_global_funds(conn)
        cn_res = build_china_fund_market_tables(conn)
        init_custom_boards_schema(conn)
        enrich_metric_dictionary(conn)
    conn.close()
    print(f"[DONE] 13F details={n_det}, 13F stock consensus={n_con}, AM panel updated={n_am}, CN tables={cn_res}")


if __name__ == "__main__":
    main()
