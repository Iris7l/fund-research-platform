"""
发展研究中心 AI 数据研究平台 · 后端主服务 (app/main.py)
统一支持六大核心模块：
  01 研究看板（五大专题研究看板 + 自建看板与扩展图表管理）
  02 智能数据采集（自然语言采集、自定义网站 URL 采集、已配置官方源一键更新与自动同步）
  03 自建图表（动态数据集发现、多维双轴 ECharts 实时构建、AI 辅助配图、保存并加入看板）
  04 智能问数（统一查询全部已发布研究数据及新增动态数据集、缺数诚实告知与采集衔接）
  05 数据资源中心（数据资源总览、统一数据源与数据集目录、指标字典、数据库与接口）
  06 数据治理中心（跨源字段映射与口径管理、质量检查与异常处理、入库与历史修订溯源）
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from app.access import research_access
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app.custom_bi import (  # noqa: E402
    ai_recommend_chart_spec,
    create_board,
    delete_board,
    delete_saved_chart,
    discover_all_datasets,
    execute_bi_spec_query,
    get_dataset_field_values,
    init_bi_schema,
    list_boards,
    list_saved_charts,
    save_chart_spec,
    update_board,
)
from app.db import execute_safe_readonly_sql, get_ro_conn, get_rw_conn  # noqa: E402
from app.llm_gateway import gateway  # noqa: E402
from app.platform_help import router as platform_help_router  # noqa: E402
from app.nl2sql_engine import answer_question  # noqa: E402
from app.p4_pipeline import (  # noqa: E402
    _sync_unified_metadata,
    collect_custom_url,
    get_p4_workbench_overview,
    init_p4_schema,
    run_collection_task,
    run_nl_collection_agent,
    review_pending_custom,
    list_pending_custom,
    verify_p4_10_samples,
)
from scripts.verify_10_samples import verify_all  # noqa: E402

app = FastAPI(title="发展研究中心 AI 数据研究平台", version="4.0.0")
app.include_router(platform_help_router)

app.middleware("http")(research_access)


@app.on_event("startup")
def _on_startup() -> None:
    init_p4_schema()
    init_bi_schema()
    conn = get_rw_conn()
    try:
        with conn:
            from app.governance_history import clean_legacy, link_derived_facts
            clean_legacy(conn)
            link_derived_facts(conn)
            _sync_unified_metadata(conn)
    finally:
        conn.close()


@app.middleware("http")
async def local_ui_cache_policy(request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    if path == "/openapi.json":
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-DRC-Launch-ID"] = os.environ.get("DRC_LAUNCH_ID", "")
    return response


STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


# ==================== Request Schemas ====================

class AskRequest(BaseModel):
    question: str
    mode: str = "enhanced_v2"
    use_live_llm: bool = True


class RawSQLRequest(BaseModel):
    sql: str
    max_rows: int = Field(default=200, ge=1, le=500)


class BIPreviewRequest(BaseModel):
    spec: dict[str, Any]


class BIAIRecommendRequest(BaseModel):
    prompt: str


class BIChartSaveRequest(BaseModel):
    spec: dict[str, Any]


class CustomBoardCreateRequest(BaseModel):
    title: str
    description: str = ""
    charts: list[dict[str, Any]] = []


class CustomBoardUpdateRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    charts: Optional[list[dict[str, Any]]] = None


class CollectionSourceRequest(BaseModel):
    target: str = "ALL_CONNECTED"
    use_live_llm: bool = True


class CollectionNLRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=6000)


class CollectionCustomURLRequest(BaseModel):
    url: str
    instruction: str = ""
    source_name: str = ""


class ReExtractDocRequest(BaseModel):
    doc_id: str


class MappingReviewRequest(BaseModel):
    mapping_id: int
    review_status: str
    reviewer: str = Field(default="", max_length=120)
    caliber_diff_note: Optional[str] = None
    comment: str = Field(default="", max_length=1500)


class AIMappingSuggestRequest(BaseModel):
    source_name: str
    field_name: str
    sample_value: str
    field_desc: str = ""


class ReviewObsRequest(BaseModel):
    obs_id: int
    review_status: str  # PUBLISHED | PENDING_REVIEW | QUARANTINED


class ReviewDQRequest(BaseModel):
    issue_id: int
    review_status: str  # CONFIRMED_HANDLED | OPEN_MONITORED | PENDING_REVIEW


class LLMConfigUpdateRequest(BaseModel):
    provider: str = "efund"
    gemini_api_key: Optional[str] = None
    gemini_model: str = "gemini-3.1-flash-lite"
    gemini_auto_fallback: Optional[bool] = None
    openai_base_url: str = "https://aigc.efunds.com.cn/v1"
    openai_api_key: Optional[str] = None
    openai_model: str = "EFundGPT-air"
    efund_user_name: Optional[str] = None
    openai_auto_fallback: Optional[bool] = None


# ==================== Health & LLM Status ====================

@app.get("/api/health")
def health_check() -> dict:
    return {"status": "ok", "service": "drc-ai-data-platform", "timestamp": datetime.now(timezone.utc).isoformat()}


@app.get("/api/llm/status")
def get_llm_status() -> dict:
    return gateway.status()


@app.post("/api/llm/config")
def update_llm_config(req: LLMConfigUpdateRequest) -> dict:
    if req.provider not in ("auto", "efund", "gemini", "openai_compatible", "local_semantic"):
        raise HTTPException(400, "不支持的模型服务")
    values=req.model_dump(exclude_unset=True)
    if "openai_model" in values and (not values["openai_model"].strip() or len(values["openai_model"])>160):
        raise HTTPException(400,"请输入有效的模型名称")
    try:
        return {"ok":True,"status":gateway.save_runtime_settings(values)}
    except OSError:
        raise HTTPException(503,"模型配置未能保存，请检查项目数据目录写权限") from None


@app.post("/api/llm/test")
def test_llm_connection() -> dict:
    if gateway.resolve_active_backend() == "local_semantic":
        return {"ok": False, "backend": "local_semantic", "reason": "未启用在线模型；请填写 API Key 后测试"}
    return gateway.generate("简短回复连通正常。", "连通自检", 0.0)


# ==================== 01 研究看板：五大专题看板 APIs ====================

@app.get("/api/themes/ltc")
def get_long_term_capital_theme() -> dict:
    conn = get_ro_conn()
    alloc = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM ltc_asset_allocation ORDER BY category_group, total_assets_usd_bn DESC, year ASC"
        ).fetchall()
    ]
    conn.close()
    return {"allocations": alloc}


@app.get("/api/themes/global-funds")
@app.get("/api/themes/funds")
def get_global_funds_theme() -> dict:
    init_p4_schema()
    conn = get_ro_conn()
    markets = [
        dict(r)
        for r in conn.execute("SELECT * FROM global_fund_market_flows ORDER BY year ASC, net_assets_usd_bn DESC").fetchall()
    ]
    nport = [
        dict(r)
        for r in conn.execute("SELECT * FROM sec_nport_fund_flows ORDER BY net_assets_usd_bn DESC").fetchall()
    ]
    overseas_qtr = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM v_p4_published WHERE granularity_level = 'MARKET' ORDER BY period_key DESC, value_std_usd_bn DESC"
        ).fetchall()
    ]
    conn.close()
    return {
        "market_flows": markets,
        "overseas_quarterly": overseas_qtr,
        "sec_nport": nport,
    }


@app.get("/api/themes/cn-funds")
def get_china_funds_theme(
    category: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = Query(default=60, le=200),
) -> dict:
    conn = get_ro_conn()
    amac_annual = [dict(r) for r in conn.execute("SELECT * FROM cn_fund_market_annual ORDER BY period ASC").fetchall()]
    etf_cats = [dict(r) for r in conn.execute("SELECT * FROM cn_etf_category_stats ORDER BY scale_trn_rmb DESC").fetchall()]
    warehouse_aggs = [dict(r) for r in conn.execute("SELECT * FROM cn_warehouse_agg_insights ORDER BY agg_id ASC").fetchall()]
    holders = [dict(r) for r in conn.execute("SELECT * FROM warehouse_holder_stats ORDER BY report_period ASC").fetchall()]

    clauses = []
    params: list[Any] = []
    if category:
        clauses.append("product_category = ?")
        params.append(category)
    if search:
        clauses.append("(product_name LIKE ? OR product_code LIKE ? OR manager_name LIKE ?)")
        params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    products = [
        dict(r)
        for r in conn.execute(
            f"SELECT product_code, product_name, product_category, asset_class, manager_name, currency, "
            f"risk_or_rating, net_assets_mn, mgmt_fee_pct, as_of_date, source_schema, source_table "
            f"FROM warehouse_product_master {where_sql} "
            f"ORDER BY CASE WHEN net_assets_mn IS NOT NULL THEN 0 ELSE 1 END, net_assets_mn DESC LIMIT ?",
            [*params, limit],
        ).fetchall()
    ]
    conn.close()
    return {
        "amac_annual": amac_annual,
        "etf_categories": etf_cats,
        "warehouse_aggs": warehouse_aggs,
        "holder_structure": holders,
        "products": products,
    }


@app.get("/api/themes/am")
def get_asset_managers_theme(
    year: Optional[int] = None,
    entity_id: Optional[str] = None,
    group: Optional[str] = None,
) -> dict:
    conn = get_ro_conn()
    clauses, params = [], []
    if year:
        clauses.append("year = ?")
        params.append(year)
    if entity_id:
        clauses.append("entity_id = ?")
        params.append(entity_id)
    if group:
        clauses.append("comparability_group = ?")
        params.append(group)
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    panel = [
        dict(r)
        for r in conn.execute(
            f"SELECT * FROM am_annual_panel {where_sql} ORDER BY year DESC, aum_total_bn DESC",
            params,
        ).fetchall()
    ]
    conn.close()
    return {"panel": panel}


@app.get("/api/themes/holdings-13f")
def get_holdings_13f_theme(
    sector: Optional[str] = None,
    ticker: Optional[str] = None,
    entity_id: Optional[str] = None,
) -> dict:
    conn = get_ro_conn()
    c_clauses, c_params = [], []
    if sector:
        c_clauses.append("gics_sector = ?")
        c_params.append(sector)
    c_where = ("WHERE " + " AND ".join(c_clauses)) if c_clauses else ""
    consensus = [
        dict(r)
        for r in conn.execute(
            f"SELECT * FROM sec_13f_stock_consensus {c_where} ORDER BY rank_no ASC",
            c_params,
        ).fetchall()
    ]
    sectors = [
        dict(r)
        for r in conn.execute(
            "SELECT gics_sector, COUNT(*) AS stock_cnt, ROUND(SUM(total_value_bn), 2) AS sector_value_bn, "
            "ROUND(AVG(yoy_shares_chg_pct), 2) AS avg_yoy_shares_chg_pct "
            "FROM sec_13f_stock_consensus GROUP BY gics_sector ORDER BY sector_value_bn DESC"
        ).fetchall()
    ]
    managers = [
        dict(r)
        for r in conn.execute(
            "SELECT entity_id, manager_name_cn, manager_type, COUNT(*) AS top_pos_cnt, "
            "ROUND(SUM(value_usd_mn)/1000.0, 2) AS top30_value_bn "
            "FROM sec_13f_holdings GROUP BY entity_id, manager_name_cn, manager_type ORDER BY top30_value_bn DESC"
        ).fetchall()
    ]
    d_clauses, d_params = [], []
    if ticker:
        d_clauses.append("ticker = ?")
        d_params.append(ticker)
    if entity_id:
        d_clauses.append("entity_id = ?")
        d_params.append(entity_id)
    if sector and not ticker and not entity_id:
        d_clauses.append("gics_sector = ?")
        d_params.append(sector)
    d_where = ("WHERE " + " AND ".join(d_clauses)) if d_clauses else ""
    details = [
        dict(r)
        for r in conn.execute(
            f"SELECT * FROM sec_13f_holdings {d_where} ORDER BY value_usd_mn DESC LIMIT 120",
            d_params,
        ).fetchall()
    ]
    conn.close()
    return {
        "consensus": consensus,
        "sector_summary": sectors,
        "managers": managers,
        "details": details,
    }


# ==================== 03 自建图表 & 自选研究看板 APIs ====================

@app.get("/api/bi/indicators")
def api_indicator_list() -> dict:
    from app.derived_indicators import list_indicators
    return {"indicators": list_indicators()}

@app.post("/api/bi/indicators/preview")
def api_indicator_preview(spec: dict[str, Any]) -> dict:
    from app.derived_indicators import preview_indicator
    try: return preview_indicator(spec)
    except (ValueError, TypeError) as exc: raise HTTPException(400, str(exc))

@app.post("/api/bi/indicators")
def api_indicator_save(spec: dict[str, Any]) -> dict:
    from app.derived_indicators import save_indicator
    try: return save_indicator(spec)
    except (ValueError, TypeError) as exc: raise HTTPException(400, str(exc))

@app.get("/api/bi/datasets")
def api_bi_datasets() -> dict:
    return {
        "datasets": discover_all_datasets(),
        "charts": list_saved_charts(),
        "boards": list_boards(),
    }


@app.get("/api/bi/datasets/{dataset_id}/values/{field}")
def api_bi_field_values(dataset_id: str, field: str) -> dict:
    try:
        return {"values": get_dataset_field_values(dataset_id, field)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/bi/preview")
def api_bi_preview(req: BIPreviewRequest) -> dict:
    try:
        return execute_bi_spec_query(req.spec)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/bi/ai-recommend")
def api_bi_ai_recommend(req: BIAIRecommendRequest) -> dict:
    if not req.prompt.strip():
        raise HTTPException(status_code=400, detail="请输入图表需求描述")
    try:
        return ai_recommend_chart_spec(req.prompt.strip())
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/bi/charts")
def api_bi_list_charts() -> dict:
    return {"charts": list_saved_charts()}


@app.post("/api/bi/charts")
def api_bi_save_chart(req: BIChartSaveRequest) -> dict:
    try:
        return {"ok": True, "chart": save_chart_spec(req.spec, None)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.put("/api/bi/charts/{chart_id}")
def api_bi_update_chart(chart_id: str, req: BIChartSaveRequest) -> dict:
    try:
        return {"ok": True, "chart": save_chart_spec(req.spec, chart_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/bi/charts/{chart_id}")
def api_bi_delete_chart(chart_id: str) -> dict:
    return delete_saved_chart(chart_id)


@app.get("/api/custom-boards")
def get_all_custom_boards() -> dict:
    return {"boards": list_boards()}


@app.post("/api/custom-boards")
def create_custom_board_api(req: CustomBoardCreateRequest) -> dict:
    return {"ok": True, "board": create_board(req.title, req.description, req.charts)}


@app.put("/api/custom-boards/{board_id}")
def update_custom_board_api(board_id: str, req: CustomBoardUpdateRequest) -> dict:
    try:
        return {"ok": True, "board": update_board(board_id, req.title, req.description, req.charts)}
    except KeyError:
        raise HTTPException(status_code=404, detail="看板不存在")


@app.delete("/api/custom-boards/{board_id}")
def delete_custom_board_api(board_id: str) -> dict:
    return delete_board(board_id)


# ==================== 02 智能数据采集 APIs ====================

@app.get("/api/collection/overview")
def api_collection_overview() -> dict:
    d = get_p4_workbench_overview()
    return {
        "sources": d["sources"],
        "schedules": d["schedules"],
        "runs": d["runs"],
        "pending": list_pending_custom(),
        "documents": d["documents"],
        "observations": d["observations"],
        "revisions": d["revisions"],
    }


@app.get("/api/collection/szse-original/{doc_id}")
def api_szse_original(doc_id: str):
    """Serve only the exact, hash-verified SZSE JSON archived at collection time."""
    import hashlib
    from pathlib import Path
    if not re.fullmatch(r"DOC_SZSE_[0-9a-f]{24}",doc_id):
        raise HTTPException(404,detail="原始份额资料不存在")
    conn=get_ro_conn()
    try:
        row=conn.execute("SELECT local_rel_path,sha256_hash,official_url FROM p4_raw_documents WHERE doc_id=?",(doc_id,)).fetchone()
    finally:
        conn.close()
    from urllib.parse import urlparse
    if not row or urlparse(row["official_url"]).hostname!="www.szse.cn":
        raise HTTPException(404,detail="原始份额资料不存在")
    path=Path(BASE_DIR)/"data"/"p4_raw_docs"/(doc_id+".json")
    if row["local_rel_path"]!="data/p4_raw_docs/"+doc_id+".json" or not path.is_file():
        raise HTTPException(404,detail="归档原件已不存在，请重新采集")
    content=path.read_bytes()
    if hashlib.sha256(content).hexdigest()!=row["sha256_hash"]:
        raise HTTPException(409,detail="归档校验失败，请重新采集")
    return Response(content=content,media_type="application/json",headers={"Content-Disposition":"inline","Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})


@app.post("/api/collection/source")
def api_collection_by_source(req: CollectionSourceRequest) -> dict:
    try:
        return run_collection_task(target=req.target, trigger_mode="SOURCE_REFRESH", use_live_llm=req.use_live_llm)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/collection/nl")
def api_collection_by_nl(req: CollectionNLRequest) -> dict:
    if not req.instruction.strip():
        raise HTTPException(status_code=400, detail="请输入自然语言采集描述")
    try:
        return run_nl_collection_agent(req.instruction.strip())
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/collection/url")
def api_collection_by_url(req: CollectionCustomURLRequest) -> dict:
    if not req.url.strip():
        raise HTTPException(status_code=400, detail="请输入目标网站或数据接口 URL")
    try:
        return collect_custom_url(
            url=req.url.strip(),
            instruction=req.instruction.strip(),
            source_name=req.source_name.strip(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


class CollectionReviewRequest(BaseModel):
    dataset_id: str
    approve: bool

@app.post("/api/collection/review")
def api_collection_review(req: CollectionReviewRequest, request: Request) -> dict:
    try: return review_pending_custom(req.dataset_id, req.approve, getattr(request.state, "research_user", None))
    except Exception as exc: raise HTTPException(status_code=400, detail=str(exc))

@app.post("/api/collection/re-extract-doc")
def api_re_extract_doc(req: ReExtractDocRequest) -> dict:
    conn = get_ro_conn()
    doc = conn.execute("SELECT * FROM p4_raw_documents WHERE doc_id = ?", (req.doc_id,)).fetchone()
    conn.close()
    if not doc:
        raise HTTPException(status_code=404, detail="未找到对应原始文件")
    pages = json.loads(doc["preview_pages_json"] or "[]")
    sample_text = "\n\n".join(f"[{p['label']}]\n{p['text'][:1200]}" for p in pages[:2])
    if gateway.resolve_active_backend() == "local_semantic":
        raise HTTPException(status_code=400, detail="未配置在线大模型")
    sys_p = (
        "你是公开报告结构化抽取助手。请严格依据下方官方文件原文片段，按标准JSON模板提取最多5条核心研究指标（严禁编造原文未出现的数字）："
        '{"document_summary": "...", "extracted_items": [{"raw_label": "...", "standard_metric_cn": "...", "period": "...", "value_raw": 0, "unit_raw": "...", "currency": "...", "locator": "..."}]}'
    )
    res = gateway.generate(sys_p, f"原件标题：{doc['doc_title']}\n原文内容：\n{sample_text}", temperature=0.0, json_mode=True)
    if not res.get("ok"):
        raise HTTPException(status_code=502, detail=res.get("reason", "模型抽取调用失败"))
    return {"ok": True, "latency_ms": res.get("latency_ms"), "result": json.loads(res["text"])}


# ==================== 04 智能问数 APIs ====================

@app.post("/api/ask")
def ask_data(req: AskRequest) -> dict:
    if not req.question.strip():
        raise HTTPException(status_code=400, detail="问题不能为空")
    if req.mode not in ("enhanced_v2", "baseline_v1"):
        raise HTTPException(status_code=400, detail="未知问数模式")
    if len(req.question) > 2000:
        raise HTTPException(status_code=400, detail="问题过长（最多2000字符）")
    return answer_question(
        req.question,
        mode=req.mode,
        use_live_llm=req.use_live_llm,
        allow_offline_fallback=False,
        query_scope="all",
        include_nl_summary=True,
        prefer_verified_lookup=True,
    )


@app.post("/api/sql")
def run_readonly_sql(req: RawSQLRequest) -> dict:
    return execute_safe_readonly_sql(req.sql, max_rows=min(req.max_rows, 500))


# ==================== 05 数据资源中心 APIs ====================

@app.get("/api/resources/overview")
def get_resources_overview() -> dict:
    init_p4_schema()
    init_bi_schema()
    conn = get_rw_conn()
    try:
        with conn:
            _sync_unified_metadata(conn)
    finally:
        conn.close()

    conn = get_ro_conn()
    try:
        sources = [dict(r) for r in conn.execute("SELECT * FROM data_sources ORDER BY priority_rank ASC, source_id ASC").fetchall()]
        metrics = [dict(r) for r in conn.execute("SELECT * FROM metric_dictionary ORDER BY domain_category, metric_code").fetchall()]
        entities = [dict(r) for r in conn.execute("SELECT * FROM entities WHERE entity_id != 'MACRO_US' ORDER BY entity_id").fetchall()]
        dw_table_cnt = conn.execute("SELECT COUNT(*) FROM dw_raw_table_catalog").fetchone()[0]
        dw_col_cnt = conn.execute("SELECT COUNT(*) FROM dw_raw_column_dictionary").fetchone()[0]
        datasets = discover_all_datasets()

        table_defs = [
            ("v_p4_published", "多源采集标准化市场与基金最新生效视图", "business"),
            ("ltc_asset_allocation", "境内外中长期资金规模、配置与收益率面板", "business"),
            ("global_fund_market_flows", "全球美欧日中四大基金市场规模与资金流面板", "business"),
            ("cn_fund_market_annual", "中国境内公募基金与上市ETF规模历年演进表", "business"),
            ("cn_etf_category_stats", "中国境内上市ETF分类规模与净流入表", "business"),
            ("cn_warehouse_agg_insights", "内部投研数仓风险等级、费率与年金聚合表", "business"),
            ("am_annual_panel", "全球12家代表性上市资管机构经营与财务宽表", "business"),
            ("sec_13f_stock_consensus", "美股13F机构共识重仓个股榜 Top 50", "business"),
            ("sec_13f_holdings", "16家全球代表性机构13F前30大重仓明细表", "business"),
            ("sec_nport_fund_flows", "美国SEC Form N-PORT旗舰基金净资产与申赎表", "business"),
            ("fact_observations", "标准化金融指标事实窄表", "business"),
            ("warehouse_product_master", "内部投研数仓 5,820 只多源产品主表", "business"),
            ("warehouse_holder_stats", "中国公募基金机构与个人持有结构序列", "business"),
            ("p4_extracted_observations", "采集抽取全版本观测值与原文定位主表", "management"),
            ("p4_raw_documents", "外部采集原件(PDF/XLSX/XML/CSV/JSON)存档台账", "management"),
            ("data_sources", "统一数据源授权与接入目录表", "management"),
            ("metric_dictionary", "统一标准指标语义字典表", "management"),
            ("field_mappings", "跨源与多语种字段映射规则表", "management"),
            ("dw_raw_table_catalog", "内部投研数仓 282 张物理表盘点目录", "catalog"),
            ("dw_raw_column_dictionary", "内部投研数仓 6,529 个原始字段定义字典", "catalog"),
        ]
        # Append any dynamically created ext_* tables
        dyn_tbls = conn.execute("SELECT table_name, name FROM bi_datasets_dynamic ORDER BY updated_at DESC").fetchall()
        for dt in dyn_tbls:
            table_defs.insert(0, (dt["table_name"], f"动态采集数据集：{dt['name']}", "dynamic"))

        existing_objs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()}
        db_tables = []
        for tname, desc, cat in table_defs:
            if tname not in existing_objs:
                continue
            cols = [dict(r) for r in conn.execute(f'PRAGMA table_info("{tname}")').fetchall()]
            cnt = conn.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]
            db_tables.append({
                "table_name": tname,
                "description": desc,
                "category": cat,
                "row_count": cnt,
                "columns": [{"name": c["name"], "type": c["type"]} for c in cols],
            })

        connected_cnt = sum(1 for s in sources if s["access_status"] == "CONNECTED")
        summary = {
            "total_sources": len(sources),
            "connected_sources": connected_cnt,
            "pending_or_restricted_sources": len(sources) - connected_cnt,
            "published_datasets": len(datasets),
            "metrics_count": len(metrics),
            "dw_catalog_tables": dw_table_cnt,
            "dw_catalog_columns": dw_col_cnt,
        }
        return {
            "summary": summary,
            "sources": sources,
            "datasets": datasets,
            "metrics": metrics,
            "entities": entities,
            "db_tables": db_tables,
        }
    finally:
        conn.close()


@app.get("/api/schema", summary="外部 Agent：发现研究数据结构")
def get_agent_schema() -> dict:
    """Return the current research schema; SQL queries use the existing read-only sandbox."""
    datasets = discover_all_datasets()
    conn = get_ro_conn()
    try:
        tables = []
        seen = set()
        extras = [
            ("fact_observations", "标准化金融指标事实表"),
            ("warehouse_product_master", "多源基金与资管产品主表"),
            ("warehouse_holder_stats", "公募基金持有结构序列"),
            ("data_sources", "数据源目录及授权状态"),
            ("metric_dictionary", "标准指标语义字典及统计口径"),
            ("field_mappings", "跨源字段映射规则"),
            ("dw_raw_table_catalog", "内部数仓原始表盘点目录"),
            ("dw_raw_column_dictionary", "内部数仓原始字段字典"),
        ]
        for d in datasets + [{"table_name": name, "name": desc, "description": desc} for name, desc in extras]:
            name = d["table_name"]
            if name in seen or not re.fullmatch(r"[a-zA-Z0-9_]{2,64}", name):
                continue
            # Only publish registered datasets and explicitly listed metadata tables.
            if name.casefold() in {"p4_pending_custom", "p4_review_receipts", "p4_dynamic_revisions", "golden_qa_cases", "eval_runs"}:
                continue
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name=? AND type IN ('table','view')", (name,)).fetchone():
                continue
            fields = {f["key"]: f for f in d.get("fields", [])}
            columns = []
            for col in conn.execute(f'PRAGMA table_info("{name}")'):
                field = fields.get(col["name"], {})
                columns.append({"name": col["name"], "type": col["type"],
                                "label": field.get("label", col["name"]), "unit": field.get("unit", "")})
            tables.append({"table_name": name, "name": d["name"], "description": d.get("description", ""),
                           "row_count": conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0],
                           "columns": columns})
            seen.add(name)
        return {"ok": True, "query_endpoint": "/api/sql", "max_rows": 500, "tables": tables}
    finally:
        conn.close()


@app.get("/api/resources/dataset-sample/{table_name}")
def get_dataset_sample(table_name: str) -> dict:
    if table_name.casefold() in {"p4_pending_custom","p4_review_receipts","p4_dynamic_revisions","golden_qa_cases","eval_runs"}:
        raise HTTPException(status_code=403,detail="该表不属于可预览的研究数据集")
    if not re.fullmatch(r"[a-zA-Z0-9_]{2,64}", table_name):
        raise HTTPException(status_code=400, detail="非法表名")
    conn = get_ro_conn()
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?",
            (table_name,),
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="数据表不存在")
        rows = [dict(r) for r in conn.execute(f'SELECT * FROM "{table_name}" LIMIT 15').fetchall()]
        cnt = conn.execute(f'SELECT COUNT(*) FROM "{table_name}"').fetchone()[0]
        return {"ok": True, "table_name": table_name, "total_rows": cnt, "rows": rows}
    finally:
        conn.close()


@app.get("/api/warehouse/tables")
def list_warehouse_tables(
    vendor: Optional[str] = None,
    domain: Optional[str] = None,
    search: Optional[str] = None,
) -> dict:
    conn = get_ro_conn()
    clauses, params = [], []
    if vendor:
        clauses.append("vendor = ?")
        params.append(vendor)
    if domain:
        clauses.append("domain_group = ?")
        params.append(domain)
    if search:
        clauses.append(
            "(table_name LIKE ? OR table_comment_cn LIKE ? OR EXISTS ("
            "SELECT 1 FROM dw_raw_column_dictionary c WHERE c.table_name = dw_raw_table_catalog.table_name AND c.column_name LIKE ?))"
        )
        params.extend([f"%{search.upper()}%", f"%{search}%", f"%{search.upper()}%"])
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    tables = [
        dict(r)
        for r in conn.execute(
            f"SELECT vendor, schema_name, table_name, excel_file, table_comment_cn, domain_group, column_count, sample_row_count "
            f"FROM dw_raw_table_catalog {where_sql} ORDER BY vendor, table_name",
            params,
        ).fetchall()
    ]
    domains = [r[0] for r in conn.execute("SELECT DISTINCT domain_group FROM dw_raw_table_catalog ORDER BY domain_group").fetchall()]
    conn.close()
    return {"domains": domains, "tables": tables}


@app.get("/api/warehouse/table/{table_name}")
def get_warehouse_table_detail(table_name: str) -> dict:
    conn = get_ro_conn()
    t = conn.execute("SELECT * FROM dw_raw_table_catalog WHERE table_name = ?", (table_name,)).fetchone()
    if not t:
        conn.close()
        raise HTTPException(status_code=404, detail="未找到目标物理表")
    t_dict = dict(t)
    t_dict["preview"] = json.loads(t_dict.pop("preview_json") or "{}")
    cols = [
        dict(r)
        for r in conn.execute(
            "SELECT ordinal_pos, column_name, sample_type, sample_value FROM dw_raw_column_dictionary WHERE table_name = ? ORDER BY ordinal_pos",
            (table_name,),
        ).fetchall()
    ]
    conn.close()
    return {"table": t_dict, "columns": cols}


# ==================== 06 数据治理中心 APIs ====================

@app.get("/api/governance/overview")
def get_governance_overview() -> dict:
    init_p4_schema()
    conn = get_rw_conn()
    try:
        with conn:
            _sync_unified_metadata(conn)
    finally:
        conn.close()

    conn = get_ro_conn()
    try:
        mappings = [
            dict(r)
            for r in conn.execute(
                "SELECT fm.*, ds.source_name, ds.access_status, md.metric_name_cn, md.standard_unit_cn "
                "FROM field_mappings fm "
                "LEFT JOIN data_sources ds ON ds.source_id = fm.source_id "
                "LEFT JOIN metric_dictionary md ON md.metric_code = fm.metric_code "
                "ORDER BY CASE WHEN fm.review_status = 'PENDING_REVIEW' THEN 0 ELSE 1 END, fm.mapping_id DESC"
            ).fetchall()
        ]
        dq_issues = [dict(r) for r in conn.execute("SELECT * FROM dq_issues ORDER BY issue_id DESC").fetchall()]
        quarantined_obs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM p4_extracted_observations WHERE review_status != 'PUBLISHED' AND review_status != 'DEMO_GAP_HIDDEN' ORDER BY obs_id DESC"
            ).fetchall()
        ]
        # Acknowledgement is separate from data-quality and publication status.
        handled_observation_ids = [int(r[0]) for r in conn.execute(
            "SELECT DISTINCT a.target_id FROM audit_review_logs a JOIN p4_extracted_observations o ON a.target_id=CAST(o.obs_id AS TEXT) "
            "WHERE (a.target_type='OBSERVATION_ACK' AND a.action='CONFIRMED_HANDLED') "
            "OR (a.target_type='OBSERVATION' AND a.action='REJECTED' AND o.review_status='QUARANTINED' "
            "AND a.log_id=(SELECT MAX(b.log_id) FROM audit_review_logs b WHERE b.target_type='OBSERVATION' AND b.target_id=a.target_id))"
        )]
        handled_collection_ids = [r[0] for r in conn.execute(
            "SELECT DISTINCT target_id FROM audit_review_logs WHERE target_type='COLLECTION_ACK' AND action='CONFIRMED_HANDLED'"
        )]
        revisions = [
            dict(r)
            for r in conn.execute(
                """
                SELECT cur.*, old.value_raw AS v1_value_raw, old.doc_id AS v1_doc_id, old.page_or_table_loc AS v1_loc
                FROM p4_extracted_observations cur
                LEFT JOIN p4_extracted_observations old
                  ON old.entity_or_market = cur.entity_or_market
                 AND old.fund_category = cur.fund_category
                 AND old.metric_code = cur.metric_code
                 AND old.period_key = cur.period_key
                 AND old.version_no = 1
                WHERE cur.version_no > 1
                ORDER BY cur.period_key DESC
                """
            ).fetchall()
        ]
        col_runs = [dict(r) for r in conn.execute("SELECT * FROM p4_collection_runs ORDER BY run_id DESC LIMIT 25").fetchall()]
        ing_runs = [dict(r) for r in conn.execute("SELECT * FROM ingestion_runs ORDER BY started_at DESC LIMIT 15").fetchall()]
        docs = []
        published_tables = {row[0] for row in conn.execute("SELECT table_name FROM bi_datasets_dynamic")}
        import re
        for r in conn.execute("SELECT * FROM p4_raw_documents ORDER BY downloaded_at DESC").fetchall():
            d = dict(r)
            d["preview_pages"] = json.loads(d.pop("preview_pages_json") or "[]")
            archived_table = re.search(r"(ext_[a-z0-9_]+)\.", d.get("local_rel_path") or "")
            d["sample_table"] = archived_table[1] if archived_table and archived_table[1] in published_tables else None
            docs.append(d)
    finally:
        conn.close()

    # Acceptance evidence belongs in docs, not the operational UI.
    spot_10k = []
    spot_overseas = []

    return {
        "mappings": mappings,
        "dq_issues": dq_issues,
        "quarantined_observations": quarantined_obs,
        "pending_collections": list_pending_custom(),
        "handled_observation_ids": handled_observation_ids,
        "handled_collection_ids": handled_collection_ids,
        "revisions": revisions,
        "collection_runs": col_runs,
        "ingestion_runs": ing_runs,
        "documents": docs,
        "spot_checks_10k": spot_10k,
        "spot_checks_overseas": spot_overseas,
    }


@app.post("/api/mappings/review")
def review_mapping(req: MappingReviewRequest, request: Request) -> dict:
    if req.review_status not in ("APPROVED", "PENDING_REVIEW", "REJECTED"):
        raise HTTPException(400, "不支持的审核状态")
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = get_rw_conn()
    from contextlib import closing
    reviewer=getattr(request.state,'research_user',None) or (req.reviewer or '').strip() or '本机操作员'
    with closing(conn), conn:
        conn.execute('BEGIN IMMEDIATE')
        mapping = conn.execute("SELECT * FROM field_mappings WHERE mapping_id=?", (req.mapping_id,)).fetchone()
        if not mapping:
            raise HTTPException(404, "映射不存在")
        if req.review_status == "APPROVED" and not conn.execute("SELECT 1 FROM metric_dictionary WHERE metric_code=?", (mapping["metric_code"],)).fetchone():
            raise HTTPException(400, "标准指标不存在，不能确认")
        same_decision = mapping['review_status'] == req.review_status
        same_note = req.caliber_diff_note is None or req.caliber_diff_note == mapping['caliber_diff_note']
        if same_decision and same_note:
            last = conn.execute(
                "SELECT reviewer, comment FROM audit_review_logs WHERE target_type='FIELD_MAPPING' AND target_id=? ORDER BY log_id DESC LIMIT 1",
                (str(req.mapping_id),),
            ).fetchone()
            if not req.comment or (last and (last['reviewer'], last['comment']) == (reviewer, req.comment)):
                return {'ok':True,'reviewed_at':mapping['reviewed_at'],'changed':False}
        if req.caliber_diff_note is not None:
            conn.execute(
                "UPDATE field_mappings SET review_status=?, caliber_diff_note=?, reviewed_by=?, reviewed_at=? WHERE mapping_id=?",
                (req.review_status, req.caliber_diff_note, reviewer, now_iso, req.mapping_id),
            )
        else:
            conn.execute(
                "UPDATE field_mappings SET review_status=?, reviewed_by=?, reviewed_at=? WHERE mapping_id=?",
                (req.review_status, reviewer, now_iso, req.mapping_id),
            )
        # Only affect observations with an exact source + raw field + metric mapping.
        # Approval never overrides an independent quality failure or auto-publishes quarantined values.
        if mapping["source_table_or_endpoint"] == "p4_extracted_observations" and req.review_status != "APPROVED":
            conn.execute("UPDATE p4_extracted_observations SET review_status=? WHERE source_code=? AND raw_metric_label=? AND metric_code=? AND review_status='PUBLISHED'", ("QUARANTINED" if req.review_status=="REJECTED" else "PENDING_REVIEW", mapping["source_id"],mapping["source_field_name"],mapping["metric_code"]))
        conn.execute(
            "INSERT INTO audit_review_logs (target_type, target_id, action, reviewer, comment, created_at) VALUES (?,?,?,?,?,?)",
            ("FIELD_MAPPING", str(req.mapping_id), req.review_status, reviewer, req.comment, now_iso),
        )

    return {"ok": True, "reviewed_at": now_iso}


@app.post("/api/mappings/ai-suggest")
def ai_suggest_field_mapping(req: AIMappingSuggestRequest) -> dict:
    conn = get_ro_conn()
    metrics = [
        f"{r['metric_code']}({r['metric_name_cn']}, 单位:{r['standard_unit_cn']})"
        for r in conn.execute("SELECT metric_code, metric_name_cn, standard_unit_cn FROM metric_dictionary").fetchall()
    ]
    conn.close()
    if gateway.resolve_active_backend() == "local_semantic":
        raise HTTPException(status_code=400, detail="当前未启用在线大模型，无法执行 AI 映射推断")
    sys_p = (
        "你是金融多源数据治理与字段映射专家。请根据给定外部源字段名与样本值，在标准指标库中匹配最合适的指标并识别口径差异。"
        "返回 JSON 对象：{\"matched_metric_code\": \"...\", \"suggested_name_cn\": \"...\", \"unit_conversion\": \"...\", "
        "\"caliber_diff_note\": \"...\", \"confidence\": 0.92, \"direct_mergeable\": false, \"needs_human_review\": true}"
    )
    user_p = (
        f"外部数据源：{req.source_name}\n原始字段名：{req.field_name}\n样本值：{req.sample_value}\n说明：{req.field_desc}\n"
        f"可选标准指标字典：{', '.join(metrics)}"
    )
    res = gateway.generate(sys_p, user_p, temperature=0.0, json_mode=True)
    if not res.get("ok"):
        raise HTTPException(status_code=502, detail=res.get("reason", "模型调用失败"))
    try:
        proposal=json.loads(res['text'])
        known={item.partition('(')[0] for item in metrics}
        if not isinstance(proposal,dict) or proposal.get('matched_metric_code') not in known:
            raise ValueError('所提指标未登记')
        confidence=float(proposal['confidence'])
        if not 0<=confidence<=1 or any(type(proposal.get(k)) is not bool for k in ('needs_human_review','direct_mergeable')):raise ValueError('映射建议缺少必要字段')
    except (KeyError,TypeError,ValueError) as exc:
        raise HTTPException(422,'模型尚未生成可核对的字典映射，请补充单位和字段说明。') from exc
    return {'ok':True,'suggestion':proposal,'model':res.get('backend','')}



@app.get("/api/observations/{obs_id}/lineage")
def observation_lineage(obs_id: int):
    from contextlib import closing
    with closing(get_ro_conn()) as c:
        if not c.execute('SELECT 1 FROM fact_observations WHERE obs_id=?',(obs_id,)).fetchone():raise HTTPException(404,'观测不存在')
        parents=c.execute('SELECT l.role,f.obs_id,f.metric_code,f.period_year,f.value_std,f.unit_std,f.source_url,f.accession_no FROM fact_lineage l JOIN fact_observations f ON l.parent_obs_id=f.obs_id WHERE l.derived_obs_id=? ORDER BY l.role DESC',(obs_id,))
        return {'obs_id':obs_id,'inputs':list(map(dict,parents))}


@app.post("/api/governance/review-obs")
def api_review_obs(req: ReviewObsRequest, request: Request) -> dict:
    if req.review_status not in ("PUBLISHED", "PENDING_REVIEW", "QUARANTINED", "REJECTED"):
        raise HTTPException(status_code=400, detail="非法状态")
    conn = get_rw_conn()
    from contextlib import closing
    with closing(conn), conn:
        conn.execute('BEGIN IMMEDIATE')
        obs = conn.execute("SELECT * FROM p4_extracted_observations WHERE obs_id=?", (req.obs_id,)).fetchone()
        if not obs: raise HTTPException(404, "记录不存在")
        if req.review_status == "PUBLISHED":
            import math
            if obs["value_raw"] is None or not math.isfinite(obs["value_raw"]) or not all(obs[k] for k in ("metric_code","unit_raw","statistical_scope","page_or_table_loc","verbatim_snippet")):
                raise HTTPException(400, "原值或来源、单位、口径证据缺失，不能发布")
            mapping=conn.execute("SELECT review_status FROM field_mappings WHERE source_id=? AND source_field_name=? AND metric_code=?",(obs["source_code"],obs["raw_metric_label"],obs["metric_code"])).fetchone()
            if not mapping or mapping["review_status"] not in ("APPROVED","VERIFIED"):
                raise HTTPException(400, "请先确认字段映射")
        rejected = req.review_status == "REJECTED"
        stored_status = "QUARANTINED" if rejected else req.review_status
        if obs['review_status']==stored_status:
            if not rejected:return {'ok':True,'changed':False}
            last = conn.execute("SELECT action FROM audit_review_logs WHERE target_type='OBSERVATION' AND target_id=? ORDER BY log_id DESC LIMIT 1", (str(req.obs_id),)).fetchone()
            if last and last['action']=='REJECTED':return {'ok':True,'changed':False}
        conn.execute('INSERT INTO audit_review_logs(target_type,target_id,action,reviewer,comment,created_at) VALUES (?,?,?,?,?,?)',('OBSERVATION',str(req.obs_id),req.review_status,getattr(request.state,'research_user',None) or '本机操作员','拒绝发布，保留原始数据' if rejected else '',datetime.now(timezone.utc).isoformat()))
        conn.execute("UPDATE p4_extracted_observations SET review_status=? WHERE obs_id=?", (stored_status, req.obs_id))
        if obs:
            conn.execute(
                "UPDATE dq_issues SET review_status=? WHERE source_reference=?",
                ("CONFIRMED_HANDLED" if req.review_status in ("PUBLISHED", "REJECTED") else req.review_status, f"OBS_UID::{obs['obs_uid']}"),
            )
    conn.close()
    return {"ok": True}


class GovernanceAcknowledgeRequest(BaseModel):
    target_type: str
    target_id: str


@app.post("/api/governance/acknowledge")
def acknowledge_governance_item(req: GovernanceAcknowledgeRequest, request: Request) -> dict:
    """Close a manual task without asserting that isolated data is valid or published."""
    from contextlib import closing
    with closing(get_rw_conn()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if req.target_type == 'OBSERVATION':
            target = conn.execute("SELECT obs_id FROM p4_extracted_observations WHERE CAST(obs_id AS TEXT)=? AND review_status NOT IN ('PUBLISHED','DEMO_GAP_HIDDEN')", (req.target_id,)).fetchone()
            kind = 'OBSERVATION_ACK'
        elif req.target_type == 'COLLECTION_BATCH':
            target = None
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='p4_pending_custom'").fetchone():
                target = conn.execute('SELECT dataset_id FROM p4_pending_custom WHERE dataset_id=?', (req.target_id,)).fetchone()
            kind = 'COLLECTION_ACK'
        else:
            raise HTTPException(400, '非法处理对象')
        if not target:
            raise HTTPException(404, '待处理记录不存在')
        if conn.execute("SELECT 1 FROM audit_review_logs WHERE target_type=? AND target_id=? AND action='CONFIRMED_HANDLED'", (kind, req.target_id)).fetchone():
            return {'ok': True, 'changed': False}
        conn.execute('INSERT INTO audit_review_logs(target_type,target_id,action,reviewer,comment,created_at) VALUES (?,?,?,?,?,?)',
                     (kind, req.target_id, 'CONFIRMED_HANDLED', getattr(request.state,'research_user',None) or '本机操作员', '人工确认已处理；不改变发布或隔离状态。', datetime.now(timezone.utc).isoformat()))
    return {'ok': True, 'changed': True}


@app.post("/api/governance/review-dq")
def api_review_dq(req: ReviewDQRequest, request: Request) -> dict:
    if req.review_status not in ("CONFIRMED_HANDLED", "OPEN_MONITORED", "PENDING_REVIEW"):
        raise HTTPException(400, "非法状态")
    conn = get_rw_conn()
    from contextlib import closing
    with closing(conn), conn:
        conn.execute('BEGIN IMMEDIATE')
        issue=conn.execute("SELECT * FROM dq_issues WHERE issue_id=?",(req.issue_id,)).fetchone()
        if not issue: raise HTTPException(404,"异常不存在")
        if req.review_status=="CONFIRMED_HANDLED" and str(issue["source_reference"] or "").startswith("OBS_UID::"):
            obs=conn.execute("SELECT review_status FROM p4_extracted_observations WHERE obs_uid=?",(issue["source_reference"][9:],)).fetchone()
            if obs and obs["review_status"]!="PUBLISHED": raise HTTPException(400,"关联数据尚未通过校验，不能标为已处理")
        if issue['review_status']==req.review_status:return {'ok':True,'changed':False}
        conn.execute('INSERT INTO audit_review_logs(target_type,target_id,action,reviewer,comment,created_at) VALUES (?,?,?,?,?,?)',('DQ_ISSUE',str(req.issue_id),req.review_status,getattr(request.state,'research_user',None) or '本机操作员','',datetime.now(timezone.utc).isoformat()))
        conn.execute("UPDATE dq_issues SET review_status=? WHERE issue_id=?", (req.review_status, req.issue_id))
    conn.close()
    return {"ok": True}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def serve_spa():
    return FileResponse(
        os.path.join(STATIC_DIR, "index.html"),
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )
