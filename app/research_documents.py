"""Recognize published financial data in documents without relying on a site's hostname."""
import csv
import io
import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation
from datetime import date, datetime
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup

TOPICS = {
    "nav": ("净值", "淨值", "单位净值", "净资产值", "nav", "net asset value", "純資産価額", "基準価額", "dwjz", "ljjz", "unit value"),
    "assets": ("管理规模", "资产规模", "行业规模", "净资产", "资产净值", "aum", "net assets", "funds under management", "total assets", "純資産総額"),
    "shares": ("份额规模","份额总数","总份额","流通份额","基金份额数量","万份","shares outstanding","current size"),
    "size": ("基金规模","实时规模","场内规模"),
    "flows": ("net inflows", "net outflows", "资金流", "净流", "净销售", "申赎", "net sales", "retail sales", "retails sales", "net flow", "fund flow"),
    "returns": ("收益率", "涨跌", "日增长率", "回报", "return", "performance", "growth rate", "yield", "jzzzl"),
    "price": ("行情", "收盘", "开盘", "历史价格", "ohlc", "close", "price"),
    "holdings": ("持仓", "重仓", "投资组合", "holdings", "portfolio"),
    "reports": ("年报", "年度报告", "中期报告", "半年报", "季报", "定期报告", "annual report", "quarterly report", "interim report", "statistical release", "disclosure"),
    "rate": ("汇率", "利率", "exchange rate", "interest rate"),
    "fee": ("费用", "管理费", "托管费", "费率", "expense ratio", "management fee"),
    "trading": ("成交量", "成交额", "交易量", "交易额", "etf市场统计", "turnover", "volume traded", "trading volume"),
    "market": ("公募基金市场数据", "行业月度统计", "市场总貌", "行业统计", "基金数量", "number of funds", "investment trusts"),
}
DOC_SUFFIX = re.compile(r"\.(?:csv|tsv|xlsx?|pdf|json|xml|txt)(?:$|[?#])", re.I)
URLS = re.compile(r"https?://[^\s<>\"'，。；）)]+")
NUMBERS = re.compile(r"(?<![0-9A-Za-z])[-+]?(?:\d{1,3}(?:[, ]\d{3})+|\d+)(?:\.\d+)?")
IDENTIFIER = re.compile(r"基金代码|证券代码|机构代码|产品代码|识别码|(?:^|[_\s])(?:code|id|identifier|isin|ticker|cusip)(?:$|[_\s])|fundcode|schemecode", re.I)
DATE_FIELD = re.compile(r"日期|统计期|统计日|交易日|报告期|时间|年份|年月|fsrq|^(?:.*[_ ])?(?:date|period|year|month|quarter|time)(?:$|[_ ])",re.I)


def plain(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value)).replace("−", "-").replace("\u00ad", "")).strip()


def topics(text):
    value = plain(text).casefold().replace("-"," ").replace("_"," ")
    def present(token):
        if re.fullmatch(r"[a-z]{1,4}", token):
            return re.search(r"(?<![a-z])"+token+r"(?![a-z])",value) is not None
        return token in value
    found = {k for k, items in TOPICS.items() if any(present(t) for t in items)}
    if "size" in found and ("assets" in found or "shares" in found): found.discard("size")
    if "nav" in found and "assets" in found:
        # “基金资产净值” is an aggregate balance, “份额净值” is per unit.
        other = re.sub(r"(?:总|基金)?资产净值|净资产(?:总额)?", "", value)
        if not any(t in other for t in TOPICS["nav"]): found.discard("nav")
    return found


def calendar_key(value):
    text = plain(value)
    if not text: return ""
    for fmt in ("%Y-%m-%d","%Y/%m/%d","%Y年%m月%d日","%d-%b-%Y","%d-%B-%Y","%b %d, %Y","%B %d, %Y","%Y年%m月","%Y-%m","%b %Y","%B %Y"):
        try:
            result = datetime.strptime(text, fmt)
            return result.strftime("%Y-%m" if fmt in ("%Y年%m月","%Y-%m","%b %Y","%B %Y") else "%Y-%m-%d")
        except ValueError: pass
    return text


def date_series(values):
    """Resolve ambiguous D-M-Y vs M-D-Y only with evidence from this column."""
    parts = [re.fullmatch(r"(\d{1,2})([-/])(\d{1,2})\2(\d{4})",plain(v)) for v in values if v]
    parts = [p for p in parts if p]
    day_first = any(int(p[1])>12 for p in parts)
    month_first = any(int(p[3])>12 for p in parts)
    def convert(v):
        if v is None: return None
        if isinstance(v, (date, datetime)): return v.strftime("%Y-%m-%d")
        text=plain(v)
        m=re.fullmatch(r"(\d{1,2})([-/])(\d{1,2})\2(\d{4})",text)
        if m and day_first != month_first:
            try: return date(int(m[4]),int(m[3] if day_first else m[1]),int(m[1] if day_first else m[3])).isoformat()
            except ValueError: return text
        return calendar_key(text)
    return convert


def nav_change_request(instruction):
    return bool(re.search(r"计算|求出|算出",instruction) and re.search(r"单位净值|每份净值|每单位净值",instruction) and re.search(r"变动率|变化率|涨跌幅",instruction))


def compute_nav_change(records, instruction):
    from app.collection_support import CollectionRejected
    dates=re.findall(r"(?<!\d)(\d{4}[-/]\d{1,2}[-/]\d{1,2})(?!\d)",URLS.sub(" ",instruction))
    if len(dates)!=2 or not records:
        raise CollectionRejected("请给出区间起止两个估值日和具体基金份额，以计算单位净值变动率。","NEEDS_INPUT")
    start,end=sorted(calendar_key(v) for v in dates)
    day=next((k for k in records[0] if DATE_FIELD.search(k)),None)
    measure=next((k for k in records[0] if re.search(r"单位净值|每份净值|^NAV(?:\s|\(|$)|^net asset value|^dwjz$",k,re.I)),None)
    if not day or not measure:
        raise CollectionRejected("该份资料没有可用的估值日及单位净值字段。","NO_DATA")
    convert=date_series([r.get(day) for r in records])
    endpoints={}
    for row in records:
        when=convert(row.get(day))
        if when not in (start,end) or not NUMBER_CELL.fullmatch(plain(row.get(measure,""))): continue
        if when in endpoints: raise CollectionRejected("同一估值日有多条净值，请提供单只基金的具体份额链接。","NEEDS_INPUT")
        endpoints[when]=Decimal(plain(row[measure]).replace(",",""))
    if start==end or set(endpoints)!={start,end} or not endpoints[start]:
        raise CollectionRejected("来源未提供这两个不同估值日可核对的有效单位净值。","NO_DATA")
    return [{"起始日期":start,"截止日期":end,"起始单位净值":float(endpoints[start]),"截止单位净值":float(endpoints[end]),
             "单位净值区间变动率(%)":float((endpoints[end]/endpoints[start]-1)*100),
             "计算口径":"(截止单位净值 / 起始单位净值 - 1) × 100。仅反映单位净值变化，未计入现金分红再投资。","来源原字段":measure}]


NUMBER_CELL = re.compile(r"^(?:[$¥￥€£]\s*)?[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:\s*[%％])?$")
MISSING = {"", "-", "--", "—", "–", ".", "na", "n.a.", "n/a", "null", "none", "nan"}


def table_matches(rows, instruction, caption=""):
    if not rows: return False
    wanted=topics(URLS.sub(" ",instruction)) - {"reports"}
    fields=list(rows[0])
    active = [f for f in fields if any(NUMBER_CELL.fullmatch(plain(r.get(f,""))) for r in rows[:35])]
    if not active: return False
    labels=" ".join(active)
    if wanted=={"nav"}:
        # Performance-by-horizon matrices use NAV as a row label but contain returns.
        # A share price needs a value column or an explicit currency-valued NAV row.
        performance_columns=sum(bool(re.search(r"(?:^|\s)(?:\d+\s*(?:y|yr|years?|mos?)|ytd|since inception)(?:$|\s)",str(f),re.I)) for f in fields)
        if performance_columns>=2:return False
        if not any("nav" in topics(f) and not re.search(r"return|growth|change|yield|涨跌|增长|收益率|%",str(f),re.I) for f in active):
            members=" ".join(str(v) for r in rows[:8] for v in r.values())
            if not re.search(r"(?:\$|¥|￥|€|£|USD|CNY|HKD|JPY|元/份)",caption+members,re.I):return False
    found=topics(labels)
    if "assets" in found and not any("assets" in topics(f) and not re.search(r"比例|占比|百分比|占.*净资产|%|ratio|percent",f,re.I) for f in active):
        found.discard("assets")
    if not wanted or wanted & found: return True
    # In a matrix, the metric may be a row label or a caption above dated observations.
    first_cells=" ".join(str(next(iter(r.values()),"")) for r in rows[:8])
    return bool(wanted & topics(caption+" "+first_cells) and any(not DATE_FIELD.search(f) and not IDENTIFIER.search(f) for f in active))


def keywords(text):
    raw=plain(URLS.sub(" ",text)).casefold()
    words=set(re.findall(r"[a-z0-9]{2,}|[\u3400-\u9fff]{2,}",raw))
    pairs={word[i:i+2] for word in words if re.search(r"[\u3400-\u9fff]",word) for i in range(len(word)-1)}
    return (words|pairs)-{"请帮","帮我","采集","一下","帮忙","获取","基金","数据","统计","请问"}


def relevance(instruction, text):
    target=topics(URLS.sub(" ",instruction))
    lower=plain(unquote(str(text))).casefold()
    return 10*len(target & topics(lower)) + sum(1 for t in keywords(instruction) if t in lower)


def decode_document(raw, content_type=""):
    match=re.search(r"charset\s*=\s*[\"']?([\w.-]+)", content_type, re.I)
    encodings=["utf-8-sig"]
    if match: encodings.append(match.group(1))
    if raw.startswith((b"\xff\xfe",b"\xfe\xff")): encodings.insert(0,"utf-16")
    for encoding in [*encodings,"gb18030","cp932","cp1252"]:
        try: return raw.decode(encoding)
        except (UnicodeError,LookupError): pass
    return raw.decode("utf-8", "replace")


def page_problem(soup):
    text=plain(soup.get_text(" ",strip=True))
    if len(text)>550: return None
    if re.search(r"验证码|人机验证|验证您是人类|access denied|verify you are human|captcha|sign in to continue|请先登录",text,re.I):
        return "RESTRICTED_LOGGED",text[:110]
    if re.search(r"服务器错误|服务端错误|系统异常|请求参数(有误|错误)|参数缺失|internal server error|bad gateway|service unavailable|missing (parameter|argument)|page not found|^404\b",text,re.I):
        return "SOURCE_ERROR",text[:110]
    return None


def incomplete_resource(url):
    p=urlparse(url)
    return p.path.endswith("/") and bool(re.search(r"(?:/api/|/[\w-]*api/|/rest/|/v\d+/)",p.path,re.I)) and not re.search(r"\d{5,}|[A-Z]{2}\d{7}",p.path,re.I)


def split_rows(grid, header_index=0):
    if len(grid)<=header_index+1: return []
    header=[plain(v) if v is not None else "" for v in grid[header_index]]
    if len(header)<2 or len([x for x in header if x])<2: return []
    if sum(bool(NUMBER_CELL.fullmatch(x)) for x in header)>len(header)/2: return []
    if not any(re.search(r"[A-Za-z\u3400-\u9fff\u3040-\u30ff]",x) for x in header): return []
    if len(header)!=len(set(x for x in header if x))+header.count(""): return []
    names=[x or f"col_{i+1}" for i,x in enumerate(header)]
    return [dict(zip(names,row)) for row in grid[header_index+1:] if len(row)==len(names) and any(str(v or "").strip() for v in row) and list(row)!=header]


def grid_score(rows, instruction, caption=""):
    if not rows: return (-1,0,0)
    hdr=" ".join(rows[0])
    sample=" ".join(str(v) for row in rows[:3] for v in row.values())
    numbers=any(re.search(r"[-+]?\d[.,\d]*",str(v)) for r in rows[:8] for v in r.values())
    return (relevance(instruction,hdr)*4+relevance(instruction,caption)*2+relevance(instruction,sample),
            int(numbers)+int(bool(topics(hdr))),min(len(rows),100))


def html_records(soup, instruction):
    options=[]
    for table in soup.find_all("table"):
        trs=[r for r in table.find_all("tr") if r.find_parent("table") is table]
        if len(trs)<2: continue
        # An index table linking to reports is a navigation aid, not observations.
        grid=[[cell.get_text(" ",strip=True) for cell in tr.find_all(["td","th"],recursive=False)] for tr in trs]
        caption=table.caption.get_text(" ",strip=True) if table.caption else ""
        for idx in range(min(5,len(grid)-1)):
            if any(NUMBER_CELL.fullmatch(plain(v)) for v in grid[idx]): continue
            rows=split_rows(grid,idx)
            local_caption=caption+" "+" ".join(" ".join(r) for r in grid[:idx] if len(r)==1)
            rows=[r for r in rows if any(NUMBER_CELL.fullmatch(plain(v)) for v in r.values())]
            if rows and soup.title and len(soup.select("table"))==1 and any(k.lower()=="total" for k in rows[0]):
                local_caption+=" "+soup.title.get_text(" ",strip=True)
                # Some official statistical releases put the currency unit in the first column heading.
                first=next(iter(rows[0]))
                if re.fullmatch(r"[£$€¥](?:m|bn|b|mn)?", first,re.I):
                    rows=[{"period":r[first],**{f"{k} ({first})":v for k,v in r.items() if k!=first}} for r in rows]
            if table_matches(rows,instruction,local_caption):
                score=grid_score(rows,instruction,local_caption)
                options.append((score,rows))
                break
    # Application state can contain the values behind a chart without visible table markup.
    for script in soup.find_all("script"):
        typ=str(script.get("type","")).lower()
        s=(script.string or "").strip()
        if not s or len(s)>4_000_000: continue
        if typ not in ("application/json","application/ld+json"):
            m=re.match(r"(?:window\.)?(?:__[\w]+__|(?:var|const|let)\s+[A-Za-z_$][\w$]*)\s*=\s*([\[{].*)",s,re.S)
            if not m: continue
            s=m[1].strip().removesuffix(";")
        try: root=json.loads(s)
        except (ValueError,RecursionError): continue
        stack=[(root,"",0)]
        while stack:
            obj,label,depth=stack.pop()
            if depth>9: continue
            if isinstance(obj,dict):
                stack.extend((v,label+" "+str(k),depth+1) for k,v in obj.items() if isinstance(v,(list,dict)))
            elif isinstance(obj,list) and obj:
                if all(isinstance(r,dict) and all(not isinstance(v,(list,dict)) for v in r.values()) for r in obj):
                    headers=" ".join(str(k) for k in obj[0])
                    if table_matches(obj,instruction,label) and topics(headers+" "+label) and any(DATE_FIELD.search(k) or IDENTIFIER.search(k) or k.lower() in ("name","fund","symbol","fsrq") for k in obj[0]):
                        options.append((grid_score(obj,instruction,label),obj))
                else: stack.extend((v,label,depth+1) for v in obj[:80] if isinstance(v,(list,dict)))
    if not options:
        if "returns" in topics(URLS.sub(" ",instruction)):
            text=plain(soup.get_text(" ",strip=True))
            cards=re.finditer(r"\b(?P<metric>(?:YTD|1[- ]year|year.to.date|annualized)\s+returns?(?:\s*\((?:NAV|MP|market price)\))?)\s*as of\s+(?P<date>\d{1,2}/\d{1,2}/\d{4}|[A-Za-z]{3,9}\s+\d{1,2},\s*\d{4})\s*(?P<value>[-+]?\d+(?:\.\d+)?)\s*%",text,re.I)
            observations=[{"metric_name":m["metric"],"date":m["date"],"value":m["value"],"unit":"%","verbatim_quote":m[0]} for m in cards]
            if observations: return observations
        if "nav" in topics(URLS.sub(" ",instruction)) and not re.search(r"历史|history",URLS.sub(" ",instruction),re.I):
            text=plain(soup.get_text(" ",strip=True))
            nav = re.search(r"\bNAV\s+as of\s+([A-Za-z]{3,9}\s+\d{1,2},\s*\d{4})\s+((?:[$£€]\s*)+)([\d,]+(?:\.\d+)?)",text,re.I)
            if nav:
                return [{"date":nav[1],"NAV ("+nav[2].strip()[0]+")":nav[3],"verbatim_quote":nav[0]}]
        return []
    score,rows=max(options,key=lambda o:o[0])
    wanted=topics(URLS.sub(" ",instruction))
    if wanted and not score[0]: return []
    return rows


def delimited_text(text):
    lines=[s for s in text.splitlines() if s.strip() and not s.startswith("#")]
    if not lines: return None
    for sep in (",",";","\t","|"):
        for idx, line in enumerate(lines[:8]):
            if line.count(sep)<1: continue
            reader=csv.reader(io.StringIO("\n".join(lines[idx:])),delimiter=sep)
            headers=next(reader,[])
            if len(headers)<2 or len(set(headers))<len(headers) or not any(re.search(r"[A-Za-z\u3400-\u9fff]",x) for x in headers): continue
            out=[]
            for row in reader:
                if len(row)==len(headers) and any(row) and row!=headers: out.append(dict(zip(headers,row)))
            if out: return out
    return None


def xml_records(raw, instruction):
    from xml.etree import ElementTree
    from app.collection_support import CollectionRejected
    if b"<!doctype" in raw.lower() or b"<!entity" in raw.lower():
        raise CollectionRejected("XML 声明了外部资源，无法作为自包含数据文件读取。","UNSUPPORTED_FORMAT")
    try: root=ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        raise CollectionRejected("XML 结构不完整，无法核对全部记录。","NO_DATA")
    tag=lambda e:e.tag.rsplit("}",1)[-1]
    meta={}
    for e in root.iter():
        if e.text and not len(e) and tag(e) in ("seriesName","seriesId","repPdDate","reportDate","asOfDate","fundCode"):
            meta.setdefault(tag(e),e.text.strip())
    candidates=[]
    for parent in root.iter():
        if len(parent)<2: continue
        groups={}
        for child in parent:
            if len(child): groups.setdefault(tag(child),[]).append(child)
        for label,items in groups.items():
            if len(items)<2:continue
            rows=[{tag(x):x.text.strip() if x.text else None for x in item if not len(x)} for item in items]
            rows=[r for r in rows if r]
            if not rows or not any(NUMBER_CELL.fullmatch(plain(v)) for r in rows[:8] for v in r.values()): continue
            desc=tag(parent)+" "+label
            if label=="invstOrSec": desc+=" portfolio holdings"
            candidates.append((grid_score(rows,instruction,desc),rows))
    if not candidates:raise CollectionRejected("XML 中没有可核对的重复业务记录。","NO_DATA")
    score,rows=max(candidates,key=lambda x:x[0])
    if topics(URLS.sub(" ",instruction)) and not score[0]:
        raise CollectionRejected("XML 记录与所请求的指标不匹配。","NO_DATA")
    return [{**meta,**r} for r in rows]


def markdown_tables(text,instruction):
    lines=text.splitlines(); tables=[]
    for i,line in enumerate(lines[:-1]):
        if "|" not in line or not re.fullmatch(r"[\s|:\-]+",lines[i+1]) or "---" not in lines[i+1]: continue
        grid=[[x.strip() for x in line.strip().strip("|").split("|")]]
        for s in lines[i+2:]:
            if "|" not in s: break
            grid.append([x.strip() for x in s.strip().strip("|").split("|")])
        rows=split_rows(grid)
        if table_matches(rows,instruction): tables.append((grid_score(rows,instruction),rows))
    return max(tables,key=lambda t:t[0])[1] if tables else []


def worksheet_records(workbook, instruction):
    """Find a business data block, ignoring cover titles, unit rows and blank margins."""
    options=[]
    for sheet in workbook.worksheets[:24]:
        grid=[]
        for i,row in enumerate(sheet.iter_rows(values_only=True)):
            if i >= 25000: raise ValueError("工作表超过单次 25000 行处理范围，请选择分期文件。")
            if any(v is not None for v in row): grid.append(row)
        def numeric_row(row):
            filled=[v for v in row if v is not None and plain(v)]
            return len(filled)>1 and any(isinstance(v,(float,int)) or NUMBER_CELL.fullmatch(plain(v)) for v in filled)
        start=next((i for i in range(1,min(30,len(grid))) if numeric_row(grid[i]) and
                    (i+1==len(grid) or numeric_row(grid[i+1]))),None)
        if start is None: continue
        body=[row for row in grid[start:] if numeric_row(row)]
        cols=[j for j in range(len(grid[start])) if any(j<len(row) and row[j] is not None for row in body[:100])]
        headers=[]
        for j in cols:
            labels=[plain(r[j]) for r in grid[:start] if j<len(r) and r[j] is not None and plain(r[j])]
            headers.append(labels[-1] if labels else "")
        if not all(headers) or len(set(headers))!=len(headers): continue
        rows=[dict(zip(headers,[r[j] if j<len(r) else None for j in cols])) for r in body]
        context=" ".join(plain(c) for r in grid[:start] for c in r if c is not None)
        units=next((plain(c) for r in grid[:start] for c in r if c is not None and re.search(r"単位|单位|units?\s*[:：]",plain(c),re.I)),None)
        if units:
            rows=[{**r,"source_unit":units} for r in rows]
        options.append((grid_score(rows,instruction,sheet.title+" "+context),rows))
    if not options: return []
    return max(options,key=lambda t:t[0])[1]


def report_facts(pages,instruction):
    """Extract clearly labelled amount/rate disclosures, including their original sentence."""
    wanted=topics(URLS.sub(" ",instruction))
    result=[]
    decimal=r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    currency=r"(?:人民币|港币|美元|港元|欧元|英镑|日元)?(?:万亿|亿|万)?元"
    rules={
        "assets": re.compile(r"(?P<metric>(?:期末|公募)?基金(?:资产净值|净资产)(?:合计|总额)?)\s*(?:为|达|约|[:：])?\s*(?P<value>"+decimal+r")\s*(?P<unit>"+currency+r")?"),
        "fee": re.compile(r"(?P<entity>[A-Za-z]\s*类基金份额)?(?:的)?(?P<metric>(?:年)?(?:管理|托管|销售服务)费率)(?:为|按|[:：])\s*(?P<value>"+decimal+r")\s*(?P<unit>%)"),
        "flows": re.compile(r"(?P<entity>[A-Za-z][A-Za-z &-]{1,45}?)\s+(?:attracted|recorded)\s+(?P<currency>EUR|USD|GBP|JPY)\s+(?P<value>"+decimal+r")\s+(?P<scale>billion|million|trillion)\s+in\s+(?P<metric>net (?:inflows|sales|outflows))\s+in\s+(?P<period>Q[1-4]\s+20\d{2})",re.I),
    }
    previous_text=""
    years_requested=set(re.findall(r"(?:19|20)\d{2}",URLS.sub(" ",instruction)))
    for number,text in pages:
        title=next((plain(s) for s in text.splitlines()[:5] if len(plain(s))>4),"")
        unit=re.search(r"单位\s*[:：]\s*("+currency+r")",text)
        period=re.search(r"20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日\s*[-至]\s*20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|截至\s*20\d{2}\s*年\s*\d{1,2}\s*月(?:底|末)?",text)
        if "returns" in wanted:
            # PDF text layers can serialize column headings followed by a separate row of values.
            lines=[plain(s) for s in text.splitlines() if s.strip()]
            for idx,line in enumerate(lines):
                m=re.match(r"(?:The\s+)?(?P<name>(?:annual\s+)?rate of (?:investment )?return)\s+for\s+(?P<period>FY\s*\d{4})\s+(?:is|was)\s*(?P<rest>.*)",line,re.I)
                if not m: continue
                tail=m["rest"]
                if not tail or re.match(r"The amount",tail,re.I): tail=lines[idx+1] if idx+1<len(lines) else ""
                value=re.match(r"([-+]?\d+(?:\.\d+)?)\s*%",tail)
                if value and (not years_requested or any(y in m["period"] for y in years_requested)):
                    result.append(dict(metric_name=m["name"],period=m["period"],value=value[1],unit="%",
                                       entity_or_item=title,page_loc=f"Page {number}",verbatim_quote=line if tail==m["rest"] else line+" "+tail))
        for line in text.splitlines():
            line=plain(line)
            for family,rule in rules.items():
                if family not in wanted and not (family=="assets" and "market" in wanted): continue
                for match in rule.finditer(line):
                    g=match.groupdict()
                    if family=="assets" and g["unit"] is None and re.search(r"\d",line[match.end():]):
                        prior_context=previous_text[-2200:]+"\n"+text[:text.find(line.split()[0])]
                        headers=[s for s in prior_context.splitlines() if len(re.findall(r"(?:19|20)\d{2}\s*年末",s))>1]
                        units=list(re.finditer(r"单位\s*[:：]\s*("+currency+r")",previous_text+"\n"+text[:text.find(line.split()[0])]))
                        amounts=re.findall(decimal,line[match.start("value"):])
                        if not headers or not units: continue
                        years=re.findall(r"((?:19|20)\d{2})\s*年末",headers[-1])
                        if len(years)!=len(amounts) or len(set(years))!=len(years): continue
                        for year,amount in zip(years,amounts):
                            if not years_requested or year in years_requested:
                                result.append(dict(metric_name=g["metric"], value=amount, unit=units[-1][1],entity_or_item=title,
                                                   period=year+"年末", page_loc=f"Page {number}",verbatim_quote=line,
                                                   header_quote=plain(headers[-1])))
                        continue
                    if family=="assets" and not g["unit"]:
                        if not unit or re.search(r"\d",line[match.end():]): continue
                    if family=="fee" and g["entity"] is None and re.search(r"[A-Za-z]\s*类",line): continue
                    result.append({"metric_name":g["metric"],"value":g["value"],"unit":g.get("unit") or
                                   (" ".join([g["currency"],g["scale"]]) if g.get("currency") else unit[1]),
                                   "entity_or_item":(g.get("entity") or title).strip(),
                                   "period":g.get("period") or (plain(period[0]) if period else None),
                                   "page_loc":f"Page {number}","verbatim_quote":line})
        previous_text=text
    # Multiple narrative/table mentions of the same fund-level return are one observation.
    seen=set()
    unique=[]
    for r in result:
        if r["metric_name"].casefold().startswith(("rate of investment return","rate of return")):
            key=tuple(plain(r[k]).casefold().replace(" ","") for k in ("metric_name","period","unit","value"))
            if key in seen: continue
            seen.add(key)
        unique.append(r)
    return unique


def page_tables(document,indices,instruction):
    """Only retain rows from real cells with an identifiable header and numeric values."""
    best=[];best_score=(-1,0,0); loc=""
    for i in indices:
        page=document[i]
        try: tables=page.find_tables().tables
        except (ValueError,RuntimeError,AttributeError): continue
        for num,table in enumerate(tables,1):
            grid=table.extract()
            for h in range(min(4,len(grid)-1)):
                rows=split_rows(grid,h)
                score=grid_score(rows,instruction)
                if table_matches(rows,instruction) and sum(k.startswith("col_") for k in rows[0]) <= len(rows[0])/3 and score>best_score and (score[0]>0 or not topics(URLS.sub(" ",instruction))) and any(any(re.fullmatch(r"[+−-]?[\d,.]+%?",plain(v)) for v in r.values() if v is not None) for r in rows[:8]):
                    best, best_score,loc=rows,score,f"Page {i+1}, Table {num}"
                    break
    return [{**r,"page_loc":loc} for r in best]


def evidence_records(records, texts, instruction=""):
    from app.collection_support import CollectionRejected
    matched=[]; seen=set()
    sources=[plain(t) for t in texts]
    def numbers(q):
        out=set()
        for m in NUMBERS.finditer(q):
            try: out.add(Decimal(m[0].replace(",","").replace(" ","")))
            except InvalidOperation: pass
        return out
    for row in records if isinstance(records,list) else []:
        if not isinstance(row,dict): continue
        quote=plain(row.get("verbatim_quote") or "")
        if len(quote)<5: continue
        requested = topics(URLS.sub(" ",instruction)) - {"reports","market"}
        label = str(row.get("metric_name",""))
        if requested and not requested & topics(label+" "+quote): continue
        if requested=={"assets"} and re.search(r"占比|比例|percent|ratio|%",label+" "+str(row.get("unit","")),re.I): continue
        if requested=={"nav"} and re.search(r"%|percent|return|growth|yield|涨跌|收益率|年化|增长率",label+" "+str(row.get('unit','')),re.I):continue
        try: value=Decimal(plain(row["value"]).replace(",","").removesuffix("%"))
        except (KeyError,InvalidOperation): continue
        if not value.is_finite() or value not in numbers(quote): continue
        for text in sources:
            if quote not in text: continue
            page=re.match(r"\[Page (\d+)\]",text)
            loc=re.search(r"\d+",str(row.get("page_loc") or ""))
            if page and loc and loc[0]!=page[1]: continue
            if page: row={**row,"page_loc":"Page "+page[1]}
            key=json.dumps(row,sort_keys=True,ensure_ascii=False)
            if key not in seen: matched.append(row);seen.add(key)
            break
    if not matched:
        n=len(records) if isinstance(records,list) else 0
        location="原文片段、数值、指标和 PDF 页码" if any(re.match(r"\[Page \d+\]",t) for t in sources) else "网页原文片段、数值和所求指标"
        raise CollectionRejected(f"模型提出 {n} 条候选，通过{location}核验的有 0 条。","NO_DATA")
    return matched

