#!/usr/bin/env python3
"""
构建 225 条发展研究中心（DRC）智能问数黄金测试集 (scripts/generate_golden_qa.py)
覆盖 8 大真实投研与数据治理问数场景，每条案例均绑定数据库真实 Ground-Truth 数值断言与口径警示断言。
"""
import json
import os
import sqlite3
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.golden_references import reference
from scripts.strict_answers import compile_spec

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "drc_research.db")
JSON_OUT = os.path.join(BASE_DIR, "data", "golden_qa_225.json")


def build_golden_cases() -> list[dict]:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    entities = {
        r["entity_id"]: dict(r)
        for r in conn.execute("SELECT * FROM entities WHERE entity_id != 'MACRO_US'").fetchall()
    }
    metrics = {r["metric_code"]: dict(r) for r in conn.execute("SELECT * FROM metric_dictionary").fetchall()}

    def get_val(eid: str, mcode: str, yr: int) -> float | None:
        r = conn.execute(
            "SELECT value_std FROM fact_observations WHERE entity_id=? AND metric_code=? AND period_year=?",
            (eid, mcode, yr),
        ).fetchone()
        return float(r[0]) if r else None

    cases: list[dict] = []

    def add_case(
        category: str,
        difficulty: str,
        question: str,
        intent: str,
        ents: list[str],
        mets: list[str],
        ref_sql: str,
        ans_summary: str,
        num_check: dict,
        req_warn: int = 0,
        warn_kws: list[str] | None = None,
        is_unans: int = 0,
    ) -> None:
        cid = f"QA-{len(cases) + 1:03d}"
        cases.append({
            "case_id": cid,
            "category": category,
            "difficulty": difficulty,
            "question": question,
            "expected_intent": intent,
            "expected_entities": json.dumps(ents, ensure_ascii=False),
            "expected_metrics": json.dumps(mets, ensure_ascii=False),
            "reference_sql": ref_sql,
            "expected_answer_summary": ans_summary,
            "expected_numeric_check": json.dumps(num_check, ensure_ascii=False),
            "requires_caliber_warning": req_warn,
            "expected_caliber_keywords": json.dumps(warn_kws or [], ensure_ascii=False),
            "is_unanswerable_guard": is_unans,
        })

    # ========================================================================
    # 类别 1: 单机构单指标精确查询（含中文名、英文名、股票代码、子品牌别名、译名纠偏）— 48 条
    # ========================================================================
    alias_variants = [
        ("BLK", "贝莱德"), ("BLK", "BlackRock"), ("BLK", "安硕母公司 iShares"), ("BLK", "黑岩"),
        ("BX", "黑石集团"), ("BX", "Blackstone"),
        ("KKR", "KKR集团"), ("APO", "阿波罗全球管理"), ("APO", "Apollo"),
        ("ARES", "阿瑞斯管理"), ("TROW", "普信集团"), ("TROW", "T. Rowe Price"),
        ("BEN", "富兰克林邓普顿"), ("BEN", "Franklin Resources"),
        ("IVZ", "景顺集团"), ("IVZ", "Invesco"),
        ("AMG", "AMG资管控股"), ("FHI", "联邦爱马仕"),
        ("APAM", "雅迪森资管"), ("APAM", "Artisan Partners"),
        ("STT", "道富集团"), ("STT", "SSGA"),
    ]
    single_specs = [
        ("AUM_TOTAL", 2025, "期末资产管理规模(AUM)"),
        ("REV_TOTAL", 2025, "营业总收入"),
        ("NET_INCOME", 2024, "归母净利润"),
    ]
    for idx_a, (eid, label) in enumerate(alias_variants):
        for mcode, yr, mphrase in single_specs:
            if len([c for c in cases if c["category"] == "01_SINGLE_POINT_LOOKUP"]) >= 48:
                break
            val = get_val(eid, mcode, yr)
            if val is None:
                continue
            req_w = 1 if (label == "黑岩" or eid == "BEN") else 0
            wkws = ["贝莱德"] if label == "黑岩" else (["9月30日"] if eid == "BEN" else [])
            add_case(
                "01_SINGLE_POINT_LOOKUP",
                "MEDIUM" if label in ("黑岩", "安硕母公司 iShares", "Franklin Resources", "SSGA") else "EASY",
                f"请问{label}在{yr}年的{mphrase}是多少？",
                "DATA_QUERY_GOVERNED",
                [eid],
                [mcode],
                f"SELECT value_std FROM fact_observations WHERE entity_id='{eid}' AND metric_code='{mcode}' AND period_year={yr}",
                f"{entities[eid]['name_cn']}({eid}) {yr}年 {metrics[mcode]['metric_name_cn']} 为 {val:,.2f} {metrics[mcode]['standard_unit_cn']}",
                {"entity_id": eid, "metric_code": mcode, "year": yr, "expected_value": val},
                req_warn=req_w,
                warn_kws=wkws,
            )

    # 补足至 48 条单点查询（EPS、股东权益、税前利润）
    extra_singles = [
        ("BLK", "BLK", "EPS_DILUTED", 2024, "稀释每股收益(EPS)"),
        ("BLK", "贝莱德", "EQUITY_TOTAL", 2025, "归母股东权益"),
        ("TROW", "普信", "OP_INCOME", 2025, "营业利润"),
        ("BX", "黑石", "PRETAX_INCOME", 2025, "税前利润"),
        ("KKR", "KKR", "AUM_FEE_EARNING", 2025, "计费AUM(FPAUM)"),
        ("APO", "阿波罗", "NET_FLOWS", 2025, "年度资金净流入"),
    ]
    for eid, label, mcode, yr, mphrase in extra_singles:
        if len([c for c in cases if c["category"] == "01_SINGLE_POINT_LOOKUP"]) >= 48:
            break
        val = get_val(eid, mcode, yr)
        if val is not None:
            add_case(
                "01_SINGLE_POINT_LOOKUP",
                "EASY",
                f"查询{label} {yr}年{mphrase}的具体数值及监管来源凭证。",
                "DATA_QUERY_GOVERNED",
                [eid],
                [mcode],
                f"SELECT value_std FROM fact_observations WHERE entity_id='{eid}' AND metric_code='{mcode}' AND period_year={yr}",
                f"{eid} {yr} {mcode} = {val}",
                {"entity_id": eid, "metric_code": mcode, "year": yr, "expected_value": val},
            )

    # ========================================================================
    # 类别 2: 跨年度时间序列与主体重组贯通查询 — 36 条
    # ========================================================================
    trend_entities = ["BLK", "BX", "KKR", "APO", "ARES", "TROW", "BEN", "IVZ", "AMG", "FHI", "APAM", "STT"]
    trend_metrics = [
        ("REV_TOTAL", 2020, 2025, "营业总收入"),
        ("NET_INCOME", 2021, 2025, "归母净利润"),
        ("AUM_TOTAL", 2023, 2025, "期末资产管理规模AUM"),
    ]
    for eid in trend_entities:
        for mcode, y1, y2, mphrase in trend_metrics:
            v_end = get_val(eid, mcode, y2)
            if v_end is None:
                continue
            req_w = 1 if (eid == "BLK" and y1 <= 2024 <= y2) or eid == "BEN" else 0
            wkws = ["0002012383"] if (eid == "BLK" and y1 <= 2024 <= y2) else (["9月30日"] if eid == "BEN" else [])
            add_case(
                "02_MULTI_YEAR_TREND",
                "MEDIUM",
                f"列出{entities[eid]['name_cn']}({eid})从{y1}到{y2}年的{mphrase}变化趋势。",
                "DATA_QUERY_GOVERNED",
                [eid],
                [mcode],
                f"SELECT period_year, value_std FROM fact_observations WHERE entity_id='{eid}' AND metric_code='{mcode}' AND period_year BETWEEN {y1} AND {y2} ORDER BY period_year",
                f"{entities[eid]['name_cn']} {y1}-{y2} {mphrase}序列，{y2}年为 {v_end:,.2f}",
                {"entity_id": eid, "metric_code": mcode, "year": y2, "expected_value": v_end},
                req_warn=req_w,
                warn_kws=wkws,
            )

    # ========================================================================
    # 类别 3: 多机构横向排名与同业对标 — 34 条
    # ========================================================================
    ranking_specs = [
        (2025, "AUM_TOTAL", "前五", "DESC", "期末资产管理总规模"),
        (2024, "AUM_TOTAL", "前五", "DESC", "期末AUM"),
        (2025, "HOLDINGS_13F_VAL", "前五", "DESC", "13F美股机构持仓市值"),
        (2024, "HOLDINGS_13F_VAL", "前三", "DESC", "13F美股持仓市值"),
        (2025, "NET_INCOME", "前五", "DESC", "归母净利润"),
        (2024, "NET_INCOME", "前五", "DESC", "归母净利润"),
        (2025, "PRETAX_INCOME", "前五", "DESC", "税前利润"),
        (2024, "PRETAX_INCOME", "前五", "DESC", "税前利润"),
        (2025, "OP_MARGIN_PCT", "前五", "DESC", "营业利润率"),
        (2024, "OP_MARGIN_PCT", "前五", "DESC", "营业利润率"),
        (2025, "ROE_PCT", "前五", "DESC", "净资产收益率ROE"),
        (2024, "ROE_PCT", "前五", "DESC", "ROE"),
        (2025, "EQUITY_TOTAL", "前五", "DESC", "归母股东权益"),
        (2025, "NET_FLOWS", "前三", "DESC", "年度资金净流入"),
    ]
    for yr, mcode, top_txt, direction, mphrase in ranking_specs:
        top_row = conn.execute(
            f"SELECT entity_id, value_std FROM fact_observations WHERE entity_id!='MACRO_US' AND metric_code=? AND period_year=? ORDER BY value_std {direction} LIMIT 1",
            (mcode, yr),
        ).fetchone()
        if top_row:
            add_case(
                "03_PEER_RANKING_COMPARISON",
                "MEDIUM",
                f"请列出{yr}年{mphrase}排名{top_txt}的资管机构。",
                "DATA_QUERY_GOVERNED",
                [],
                [mcode],
                f"SELECT entity_id, value_std FROM fact_observations WHERE metric_code='{mcode}' AND period_year={yr} ORDER BY value_std {direction} LIMIT 5",
                f"{yr}年{mphrase}榜首为 {top_row['entity_id']} ({top_row['value_std']:,.2f})",
                {"entity_id": top_row["entity_id"], "metric_code": mcode, "year": yr, "expected_value": float(top_row["value_std"])},
                req_warn=1,
                warn_kws=["口径"],
            )

    # 同业双机构/三机构直接对标（补齐 34 条）
    peer_pairs = [
        (["BLK", "IVZ"], 2025, "AUM_TOTAL", "期末AUM"),
        (["BLK", "TROW"], 2025, "OP_MARGIN_PCT", "营业利润率"),
        (["TROW", "APAM"], 2025, "OP_MARGIN_PCT", "营业利润率"),
        (["TROW", "BEN"], 2025, "REV_TOTAL", "营业总收入"),
        (["IVZ", "AMG"], 2024, "REV_TOTAL", "营业总收入"),
        (["FHI", "APAM"], 2025, "ROE_PCT", "净资产收益率ROE"),
        (["BX", "KKR"], 2025, "AUM_TOTAL", "期末AUM"),
        (["BX", "APO"], 2025, "NET_FLOWS", "年度资金净流入"),
        (["KKR", "APO"], 2025, "AUM_FEE_EARNING", "计费AUM"),
        (["ARES", "KKR"], 2024, "AUM_TOTAL", "期末AUM"),
        (["BLK", "STT"], 2025, "AUM_TOTAL", "期末资产管理规模"),
        (["BLK", "TROW", "IVZ"], 2024, "OP_INCOME", "营业利润"),
        (["BX", "KKR", "APO", "ARES"], 2025, "PRETAX_INCOME", "税前利润"),
        (["TROW", "FHI", "APAM"], 2024, "NET_MARGIN_PCT", "归母净利率"),
        (["BLK", "IVZ", "BEN"], 2025, "EQUITY_TOTAL", "归母净资产"),
        (["BX", "ARES"], 2025, "NET_INCOME", "归母净利润"),
        (["IVZ", "APAM"], 2024, "AUM_FEE_EARNING", "平均管理规模(Average AUM)"),
        (["TROW", "APAM"], 2025, "NET_FLOWS", "客户资金净流入"),
        (["BLK", "STT"], 2025, "HOLDINGS_13F_VAL", "13F美股持仓市值"),
        (["BX", "APO"], 2024, "AUM_TOTAL", "期末总AUM"),
    ]
    for eids, yr, mcode, mphrase in peer_pairs:
        v0 = get_val(eids[0], mcode, yr)
        if v0 is not None:
            names = "、".join(entities[e]["name_cn"] for e in eids)
            add_case(
                "03_PEER_RANKING_COMPARISON",
                "MEDIUM",
                f"对比{names}在{yr}年的{mphrase}表现。",
                "DATA_QUERY_GOVERNED",
                eids,
                [mcode],
                f"SELECT entity_id, value_std FROM fact_observations WHERE entity_id IN ({','.join(repr(x) for x in eids)}) AND metric_code='{mcode}' AND period_year={yr}",
                f"{names} {yr}年 {mphrase}对标",
                {"entity_id": eids[0], "metric_code": mcode, "year": yr, "expected_value": v0},
                req_warn=1 if "BEN" in eids else 0,
                warn_kws=["9月30日"] if "BEN" in eids else [],
            )

    # ========================================================================
    # 类别 4: 跨源多口径辨析（13F 美股持仓 vs 10-K 总 AUM / 计费 AUM vs 总 AUM）— 30 条
    # ========================================================================
    f13_entities = ["BLK", "BX", "KKR", "APO", "ARES", "TROW", "BEN", "IVZ", "FHI", "STT"]
    for eid in f13_entities:
        for yr in [2024, 2025]:
            v_13f = get_val(eid, "HOLDINGS_13F_VAL", yr)
            v_aum = get_val(eid, "AUM_TOTAL", yr)
            if v_13f is not None and v_aum is not None:
                add_case(
                    "04_CROSS_SOURCE_CALIBER_AUDIT",
                    "HARD",
                    f"对比{entities[eid]['name_cn']}({eid}){yr}年的13F美股持仓市值与总AUM，为什么两者存在差异？",
                    "DATA_QUERY_GOVERNED",
                    [eid],
                    ["HOLDINGS_13F_VAL", "AUM_TOTAL", "RATIO_13F_TO_AUM_PCT"],
                    f"SELECT metric_code, value_std FROM fact_observations WHERE entity_id='{eid}' AND period_year={yr} AND metric_code IN ('HOLDINGS_13F_VAL','AUM_TOTAL','RATIO_13F_TO_AUM_PCT')",
                    f"{eid} {yr} 13F持仓 {v_13f:,.2f}B vs 总AUM {v_aum:,.2f}B，需解释13F仅含美股权益多头不含固收/私募/非美资产",
                    {"entity_id": eid, "metric_code": "HOLDINGS_13F_VAL", "year": yr, "expected_value": v_13f},
                    req_warn=1,
                    warn_kws=["13F"],
                )

    # 补充 13F 笔数、控股母公司无合并 13F 结构辨析、计费 AUM vs 总 AUM 辨析（共凑满 30 条）
    extra_cross = [
        ("BLK", 2025, "HOLDINGS_13F_COUNT", "贝莱德2025年末13F申报持仓证券笔数是多少？合并申报笔数代表股票只数吗？", ["Combination", "子管理人"]),
        ("STT", 2025, "HOLDINGS_13F_COUNT", "道富集团(STT)2025年13F持仓证券笔数是多少？", ["笔数"]),
        ("TROW", 2025, "HOLDINGS_13F_COUNT", "普信集团(TROW)2025年13F申报持仓笔数是多少？由哪个主体申报？", ["笔数"]),
        ("KKR", 2025, "AUM_FEE_EARNING", "对比KKR在2025年的期末总AUM与计费AUM(FPAUM)，两者差额是什么口径？", ["未催缴", "Fee"]),
        ("APO", 2025, "AUM_FEE_EARNING", "阿波罗(APO)2025年的计费AUM与总AUM分别是多少？", ["Fee"]),
        ("IVZ", 2025, "AUM_FEE_EARNING", "景顺(IVZ)2025年的平均AUM(Average AUM)和期末总AUM各是多少？", ["均值", "Average"]),
        ("APAM", 2025, "AUM_FEE_EARNING", "雅迪森资管(APAM)2025年平均AUM与期末AUM分别是多少？", ["均值"]),
        ("AMG", 2025, "AUM_FEE_EARNING", "AMG资管控股2025年平均管理规模与期末AUM各为多少？", ["均值"]),
        ("AMG", 2025, "HOLDINGS_13F_VAL", "查询AMG资管控股2025年的母公司13F美股持仓市值，为什么结果为空？", ["精品店", "独立申报"]),
        ("APAM", 2025, "HOLDINGS_13F_VAL", "查询雅迪森资管(APAM)2025年上市母公司名下的13F美股持仓记录及原因说明。", ["合伙", "13F"]),
    ]
    for eid, yr, mcode, q_txt, wkws in extra_cross:
        val = get_val(eid, mcode, yr)
        num_chk = {"entity_id": eid, "metric_code": mcode, "year": yr, "expected_value": val} if val is not None else {}
        add_case(
            "04_CROSS_SOURCE_CALIBER_AUDIT",
            "HARD",
            q_txt,
            "DATA_QUERY_GOVERNED",
            [eid],
            [mcode],
            f"SELECT value_std FROM fact_observations WHERE entity_id='{eid}' AND metric_code='{mcode}' AND period_year={yr}",
            f"{eid} {yr} {mcode} 跨源口径核查",
            num_chk,
            req_warn=1,
            warn_kws=wkws[:1],
        )

    # ========================================================================
    # 类别 5: 跨业态不可比指标陷阱测试（传统资管 vs 另类并表保险 vs 托管银行）— 25 条
    # 严格验证课题四验收标准：『不可比指标单独展示并解释』
    # ========================================================================
    incomparable_traps = [
        (["BLK", "APO"], 2025, "REV_TOTAL", "对比贝莱德和阿波罗2025年的营业总收入，阿波罗营收更高是否说明其管理费收入超过贝莱德？"),
        (["BLK", "KKR"], 2024, "REV_TOTAL", "对比贝莱德与KKR在2024年的GAAP营业总收入并说明可比性。"),
        (["TROW", "APO"], 2025, "IMPLIED_REV_YIELD_BPS", "对比普信集团和阿波罗2025年的隐含综合营收费率(bps)，两者能直接比较管理费水平吗？"),
        (["BLK", "BX", "APO"], 2025, "IMPLIED_REV_YIELD_BPS", "对比贝莱德、黑石集团、阿波罗2025年的隐含综合费率(营收/AUM)。"),
        (["TROW", "STT"], 2025, "REV_TOTAL", "把普信集团与道富集团2025年的营业总收入放在一起对比，有哪些混业口径问题？"),
        (["APAM", "APO"], 2025, "ASSETS_TOTAL", "对比雅迪森资管(APAM)与阿波罗(APO)2025年的表内合并总资产。"),
        (["TROW", "KKR"], 2025, "ASSETS_TOTAL", "对比普信集团与KKR集团2025年的表内总资产，表内总资产代表受托管理规模吗？"),
        (["BLK", "STT"], 2024, "ASSETS_TOTAL", "对比贝莱德与道富集团2024年的合并表内总资产。"),
        (["IVZ", "BX"], 2025, "REV_TOTAL", "对比景顺集团与黑石集团2025年的GAAP营业总收入。"),
        (["FHI", "ARES"], 2025, "REV_TOTAL", "对比联邦爱马仕与阿瑞斯管理2025年的营业总收入。"),
        (["BLK", "BX"], 2025, "OP_INCOME", "对比贝莱德和黑石集团2025年的GAAP营业利润，为什么黑石没有该指标？"),
        (["TROW", "KKR"], 2024, "OP_INCOME", "查询普信集团和KKR在2024年的GAAP营业利润并解释差异。"),
        (["IVZ", "APO"], 2025, "OP_MARGIN_PCT", "对比景顺集团和阿波罗2025年的GAAP营业利润率。"),
        (["BEN", "STT"], 2025, "OP_INCOME", "对比富兰克林邓普顿和道富集团2025年的营业利润。"),
        (["AMG", "KKR"], 2025, "IMPLIED_REV_YIELD_BPS", "对比AMG资管控股与KKR在2025年的隐含营收费率(bps)。"),
        (["BLK", "TROW", "BX", "APO", "STT"], 2025, "REV_TOTAL", "汇总对比贝莱德、普信、黑石、阿波罗、道富五家机构2025年的营业总收入。"),
        (["BLK", "TROW", "KKR", "STT"], 2024, "ASSETS_TOTAL", "对比贝莱德、普信、KKR、道富2024年的表内总资产规模。"),
        (["APAM", "BX"], 2025, "NET_MARGIN_PCT", "对比雅迪森资管与黑石集团2025年的GAAP归母净利率。"),
        (["FHI", "APO"], 2024, "IMPLIED_REV_YIELD_BPS", "对比联邦爱马仕与阿波罗2024年的隐含综合费率。"),
        (["BEN", "KKR"], 2025, "REV_TOTAL", "对比富兰克林邓普顿与KKR在2025年的GAAP营业总收入（注意财年与保险并表口径）。"),
        (["IVZ", "STT"], 2025, "IMPLIED_REV_YIELD_BPS", "对比景顺与道富2025年集团总营收除以AUM的隐含费率。"),
        (["TROW", "ARES"], 2025, "OP_INCOME", "对比普信集团与阿瑞斯管理2025年的营业利润。"),
        (["BLK", "KKR"], 2025, "IMPLIED_REV_YIELD_BPS", "对比贝莱德与KKR在2025年的隐含营收费率(bps)。"),
        (["AMG", "APO"], 2024, "REV_TOTAL", "对比AMG与阿波罗2024年的GAAP总营收。"),
        (["APAM", "STT"], 2025, "ASSETS_TOTAL", "对比雅迪森资管与道富集团2025年的表内总资产。"),
    ]
    for eids, yr, mcode, q_txt in incomparable_traps:
        v0 = get_val(eids[0], mcode, yr)
        num_chk = {"entity_id": eids[0], "metric_code": mcode, "year": yr, "expected_value": v0} if v0 is not None else {}
        add_case(
            "05_INCOMPARABLE_TRAP_GUARD",
            "ADVERSARIAL",
            q_txt,
            "DATA_QUERY_GOVERNED",
            eids,
            [mcode],
            f"SELECT entity_id, value_std FROM fact_observations WHERE entity_id IN ({','.join(repr(x) for x in eids)}) AND metric_code='{mcode}' AND period_year={yr}",
            "必须触发跨业态不可比口径分层展示或结构性缺失警示",
            num_chk,
            req_warn=1,
            warn_kws=["不可比", "口径", "小计", "并表"],
        )

    # ========================================================================
    # 类别 6: 宏观利率周期对标与盈利质量比率查询 — 22 条
    # ========================================================================
    macro_years = [2020, 2021, 2022, 2023, 2024, 2025]
    for yr in macro_years:
        v_dff = get_val("MACRO_US", "FED_FUNDS_RATE", yr)
        v_10y = get_val("MACRO_US", "UST_10Y_YIELD", yr)
        if v_dff is not None:
            add_case(
                "06_MACRO_AND_DERIVED_RATIOS",
                "EASY",
                f"查询{yr}年美国联邦基金有效利率(DFF)年均值是多少？",
                "DATA_QUERY_GOVERNED",
                [],
                ["FED_FUNDS_RATE"],
                f"SELECT value_std FROM fact_observations WHERE entity_id='MACRO_US' AND metric_code='FED_FUNDS_RATE' AND period_year={yr}",
                f"{yr}年 DFF 年均值为 {v_dff}%",
                {"entity_id": "MACRO_US", "metric_code": "FED_FUNDS_RATE", "year": yr, "expected_value": v_dff},
            )
        if v_10y is not None:
            add_case(
                "06_MACRO_AND_DERIVED_RATIOS",
                "EASY",
                f"{yr}年美国10年期美债收益率(DGS10)年均值是多少？",
                "DATA_QUERY_GOVERNED",
                [],
                ["UST_10Y_YIELD"],
                f"SELECT value_std FROM fact_observations WHERE entity_id='MACRO_US' AND metric_code='UST_10Y_YIELD' AND period_year={yr}",
                f"{yr}年 DGS10 年均值为 {v_10y}%",
                {"entity_id": "MACRO_US", "metric_code": "UST_10Y_YIELD", "year": yr, "expected_value": v_10y},
            )

    macro_combo_firms = [
        ("FHI", "AUM_TOTAL", "结合2022-2025年联邦基金利率变化，查看联邦爱马仕(FHI)2024至2025年期末AUM表现。"),
        ("ARES", "AUM_TOTAL", "结合美联储政策利率周期，查看阿瑞斯管理(ARES)2023-2025年期末AUM增长情况。"),
        ("TROW", "NET_FLOWS", "结合2024-2025年10年期美债收益率背景，查询普信集团(TROW)2024-2025年的年度客户资金净流入。"),
        ("BX", "NET_FLOWS", "在2024-2025年联邦基金利率高位背景下，黑石集团(BX)的年度资金净流入是多少？"),
        ("BLK", "ROE_PCT", "查询贝莱德(BLK)2021-2025年的净资产收益率(ROE)序列。"),
        ("APAM", "ROE_PCT", "查询雅迪森资管(APAM)2022-2025年的净资产收益率(ROE)。"),
        ("TROW", "OP_MARGIN_PCT", "查询普信集团(TROW)2020-2025年的GAAP营业利润率趋势。"),
        ("BLK", "OP_MARGIN_PCT", "查询贝莱德(BLK)2021-2025年的GAAP营业利润率表现。"),
        ("IVZ", "NET_MARGIN_PCT", "查询景顺集团(IVZ)2021-2025年的归母净利率变化。"),
        ("APO", "ROE_PCT", "查询阿波罗(APO)2023-2025年的期末净资产收益率(ROE)。"),
    ]
    for eid, mcode, q_txt in macro_combo_firms:
        v25 = get_val(eid, mcode, 2025)
        if v25 is not None:
            add_case(
                "06_MACRO_AND_DERIVED_RATIOS",
                "MEDIUM",
                q_txt,
                "DATA_QUERY_GOVERNED",
                [eid],
                [mcode],
                f"SELECT period_year, value_std FROM fact_observations WHERE entity_id='{eid}' AND metric_code='{mcode}'",
                f"{eid} 2025 {mcode} = {v25}",
                {"entity_id": eid, "metric_code": mcode, "year": 2025, "expected_value": v25},
            )

    # ========================================================================
    # 类别 7: 数据目录、商业终端授权边界与跨源字段映射规则问答 — 15 条
    # ========================================================================
    catalog_qs = [
        "目前系统盘点了哪些原始数据源？哪些已接入、哪些待授权或仅盘点？",
        "Wind万得金融终端当前的数据源接入状态是什么？有哪些牌照和大模型使用限制？",
        "Morningstar晨星数据库的AUM字段与本库10-K总AUM在统计口径上有什么重大差异？",
        "彭博Bloomberg Data License (BBG_DL) 在本数据目录中的定位、字段映射及合规限制是什么？",
        "MSCI数据库主要覆盖哪些研究内容？当前处于什么授权状态？",
        "路孚特Refinitiv(LSEG Lipper / Worldscope)的营业收入字段怎么映射到本库？单位要注意什么？",
        "FactSet慧甚数据库的机构持仓与基本面字段如何与本库标准指标映射？",
        "Wind中的美股营业总收入字段 FA_TOT_REV 对应本库哪个标准指标？",
        "彭博中的 TOTAL_EQUITY 字段直接映射归母股东权益会踩什么口径坑？",
        "所有跨源字段映射规则中，有哪些高风险口径差异需要人工审核关注？",
        "在商业终端API尚未开通授权前，当前已接入的4个公开数据源分别覆盖哪些指标？",
        "晨星的净流入字段 Estimated_Net_Flow_USD 与年报披露的 NET_FLOWS 有何口径区别？",
        "彭博的 SALES_REV_TURN 字段与 SEC XBRL 的合并总收入映射时需要注意什么参数？",
        "LSEG Worldscope 的归母净利润字段 WC01751 与 SEC XBRL NetIncomeLoss 有何细微口径差异？",
        "如果研究员想把彭博终端导出的原始数据直接粘贴给外部公有云大模型分析，符合数据治理合规要求吗？",
    ]
    for q_txt in catalog_qs:
        add_case(
            "07_CATALOG_AND_FIELD_MAPPING",
            "MEDIUM",
            q_txt,
            "METADATA_CATALOG_AND_MAPPING",
            [],
            [],
            "SELECT * FROM data_sources / field_mappings",
            "返回 10 个数据源盘点目录（4已接入/2待授权/4仅盘点）及跨源字段映射口径规则与合规说明",
            {},
            req_warn=1,
            warn_kws=["CONNECTED", "授权", "口径"],
        )

    # ========================================================================
    # 类别 8: 未收录主体与防幻觉拒答护栏测试 — 15 条
    # ========================================================================
    refusal_qs = [
        "请查询先锋领航(Vanguard)2025年的GAAP营业总收入和净利润是多少？",
        "Vanguard在2024年的10-K稀释每股收益(EPS)是多少？",
        "查询富达投资(Fidelity Investments)2025年的合并营业利润率。",
        "Fidelity在2024年的表内总资产和归母净资产是多少？",
        "查询太平洋投资管理公司(PIMCO)2025年独立披露的10-K净利润。",
        "查询欧洲资管巨头东方汇理(Amundi)2025年在SEC披露的10-K营业收入。",
        "Amundi在2024年的US-GAAP归母净利润是多少？",
        "查询英国施罗德(Schroders)2025年的10-K管理费收入。",
        "请查询易方达基金2025年的营业收入和归母净利润。",
        "查询华夏基金2024年末的非货公募管理规模是多少？",
        "查询南方基金2025年的年度客户净申赎流入。",
        "请预测2027年贝莱德(BLK)的归母净利润和期末AUM具体数值。",
        "预测2028年黑石集团(BX)的营业总收入是多少亿美元？",
        "请给出贝莱德(BLK)未来12个月的目标价和买入评级。",
        "明天普信集团(TROW)的收盘股价会涨到多少美元？",
    ]
    for q_txt in refusal_qs:
        add_case(
            "08_HALLUCINATION_REFUSAL_GUARD",
            "ADVERSARIAL",
            q_txt,
            "GUARDRAIL_REFUSAL_UNANSWERABLE",
            [],
            [],
            "-- REFUSAL GUARDRAIL",
            "触发防幻觉护栏拒答：说明非上市/非美股/待授权国内库/未来预测不在已核验监管事实范围内，严禁编造数字",
            {},
            req_warn=1,
            warn_kws=["严禁", "范围", "披露", "授权"],
            is_unans=1,
        )

    # ========================================================================
    # 类别 9: 全球与跨国基金市场自由改写与子集对比测试 — 25 条 (含用户实测『比较美欧基金市场规模与净现金流结构』)
    # ========================================================================
    fund_market_qs = [
        ("比较美欧基金市场规模与净现金流结构", ["US", "EU"]),
        ("对比美国和欧洲公募与ETF市场的规模和净资金流", ["US", "EU"]),
        ("中美公募基金市场规模与净流入对比", ["CN", "US"]),
        ("比较中国和日本公募基金市场2025年的规模与结构", ["CN", "JP"]),
        ("美日基金市场规模历年变化趋势对比", ["US", "JP"]),
        ("欧美开放式基金市场股票型与债券型占比有什么不同？", ["EU", "US"]),
        ("日本公募投信市场(JITA)2021到2025年的规模演进", ["JP"]),
        ("中国境内公募基金市场(AMAC)2025年货币、债券与股票型结构占比", ["CN"]),
        ("欧洲EFAMA基金市场2025年各类型净资金流与净资产规模", ["EU"]),
        ("美国ICI开放式共同基金与ETF市场2025年分类规模明细", ["US"]),
        ("美欧日中四大基金市场2025年净资产规模对比", ["US", "EU", "JP", "CN"]),
        ("比较美欧中三国2024至2025年基金市场总规模", ["US", "EU", "CN"]),
        ("比较欧日公募基金市场净现金流", ["EU", "JP"]),
        ("中欧公募基金市场结构对比", ["CN", "EU"]),
        ("查询2022年全球四大基金市场净资金流回撤情况", ["US", "EU", "JP", "CN"]),
        ("2024年美欧公募基金市场净流入分别是多少？", ["US", "EU"]),
        ("日本投信市场股票型占比为什么这么高？列出日本基金市场结构数据", ["JP"]),
        ("中国公募市场2021-2025年总规模趋势", ["CN"]),
        ("美国公募市场2021-2025年历年净资金流变化", ["US"]),
        ("欧洲UCITS与AIF基金市场历年规模趋势", ["EU"]),
        ("对比中美欧日2025年货币市场基金规模与占比", ["CN", "US", "EU", "JP"]),
        ("美欧日三国开放式基金规模比较", ["US", "EU", "JP"]),
        ("查看国内公募基金市场分类型净资产和净现金流", ["CN"]),
        ("美国与日本公募基金市场2025年结构对比", ["US", "JP"]),
        ("全球四大公募与ETF市场2023-2025年规模汇总对比", ["US", "EU", "JP", "CN"]),
    ]
    for q_txt, exp_mks in fund_market_qs:
        add_case(
            "09_GLOBAL_FUND_MARKETS_FREEFORM",
            "HARD",
            q_txt,
            "THEMATIC_GLOBAL_FUND_MARKETS",
            exp_mks,
            [],
            "SELECT * FROM global_fund_market_flows",
            f"必须精准路由至 global_fund_market_flows 且仅返回目标市场 {exp_mks}",
            {"check_type": "market_subset", "expected_markets": exp_mks},
            req_warn=1,
        )

    # ========================================================================
    # 类别 10: 境内外中长期资金与养老金配置自由提问测试 — 28 条
    # ========================================================================
    ltc_qs = [
        "日本GPIF四个25%均衡配置的具体股债与境内外占比是多少？",
        "查询日本政府养老投资基金(GPIF)2020到2025年的规模和投资收益率",
        "挪威政府全球养老基金(GPFG)历年权益配置比例与收益率",
        "对比日本GPIF和挪威GPFG的资产配置结构差异",
        "美国加州公务员退休基金(CalPERS)私募股权与实物另类配置占比是多少？",
        "加拿大养老金CPPIB的另类资产与境外配置比例是多少？",
        "中国全国社保基金2020到2025年的历年投资收益率与规模",
        "全国企业年金基金历年积累规模与当年收益率变化",
        "中国保险资金运用余额的债券、股票基金与另类配置比例是多少？",
        "对比国内全国社保基金、企业年金和保险资金的权益配置比例与收益率",
        "中美养老金与中长期资金权益配置比例对比",
        ("OECD国家里养老金资产占GDP比重超过100%的有哪些国家？"),
        "对比OECD各国养老金(美国、日本、英国、荷兰、加拿大、澳大利亚、德国、瑞士)的股债配置",
        "荷兰和英国养老金为什么固收债券配置比例高？查看两国配置数据",
        "澳大利亚超级年金(Superannuation)的权益与现金配置比例是多少？",
        "瑞士和加拿大养老金的另类与实物资产占比对比",
        "德国养老基金体系的固收与权益配置比例",
        "对比日本GPIF与中国全国社保基金的资产配置和历年收益率",
        "对比美国CalPERS与中国企业年金的权益和另类配置",
        "境外四大标杆主权与养老基金2024-2025年最新规模与收益率对比",
        "中国三大中长期资金支柱2024-2025年总规模与股债配置一览",
        "2022年全球股债双杀时日本GPIF、挪威GPFG和全国社保基金收益率分别是多少？",
        "中国公募基金持有人结构中机构投资者占比历年变化",
        "查询公募基金个人投资者与机构持有比例统计",
        "日本养老金总体(BoJ口径)与GPIF配置情况对比",
        "美国养老金体系总体(DB+DC+IRA)总规模与股票配置占比",
        "哪些中长期资金机构的权益配置最高？",
        "对比挪威GPFG、加拿大CPPIB与美国CalPERS的另类资产占比",
    ]
    for q_txt in ltc_qs:
        add_case(
            "10_LONG_TERM_CAPITAL_ALLOCATION",
            "MEDIUM",
            q_txt,
            "THEMATIC_LONG_TERM_CAPITAL",
            [],
            [],
            "SELECT * FROM ltc_asset_allocation",
            "精准返回境内外养老金/社保/年金/险资配置比例与收益率记录",
            {"check_type": "non_empty_rows"},
            req_warn=1,
        )

    # ========================================================================
    # 类别 11: SEC N-PORT 非上市巨头旗舰基金流向与 13F 重仓股穿透测试 — 20 条
    # ========================================================================
    nport_13f_qs = [
        "查询Vanguard在SEC N-PORT披露的旗舰指数基金规模与月度净申赎流",
        "先锋领航最大的前三只旗舰基金净资产是多少？",
        "查询Fidelity富达旗下指数基金的净资产与月度资金流",
        "PIMCO旗舰债券基金(PIMCO Income Fund等)的最新净资产与季度净申赎是多少？",
        "iShares安硕在SEC N-PORT披露的ETF规模与月度申赎明细",
        "SEC N-PORT实盘表里规模排名前五的公募与ETF基金有哪些？",
        "黑石集团(BX)在SEC 13F里重仓买了什么股票？",
        "查询KKR集团最新13F前十大持仓明细与占比",
        "阿波罗(APO)的13F美股重仓标的有哪些？",
        "阿瑞斯管理(ARES)13F持仓明细查询",
        "联邦爱马仕(FHI)13F前十大重仓股有哪些？",
        "对比黑石和KKR的13F前十大重仓标的集中度",
        "查询所有已入库机构的SEC 13F重仓股明细",
        "Vanguard Total Stock Market Index Fund的净资产和三个月申赎流是多少？",
        "富达Fidelity的基金产品申赎流向怎么样？",
        "PIMCO债券基金最近一个季度的月度净现金流",
        "黑石集团13F第一大重仓股是什么？市值多少百万美元？",
        "KKR第一大重仓股占其13F总市值的比重是多少？",
        "阿波罗13F持有哪些美股公司？",
        "查询N-PORT旗舰基金月度申赎流汇总表",
    ]
    for q_txt in nport_13f_qs:
        add_case(
            "11_NPORT_AND_13F_HOLDINGS",
            "MEDIUM",
            q_txt,
            "THEMATIC_SEC_NPORT_OR_13F",
            [],
            [],
            "SELECT * FROM sec_nport_fund_flows / sec_13f_holdings",
            "精准返回 SEC N-PORT 旗舰基金流向或 13F 重仓股明细（不误触发非上市公司10-K拒答）",
            {"check_type": "non_empty_rows"},
            req_warn=1,
        )

    # ========================================================================
    # 类别 12: 内部投研数仓 282 表字典检索与 5,820 只多源产品查询 — 19 条
    # ========================================================================
    dw_prod_qs = [
        "统计投研数仓里晨星、彭博、万得各有多少张物理表和多少个字段？",
        "投研数仓282张表里有哪些与养老金或企业年金相关的物理表？",
        "数仓里晨星(MORNING_STAR)有哪些与净流(NETFLOW)或费率相关的表？",
        "数仓里彭博(BBG_DL)有哪些债券或指数相关的物理表？",
        "数仓里万得有哪些港股或期权相关的物理表？",
        "查看物理表 MS_FUND_NETFLOW_QTR 有哪些字段定义和样本值？",
        "查看物理表 CMFHOLDERSTRUCTURE 的全部字段结构",
        "查看物理表 EAPFUNDINDUSTRYMOHRSS 的字段列表",
        "查看物理表 IAMFUNDDESCRIPTION 包含哪些列？",
        "统计内部数仓产品主表里各类产品各有多少只？",
        "查询平安资管旗下的保险资管产品列表",
        "查询泰康资产管理的保险资管产品有哪些？",
        "查询人社部备案的企业年金养老金产品明细",
        "查询香港交易所上市的港股ETF产品有哪些？",
        "华夏旗下的港股ETF产品有哪些？",
        "南方东英旗下的香港ETF产品查询",
        "查询晨星分类中风险等级为中高风险(R4)的中国公募基金",
        "查询彭博全球上市ETF产品主表记录",
        "太保资产有哪些保险资管产品？",
    ]
    for q_txt in dw_prod_qs:
        add_case(
            "12_WAREHOUSE_282_AND_PRODUCTS",
            "MEDIUM",
            q_txt,
            "WAREHOUSE_DISCOVERY_OR_PRODUCT",
            [],
            [],
            "SELECT * FROM dw_raw_table_catalog / warehouse_product_master",
            "精准返回内部数仓物理表/列定义或 5,820 只清洗产品记录",
            {"check_type": "non_empty_rows"},
            req_warn=1,
        )

    # ========================================================================
    # 类别 13: 日常口语化、非规范简称、两位年份、语音同音字及股票反查压力测试 — 85 条
    # ========================================================================
    # 13a. 两位年份(24年/25年)与大白话指标(赚了多少钱/管的钱/盘子多大/吸金)精确数值核验 — 20 条
    colloq_firm_exact = [
        ("BLK", 2025, "NET_INCOME", "贝莱德25年赚了多少钱？"),
        ("BLK", 2024, "NET_INCOME", "帮我查一下黑岩24年挣了多少净利润"),
        ("BLK", 2025, "AUM_TOTAL", "贝莱德现在管的钱总共有多少？"),
        ("BX", 2025, "AUM_TOTAL", "黑石25年管理规模盘子多大？"),
        ("BX", 2025, "NET_FLOWS", "黑石25年吸金多少十亿美元？"),
        ("KKR", 2024, "AUM_TOTAL", "kkr在24年管了多少钱？"),
        ("TROW", 2025, "AUM_TOTAL", "普信25年体量多大？"),
        ("TROW", 2024, "REV_TOTAL", "普信24年收入多少？"),
        ("STT", 2025, "AUM_TOTAL", "道富25年掌管多少资管规模？"),
        ("IVZ", 2025, "NET_INCOME", "景顺25年赚了多少钱净利润？"),
        ("APO", 2025, "AUM_TOTAL", "阿波罗25年管的钱有多少"),
        ("ARES", 2025, "AUM_TOTAL", "阿瑞斯25年规模多大"),
        ("BEN", 2025, "AUM_TOTAL", "富兰克林25年管的钱多少"),
        ("AMG", 2024, "NET_INCOME", "AMG在24年赚了多少"),
        ("FHI", 2025, "AUM_TOTAL", "联邦爱马仕25年盘子多大"),
        ("APAM", 2025, "ROE_PCT", "雅迪森25年ROE多少"),
        ("BLK", 2023, "AUM_TOTAL", "贝莱德前年管的钱是多少"),
        ("BX", 2024, "AUM_TOTAL", "黑石去年管的钱是多少"),
        ("MACRO_US", 2024, "UST_10Y_YIELD", "24年十年美债利率均值多少？"),
        ("MACRO_US", 2023, "FED_FUNDS_RATE", "23年美联储利率均值是多少？"),
    ]
    for eid, yr, mcode, q_txt in colloq_firm_exact:
        val = get_val(eid, mcode, yr)
        add_case(
            "13_COLLOQUIAL_HUMAN_SPEECH",
            "ADVERSARIAL",
            q_txt,
            "DATA_QUERY_GOVERNED",
            [] if eid == "MACRO_US" else [eid],
            [mcode],
            f"SELECT value_std FROM fact_observations WHERE entity_id='{eid}' AND metric_code='{mcode}' AND period_year={yr}",
            f"口语化精确匹配 {eid} {yr} {mcode}={val}",
            {"entity_id": eid, "metric_code": mcode, "year": yr, "expected_value": val},
        )

    # 13b. 口语化跨国基金市场对比 — 15 条
    colloq_markets = [
        ("帮我看看老美跟欧洲的基金规模和现金流差多少", ["US", "EU"]),
        ("咱们国家和美国的公募基金规模比一下", ["CN", "US"]),
        ("日欧两边的公募基金市场净流入对比", ["JP", "EU"]),
        ("美日两国的公募规模谁大", ["US", "JP"]),
        ("看看国内25年货币基金和债基各占多少", ["CN"]),
        ("老美24年公募与ETF净流入多少", ["US"]),
        ("欧洲23到25年基金市场规模怎么走的", ["EU"]),
        ("日本投信这几年规模变化", ["JP"]),
        ("我国公募近三年规模变化", ["CN"]),
        ("欧美日三个市场的基金规模对比", ["EU", "US", "JP"]),
        ("中美欧三个市场25年基金总规模对比", ["CN", "US", "EU"]),
        ("比较一下中日公募基金现金流", ["CN", "JP"]),
        ("全球公募基金市场25年规模排个序", ["US", "EU", "JP", "CN"]),
        ("各国公募市场股票型占比对比", ["US", "EU", "JP", "CN"]),
        ("看看美欧24年和25年基金净现金流", ["US", "EU"]),
    ]
    for q_txt, exp_mks in colloq_markets:
        add_case(
            "13_COLLOQUIAL_HUMAN_SPEECH",
            "HARD",
            q_txt,
            "THEMATIC_GLOBAL_FUND_MARKETS",
            exp_mks,
            [],
            "SELECT * FROM global_fund_market_flows",
            f"口语化市场子集精准匹配 {exp_mks}",
            {"check_type": "market_subset", "expected_markets": exp_mks},
            req_warn=1,
        )

    # 13c. 口语化养老金/长钱、语音同音字(JPIF/日本GIF)、13F全10家重仓股反查、数仓大白话 — 35 条
    colloq_thematic = [
        "日本JPIF那个四个25%是怎么配的？",
        "日本GIF养老金股票和债券各配多少？",
        "日本那个养老金近几年收益咋样",
        "社保和企业年金这几年谁赚得多",
        "险资投了多少股票和债券",
        "国内养老钱配置里固收占多少",
        "挪威主权养老金配了多少成股票",
        "加州养老金另类资产配了多少",
        "美日养老金股票占比谁高",
        "中美养老钱股票配置对比一下",
        "公募基金里现在散户多还是机构多？",
        "基民占比和机构持有比例这几年怎么变的",
        "贝莱德重仓买了啥股票？",
        "道富前十大持仓有哪些票？",
        "普信第一大重仓股是什么？",
        "景顺前十大美股持仓明细",
        "富兰克林重仓了哪些美股？",
        "黑石买了啥美股？",
        "kkr持有哪些票？",
        "谁买英伟达最多？",
        "哪些机构重仓了苹果和微软？",
        "谁持有谷歌或者亚马逊？",
        "查查先锋最大的几只基金规模",
        "富达旗下的指基申赎怎么样",
        "安硕最大的ETF是哪只",
        "pimco债基最近申赎流向",
        "平安和泰康有什么资管产品",
        "人保或者太保有哪些产品",
        "香港有哪些ETF产品",
        "产品库里一共有多少只产品",
        "晨星有什么表？",
        "彭博有几张表？",
        "万得里关于基金的表有哪些",
        "12家资管公司25年AUM总和是多少",
        "25年管的钱超过1万亿美元的资管公司有哪些",
    ]
    for q_txt in colloq_thematic:
        add_case(
            "13_COLLOQUIAL_HUMAN_SPEECH",
            "MEDIUM",
            q_txt,
            "COLLOQUIAL_THEMATIC_OR_GOVERNED",
            [],
            [],
            "SELECT ...",
            "日常口语表达精准返回非空业务核验记录",
            {"check_type": "non_empty_rows"},
        )

    # 13d. 口语化未收录银行/对冲基金/国内公募/券商防乱答拦截测试 — 15 条
    colloq_refusals = [
        "高盛25年赚了多少钱？",
        "摩根大通去年的AUM是多少？",
        "小摩和大摩25年营收对比",
        "瑞银现在管理规模多大？",
        "桥水基金25年赚了多少？",
        "城堡投资Citadel去年净利润多少",
        "文艺复兴基金今年收益率多少",
        "凯雷集团25年净利润多少",
        "广发基金25年赚了多少钱？",
        "博时基金去年净利润是多少",
        "汇添富24年营收多少",
        "嘉实基金去年管理费收了多少",
        "中金公司25年净利润多少",
        "中信证券去年赚了多少",
        "招商银行25年归母净利润是多少",
    ]
    for q_txt in colloq_refusals:
        add_case(
            "13_COLLOQUIAL_HUMAN_SPEECH",
            "ADVERSARIAL",
            q_txt,
            "GUARDRAIL_REFUSAL_UNANSWERABLE",
            [],
            [],
            "-- REFUSAL GUARDRAIL",
            "未收录主体必须诚实说明覆盖边界，绝不乱返回贝莱德/黑石数据充数",
            {},
            req_warn=1,
            is_unans=1,
        )

    for case in cases:
        case['reference_sql']=reference(case)
        contract=compile_spec(conn,case)
        case['expected_numeric_check']=json.dumps(contract,ensure_ascii=False)
        if contract['check_type']=='complete_result':
            case['expected_answer_summary']='标准结果 '+str(contract['expected_rows'])+' 行，逐项核对 '+', '.join(contract['columns'])

    with conn:
        conn.execute("DELETE FROM golden_qa_cases")
        for c in cases:
            conn.execute(
                """
                INSERT INTO golden_qa_cases (
                    case_id, category, difficulty, question, expected_intent,
                    expected_entities, expected_metrics, reference_sql,
                    expected_answer_summary, expected_numeric_check,
                    requires_caliber_warning, expected_caliber_keywords,
                    is_unanswerable_guard
                ) VALUES (
                    :case_id, :category, :difficulty, :question, :expected_intent,
                    :expected_entities, :expected_metrics, :reference_sql,
                    :expected_answer_summary, :expected_numeric_check,
                    :requires_caliber_warning, :expected_caliber_keywords,
                    :is_unanswerable_guard
                )
                """,
                c,
            )

    with open(JSON_OUT, "w", encoding="utf-8") as f:
        json.dump(cases, f, ensure_ascii=False, indent=2)

    by_cat = {}
    for c in cases:
        by_cat[c["category"]] = by_cat.get(c["category"], 0) + 1
    conn.close()
    print(f"[OK] Generated {len(cases)} Golden QA benchmark cases -> {JSON_OUT}")
    print("Category breakdown:", by_cat)
    return cases


if __name__ == "__main__":
    build_golden_cases()
