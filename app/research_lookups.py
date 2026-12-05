"""Resolve unambiguous single observations using the research dictionary and its source records."""
import re
from contextlib import closing

from app.db import execute_safe_readonly_sql, get_ro_conn

# Lookup only after the entity, metric, year and complete question are accounted for.
# Additional conditions, comparisons and unit conversions go to the main query engine.
POLITE = re.compile(r"请问|请查一下|请查|请查询|帮我查一下|帮我查|我想知道|查询|查一下|是多少|有多少|多少|是什么|是|为|的|在|年|请|查|指标|数值|数据|[\s，,、？?。.：:()（）-]+")
YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?:年)?(?!\d)")
PRODUCT_LIST = re.compile(
    r"(?:请问|请|帮我|麻烦|查询|查看|查一下|查查|列出|看看|查|\s)*"
    r"(?P<managers>[\u3400-\u9fff、，,\s]{2,60}?)"
    r"(?:旗下的?|管理的|的)?(?:都有|有)?(?:哪些|什么|哪几只|哪几个)?"
    r"(?P<kind>保险资产管理|保险资管|资产管理|资管)?产品"
    r"(?:的?(?:列表|清单)|都?有哪些|有哪些|有什么)?[呢吗？?。\s]*"
)


def norm(text):
    return str(text or "").casefold().strip()


def catalog_product_list(question):
    """Resolve simple manager product lists against the published product directory."""
    request = PRODUCT_LIST.fullmatch(question.strip())
    if not request:
        return None
    names = re.split(r"或者|以及|[、，,和或与]", request["managers"])
    # For an asset-management product list, a brand may have several manager
    # names in the directory. Return each registered name alongside the product.
    names = [re.sub(r"(?:资管|资产管理)$", "", s.strip()) if request["kind"] else s.strip() for s in names]
    if not all(re.fullmatch(r"[\u3400-\u9fff]{2,24}", name) for name in names):
        return None
    names = list(dict.fromkeys(names))
    conditions = " OR ".join("instr(manager_name, ?) > 0" for name in names)
    params = list(names)
    if request["kind"]:
        conditions = "(" + conditions + ") AND instr(product_category, ?) > 0"
        params.append("保险资管" if request["kind"].startswith("保险") else "资管")
    stmt = ("SELECT product_code, product_name, manager_name, product_category, source_schema, source_table "
            "FROM warehouse_product_master WHERE " + conditions + " ORDER BY product_code, product_name")
    result = execute_safe_readonly_sql(stmt, params, max_rows=2000)
    rows = result["rows"]
    if not rows or result["truncated"] or not all(any(name in row["manager_name"] for row in rows) for name in names):
        return None
    with closing(get_ro_conn()) as conn:
        sql = stmt
        for value in params:
            sql = sql.replace("?", conn.execute("SELECT quote(?)", (value,)).fetchone()[0], 1)
    scope = "管理人登记名称含“" + "”或“".join(names) + "”"
    if request["kind"]:
        scope += "，产品分类含“" + params[-1] + "”"
    answer = f"在已入库产品目录中查到 {len(rows)} 条记录（{scope}）。明细列出了各产品的登记管理人。"
    return dict(ok=True, used_live_llm=False, llm_backend="verified_sql", intent="PRODUCT_DIRECTORY",
                mode="enhanced_v2", query_scope="all", is_refusal=False, sql=sql, facts=rows,
                natural_answer=answer, fact_summary=answer, source_caption="数仓产品主表",
                scope_caption=scope, caliber_warnings=[], incomparable_groups=[], markdown_export=answer)


def labels(record):
    chinese=record["metric_name_cn"]
    return (chinese, re.sub(r"[（(].*?[）)]","",chinese).strip(), record["metric_code"], record["metric_name_en"])


def verified_point(question, meta):
    years=YEAR.findall(question)
    if len(years)!=1: return None
    clean=YEAR.sub("",norm(question),count=1)
    for m in sorted(meta["metrics"].values(),key=lambda x:-len(x["metric_name_cn"])):
        token=next((norm(a) for a in labels(m) if a and norm(a) in clean),None)
        if not token: continue
        leftover=clean.replace(token,"",1)
        matches=[]
        for entity in meta["entities"].values():
            names=[entity["name_cn"],entity["name_en"],entity["entity_id"]]
            names.extend(a["alias_text"] for a in meta["aliases"] if a["entity_id"]==entity["entity_id"])
            for alias in sorted({norm(v) for v in names if v},key=len,reverse=True):
                if alias in leftover and not POLITE.sub("",leftover.replace(alias,"",1)):
                    matches.append(entity);break
        if len(matches)!=1: continue
        e=matches[0]; year=int(years[0]); code=m["metric_code"]
        stmt="""SELECT e.name_cn AS 机构名称,f.entity_id AS 机构代码,f.period_year AS 年份,m.metric_name_cn AS 指标,
                       f.value_std AS 标准数值,m.standard_unit_cn AS 单位,f.source_id AS 数据源,
                       f.source_url AS 原文网址,f.accession_no AS 凭证号
                FROM fact_observations f JOIN entities e ON e.entity_id=f.entity_id
                JOIN metric_dictionary m ON m.metric_code=f.metric_code
                WHERE f.entity_id=? AND f.metric_code=? AND f.period_year=? AND f.value_std IS NOT NULL"""
        if m.get("is_derived"):
            stmt = stmt.replace("f.accession_no AS 凭证号", """f.accession_no AS 凭证号,
                (SELECT part.source_url FROM fact_lineage l JOIN fact_observations part ON part.obs_id=l.parent_obs_id
                 WHERE l.derived_obs_id=f.obs_id AND l.role='denominator') AS 分母原文网址,
                f.source_field AS 计算口径""").replace("f.source_url AS 原文网址","f.source_url AS 分子原文网址")
        with closing(get_ro_conn()) as c:
            rows=[dict(r) for r in c.execute(stmt,(e["entity_id"],code,year))]
            if len(rows)!=1: return None
            literals=[c.execute("SELECT quote(?)",(v,)).fetchone()[0] for v in (e["entity_id"],code,year)]
        bound=stmt
        for v in literals: bound=bound.replace("?",v,1)
        r=rows[0]; answer=f"{r['机构名称']} {year} 年的{r['指标']}为 {r['标准数值']:,.12g} {r['单位']}。"
        return {"ok":True,"used_live_llm":False,"llm_backend":"verified_sql","intent":"SINGLE_POINT_LOOKUP",
                "is_refusal":False,"mode":"enhanced_v2","query_scope":"all","sql":bound,"facts":rows,
                "natural_answer":answer,"fact_summary":answer,"source_caption":r["数据源"],"scope_caption":"按主体、标准指标和年度精确查询",
                "caliber_warnings":[],"incomparable_groups":[],"markdown_export":answer+"\n\n数据源："+r["数据源"]}
    return None


def holdings_directory(conn):
    inventories=[("ltc_asset_allocation","inst_code,inst_name_cn,year","中长期资金主体代码、名称及实际有数年份"),
                 ("global_fund_market_flows","market_code,fund_type","市场和该市场实际收录的基金类型"),
                 ("sec_nport_fund_flows","fund_name","N-PORT 已披露的完整基金名称"),
                 ("field_mappings","source_id","已登记的字段映射来源"),
                 ("warehouse_product_master","product_category","数仓真实产品分类，上市地见产品分类，投资方向见资产类别")]
    lines=[]
    for table,cols,label in inventories:
        items=conn.execute(f"SELECT DISTINCT {cols} FROM {table} ORDER BY 1 LIMIT 100").fetchall()
        lines.append(label+"："+"；".join(" / ".join(str(x) for x in r) for r in items))
    return "\n".join(lines)


def summary_supported(text, rows):
    """Any numerical claim in prose must be present, at its displayed precision, in the result."""
    from decimal import Decimal, InvalidOperation
    find=re.compile(r"(?<![a-zA-Z])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
    source=set()
    for r in rows[:10]:
        for k,v in r.items():
            if v is None or re.search(r"url|网址|凭证|链接|accession",str(k),re.I): continue
            for n in find.findall(str(v)):
                try: source.add(Decimal(n.replace(",","")))
                except InvalidOperation: pass
    for m in find.finditer(text):
        num=Decimal(m[0].replace(",",""))
        if num in source: continue
        if num.as_tuple().exponent<0 and any(abs(x-num)<=Decimal(5).scaleb(num.as_tuple().exponent-1) for x in source): continue
        return False
    return True


def documented_lookup(question, meta):
    """Resolve explicit catalogue policy or filing-structure questions from stored metadata."""
    if re.search(r"授权|合规|公有云|外部.{0,8}(?:模型|API)|外发|许可",question,re.I):
        matches=[]
        for src in meta['sources'].values():
            label=src['source_name']; tokens=[src['source_id'],re.split(r'[金融数据全终（(与 ]',label)[0]]
            tokens.extend(re.findall(r'[A-Za-z]{4,}',str(src['vendor'] or '')))
            if any(len(t)>=2 and t.casefold() in question.casefold() for t in tokens): matches.append(src)
        if len(matches)==1:
            src=matches[0];stmt='SELECT source_name AS 来源, access_status AS 接入状态, license_and_ai_constraints AS 已登记的使用约束 FROM data_sources WHERE source_id=?'
            return lookup_result(stmt,[src['source_id']],lambda r:'系统数据目录对'+r['来源']+'登记的使用约束为「'+r['已登记的使用约束']+'」。', '数据源目录', ['所引内容为本平台登记的使用约束，适用范围以本机构签署的授权文件为准。'])
    if '13f' in question.casefold() and re.search(r'为什么|为何|原因|缺失|为空',question):
        entities=[e for e in meta['entities'].values() if any(str(x).lower() in question.lower() for x in (e['name_cn'],e['name_en'],e['entity_id']) if x)]
        if len(entities)==1 and entities[0]['subsidiary_13f_name'] and not entities[0]['subsidiary_13f_cik']:
            stmt='SELECT name_cn AS 机构, subsidiary_13f_name AS 申报说明, governance_note AS 口径说明 FROM entities WHERE entity_id=?'
            return lookup_result(stmt,[entities[0]['entity_id']],lambda r:r['机构']+'的申报记录说明为「'+r['申报说明']+'」。','主体主数据',['以母公司和实际申报主体区分持仓统计。'])
    return None


def lookup_result(stmt, args, render, source, warnings):
    with closing(get_ro_conn()) as conn:
        rows=list(map(dict,conn.execute(stmt,args)))
        shown=stmt
        for value in args: shown=shown.replace('?',conn.execute('SELECT quote(?)',(value,)).fetchone()[0],1)
    if len(rows)!=1:return None
    answer=render(rows[0])
    return dict(ok=True,used_live_llm=False,llm_backend='verified_sql',intent='VERIFIED_LOOKUP',mode='enhanced_v2',query_scope='all',is_refusal=False,sql=shown,facts=rows,natural_answer=answer,fact_summary=answer,source_caption=source,scope_caption=source,caliber_warnings=warnings,incomparable_groups=[],markdown_export=answer)


def filed_fund_metric(question):
    """Recognize simple published observations, leaving comparisons and calculations to SQL planning."""
    from app.exchange_funds import DATES, AUM, REFERENCE
    from datetime import date
    codes=re.findall(r'(?<!\d)\d{6}(?!\d)',question)
    if len(codes)!=1 or AUM.search(question) or REFERENCE.search(question) or re.search(r'实时|盘中|预计|预测|未来|增长|累计|涨跌|收益|市价|回撤|复权|金额|成交|比较|对比|差|比率|排名|折算|总和|合计|平均|百万|亿份',question):return None
    metrics=[]
    if re.search(r'份额规模|总份额|份额数量|流通份额|(?:多少|几)万份',question):metrics.append('shares_10k')
    if re.search(r'单位净值|日终净值',question):metrics.append('unit_nav')
    if len(metrics)!=1:return None
    try: dates=[date(int(y),int(m),int(d)).isoformat() for y,m,d in DATES.findall(question)]
    except ValueError:return None
    if not dates or len(dates)>2 or dates[0]>dates[-1]:return None
    return codes[0],metrics[0],dates


def filed_tables(conn):
    import json
    return [(r['table_name'],{f['key'] for f in json.loads(r['fields_json'])}) for r in conn.execute('SELECT table_name,fields_json FROM bi_datasets_dynamic ORDER BY updated_at DESC,table_name') if re.fullmatch(r'ext_szse_[0-9a-f]{12}',r['table_name'])]


def filed_observation(question):
    scope=filed_fund_metric(question)
    if not scope or len(scope[2])!=1 or re.search(r'趋势|走势|天数|多少只|最高|最低|截至|之前|以后|以前|之后|以来|大于|小于|超过|低于|累计',question):return None
    code,metric,dates=scope;day=dates[0]
    src='shares_source' if metric=='shares_10k' else 'nav_source'; label='场内份额规模' if metric=='shares_10k' else '单位净值';unit='万份' if metric=='shares_10k' else '（原披露每份净值）'
    with closing(get_ro_conn()) as conn:
        matches=[]
        for table,fields in filed_tables(conn):
            if metric not in fields:continue
            stmt=f'SELECT fund_code AS 基金代码,fund_name AS 基金简称,size_date AS 日期,"{metric}" AS 数值,"{src}" AS 原文网址 FROM "{table}" WHERE fund_code=? AND size_date=? AND "{metric}" IS NOT NULL'
            hit=conn.execute(stmt,(code,day)).fetchone()
            if hit:matches.append((stmt,hit['数值']))
    if not matches or len({v for _,v in matches})!=1:return None
    return lookup_result(matches[0][0],[code,day],lambda r:f"{r['基金简称']}（{code}）{day} 的{label}为 {r['数值']:,.12g} {unit}。", '已发布的场内基金日度披露',[])
