"""
统一自建图表与研究看板服务 (app/custom_bi.py)
直接复用并融合 investment-platform (app/bi.py + app/workbench.py) 的字段绑定查询引擎、多系列双轴配置与看板管理模型，
同时实现 100% 动态数据集与指标发现：任何经由『智能数据采集』新增入库的数据表、新指标或自定义网站数据集，
均无需修改前后端代码即可自动出现在自建图表与研究看板的可选列表中。
"""
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
import re
from typing import Any, Optional
import uuid

from app.db import get_ro_conn, get_rw_conn
from app.llm_gateway import gateway

ALLOWED_AGGS = {"avg", "sum", "min", "max", "count"}
ALLOWED_KINDS = {"line", "area", "bar", "horizontal", "stack", "combo", "pie", "table"}

# 核心业务表友好命名与常用字段中文标签（未列出的动态列或新采集表将自动从 metric_dictionary 与列注释推断！）
BUILTIN_DATASETS_META: list[tuple[str, str, str]] = [
    ("v_p4_published", "多源采集标准化市场与基金序列（动态同步）", "境外与境内自动采集入库的最新生效序列，自动包含新增来源与新指标"),
    ("ltc_asset_allocation", "境内外中长期资金规模与资产配置", "OECD养老金、GPIF、NBIM、CalPERS、全国社保、企业年金与保险资金"),
    ("global_fund_market_flows", "全球四大公募与ETF市场规模及资金流", "美国ICI、欧洲EFAMA、日本JITA、中国AMAC年度规模与净流"),
    ("cn_fund_market_annual", "中国境内公募基金与ETF规模演进", "中基协公募总规模、非货核心规模与上交所境内ETF历年演进"),
    ("cn_etf_category_stats", "中国境内上市ETF分类规模与净流入", "股票、跨境、债券、商品、货币ETF规模与年度净流入"),
    ("cn_warehouse_agg_insights", "投研数仓公募风险、险资与企业年金聚合", "晨星风险等级、保险资管费率结构、人社部企业年金备案结构"),
    ("am_annual_panel", "全球上市资管机构经营与财务年度面板", "12家全球代表性资管总AUM、计费AUM、净流入、内生增速、利润率与ROE"),
    ("sec_13f_stock_consensus", "美股13F机构共识重仓个股榜", "16家全球代表性机构共识重仓Top 50美股、持有家数与股数同比增减"),
    ("sec_13f_holdings", "全球代表性机构13F美股重仓明细", "16家机构前30大美股持仓市值、股数与组合权重"),
    ("sec_nport_fund_flows", "美国旗舰公募与ETF单品月度申赎监控", "Vanguard、iShares、Fidelity、PIMCO旗舰单品净资产与月度净流"),
    ("fact_observations", "标准化金融指标事实表", "按机构、指标、单位及来源筛选后计算"),
    ("warehouse_product_master", "基金与资管产品主表", "按产品、管理人、币种和统计日期研究"),
    ("warehouse_holder_stats", "公募基金持有结构序列", "机构和个人投资者平均持有比例"),
]

NATIVE_CHARTS = [('ltc', 'svg-ltc-alloc', '中长期资金资产配置', 'ltc_asset_allocation'), ('ltc', 'svg-ltc-return', '中长期资金收益率对比', 'ltc_asset_allocation'), ('global-funds', 'svg-gfund-markets', '全球基金市场规模与净流入', 'global_fund_market_flows'), ('global-funds', 'svg-gfund-mix', '全球基金市场资产结构', 'global_fund_market_flows'), ('cn-funds', 'svg-cn-amac-trend', '中国公募基金规模', 'cn_fund_market_annual'), ('cn-funds', 'svg-cn-etf-or-holder', '中国上市ETF分类规模与净流入', 'cn_etf_category_stats'), ('cn-funds', 'svg-cn-warehouse-agg', '公募基金风险等级分布', 'cn_warehouse_agg_insights'), ('am', 'svg-am-aum', '全球资管机构资产管理规模', 'am_annual_panel'), ('am', 'svg-am-growth', '全球资管机构净流入与内生增长率', 'am_annual_panel'), ('holdings-13f', 'svg-13f-top-stocks', '机构重仓美股', 'sec_13f_stock_consensus'), ('holdings-13f', 'svg-13f-sector-or-chg', '机构重仓美股行业分布', 'sec_13f_stock_consensus')]

COLUMN_LABELS_CN: dict[str, tuple[str, str]] = {
    # (中文名称, 单位)
    "inst_code": ("机构编码", ""),
    "inst_name_cn": ("机构/体系名称", ""),
    "country_or_region": ("国家或地区", ""),
    "category_group": ("长钱类别", ""),
    "year": ("年度", ""),
    "period": ("统计期", ""),
    "period_year": ("统计年度", ""), "period_end_date": ("期末日期", ""),
    "report_period": ("报告期", ""), "as_of_date": ("统计日期", ""),
    "value_std": ("标准化数值（单位见 unit_std）", ""), "unit_std": ("标准单位", ""),
    "net_assets_mn": ("基金净资产（百万本币）", "百万本币"),
    "net_flow_1y_mn": ("一年净流入（百万本币）", "百万本币"),
    "fund_sample_count": ("样本基金数量", "只"),
    "avg_inst_holding_pct": ("机构平均持有比例", "%"),
    "avg_retail_holding_pct": ("个人平均持有比例", "%"),
    "period_key": ("统计期间", ""),
    "period_freq": ("统计频率", ""),
    "report_date": ("报告日期", ""),
    "total_assets_usd_bn": ("受托资产总规模", "十亿美元"),
    "aum_yoy_pct": ("规模同比增速", "%"),
    "pct_of_gdp": ("占GDP比重", "%"),
    "equity_pct": ("权益配置占比", "%"),
    "fixed_income_pct": ("固收配置占比", "%"),
    "alternatives_pct": ("另类与实物占比", "%"),
    "cash_and_other_pct": ("现金及其他占比", "%"),
    "foreign_alloc_pct": ("境外资产占比", "%"),
    "annual_return_pct": ("当年投资收益率", "%"),
    "market_code": ("市场代码", ""),
    "market_name_cn": ("基金市场", ""),
    "fund_type": ("基金类型", ""),
    "net_assets_usd_bn": ("期末基金净资产", "十亿美元"),
    "net_flows_usd_bn": ("年度资金净流入", "十亿美元"),
    "market_share_pct": ("市场内部占比", "%"),
    "manager_count": ("管理人家数", "家"),
    "fund_count": ("基金数量", "只"),
    "total_shares_trn": ("基金总份额", "万亿份"),
    "total_nav_trn_rmb": ("公募总净值规模", "万亿元"),
    "non_monetary_nav_trn": ("非货公募核心规模", "万亿元"),
    "equity_fund_trn": ("股票型基金规模", "万亿元"),
    "hybrid_fund_trn": ("混合型基金规模", "万亿元"),
    "bond_fund_trn": ("债券型基金规模", "万亿元"),
    "money_market_trn": ("货币市场基金规模", "万亿元"),
    "qdii_fof_other_trn": ("QDII/FOF及其他规模", "万亿元"),
    "etf_total_trn": ("境内上市ETF总规模", "万亿元"),
    "etf_share_pct": ("ETF占公募总规模比重", "%"),
    "non_monetary_pct": ("非货占总规模比重", "%"),
    "etf_category": ("ETF资产类别", ""),
    "product_count": ("产品数量", "只"),
    "scale_trn_rmb": ("期末净值规模", "万亿元"),
    "share_pct": ("规模占比", "%"),
    "net_inflow_bn_rmb": ("年度资金净流入", "十亿元"),
    "yoy_growth_pct": ("同比增速", "%"),
    "theme_group": ("聚合专题", ""),
    "dimension_name": ("细分维度/管理人", ""),
    "avg_mgmt_fee_pct": ("平均管理费率", "%"),
    "avg_cust_fee_pct": ("平均托管费率", "%"),
    "entity_id": ("机构代码", ""),
    "name_cn": ("机构名称", ""),
    "comparability_group": ("同业可比分组", ""),
    "aum_total_bn": ("期末总AUM", "十亿美元"),
    "fee_aum_bn": ("计费/平均AUM", "十亿美元"),
    "net_flows_bn": ("年度客户净流入", "十亿美元"),
    "organic_growth_pct": ("AUM内生有机增长率", "%"),
    "holdings_13f_bn": ("13F美股多头市值", "十亿美元"),
    "ratio_13f_to_aum_pct": ("13F占总AUM比重", "%"),
    "rev_total_mn": ("营业总收入", "百万美元"),
    "rev_mgmt_fee_mn": ("管理费与顾问费收入", "百万美元"),
    "op_income_mn": ("营业利润", "百万美元"),
    "pretax_income_mn": ("税前利润", "百万美元"),
    "net_income_mn": ("归母净利润", "百万美元"),
    "assets_total_mn": ("表内合并总资产", "百万美元"),
    "equity_total_mn": ("归母股东权益", "百万美元"),
    "eps_diluted": ("稀释每股收益", "美元/股"),
    "op_margin_pct": ("营业利润率", "%"),
    "roe_pct": ("净资产收益率ROE", "%"),
    "implied_rev_bps": ("隐含综合费率", "bps"),
    "rank_no": ("排名", ""),
    "ticker": ("股票代码", ""),
    "issuer_name": ("发行人英文名", ""),
    "stock_name_cn": ("股票名称", ""),
    "gics_sector": ("GICS行业", ""),
    "holder_count": ("重仓持有机构数", "家"),
    "total_value_bn": ("合计持仓市值", "十亿美元"),
    "share_of_sample_13f_pct": ("占样本13F总市值比重", "%"),
    "avg_weight_pct": ("平均占组合权重", "%"),
    "total_shares_mn": ("合计持股数量", "百万股"),
    "yoy_shares_chg_pct": ("持股数同比增减率", "%"),
    "top_holder_name": ("头号重仓机构", ""),
    "top_holder_value_bn": ("头号机构持仓市值", "十亿美元"),
    "manager_name_cn": ("持仓机构名称", ""),
    "manager_type": ("机构类型", ""),
    "value_usd_mn": ("持仓市值", "百万美元"),
    "shares": ("持股数量", "股"),
    "shares_chg_pct": ("持股数同比变动", "%"),
    "weight_in_13f_pct": ("占机构13F组合比重", "%"),
    "series_id": ("基金系列ID", ""),
    "fund_name": ("基金名称", ""),
    "manager_group": ("管理人集团", ""),
    "m1_net_flow_mn": ("第1月净申赎", "百万美元"),
    "m2_net_flow_mn": ("第2月净申赎", "百万美元"),
    "m3_net_flow_mn": ("第3月净申赎", "百万美元"),
    "qtr_net_flow_mn": ("季度合计净申赎", "百万美元"),
    # v_p4_published dynamic standardized columns
    "source_code": ("数据来源编码", ""),
    "region": ("国家或地区", ""),
    "granularity_level": ("统计粒度", ""),
    "entity_or_market": ("研究对象/市场", ""),
    "fund_category": ("基金/资产类别", ""),
    "metric_code": ("标准指标编码", ""),
    "metric_name_cn": ("指标名称", ""),
    "value_raw": ("原始币种数值", "原币单位"),
    "currency_raw": ("原始币种", ""),
    "value_native_bn": ("本币规模/流量", "本币十亿/兆"),
    "value_std_usd_bn": ("统一折算美元数值", "十亿美元"),
    "fx_rate_to_usd": ("折算美元汇率", ""),
}

SKIP_INTERNAL_COLS = {
    "obs_id", "holding_id", "agg_id", "record_hash", "evidence_snippet", "is_ai_inferred", "ingested_at", "section_locator", "filing_date", "accession_no", "filing_url", "caliber_note",
    "source_authority", "note", "verbatim_snippet", "page_or_table_loc", "fx_source_note",
    "comparability_note", "statistical_scope", "created_at", "doc_id", "raw_metric_label",
    "raw_language", "extraction_method", "confidence", "prev_shares", "cusip", "security_class",
    "security_type", "unit_raw", "unit_native_cn", "version_no", "prev_value_raw",
    "revision_delta", "revision_note", "source_table", "fiscal_year_end", "business_model_cn",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def init_bi_schema(conn: Optional[Any] = None) -> None:
    own = conn is None
    if own:
        conn = get_rw_conn()
    with conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS bi_datasets_dynamic (
                dataset_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                source_id TEXT NOT NULL,
                table_name TEXT NOT NULL,
                description TEXT DEFAULT '',
                fields_json TEXT NOT NULL,
                row_count INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS bi_saved_charts (
                chart_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                dataset_id TEXT NOT NULL,
                spec_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS user_custom_boards (
                board_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                charts_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        # Seed initial published charts & default custom board if bi_saved_charts is empty
        c_cnt = conn.execute("SELECT COUNT(*) FROM bi_saved_charts").fetchone()[0]
        if c_cnt == 0:
            now = _now_iso()
            seed_specs = [
                (
                    "chart-seed-13f",
                    "全球机构共识重仓美股 Top 10 持仓市值",
                    "sec_13f_stock_consensus",
                    {
                        "title": "全球机构共识重仓美股 Top 10 持仓市值",
                        "binding": {
                            "dataset": "sec_13f_stock_consensus",
                            "kind": "horizontal",
                            "x": "stock_name_cn",
                            "group": None,
                            "measures": ["total_value_bn"],
                            "aggregation": "sum",
                            "match": {},
                            "top_n": 10,
                            "sort_dir": "desc",
                            "series_config": [{"field": "total_value_bn", "label": "合计持仓市值", "axis": "left", "mark": "bar", "color": "#183661", "where": {}}],
                            "appearance": {"color": "#183661", "smooth": False, "legend": True},
                        },
                    },
                ),
                (
                    "chart-seed-cn-etf",
                    "2021–2026.08 中国公募非货核心规模与境内 ETF 跃升对比",
                    "cn_fund_market_annual",
                    {
                        "title": "2021–2026.08 中国公募非货核心规模与境内 ETF 跃升对比",
                        "binding": {
                            "dataset": "cn_fund_market_annual",
                            "kind": "combo",
                            "x": "period",
                            "group": None,
                            "measures": ["non_monetary_nav_trn", "etf_total_trn"],
                            "aggregation": "sum",
                            "match": {},
                            "top_n": 20,
                            "sort_dir": "asc",
                            "series_config": [
                                {"field": "non_monetary_nav_trn", "label": "非货公募规模", "axis": "left", "mark": "bar", "color": "#183661", "where": {}},
                                {"field": "etf_total_trn", "label": "境内上市ETF规模", "axis": "left", "mark": "line", "color": "#1b6e56", "where": {}},
                            ],
                            "appearance": {"color": "#183661", "smooth": True, "legend": True},
                        },
                    },
                ),
            ]
            for cid, ctitle, dsid, sp in seed_specs:
                conn.execute(
                    "INSERT INTO bi_saved_charts VALUES (?,?,?,?,?,?)",
                    (cid, ctitle, dsid, json.dumps(sp, ensure_ascii=False), now, now),
                )

            # Ensure board-default uses clean chart references
            conn.execute("DELETE FROM user_custom_boards WHERE board_id = 'board-default'")
            conn.execute(
                "INSERT INTO user_custom_boards VALUES (?,?,?,?,?,?)",
                (
                    "board-default",
                    "自选综合投研看板",
                    "跨市场规模、机构重仓与最新采集序列自选看板",
                    json.dumps(
                        [
                            {"chart_id": "chart-seed-13f", "width": 1},
                            {"chart_id": "chart-seed-cn-etf", "width": 1},
                        ],
                        ensure_ascii=False,
                    ),
                    now,
                    now,
                ),
            )
        # Register existing chart renderers without duplicating their business queries.
        for theme, host, title, dataset in NATIVE_CHARTS:
            spec = {"title": title, "native_chart": {"theme": theme, "host": host}, "binding": {"dataset": dataset}}
            conn.execute("INSERT OR IGNORE INTO bi_saved_charts VALUES (?,?,?,?,?,?)", ("native-"+host, title, dataset, json.dumps(spec, ensure_ascii=False), _now_iso(), _now_iso()))
    if own:
        conn.close()


def _infer_table_fields(conn: Any, table_name: str, metric_units: dict[str, tuple[str, str]]) -> list[dict[str, Any]]:
    cols = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    fields = []
    for c in cols:
        cname = c["name"]
        if cname in SKIP_INTERNAL_COLS:
            continue
        ctype = (c["type"] or "").upper()
        is_date_col = cname in ("year", "period", "period_key", "report_date", "record_date", "date", "time_period", "period_year", "period_end_date", "as_of_date", "report_period")
        is_id_or_code = cname.endswith(("_id", "_code")) or cname in ("year", "rank_no")
        is_num = any(t in ctype for t in ("REAL", "FLOAT", "DOUBLE", "NUM", "INT")) and not is_date_col and not is_id_or_code

        if cname in COLUMN_LABELS_CN:
            lbl, unit = COLUMN_LABELS_CN[cname]
        elif cname.upper() in metric_units:
            lbl, unit = metric_units[cname.upper()]
        else:
            lbl = cname
            unit = "%" if cname.endswith("_pct") else ("十亿美元" if cname.endswith("_bn") else ("百万美元" if cname.endswith("_mn") else ""))

        kind = "date" if is_date_col else ("number" if is_num else "text")
        role = "both" if is_num else "dimension"
        fields.append({
            "key": cname,
            "label": lbl,
            "kind": kind,
            "role": role,
            "unit": unit if is_num else "",
        })
    return fields


def discover_all_datasets() -> list[dict[str, Any]]:
    """
    Dynamically discovers ALL available datasets in the unified research database:
      1. Built-in thematic & standardized collected views (inspecting live columns via PRAGMA)
      2. Dynamically registered datasets in `bi_datasets_dynamic` (created automatically when new websites/files are collected!)
    """
    init_bi_schema()
    conn = get_ro_conn()
    try:
        metric_units = {
            r["metric_code"].upper(): (r["metric_name_cn"], r["standard_unit_cn"])
            for r in conn.execute("SELECT metric_code, metric_name_cn, standard_unit_cn FROM metric_dictionary").fetchall()
        }
        existing_objs = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
        }

        datasets: list[dict[str, Any]] = []
        seen_tables = set()

        for tname, d_title, d_desc in BUILTIN_DATASETS_META:
            if tname not in existing_objs:
                continue
            fields = _infer_table_fields(conn, tname, metric_units)
            if not fields:
                continue
            cnt = conn.execute(f"SELECT COUNT(*) FROM {tname}").fetchone()[0]
            datasets.append({
                "id": tname,
                "name": d_title,
                "description": d_desc,
                "table_name": tname,
                "source": "unified_db",
                "row_count": cnt,
                "fields": fields,
            })
            seen_tables.add(tname)

        # Append any dynamically ingested custom datasets from bi_datasets_dynamic!
        dyn_rows = conn.execute("SELECT * FROM bi_datasets_dynamic ORDER BY updated_at DESC").fetchall()
        for dr in dyn_rows:
            tname = dr["table_name"]
            if tname not in existing_objs or dr["dataset_id"] in seen_tables:
                continue
            try:
                fields = json.loads(dr["fields_json"] or "[]")
            except Exception:
                fields = []
            if not fields:
                fields = _infer_table_fields(conn, tname, metric_units)
            cnt = conn.execute(f"SELECT COUNT(*) FROM {tname}").fetchone()[0]
            datasets.append({
                "id": dr["dataset_id"],
                "name": dr["name"],
                "description": dr["description"],
                "table_name": tname,
                "source": dr["source_id"],
                "row_count": cnt,
                "updated_at": dr["updated_at"],
                "fields": fields,
            })
            seen_tables.add(dr["dataset_id"])

        return datasets
    finally:
        conn.close()


def register_dynamic_dataset(
    conn: Any,
    dataset_id: str,
    name: str,
    source_id: str,
    table_name: str,
    fields: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    description: str = "",
    revision_keys: tuple = (),
) -> dict[str, Any]:
    """
    Creates/updates a real SQLite table `table_name` (safe identifier `ext_*`) AND registers it in `bi_datasets_dynamic`
    so both ECharts Studio (`03 自建图表`) and NL2SQL (`04 智能问数`) immediately discover and query it!
    """
    if not re.fullmatch(r"ext_[a-z0-9_]{2,48}", table_name):
        raise ValueError(f"非法动态数据表名: {table_name}")

    col_defs = []
    valid_keys = []
    for f in fields:
        k = re.sub(r"[^a-zA-Z0-9_]", "_", str(f["key"])).strip("_").lower()
        if not k or k[0].isdigit():
            k = f"col_{k}"
        f["key"] = k
        valid_keys.append(k)
        sql_t = "REAL" if f.get("kind") == "number" else "TEXT"
        col_defs.append(f'"{k}" {sql_t}')

    existing = conn.execute("SELECT fields_json FROM bi_datasets_dynamic WHERE dataset_id=?", (dataset_id,)).fetchone()
    conn.execute(f'CREATE TABLE IF NOT EXISTS "{table_name}" ({", ".join(col_defs)})')
    old_cols = {r[1]: r[2] for r in conn.execute(f'PRAGMA table_info("{table_name}")')}
    if existing:
        old_fields = json.loads(existing[0] or "[]")
        if {f["key"] for f in old_fields} != set(valid_keys) or any(old_cols.get(f["key"]) != ("REAL" if f.get("kind")=="number" else "TEXT") for f in fields):
            raise ValueError("数据字段或类型发生变化，需要人工核对后另建数据集；原有数据未覆盖。")
        # Preserve the original approved field meanings and units.
        fields = old_fields
    inserted = deduped = revised = 0
    if rows and valid_keys:
        col_list = ", ".join(f'"{k}"' for k in valid_keys)
        placeholders = ", ".join(["?"] * len(valid_keys))
        existing_rows = {tuple(r) for r in conn.execute(f'SELECT {col_list} FROM "{table_name}"')}
        # If date/period plus stable identifiers identify an observation, do not silently append a conflicting revision.
        # A revision must be reconciled explicitly, not double-counted or overwrite history.
        date_keys=[f["key"] for f in fields if f.get("kind")=="date" or f["key"].lower() in ("fsrq","record_date","time_period","period","date","year")]
        from .research_documents import IDENTIFIER
        id_keys=[f["key"] for f in fields if f.get("kind")!="number" and (f["key"].lower() in ("key","entity","entity_id","entity_or_item","entity_or_market","fundcode","fund_code","fund_name","metric_name","category","currency","unit","country","region","symbol","ticker","isin","security_desc","security_type_desc","series","series_id","name","type","plan","option") or f["key"].endswith(("_id","_code")) or IDENTIFIER.search(f.get("orig_label","")))]
        key_positions=[valid_keys.index(k) for k in dict.fromkeys(date_keys+id_keys) if k in valid_keys] if date_keys else []
        if revision_keys:
            key_positions=[valid_keys.index(k) for k in revision_keys]
            conn.execute("CREATE TABLE IF NOT EXISTS p4_dynamic_revisions(dataset_id TEXT, revised_at TEXT, old_row TEXT, new_row TEXT)")
        def business_key(row): return tuple(row[i] for i in key_positions)
        identities={business_key(v):v for v in existing_rows if key_positions and all(x is not None for x in business_key(v))}
        for r in rows:
            vals = []
            for k in valid_keys:
                raw_v=r.get(k)
                vals.append(float(raw_v) if old_cols[k]=="REAL" and raw_v is not None else (str(raw_v).strip() if raw_v is not None else None))
            v=tuple(vals)
            if v in existing_rows:
                deduped+=1; continue
            if key_positions and all(x is not None for x in business_key(v)):
                identity=business_key(v)
                if identity in identities and identities[identity]!=v:
                    if not revision_keys: raise ValueError("同一业务日期和标识出现不同数值或属性，需核对修订；原有数据未覆盖。")
                    old=identities[identity]
                    # A temporary missing NAV cannot erase a previously verified exact-date value.
                    if "unit_nav" in valid_keys and old[valid_keys.index("unit_nav")] is not None and v[valid_keys.index("unit_nav")] is None:
                        vals=list(v)
                        for col in ("unit_nav","nav_date","nav_source","nav_doc"):
                            pos=valid_keys.index(col);vals[pos]=old[pos]
                        v=tuple(vals)
                    if v==old: deduped+=1;continue
                    conn.execute("INSERT INTO p4_dynamic_revisions VALUES (?,?,?,?)",(table_name,_now_iso(),json.dumps(dict(zip(valid_keys,old)),ensure_ascii=False),json.dumps(dict(zip(valid_keys,v)),ensure_ascii=False)))
                    sets=", ".join(f'"{k}"=?' for k in valid_keys)
                    where=" AND ".join(f'"{k}"=?' for k in revision_keys)
                    conn.execute(f'UPDATE "{table_name}" SET {sets} WHERE {where}',(*v,*identity))
                    existing_rows.discard(old);existing_rows.add(v);identities[identity]=v;revised+=1;continue
                identities[identity]=v
            conn.execute(f'INSERT INTO "{table_name}" ({col_list}) VALUES ({placeholders})',v)
            existing_rows.add(v); inserted+=1
    total = conn.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()[0]
    now = _now_iso()
    conn.execute(
        """
        INSERT INTO bi_datasets_dynamic (dataset_id, name, source_id, table_name, description, fields_json, row_count, updated_at, revision)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        ON CONFLICT(dataset_id) DO UPDATE SET
            name=excluded.name,
            source_id=excluded.source_id,
            table_name=excluded.table_name,
            description=excluded.description,
            fields_json=excluded.fields_json,
            row_count=excluded.row_count,
            updated_at=excluded.updated_at,
            revision=bi_datasets_dynamic.revision + 1
        """,
        (dataset_id, name, source_id, table_name, description, json.dumps(fields, ensure_ascii=False), total, now),
    )
    return {"dataset_id": dataset_id, "table_name": table_name, "row_count": total, "inserted": inserted, "deduped": deduped, "revised": revised}


def get_dataset_field_values(dataset_id: str, field_key: str) -> list[str]:
    datasets = discover_all_datasets()
    ds = next((d for d in datasets if d["id"] == dataset_id), None)
    if not ds:
        raise ValueError("数据集不存在")
    f_map = {f["key"]: f for f in ds["fields"]}
    if field_key not in f_map:
        raise ValueError("字段不属于当前数据集")
    tname = ds["table_name"]
    conn = get_ro_conn()
    try:
        rows = conn.execute(
            f'SELECT DISTINCT CAST("{field_key}" AS TEXT) FROM "{tname}" WHERE "{field_key}" IS NOT NULL ORDER BY 1 LIMIT 120'
        ).fetchall()
        return [str(r[0]) for r in rows if r[0] is not None and str(r[0]).strip() != ""]
    finally:
        conn.close()


def execute_bi_spec_query(spec: dict[str, Any]) -> dict[str, Any]:
    """
    Executes an investment-platform compatible BI spec and returns:
      {rows: [{x, group, metric, value}], fields: [...], dataset_name, latest_values}
    """
    b = spec.get("binding") or spec
    ds_id = str(b.get("dataset") or "")
    datasets = discover_all_datasets()
    ds = next((d for d in datasets if d["id"] == ds_id), None)
    if not ds:
        raise ValueError(f"数据集不存在: {ds_id}")

    fields = {f["key"]: f for f in ds["fields"]}
    kind = str(b.get("kind") or "bar").lower()
    if kind not in ALLOWED_KINDS:
        kind = "bar"

    x_field = str(b.get("x") or "")
    if x_field not in fields:
        raise ValueError(f"请选择有效的横轴维度字段")

    group_field = str(b.get("group") or "").strip() or None
    if group_field and group_field not in fields:
        group_field = None
    if group_field == x_field:
        group_field = None

    raw_measures = b.get("measures") or b.get("y_fields") or []
    if isinstance(raw_measures, str):
        raw_measures = [raw_measures]
    measures = [m for m in raw_measures if m in fields and fields[m]["kind"] == "number"]
    if not measures:
        raise ValueError("请至少选择一个有效的数值指标字段")

    agg = str(b.get("aggregation") or b.get("agg") or "sum").lower()
    if agg not in ALLOWED_AGGS:
        agg = "sum"

    match_conds: dict[str, Any] = b.get("match") or {}
    # Backward compatibility with legacy filter_field / filter_value
    if b.get("filter_field") and b.get("filter_value"):
        match_conds = {**match_conds, str(b["filter_field"]): str(b["filter_value"])}

    date_field = str(b.get("date_field") or "").strip() or None
    start_val = str(spec.get("start") or b.get("start") or "").strip()
    end_val = str(spec.get("end") or b.get("end") or "").strip()

    tname = ds["table_name"]
    clauses = [f'"{x_field}" IS NOT NULL']
    params: list[Any] = []
    for mk, mv in match_conds.items():
        if mk in fields and str(mv).strip() != "":
            clauses.append(f'CAST("{mk}" AS TEXT) = ?')
            params.append(str(mv).strip())
    if date_field and date_field in fields:
        if start_val:
            clauses.append(f'CAST("{date_field}" AS TEXT) >= ?')
            params.append(start_val)
        if end_val:
            clauses.append(f'CAST("{date_field}" AS TEXT) <= ?')
            params.append(end_val)

    where_sql = "WHERE " + " AND ".join(clauses)
    conn = get_ro_conn()
    try:
        raw_rows = [dict(r) for r in conn.execute(f'SELECT * FROM "{tname}" {where_sql}', params).fetchall()]
    finally:
        conn.close()

    series_cfg = b.get("series_config") or []
    use_custom_series = bool(series_cfg) and not group_field and any(
        s.get("where") or s.get("label") for s in series_cfg
    )

    buckets: dict[tuple[str, str, str], list[float]] = {}

    for row in raw_rows:
        xv = str(row.get(x_field) if row.get(x_field) is not None else "").strip()
        if not xv:
            continue
        gv = str(row.get(group_field) or "").strip() if group_field else ""

        if use_custom_series:
            selected = []
            for idx, sc in enumerate(series_cfg):
                sf = sc.get("field")
                if sf not in fields:
                    continue
                s_where = sc.get("where") or {}
                if all(str(row.get(wk) or "") == str(wv) for wk, wv in s_where.items() if str(wv).strip()):
                    selected.append((f"series_{idx}", sf))
        else:
            selected = [(m, m) for m in measures]

        for m_key, src_col in selected:
            val = row.get(src_col)
            if val is None or val == "":
                continue
            try:
                num_v = float(val)
            except (ValueError, TypeError):
                continue
            if not math.isfinite(num_v):
                continue
            bkey = (xv, gv, m_key)
            if bkey not in buckets:
                buckets[bkey] = [0.0, 0.0, num_v, num_v]
            st = buckets[bkey]
            st[0] += 1.0
            st[1] += num_v
            st[2] = min(st[2], num_v)
            st[3] = max(st[3], num_v)

    points = []
    x_primary_totals: dict[str, float] = defaultdict(float)
    primary_metric_key = "series_0" if use_custom_series else measures[0]

    for (xv, gv, m_key), (cnt, tot, vmin, vmax) in buckets.items():
        val = {
            "avg": tot / cnt,
            "sum": tot,
            "min": vmin,
            "max": vmax,
            "count": cnt,
        }[agg]
        if kind == "pie" and val < 0:
            continue
        rounded = round(val, 9)
        points.append({"x": xv, "group": gv, "metric": m_key, "value": rounded})
        if m_key == primary_metric_key:
            x_primary_totals[xv] += rounded

    # Sort X categories intelligently: chronological if date/period/year, else by sort_dir on primary metric
    sort_dir = str(b.get("sort_dir") or ("asc" if fields[x_field]["kind"] == "date" else "desc")).lower()
    top_n = max(1, min(int(b.get("top_n") or 25), 60))

    all_categories = dict.fromkeys(p["x"] for p in points)
    if fields[x_field]["kind"] == "date" or x_field in ("year", "period", "period_key"):
        from .research_documents import calendar_key
        ordered_xs = sorted(all_categories, key=calendar_key, reverse=(sort_dir == "desc"))
        if b.get("latest_periods") and sort_dir=="asc":
            ordered_xs=ordered_xs[-top_n:]
        else:
            ordered_xs=ordered_xs[:top_n]
    else:
        ordered_xs = [
            k for k, _ in sorted(((v, x_primary_totals.get(v, float("-inf") if sort_dir != "asc" else float("inf"))) for v in all_categories), key=lambda kv: kv[1], reverse=(sort_dir != "asc"))
        ][:top_n]

    allowed_x = set(ordered_xs)
    x_rank = {x: i for i, x in enumerate(ordered_xs)}
    points = [p for p in points if p["x"] in allowed_x]
    points.sort(key=lambda p: (x_rank.get(p["x"], 999), p["group"], p["metric"]))

    result_fields = list(ds["fields"])
    if use_custom_series:
        for idx, sc in enumerate(series_cfg):
            sf = sc.get("field")
            if sf in fields:
                auto_lbl = " · ".join(
                    x for x in [next(iter((sc.get("where") or {}).values()), ""), fields[sf]["label"]] if x
                )
                result_fields.append({
                    **fields[sf],
                    "key": f"series_{idx}",
                    "label": sc.get("label") or auto_lbl or fields[sf]["label"],
                })

    return {
        "ok": True,
        "scenario": "bi",
        "dataset": ds_id,
        "dataset_name": ds["name"],
        "rows": points,
        "fields": result_fields,
        "use_custom_series": use_custom_series,
    }


def ai_recommend_chart_spec(prompt_text: str) -> dict[str, Any]:
    from .chart_planning import rank_catalog, local_plan, requested_limit, filed_chart_request
    from .llm_gateway import model_budget, remaining_seconds
    ranked=rank_catalog(prompt_text, discover_all_datasets())
    if not ranked: raise ValueError("数据库中还没有含数值指标、可用于绘图的数据集。")
    datasets={d["id"]:d for _,d,_ in ranked}
    candidates=[]
    for _,d,weighted in ranked[:4]:
        dimensions=[(f["key"],f["label"]) for f in d["fields"] if f["kind"]!="number"]
        candidates.append({"id":d["id"],"name":d["name"],"description":(d.get("description") or "")[:220],"x_or_group":dimensions[:22],
                           "measures":[(f["key"],f["label"],f.get("unit","")) for _,f in weighted[:13]]})
    sys_p='根据研究需求和候选数据字典生成一幅图。使用实际字段和值，保留基金范围、期间、单位和排名条件。无法表示的条件返回 {"clarify":"需要补充什么"}。只输出 JSON，字段为 title,dataset,kind(line/bar/horizontal/stack/combo/pie/area/table),x,group,measures(1或2个字段),aggregation(avg/sum/min/max/count),match(等值过滤字典),date_field,start,end,sort_dir(asc/desc),top_n。年度对比必须限制年份。'
    prompt=json.dumps({"研究需求":prompt_text,"候选数据集":candidates},ensure_ascii=False,separators=(",",":"))
    def preview(rec,mode,reason=""):
        if not isinstance(rec,dict):raise ValueError("模型返回的配置不是对象")
        if rec.get("clarify"):raise ValueError(str(rec["clarify"])[:160])
        ds=datasets.get(rec.get("dataset"))
        if not ds:raise ValueError("所选数据集不存在")
        fields={f["key"]:f for f in ds["fields"]}
        x,group=rec.get("x"),rec.get("group") or None
        if x not in fields or (group and group not in fields):raise ValueError("横轴或分组字段不存在")
        if any(f["kind"]!="number" for f in fields.values()) and (fields[x]["kind"]=="number" or (group and fields[group]["kind"]=="number")):raise ValueError("横轴与分组应使用实际业务维度")
        measures=rec.get("measures")
        if not isinstance(measures,list) or not 1<=len(measures)<=2 or any(m not in fields or fields[m]["kind"]!="number" for m in measures):raise ValueError("指标必须是该表的一到两个数值字段")
        match=rec.get("match") or {}
        if not isinstance(match,dict) or any(k not in fields or not isinstance(v,(str,int,float)) for k,v in match.items()):raise ValueError("筛选条件不匹配")
        kind=rec.get("kind") or "bar";agg=rec.get("aggregation") or "avg";order=rec.get("sort_dir") or "desc"
        if kind not in ALLOWED_KINDS or agg not in ALLOWED_AGGS or order not in ("asc","desc"):raise ValueError("图形、聚合或排序设置无效")
        if agg=="sum" and any(fields[m].get("unit")=="%" for m in measures):raise ValueError("百分比不可直接求和")
        date_field=rec.get("date_field") or next((k for k,f in fields.items() if f["kind"]=="date"),None)
        if date_field and date_field not in fields:raise ValueError("日期字段不存在")
        years=set(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)",prompt_text))
        if len(years)==1 and date_field=="year":
            year=next(iter(years))
            if any(str(v)[:4]!=year for v in (match.get("year"),rec.get("start"),rec.get("end")) if v):
                raise ValueError("图表期间和请求的年份不一致")
            match={**match,"year":year}
        unit0=fields[measures[0]].get("unit") or ""
        series=[{"field":m,"axis":"right" if i and fields[m].get("unit")!=unit0 else "left","mark":"line" if kind=="line" else "bar","where":{}} for i,m in enumerate(measures)]
        binding=dict(dataset=ds["id"],kind=kind,x=x,group=group,measures=measures,aggregation=agg,match=match,
                     sort_dir=order,top_n=requested_limit(prompt_text),series_config=series,
                     date_field=date_field,start=rec.get("start") or "",end=rec.get("end") or "",
                     appearance={"color":"#285b91","smooth":True,"legend":True})
        if re.search(r"最近|最新|近\s*\d+|last\s+\d+",prompt_text,re.I) and fields[x]["kind"]=="date":
            binding["latest_periods"]=True
        spec={"title":rec.get("title") or prompt_text[:64],"binding":binding}
        result=execute_bi_spec_query(spec)
        if not result.get("rows"):raise ValueError("指定的期间、基金或筛选条件下没有数值，请检查数据覆盖")
        return {"ok":True,"spec":spec,"preview":result,"recommendation_mode":mode,"model_diagnostic":reason}

    filed=filed_chart_request(prompt_text,ranked)
    if filed:
        return preview(filed,"verified_local_fields")

    backend=gateway.resolve_active_backend()
    last_error="未配置在线模型";error_code="NOT_CONFIGURED";response={}
    if backend!="local_semantic":
        with model_budget(86,42):
            request=prompt
            for _ in range(2):
                response=gateway.generate(sys_p,request,temperature=0,json_mode=True)
                if not response.get("ok"):
                    error_code=response.get("error_code","MODEL_ERROR")
                    last_error=f"{response.get('backend') or backend} {error_code}，耗时 {response.get('latency_ms',0)/1000:.1f} 秒。{response.get('reason','服务调用失败')}"
                    break
                try:
                    rec=json.loads(response["text"])
                    return preview(rec,"online_model")
                except (KeyError,ValueError,TypeError) as exc:
                    last_error=str(exc);error_code="INVALID_SPEC"
                    request=prompt+"\n校验反馈："+last_error+"\n上次输出："+str(response.get("text",""))[:1000]
                    if remaining_seconds(3)<2:break
    fallback=local_plan(prompt_text,ranked,get_dataset_field_values)
    if fallback:
        try:return preview(fallback,"verified_local_fields",last_error)
        except (TypeError,KeyError,ValueError) as exc:last_error+=f"。本地匹配：{exc}"
    raise ValueError(last_error+"。请说明要画的对象、指标和期间，例如“对比2025年全球上市资管机构期末总AUM与计费AUM”。")


# ==================== Saved Charts & Boards CRUD ====================

def list_saved_charts() -> list[dict[str, Any]]:
    init_bi_schema()
    conn = get_ro_conn()
    try:
        rows = conn.execute("SELECT * FROM bi_saved_charts ORDER BY updated_at DESC").fetchall()
        return [
            {
                "id": r["chart_id"],
                "title": r["title"],
                "dataset_id": r["dataset_id"],
                "spec": json.loads(r["spec_json"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def save_chart_spec(spec: dict[str, Any], chart_id: Optional[str] = None) -> dict[str, Any]:
    init_bi_schema()
    if chart_id and chart_id.startswith("native-"):
        raise ValueError("专题图表不可覆盖，请另建图表")
    # Validate spec before saving
    execute_bi_spec_query(spec)
    cid = chart_id or f"chart-{uuid.uuid4().hex[:8]}"
    title = str(spec.get("title") or "未命名研究图表").strip()
    ds_id = str((spec.get("binding") or {}).get("dataset") or "")
    now = _now_iso()
    conn = get_rw_conn()
    with conn:
        existing = conn.execute("SELECT created_at FROM bi_saved_charts WHERE chart_id = ?", (cid,)).fetchone()
        created = existing["created_at"] if existing else now
        conn.execute(
            "INSERT OR REPLACE INTO bi_saved_charts VALUES (?, ?, ?, ?, ?, ?)",
            (cid, title, ds_id, json.dumps(spec, ensure_ascii=False), created, now),
        )
    conn.close()
    return {"id": cid, "title": title, "dataset_id": ds_id, "spec": spec, "updated_at": now}


def delete_saved_chart(chart_id: str) -> dict[str, Any]:
    if chart_id.startswith("native-"):
        return {"ok": False, "message": "专题图表不可删除"}
    init_bi_schema()
    conn = get_rw_conn()
    with conn:
        deleted = conn.execute("DELETE FROM bi_saved_charts WHERE chart_id = ?", (chart_id,)).rowcount
        # Also remove references from custom boards
        boards = conn.execute("SELECT board_id, charts_json FROM user_custom_boards").fetchall()
        for b in boards:
            items = json.loads(b["charts_json"] or "[]")
            filtered = [it for it in items if it.get("chart_id") != chart_id]
            if len(filtered) != len(items):
                conn.execute(
                    "UPDATE user_custom_boards SET charts_json=?, updated_at=? WHERE board_id=?",
                    (json.dumps(filtered, ensure_ascii=False), _now_iso(), b["board_id"]),
                )
    conn.close()
    return {"ok": deleted > 0}


def list_boards() -> list[dict[str, Any]]:
    init_bi_schema()
    conn = get_ro_conn()
    try:
        charts_map = {
            r["chart_id"]: json.loads(r["spec_json"])
            for r in conn.execute("SELECT chart_id, spec_json FROM bi_saved_charts").fetchall()
        }
        rows = conn.execute("SELECT * FROM user_custom_boards ORDER BY created_at ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            raw_items = json.loads(d.pop("charts_json") or "[]")
            resolved_items = []
            for it in raw_items:
                cid = it.get("chart_id")
                if cid and cid in charts_map:
                    resolved_items.append({"chart_id": cid, "width": it.get("width", 1), "spec": charts_map[cid]})
                elif it.get("dataset") or it.get("binding"):
                    # Legacy inline spec compatibility
                    sp = it if it.get("binding") else {
                        "title": it.get("title", "图表"),
                        "binding": {
                            "dataset": it.get("dataset"),
                            "kind": it.get("chart_type", "bar"),
                            "x": it.get("x_field"),
                            "measures": it.get("y_fields", []),
                            "aggregation": it.get("agg", "sum"),
                            "match": {it["filter_field"]: it["filter_value"]} if it.get("filter_field") and it.get("filter_value") else {},
                            "top_n": it.get("top_n", 12),
                            "sort_dir": it.get("sort_dir", "desc"),
                        },
                    }
                    resolved_items.append({"chart_id": cid or f"inline-{len(resolved_items)}", "width": it.get("width", 1), "spec": sp})
            d["charts"] = resolved_items
            out.append(d)
        return out
    finally:
        conn.close()


def create_board(title: str, description: str = "", charts: Optional[list] = None) -> dict[str, Any]:
    init_bi_schema()
    bid = f"board-{uuid.uuid4().hex[:8]}"
    now = _now_iso()
    charts_list = charts if charts is not None else []
    conn = get_rw_conn()
    with conn:
        conn.execute(
            "INSERT INTO user_custom_boards VALUES (?, ?, ?, ?, ?, ?)",
            (bid, title.strip() or "未命名研究看板", description.strip(), json.dumps(charts_list, ensure_ascii=False), now, now),
        )
    conn.close()
    return next((b for b in list_boards() if b["board_id"] == bid), {"board_id": bid, "title": title, "charts": charts_list})


def update_board(
    board_id: str,
    title: Optional[str] = None,
    description: Optional[str] = None,
    charts: Optional[list] = None,
) -> dict[str, Any]:
    init_bi_schema()
    conn = get_rw_conn()
    cur = conn.execute("SELECT * FROM user_custom_boards WHERE board_id = ?", (board_id,)).fetchone()
    if not cur:
        # Allow auto-creating thematic addon boards like 'addon-global-funds'
        if board_id.startswith("addon-"):
            now = _now_iso()
            with conn:
                conn.execute(
                    "INSERT INTO user_custom_boards VALUES (?, ?, ?, ?, ?, ?)",
                    (board_id, title or board_id, description or "专题扩展图表", json.dumps(charts or [], ensure_ascii=False), now, now),
                )
            conn.close()
            return next((b for b in list_boards() if b["board_id"] == board_id), {})
        conn.close()
        raise KeyError("看板不存在")

    new_title = title.strip() if (title is not None and title.strip()) else cur["title"]
    new_desc = description.strip() if description is not None else cur["description"]
    if charts is not None:
        # Store compact {chart_id, width} items when chart_id is in bi_saved_charts
        clean_items = [{"chart_id": c["chart_id"], "width": c.get("width", 1)} if "chart_id" in c and len(c) <= 3 else c for c in charts]
    else:
        clean_items = json.loads(cur["charts_json"] or "[]")

    now = _now_iso()
    with conn:
        conn.execute(
            "UPDATE user_custom_boards SET title=?, description=?, charts_json=?, updated_at=? WHERE board_id=?",
            (new_title, new_desc, json.dumps(clean_items, ensure_ascii=False), now, board_id),
        )
    conn.close()
    return next((b for b in list_boards() if b["board_id"] == board_id), {})


def delete_board(board_id: str) -> dict[str, Any]:
    init_bi_schema()
    conn = get_rw_conn()
    with conn:
        deleted = conn.execute("DELETE FROM user_custom_boards WHERE board_id = ?", (board_id,)).rowcount
    conn.close()
    return {"ok": deleted > 0, "deleted": deleted}
