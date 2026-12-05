#!/usr/bin/env python3
"""
解析内部投研数仓表样例 (表样例5000_总索引.xlsx + 表样例5000_01..07.xlsx)：
  1. dw_raw_table_catalog    : 281+ 张真实数仓表全景目录与业务域分类
  2. dw_raw_column_dictionary: 6,500+ 个真实字段类型、非空率与样本值字典
  3. warehouse_product_master: 整合晨星全球/中国基金、彭博ETF、港股ETF、企业年金养老金、保险资管产品标准宽表
  4. warehouse_holder_stats  : 中国共同基金机构 vs 个人投资者持有结构年度统计
"""
import glob
import json
import os
import sqlite3
import openpyxl

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "drc_research.db")
EXCEL_DIR = "/home/antigravity/research-data"

DDL = """
CREATE TABLE IF NOT EXISTS dw_raw_table_catalog (
    table_id INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor TEXT NOT NULL,
    schema_name TEXT NOT NULL,
    table_name TEXT NOT NULL UNIQUE,
    excel_file TEXT NOT NULL,
    table_comment_cn TEXT,
    domain_group TEXT NOT NULL,
    column_count INTEGER NOT NULL DEFAULT 0,
    sample_row_count INTEGER NOT NULL DEFAULT 0,
    preview_json TEXT
);

CREATE TABLE IF NOT EXISTS dw_raw_column_dictionary (
    col_id INTEGER PRIMARY KEY AUTOINCREMENT,
    schema_name TEXT NOT NULL,
    table_name TEXT NOT NULL,
    ordinal_pos INTEGER NOT NULL,
    column_name TEXT NOT NULL,
    sample_type TEXT NOT NULL,
    sample_value TEXT,
    UNIQUE(table_name, column_name)
);

CREATE TABLE IF NOT EXISTS warehouse_product_master (
    product_uid TEXT PRIMARY KEY,
    product_code TEXT NOT NULL,
    product_name TEXT NOT NULL,
    product_category TEXT NOT NULL,   -- 全球公募/ETF(晨星) | 中国公募基金 | 全球上市ETF(彭博) | 香港上市ETF | 企业年金养老金产品 | 保险资管产品
    asset_class TEXT,
    manager_name TEXT,
    currency TEXT,
    risk_or_rating TEXT,
    net_assets_mn REAL,
    net_flow_1y_mn REAL,
    equity_Or_bond_note TEXT,
    mgmt_fee_pct REAL,
    as_of_date TEXT,
    source_schema TEXT NOT NULL,
    source_table TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS warehouse_holder_stats (
    report_period TEXT PRIMARY KEY,
    fund_sample_count INTEGER NOT NULL,
    avg_inst_holding_pct REAL NOT NULL,
    avg_retail_holding_pct REAL NOT NULL,
    source_table TEXT NOT NULL
);
"""


def classify_domain(vendor: str, tname: str, comment: str) -> str:
    txt = f"{vendor} {tname} {comment or ''}".upper()
    if any(k in txt for k in ["EAPFUND", "IAMFUND", "年金", "养老", "保险资管", "CNBD", "投资者统计"]):
        return "养老金·保险资管·机构长钱"
    if any(k in txt for k in ["MORNING_STAR", "CMF", "CMFUND", "CMONEY", "FUND", "LOF", "ETF", "QDII", "基金"]):
        return "公募基金·全球基金·ETF"
    if any(k in txt for k in ["HKSHARE", "HKSTOCK", "HKGSD", "HKINDEX", "HKFUTURES", "港股", "香港"]):
        return "港股市场与跨境互联互通"
    if any(k in txt for k in ["BOND", "CREDIT", "IRS", "CSIIMPLICIT", "PLEDGE", "债券", "信用", "利率"]):
        return "固定收益·债券·信用评级"
    if any(k in txt for k in ["OPTION", "FUTURE", "FX", "FOREX", "CURNCY", "WARRANT", "期权", "期货", "外汇"]):
        return "衍生品·外汇·宏观指标"
    return "股票·指数·公司行为"


def clean_str(v) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s in ("None", "NaT", "nan") else s


def safe_float(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except Exception:
        return None


def main() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(DDL)

    # 1. Load Master Index
    idx_wb = openpyxl.load_workbook(os.path.join(EXCEL_DIR, "表样例5000_总索引.xlsx"), read_only=True, data_only=True)
    idx_ws = idx_wb[idx_wb.sheetnames[0]]
    index_map = {}
    for i, r in enumerate(idx_ws.iter_rows(values_only=True)):
        if i == 0 or not r[2]:
            continue
        index_map[str(r[2]).strip()] = (clean_str(r[0]), clean_str(r[1]), clean_str(r[3]), clean_str(r[4]))
    idx_wb.close()

    cat_rows = []
    col_rows = []

    # Aux dicts for joining Morningstar global funds
    ms_assets = {}
    ms_flows = {}
    ms_alloc = {}
    ms_base = []
    products = []
    holder_by_period = {}

    SPECIAL_SHEETS = {
        "T_MS_FUND_LEVEL_NET_ASSET", "MS_FUND_NETFLOW_QTR", "T_MS_ASSET_ALLOC_BREAKDOWN",
        "VEFD_MS_FUND_BASEINFO", "CHINA_MS_FUND_RISK", "T_DL_FUND_MASTER",
        "HKETFDESCRIPTION", "EAPFUNDINDUSTRYMOHRSS", "IAMFUNDDESCRIPTION", "CMFHOLDERSTRUCTURE",
    }

    for path in sorted(glob.glob(os.path.join(EXCEL_DIR, "表样例5000_0*.xlsx"))):
        fname = os.path.basename(path)
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        for sname in wb.sheetnames:
            ws = wb[sname]
            est_total_rows = max(0, (ws.max_row or 1) - 1)
            it = ws.iter_rows(values_only=True)
            hdr = list(next(it, ()))
            if not hdr:
                continue
            sample_rows = []
            row_cnt = 0
            is_special = sname in SPECIAL_SHEETS
            for r in it:
                row_cnt += 1
                if len(sample_rows) < 5:
                    sample_rows.append([clean_str(x)[:60] for x in r[:12]])
                if not is_special and row_cnt >= 5:
                    row_cnt = est_total_rows or 5000
                    break

                # Specialized thematic extraction on key sheets
                if sname == "T_MS_FUND_LEVEL_NET_ASSET" and r[0] and r[3]:
                    v = safe_float(r[3])
                    if v and v > 0:
                        ms_assets[clean_str(r[0])] = (round(v / 1e6, 2), clean_str(r[4]) or "USD", clean_str(r[2])[:10])
                elif sname == "MS_FUND_NETFLOW_QTR" and r[1]:
                    f1y = safe_float(r[7])
                    if f1y is not None:
                        ms_flows[clean_str(r[1])] = (round(f1y / 1e6, 2), clean_str(r[3])[:10])
                elif sname == "T_MS_ASSET_ALLOC_BREAKDOWN" and r[0] and r[2]:
                    nv = safe_float(r[3])
                    if nv and nv > 5:
                        ms_alloc.setdefault(clean_str(r[0]), []).append(f"{r[2]}:{nv:.1f}%")
                elif sname == "VEFD_MS_FUND_BASEINFO" and r[0] and r[7]:
                    if len(ms_base) < 1200:
                        ms_base.append(r)
                elif sname == "CHINA_MS_FUND_RISK" and r[0] and r[1]:
                    if row_cnt <= 1200:
                        products.append((
                            f"MS_CN_{clean_str(r[0])}", clean_str(r[0]), clean_str(r[1]),
                            "中国公募基金(晨星分类)", clean_str(r[9]) or "公募基金",
                            clean_str(r[1])[:2] + "基金", "CNY", clean_str(r[3]),
                            None, None, None, None, clean_str(r[4])[:10], "MORNING_STAR", sname
                        ))
                elif sname == "T_DL_FUND_MASTER" and r[0]:
                    products.append((
                        f"BBG_{clean_str(r[0])}", clean_str(r[2]) or clean_str(r[0]),
                        clean_str(r[2]) or clean_str(r[0]), "全球上市ETF与基金(彭博)",
                        "Global ETF/Fund", clean_str(r[1]) or "Global Manager",
                        clean_str(r[8]) or "USD", None, None, None, None, None,
                        clean_str(r[4])[:8], "BBG_DL", sname
                    ))
                elif sname == "HKETFDESCRIPTION" and r[1]:
                    products.append((
                        f"HKETF_{clean_str(r[1])}", clean_str(r[1]),
                        clean_str(r[4]) or clean_str(r[2]), "香港交易所上市ETF",
                        "跨境/港股ETF", clean_str(r[12]) or "香港持牌资管",
                        clean_str(r[10]) or "HKD", None, None, None, None, None,
                        clean_str(r[5])[:8], "TYDW_FILESYNC", sname
                    ))
                elif sname == "EAPFUNDINDUSTRYMOHRSS" and r[1]:
                    if row_cnt <= 1200:
                        sec = clean_str(r[2])
                        atype = "混合/含权养老金产品" if sec.endswith(("01", "02", "03")) else "固收/货币养老金产品"
                        products.append((
                            f"EAP_{clean_str(r[1])}", clean_str(r[1]),
                            f"人社部备案企业年金养老金产品 ({clean_str(r[1])})",
                            "企业年金养老金产品", atype, "年金投资管理人", "CNY",
                            f"人社部分类:{sec}", None, None, None, None,
                            clean_str(r[3])[:8], "TYDW_FILESYNC", sname
                        ))
                elif sname == "IAMFUNDDESCRIPTION" and r[1] and r[2]:
                    if row_cnt <= 1200:
                        products.append((
                            f"IAM_{clean_str(r[1])}", clean_str(r[1]), clean_str(r[2]),
                            "保险资管产品", clean_str(r[6]) or "保险资管组合",
                            clean_str(r[4]) or "保险资管机构", "CNY", clean_str(r[3]) or "组合类",
                            safe_float(r[14]), None, None, safe_float(r[13]),
                            clean_str(r[9])[:8], "TYDW_FILESYNC", sname
                        ))
                elif sname == "CMFHOLDERSTRUCTURE" and r[4] and r[9] is not None and r[11] is not None:
                    yr = clean_str(r[4])[:4]
                    ipct, rpct = safe_float(r[9]), safe_float(r[11])
                    if yr.isdigit() and ipct is not None and rpct is not None and 0 <= ipct <= 100:
                        holder_by_period.setdefault(yr, []).append((ipct, rpct))

            vendor, schema_nm, _, comment_cn = index_map.get(sname, ("Wind", "TYDW_FILESYNC", fname, sname))
            dom = classify_domain(vendor, sname, comment_cn)
            preview = {"columns": [clean_str(c) for c in hdr[:12]], "rows": sample_rows}
            cat_rows.append((vendor, schema_nm, sname, fname, comment_cn or sname, dom, len(hdr), row_cnt, json.dumps(preview, ensure_ascii=False)))

            first_row = sample_rows[0] if sample_rows else []
            for pos, col_nm in enumerate(hdr, 1):
                cnm = clean_str(col_nm)
                if not cnm:
                    continue
                sval = first_row[pos - 1] if pos - 1 < len(first_row) else ""
                stype = "NUMERIC" if re.match(r"^-?\d+(\.\d+)?$", sval) else ("DATE" if any(k in cnm for k in ["DATE", "_DT", "TIME", "PERIOD"]) else "TEXT") if "re" in globals() else "TEXT"
                col_rows.append((schema_nm, sname, pos, cnm, stype, sval[:80]))
        wb.close()

    # Assemble Morningstar global fund records
    for r in ms_base:
        mid = clean_str(r[0])
        aum_info = ms_assets.get(mid, (None, clean_str(r[6]) or "USD", clean_str(r[9])[:10]))
        fl_info = ms_flows.get(mid, (None, ""))
        alloc_str = ", ".join(ms_alloc.get(mid, [])[:3]) or None
        products.append((
            f"MS_GLB_{mid}", clean_str(r[4]) or mid, clean_str(r[7]),
            "全球公募与跨境基金(晨星)", clean_str(r[10]) or "Open-End Fund",
            clean_str(r[11]) or clean_str(r[8])[:28], aum_info[1], None,
            aum_info[0], fl_info[0], alloc_str, None,
            fl_info[1] or aum_info[2], "MORNING_STAR", "VEFD_MS_FUND_BASEINFO"
        ))

    with conn:
        conn.execute("DELETE FROM dw_raw_table_catalog")
        conn.execute("DELETE FROM dw_raw_column_dictionary")
        conn.execute("DELETE FROM warehouse_product_master")
        conn.execute("DELETE FROM warehouse_holder_stats")

        conn.executemany(
            """
            INSERT OR REPLACE INTO dw_raw_table_catalog
            (vendor, schema_name, table_name, excel_file, table_comment_cn, domain_group, column_count, sample_row_count, preview_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            cat_rows,
        )
        conn.executemany(
            """
            INSERT OR REPLACE INTO dw_raw_column_dictionary
            (schema_name, table_name, ordinal_pos, column_name, sample_type, sample_value)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            col_rows,
        )
        conn.executemany(
            """
            INSERT OR REPLACE INTO warehouse_product_master
            (product_uid, product_code, product_name, product_category, asset_class, manager_name,
             currency, risk_or_rating, net_assets_mn, net_flow_1y_mn, equity_Or_bond_note,
             mgmt_fee_pct, as_of_date, source_schema, source_table)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            products,
        )
        for yr, pairs in sorted(holder_by_period.items()):
            avg_i = round(sum(p[0] for p in pairs) / len(pairs), 2)
            avg_r = round(sum(p[1] for p in pairs) / len(pairs), 2)
            conn.execute(
                "INSERT INTO warehouse_holder_stats VALUES (?, ?, ?, ?, 'CMFHOLDERSTRUCTURE')",
                (yr, len(pairs), avg_i, avg_r),
            )

    print(f"[OK] Warehouse ingested: tables={len(cat_rows)}, columns={len(col_rows)}, products={len(products)}")
    conn.close()


if __name__ == "__main__":
    import re
    main()
