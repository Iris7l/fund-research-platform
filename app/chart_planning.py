"""Match a chart request to the actual BI catalog and verify an optional exact local plan."""
import re
from .research_documents import keywords, plain

ALIASES={
 "total_nav_trn_rmb":("公募基金资产规模","公募基金总规模","公募总规模","公募基金总净值","国内公募规模"),
 "aum_total_bn":("总aum","管理资产总规模","资产管理总规模","期末总管理规模"), "fee_aum_bn":("计费aum","计费资产规模","收费aum"),
 "rev_total_mn":("营业收入","总营收"),"net_income_mn":("净利润",),
 "net_assets_usd_bn":("基金净资产","基金市场规模"),"net_flows_usd_bn":("基金净流入","净资金流"),
 "fund_count":("基金数量","基金只数"),"total_assets_usd_bn":("受托资产规模",),
 "holder_count":("持有机构数","重仓机构数"),"total_value_bn":("合计持仓市值",),
 "scale_trn_rmb":("etf规模","etf净值规模"),"net_inflow_bn_rmb":("etf净流入",),
 "nav":("单位净值","历史净值","net asset value"),"return_pct":("收益率","回报率"),
}
def compact(s): return re.sub(r"[\W_]+","",plain(s).lower())
def measure_score(q,f):
    key=f["key"]; label=f.get("label") or key
    names=[label,key,*ALIASES.get(key,())]
    if "/" in label:
        parts=label.split("/")
        tail=re.search(r"[A-Za-z]+$",parts[-1])
        if tail: names.append(parts[0]+tail[0])
    names=[compact(n) for n in names if len(compact(n))>=2]
    exact=max((len(n) for n in names if n in compact(q)),default=0)
    shared=keywords(q)&keywords(label)
    return (12+min(exact,15) if exact else 0) + min(5,len(shared))

def rank_catalog(q,datasets):
    ranked=[]
    for d in datasets:
        if not d.get("row_count"): continue
        numeric=[f for f in d["fields"] if f["kind"]=="number"]
        if not numeric: continue
        measures=sorted(((measure_score(q,f),f) for f in numeric),key=lambda a:-a[0])
        name_score=2*len(keywords(q)&keywords(d["name"]))+len(keywords(q)&keywords(d.get("description","")))
        if compact(d["id"]) in compact(q):name_score+=30
        ranked.append((name_score+sum(s for s,f in measures[:2]),d,measures))
    return sorted(ranked,key=lambda row:-row[0])

def local_plan(q,ranked,fetch_values):
    """Accept clear requests only. An unknown entity, unit, or aggregation needs clarification."""
    if not ranked: return None
    score,ds,fields=ranked[0]
    chosen=[f for weight,f in fields if weight>=14]
    if not (1<=len(chosen)<=2) or (len(ranked)>1 and score-ranked[1][0]<3): return None
    measures=[f["key"] for f in chosen]
    dims=[f for f in ds["fields"] if f["kind"]!="number"]
    time_f=next((f["key"] for f in dims if f["kind"]=="date"),None)
    trend=bool(re.search(r"趋势|走势|历年|逐年|按年|历史|折线|time.series|trend",q,re.I))
    years=re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)",q)
    match={};start=end=""
    if years:
        if not time_f: return None
        if len(set(years))==1 and time_f=="year": match[time_f]=years[0]
        elif time_f=="year": start,end=min(years),max(years)
        else: start,end=min(years),max(years)+"-12-31"
    if trend and not time_f: return None
    dimensions={f["key"]:f for f in dims}
    preferred=("name_cn","market_name_cn","inst_name_cn","issuer_name","fund_name","stock_name","etf_category","category","fund_type","issuer")
    x=time_f if trend else next((k for k in preferred if k in dimensions),None)
    if not x: x=time_f or next((f["key"] for f in dims if not f["key"].endswith("_id")),None)
    if not x:return None
    # Keep fallback literal. Never drop requested companies, periods or filters silently.
    recognized=q.casefold()
    for term in [ds['name'],ds['id'],*(x for f in chosen for x in (f['key'],f['label'],*ALIASES.get(f['key'],())))]:
        recognized=recognized.replace(term.casefold(),"")
    for f in dims:
        if f["key"] in ("year","period") or len(dims)>30:continue
        members=[v for v in fetch_values(ds["id"],f["key"]) if 2<=len(str(v))<=50 and not str(v).isdigit() and str(v).casefold() in q.casefold()]
        if members:
            # Multiple requested entities need grouped/filtered query semantics handled by the model.
            if len(members)>1:return None
            val=str(members[0]);match[f["key"]]=val;recognized=recognized.replace(val.casefold(),"")
    if x in match and not trend:return None
    known=sorted(set(re.findall(r"[A-Za-z]{2,}|[\u3400-\u9fff]",ds["name"]+" "+ds.get("description",""))),key=len,reverse=True)
    for term in ("前十","前五","前","绘制","画一张","画","做一张","生成","图表","对比","比较","展示","分别","按","历年","逐年","历史","走势","趋势","折线图","折线","柱状图","柱状","排行","排名","升序","降序","各","最","查看","请","的","和","与","及","个","年","至","到",*known):
        recognized=recognized.replace(term.casefold(),"")
    if re.search(r"[a-z]{2,}|[\u3400-\u9fff]{2,}",recognized):return None
    if not trend and time_f and time_f not in match and not start and len(fetch_values(ds["id"],time_f))>1:return None
    if ds["id"]=="global_fund_market_flows" and "fund_type" not in match:
        options=fetch_values(ds["id"],"fund_type")
        totals=[s for s in options if str(s).startswith("全部")]
        if len(totals)!=1:return None
        match["fund_type"]=totals[0]
    if ds["id"]=="v_p4_published" and not {"metric_code","unit_raw"}<=set(match):return None
    n=re.search(r"(?:前\s*|top\s*)(\d{1,2})",q,re.I)
    return dict(title=q.strip()[:64]+"（本地字段匹配）",dataset=ds["id"],kind="line" if trend else "bar",x=x,
                group=None,measures=measures,aggregation="avg",match=match,sort_dir="asc" if trend else "desc",
                top_n=int(n[1]) if n else 60,date_field=time_f,start=start,end=end)



def requested_limit(request):
    match = re.search(r"(?:前|后|最近|最新|top|bottom|last)\s*([0-9]{1,4}|[一二三四五六七八九十两]{1,3})(?:名|家|只|个|期|年|天|条)?", request, re.I)
    if not match:
        return 60
    token = match[1]
    digits = dict(zip("一二三四五六七八九", range(1,10)), 两=2)
    if token.isdigit():
        number = int(token)
    elif "十" in token:
        tens, units = token.split("十", 1)
        number = 10 * digits.get(tens, 1) + digits.get(units, 0)
    else:
        number = digits.get(token, 60)
    return min(60, max(1, number))


def filed_chart_request(q,ranked):
    """Bind a product/date request to values actually published by the exchange collector."""
    from contextlib import closing
    from app.db import get_ro_conn
    from app.research_lookups import filed_fund_metric, filed_tables
    scope=filed_fund_metric(q)
    if not scope or re.search(r'前[五十\d]|历史最高|自定义|预测|以外|以[前后]|之[前后]|之外|占比|每周|每月|按月|按季',q):return None
    code,metric,dates=scope
    allowed={d['id'] for _,d,_ in ranked};options=[]
    with closing(get_ro_conn()) as conn:
        for table,fields in filed_tables(conn):
            if table not in allowed or metric not in fields:continue
            stmt=f'SELECT size_date,"{metric}" FROM "{table}" WHERE fund_code=? AND size_date BETWEEN ? AND ? AND "{metric}" IS NOT NULL ORDER BY size_date'
            points=dict(conn.execute(stmt,(code,dates[0],dates[-1])))
            if points:options.append((table,points))
    if not options:return None
    table,points=max(options,key=lambda pair:len(pair[1]))
    if any(any(points.get(day)!=value for day,value in other.items()) for _,other in options):
        raise ValueError('同一范围涉及多张各有不同记录的已发布表，请选择需要使用的数据集。')
    kind='table' if '表格' in q else ('bar' if '柱' in q else 'line')
    return dict(title=q.strip()[:64],dataset=table,kind=kind,x='size_date',group=None,measures=[metric],aggregation='avg',match={'fund_code':code},date_field='size_date',start=dates[0],end=dates[-1],sort_dir='asc')
