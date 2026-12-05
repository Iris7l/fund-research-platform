"""Dated SZSE fund shares and publicly disclosed per-unit NAV, with raw-source lineage."""
import hashlib
import json
from functools import cached_property
import re
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from app.collection_support import CollectionRejected
from app.research_documents import URLS, decode_document

REPORT = "https://www.szse.cn/api/report/ShowReport/data"
VOLUME_PAGE = "https://www.szse.cn/market/fund/volume/etf/index.html"
NAV_PAGE = "https://fund.eastmoney.com/cnjy_jzzzl.html"
TREND = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
CATEGORIES = ("ETF", "LOF", "不动产基金")
SZSE = re.compile(r"深圳证券交易所|深交所|深市|深圳市场|\bSZSE\b", re.I)
DATES = re.compile(r"(?<!\d)(20\d\d)[年./-](\d{1,2})[月./-](\d{1,2})日?(?!\d)")
AUM = re.compile(r"资产(?:管理)?规模|资产净值|净资产|管理规模|\bAUM\b", re.I)
REFERENCE = re.compile(r"IOPV|iNAV|盘中(?:参考|估算|估计)?净值|参考净值|实时单位净值", re.I)


@dataclass
class Request:
    categories: tuple
    codes: tuple
    start: date | None
    end: date | None
    shares: bool
    nav: bool
    gaps: tuple
    realtime: bool


def parse_request(text, url=None):
    parts = urlparse(url or "")
    path = parts.path.lower()
    portal = parts.hostname in {"www.szse.cn", "docs.static.szse.cn"} and "/fund/volume/" in path
    q = URLS.sub(" ", text)
    if url and not portal or not (portal or SZSE.search(q)):
        return None
    if re.search(r"上交所|沪深|上海证券交易所|港交所", q):
        return None
    if not portal and not re.search(r"基金|ETF|LOF|REIT|净值|份额", q, re.I):
        return None
    excluded_nav = REFERENCE.sub(" ", AUM.sub(" ", q))
    nav = bool(re.search(r"净值|\bNAV\b", excluded_nav, re.I))
    shares = bool(re.search(r"份额规模|份额总数|总份额|份额数量|股本|规模|流通份额", AUM.sub(" ", q))) or (portal and not q.strip())
    if not (shares or nav or REFERENCE.search(q) or AUM.search(q)):
        return None
    if nav and re.search(r"增长率|变动率|收益率|净值回撤|累计净值", q):
        return None
    categories = tuple(k for k in CATEGORIES if (k in q.upper() or k == "不动产基金" and re.search("REIT|基础设施", q, re.I)))
    if not categories and portal:
        categories = tuple(k for k, token in zip(CATEGORIES, ("etf", "lof", "reits")) if "/"+token+"/" in path)
    codes = tuple(dict.fromkeys(re.findall(r"(?<!\d)\d{6}(?!\d)", q)))
    try:
        days = [date(int(y), int(m), int(d)) for y,m,d in DATES.findall(q)]
    except ValueError:
        raise CollectionRejected("日期无效，请给出实际存在的交易日期。", "NEEDS_INPUT")
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    if not days and ("昨日" in q or "昨天" in q): days = [today-timedelta(days=1)]
    if not days and ("今日" in q or "今天" in q): days = [today]
    if not days and re.search(r"20\d{2}|近[一二三十\d]+[年月周天]|上(?:周|月|年)|过去|历史|历年|本月|今年",q):
        raise CollectionRejected("请给出需要的起止交易日期，便于核对每个交易日的披露。", "NEEDS_INPUT")
    if len(days)>2 or len(days)==2 and (days[1]<days[0] or (days[1]-days[0]).days>31):
        raise CollectionRejected("单次查询支持按日期顺序最多 31 天，请缩小或更正日期范围。","NEEDS_INPUT")
    if not codes and not re.search(r"全(?:部|市场)|所有|各只",q) and re.search(r"(?:华夏|易方达|嘉实|南方|博时|沪深300|深证100|中证\d+|创业板指|科创\d+)|[\u4e00-\u9fff]{2,}(?:混合|联接|精选)", q):
        raise CollectionRejected("这看起来是指定产品。请补充六位场内基金代码，以区分不同产品与份额。", "NEEDS_INPUT")
    gaps = []
    realtime = bool(re.search(r"实时|即时|盘中|IOPV|iNAV",q,re.I))
    if realtime: gaps.append("盘中实时份额和参考净值（IOPV）未接入可核验行情源；公开报表为日度披露。")
    if AUM.search(q): gaps.append("以金额计量的基金资产净值需按管理人披露核对，交易所场内份额不能代替该金额。")
    if not (shares or nav):
        raise CollectionRejected(" ".join(gaps) or "请说明需要的规模口径。","NEEDS_INPUT")
    return Request(categories or CATEGORIES,codes,days[0] if days else None,days[-1] if days else None,shares,nav,tuple(gaps),realtime)


@dataclass
class Source:
    url: str
    content: bytes
    fmt: str
    label: str

    @cached_property
    def doc_id(self):
        return "DOC_SZSE_" + hashlib.sha256(self.url.encode()+b"\0"+self.content).hexdigest()[:24]


def number(value):
    try:
        x=Decimal(str(value).replace(",","").strip())
        return float(x) if x.is_finite() and x>=0 else None
    except InvalidOperation:
        return None


def report_url(category, start, end, codes=(), page=1):
    params={"SHOWTYPE":"JSON","CATALOGID":"scsj_fund_jjgm","jjlb":category,"txtStart":start.isoformat(),"txtEnd":end.isoformat(),"PAGENO":page}
    if len(codes)==1: params["txtDm"]=codes[0]
    return REPORT+"?"+urlencode(params)


def report_page(fetch, url):
    r=fetch(url)
    if r.status_code in (401,403,429): raise CollectionRejected(f"交易所访问受限（HTTP {r.status_code}）。","RESTRICTED_LOGGED")
    r.raise_for_status()
    blocks=r.json()
    block=next((x for x in blocks if x.get("metadata",{}).get("catalogid")=="scsj_fund_jjgm"),None)
    if not block: raise CollectionRejected("交易所响应没有基金规模报表。","SOURCE_ERROR")
    meta=block["metadata"]
    if "万份" not in str(meta.get("cols",{}).get("current_size","")): raise CollectionRejected("交易所规模字段单位发生变化，需要重新核对。","SOURCE_ERROR")
    return meta,block["data"],Source(str(r.url),r.content,"JSON","深交所基金份额规模")


def share_records(fetch, request, day0, day1, category):
    def get(page):
        url=report_url(category,day0,day1,request.codes,page)
        meta,rows,src=report_page(fetch,url)
        if int(meta["pageno"])!=page: raise CollectionRejected("交易所返回的页码与请求不一致。","SOURCE_ERROR")
        return meta,rows,src
    meta,first,source=get(1)
    total=int(meta["recordcount"]); pages=int(meta["pagecount"])
    if pages>100 or total>20000: raise CollectionRejected("区间的交易所记录过多，请缩短日期范围或指定基金。","NEEDS_INPUT")
    blocks=[(meta,first,source)]
    if pages>1:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(copy_context().run,get,page) for page in range(2,pages+1)]
            try:
                for f in futures: blocks.append(f.result())
            finally:
                for f in futures: f.cancel()
    seen=set(); data=[]; sources=[]
    for m,items,src in blocks:
        if int(m["recordcount"])!=total: raise CollectionRejected("取数期间官方报表发生更新，请重新采集。","SOURCE_CHANGED")
        sources.append(src)
        for item in items:
            code=str(item["fund_code"]).strip(); day=date.fromisoformat(item["size_date"])
            if (code,day) in seen or not day0<=day<=day1 or not re.fullmatch(r"\d{6}",code):
                raise CollectionRejected("交易所记录日期、代码或分页重复，未接受这组结果。","SOURCE_ERROR")
            seen.add((code,day))
            if request.codes and code not in request.codes: continue
            # current_size can legitimately be zero.
            size=number(item["current_size"])
            if size is None: raise CollectionRejected("交易所规模值缺失或无效。","SOURCE_ERROR")
            data.append({"fund_code":code,"fund_name":item["security_short_name"].strip(),"category":category,
                         "size_date":day.isoformat(),"shares_10k":size,"shares_source":src.url,"shares_doc":src.doc_id})
    if len(seen)!=total: raise CollectionRejected("交易所公布总数与收到的唯一记录数不一致。","SOURCE_ERROR")
    return data,sources


def listed_nav(content, ctype=""):
    soup=BeautifulSoup(decode_document(content,ctype),"html.parser")
    table=soup.select_one("table#oTable")
    if not table: raise CollectionRejected("净值页没有披露目标表格。","NO_DATA")
    rows=table.find_all("tr")
    def cells(row): return [c.get_text(" ",strip=True) for c in row.find_all(["th","td"],recursive=False)]
    if len(rows)<3: raise CollectionRejected("净值表为空。","NO_DATA")
    header=cells(rows[0]); sub=cells(rows[1]); dates=[s for s in header if re.fullmatch(r"\d{4}-\d\d-\d\d",s)]
    if "基金代码" not in header or len(dates)!=2 or sub[:4]!=["单位净值","累计净值"]*2:
        raise CollectionRejected("净值表列名或日期发生变化。","SOURCE_ERROR")
    ci=header.index("基金代码"); base=header.index(dates[0]); values={}
    for row in rows[2:]:
        cols=cells(row)
        if len(cols)<=base+3 or not re.fullmatch(r"\d{6}",cols[ci]): continue
        for j,day in enumerate(dates):
            val=number(cols[base+2*j])
            if val is None: continue
            key=(cols[ci],day)
            if key in values and values[key]!=val: raise CollectionRejected("同一基金和日期的净值存在冲突。","SOURCE_ERROR")
            values[key]=val
    return values


def published_nav_history(content, expected_code):
    """Read only literal public declarations in a fund's daily NAV series."""
    source=decode_document(content,"")
    decoder=json.JSONDecoder()
    def declaration(name):
        found=re.search(r"\bvar\s+"+name+r"\s*=\s*",source)
        if not found: raise CollectionRejected("产品页缺少历史净值字段。","NO_DATA")
        return decoder.raw_decode(source[found.end():])[0]
    if declaration("fS_code")!=expected_code:
        raise CollectionRejected("所取产品的代码与请求不一致。","SOURCE_ERROR")
    entries=declaration("Data_netWorthTrend")
    if not isinstance(entries,list) or not entries:
        raise CollectionRejected("该产品没有披露单位净值系列。","NO_DATA")
    points={}
    for row in entries:
        if not isinstance(row,dict) or not isinstance(row.get("x"),int):
            raise CollectionRejected("净值系列的时间字段无效。","SOURCE_ERROR")
        day=datetime.fromtimestamp(row["x"]/1000,ZoneInfo("Asia/Shanghai")).date().isoformat()
        val=number(row.get("y"))
        if val is None: continue
        if day in points and points[day]!=val:
            raise CollectionRejected("该基金同一估值日出现冲突数值。","SOURCE_ERROR")
        points[day]=val
    return [{"基金代码":expected_code,"日期":day,"单位净值":val} for day,val in sorted(points.items())]


def supplement_nav(fetch, missing, values, refs, sources):
    """Read the public all-funds table as data, including LOFs omitted from the listed table."""
    decoder=json.JSONDecoder()
    wanted={code for code,_ in missing}
    for page in range(1,7):
        params={"t":1,"lx":1,"sort":"bzdm,desc","page":f"{page},5000","onlySale":0}
        url="https://fund.eastmoney.com/Data/Fund_JJJZ_Data.aspx?"+urlencode(params)
        r=fetch(url);r.raise_for_status()
        text=decode_document(r.content,r.headers.get("content-type",""))
        def field(name):
            m=re.search(r"(?:[,{]\s*)"+name+r"\s*:\s*",text)
            if not m: raise ValueError("公开净值表缺少 "+name)
            return decoder.raw_decode(text[m.end():])[0]
        days=field("showday")
        if len(days)!=2 or not all(isinstance(d,str) and date.fromisoformat(d).isoformat()==d for d in days): raise ValueError("净值表日期有误")
        if not set(days) & {d for _,d in missing}: break
        if int(field("curpage"))!=page: raise ValueError("净值页码不匹配")
        entries=field("datas")
        src=Source(str(r.url),r.content,"JS","天天基金每日开放式基金净值表"); sources.append(src)
        page_codes=[]
        for v in entries:
            if not isinstance(v,list) or len(v)<17 or not re.fullmatch(r"\d{6}",str(v[0])): continue
            code=v[0];page_codes.append(code)
            if code not in wanted or re.search(r"货币|现金宝",str(v[1])): continue
            for i,day in enumerate(days):
                key=(code,day)
                if key not in missing: continue
                # Some products explicitly display a per-cell date alongside a quote.
                # Only a clean numeric entry under the requested date is admissible.
                val=number(v[3+2*i])
                if val is None: continue
                values[key]=val;refs[key]=src
        if page>=int(field("pages")) or not page_codes: break
        if page_codes==sorted(page_codes,reverse=True) and min(page_codes)<=min(wanted): break


def collect(request, fetch):
    today=datetime.now(ZoneInfo("Asia/Shanghai")).date()
    until=request.end or today
    since=request.start
    sources=[]; notes=list(request.gaps); issues=[]; rows=[]; counts={}
    if since is None:
        # A multi-day response is not guaranteed to be sorted by date. Probe exact
        # market dates, newest first; never infer the latest day from page one.
        for offset in range(16):
            day=today-timedelta(days=offset)
            if day.weekday()>4: continue
            _,items,_=report_page(fetch,report_url(request.categories[0],day,day))
            if items:
                since=until=day
                break
        if since is None: raise CollectionRejected("最近十六天未查询到所选市场的日度披露。","NO_DATA")
    for cat in request.categories:
        try:
            group,raw=share_records(fetch,request,since,until,cat)
        except (CollectionRejected, ValueError, KeyError, OSError) as exc:
            issues.append(f"{cat} 份额未取得：{exc}");continue
        except Exception as exc:
            issues.append(f"{cat} 份额来源连接失败（{type(exc).__name__}）。");continue
        counts[cat]=len(group);rows.extend(group);sources.extend(raw)
    if not rows: raise CollectionRejected(" ".join(issues) or "所选交易日期及基金范围没有官方份额披露。","NO_DATA" if not issues else "SOURCE_ERROR")
    nav_values={}; nav_sources={}
    if request.nav:
        try:
            r=fetch(NAV_PAGE);r.raise_for_status(); src=Source(str(r.url),r.content,"HTML","天天基金场内交易基金净值表")
            nav_values=listed_nav(r.content,r.headers.get("content-type",""))
            sources.append(src);nav_sources=dict.fromkeys(nav_values,src)
        except Exception as exc: issues.append(f"场内基金净值表未能读取（{type(exc).__name__}）。")
        missing_nav={(r["fund_code"],r["size_date"]) for r in rows if (r["fund_code"],r["size_date"]) not in nav_values}
        if not request.codes and missing_nav:
            try: supplement_nav(fetch,missing_nav,nav_values,nav_sources,sources)
            except Exception as exc: issues.append(f"增补净值表读取未完成（{type(exc).__name__}）。")
        # Historical observations outside the two-day market table are available
        # by code. Never perform thousands of individual requests for one snapshot.
        if 0<len(request.codes)<=8:
            for code in request.codes:
                if not any(r["fund_code"]==code and (code,r["size_date"]) not in nav_values for r in rows): continue
                try:
                    response=fetch(TREND.format(code=code))
                    response.raise_for_status()
                    history=published_nav_history(response.content,code)
                    src=Source(str(response.url),response.content,"JS","天天基金产品披露的历史单位净值")
                    sources.append(src)
                    for point in history:
                        day=point["日期"]
                        if since.isoformat() <= day <= until.isoformat():
                            key=(code,day)
                            if key not in nav_values:
                                nav_values[key]=point["单位净值"];nav_sources[key]=src
                except Exception as exc: issues.append(f"{code} 历史净值未能读取（{type(exc).__name__}）。")
        for row in rows:
            # Exact date and observed exchange membership are both required.
            key=(row["fund_code"],row["size_date"]); ref=nav_sources.get(key)
            row.update(unit_nav=nav_values.get(key),nav_date=key[1] if ref else None,nav_source=ref.url if ref else None,nav_doc=ref.doc_id if ref else None)
    matches=sum(r.get("unit_nav") is not None for r in rows)
    if request.nav and matches!=len(rows): notes.append(f"有 {len(rows)-matches} 条未取得同日单位净值，保留空值。")
    if request.nav and not request.shares:
        rows=[r for r in rows if r["unit_nav"] is not None]
        if not rows: raise CollectionRejected("已核对市场范围，所查日期没有可匹配的单位净值；可指定一只基金和日期查询历史披露。","NO_DATA")
    missing=set(request.codes)-{r["fund_code"] for r in rows}
    if missing: notes.append("所选范围没有可核对的记录："+"、".join(sorted(missing))+"。")
    notes.extend(issues)
    return rows,sources,{"from":since.isoformat(),"to":until.isoformat(),"category_counts":counts,
                          "size_rows":sum(counts.values()),"same_date_nav_rows":matches,"gaps":notes,"realtime":False}


def alternate_history_scope(url, instruction):
    """Equivalent public product disclosure for an explicitly requested unit-NAV interval."""
    from urllib.parse import parse_qs
    parsed=urlparse(url)
    if parsed.hostname!='api.fund.eastmoney.com' or parsed.path.lower()!='/f10/lsjz':return None
    text=URLS.sub(' ',instruction)
    if not re.search(r'净值|net asset value|\bnav\b',text,re.I) or re.search(r'累计|增长|收益|分红|申购|赎回|价格',text):return None
    params={k.casefold():v for k,v in parse_qs(parsed.query).items()}
    code=params.get('fundcode',[''])[0]
    if not re.fullmatch(r'\d{6}',code) or params.get('pageindex',['1'])!=['1']:return None
    try:
        start=date.fromisoformat(params['startdate'][0]);end=date.fromisoformat(params['enddate'][0]);page_size=int(params.get('pagesize',['20'])[0])
    except (ValueError,KeyError):return None
    if not 1<=(end-start).days+1<=min(366,page_size):return None
    named=set(re.findall(r'(?<!\d)\d{6}(?!\d)',text))
    if named and named!={code}:return None
    return code,start.isoformat(),end.isoformat()
