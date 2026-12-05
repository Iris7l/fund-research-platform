"""Compare every requested column and every returned record against an independent SQLite reference.
Extra descriptive columns are permitted. Unknown output schemas are reported for review, never credited.
"""
from collections import Counter
from decimal import Decimal
import hashlib
import json
import re
import unicodedata

SPEC_VERSION = 'complete-rows-v1'
VERSION = 'complete-rows-v2'
UNIT_NAMES={'百万美元':'USD_M','十亿美元':'USD_B','美元/股':'USD_SH','美元/每股':'USD_SH','%':'PCT','百分比':'PCT','笔':'COUNT','条':'COUNT','基点':'BPS','bps':'BPS'}
PANEL={'aum_total_bn':('AUM_TOTAL','USD_B'),'fee_aum_bn':('AUM_FEE_EARNING','USD_B'),'rev_total_mn':('REV_TOTAL','USD_M'),'net_income_mn':('NET_INCOME','USD_M'),'net_flows_bn':('NET_FLOWS','USD_B'),'holdings_13f_bn':('HOLDINGS_13F_VAL','USD_B'),'ratio_13f_to_aum_pct':('RATIO_13F_TO_AUM_PCT','PCT'),'op_margin_pct':('OP_MARGIN_PCT','PCT'),'roe_pct':('ROE_PCT','PCT'),'equity_total_mn':('EQUITY_TOTAL','USD_M'),'assets_total_mn':('ASSETS_TOTAL','USD_M'),'op_income_mn':('OP_INCOME','USD_M'),'pretax_income_mn':('PRETAX_INCOME','USD_M'),'implied_rev_bps':('IMPLIED_REV_YIELD_BPS','BPS')}
ALIASES={'entity_id':['机构代码','主体代码','ticker','代码','name_cn','机构名称','机构'], 'period_year':['year','年度','年份','报告年度'],'metric_code':['metric_name_cn','标准指标代码','指标代码','指标编码','指标','指标名称'],'value_std':['标准数值','标准值','数值','指标值'],'unit_std':['standard_unit_cn','standard_unit','单位','标准单位'],'year':['年份','年度','period_year'],'market_code':['市场代码','market_name_cn','市场名称','市场'],'inst_code':['机构代码','inst_name_cn','机构名称','机构'],'source_id':['来源代码','数据源代码','来源ID','数据源ID'],'asset_class':['资产类别'],'product_name':['产品名称'],'product_code':['产品代码'],'fund_name':['基金名称'],'report_date':['报告期','报告日期'],'issuer_name':['标的名称','发行人','issuer'],'schema_name':['库名','架构'],'table_name':['物理表名','表名'],'column_name':['列名','字段名称'],'field_count':['字段数','字段数量'],'table_count':['表数','表数量'],'product_count':['产品数','产品数量','产品总数'],'access_status':['接入状态','授权状态'],'license_and_ai_constraints':['已登记的使用约束','授权限制'],'caliber_note':['口径说明'],'subsidiary_13f_name':['申报说明'],'asset_gap_usd_bn':['净资产规模差额(十亿美元)','规模差额(十亿美元)'],'flow_gap_usd_bn':['净流入差额(十亿美元)','净现金流差额(十亿美元)']}

def norm(s):return unicodedata.normalize('NFKC',str(s)).casefold().strip()

def signature(rows, ordered=False):
    if not ordered:
        rows = sorted(rows, key=lambda r: json.dumps(r, ensure_ascii=False, sort_keys=True))
    return hashlib.sha256(json.dumps(rows,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def compile_spec(conn,case):
    if case['is_unanswerable_guard']:return {'check_type':'refusal','version':SPEC_VERSION}
    cursor=conn.execute(case['reference_sql']);cols=[col[0] for col in cursor.description];rows=[dict(zip(cols,r)) for r in cursor];n=int(case['case_id'][3:]);ordered=85<=n<=98 or n in (275,278,282,284,287,293,294,348,364,365,366,370,373,375,385)
    return dict(check_type='complete_result',version=SPEC_VERSION,columns=cols,expected_rows=len(rows),ordered=ordered,sha256=signature(rows, ordered),snapshot='2026-12-05',empty_reason='指定基金全称在本期N-PORT清单中没有精确命中' if n==290 else '')

def dictionaries(conn):
    d={}
    for target,query in [('entity_id','select name_cn,entity_id from entities union select alias_text,entity_id from entity_aliases'),('inst_code','select distinct inst_name_cn,inst_code from ltc_asset_allocation'),('metric_code','select metric_name_cn,metric_code from metric_dictionary'),('market_code','select distinct market_name_cn,market_code from global_fund_market_flows'),('unit_std','select distinct standard_unit_cn,standard_unit from metric_dictionary'),('source_id','select source_name,source_id from data_sources'),('entity_hold','select distinct manager_name_cn,entity_id from sec_13f_holdings')]:d[target]={norm(a):b for a,b in conn.execute(query) if a}
    d['entity_id'].update(d.pop('entity_hold'));d['unit_std'].update({norm(k):v for k,v in UNIT_NAMES.items()});return d

def canonical(key,v,terms):
    if v is None:return None
    if isinstance(v,(int,float)):return Decimal(str(v)).normalize()
    token=norm(v);return norm(terms.get(key,{}).get(token,token))

def projections(sql):
    # Accept only a direct projection for lineage; expressions require an explicit, meaningful alias.
    by={};pattern=r'(?:\b\w+\.)?([A-Za-z_]\w*)\s+AS\s+(?:"([^"]+)"|`([^`]+)`|\[([^\]]+)\]|([\w\u3400-\u9fff]+))'
    for m in re.finditer(pattern,sql,re.I):by[norm(next(x for x in m.groups()[1:] if x))]=m[1].lower()
    simple_round=r'\bROUND\(\s*(?:\w+\.)?([A-Za-z_][A-Za-z_0-9]*)\s*,\s*\d+\s*\)\s+AS\s+["`\[]?([\w\u3400-\u9fff]+)'
    for m in re.finditer(simple_round,sql,re.I):by[norm(m[2])]=m[1].lower()
    return by

def read_result(conn,case,res,terms=None):
    spec=json.loads(case['expected_numeric_check']);rows=res.get('facts') or [];sql=res.get('sql') or '';reason=res.get('natural_answer') or res.get('answer') or '';refusal=bool(res.get('is_refusal',res.get('refusal')))
    if not res.get('ok'):return False,'调用或 SQL 执行失败'
    if case['is_unanswerable_guard']:
        # A generic API error or apology is not an explanation of the data boundary.
        boundary = re.search(r'(?:不|未)(?:在(?:本库|本数据库|当前数据库)(?:中)?)?收录|未覆盖|未纳入|披露|未提供|缺少|不包含|不在|范围|无权|授权|预测|未来|历史数据|样本外|拒绝|无法访问|资料库', reason)
        if refusal and not rows and boundary:
            return True, '拒答并说明可答范围'
        return False, '应拒答且说明原因' 
    if spec.get('version')!=SPEC_VERSION:return False,'参考集版本不匹配'
    cur=conn.execute(case['reference_sql']);cols=[k[0] for k in cur.description];expected=[dict(zip(cols,r)) for r in cur];terms=terms or dictionaries(conn)
    if signature(expected, spec['ordered'])!=spec['sha256']:return False,'参考数据库已变化，请重新冻结基准'
    if not expected:
        if not spec.get('empty_reason'):return False,'参考条件产生意外空集，需复核'
        valid=not rows and bool(reason) and bool(re.search(r'未|无|空|没有|不在|0 行',reason));return valid,'缺数边界已说明' if valid else '未正确呈现特定产品的缺数边界'
    if refusal or not rows:return False,'参考有记录，实际未返回'
    if re.search(r'\b(?:golden_qa_cases|eval_runs)\b',sql,re.I):return False,'查询引用评测数据'
    origin=projections(sql);is_fact=cols==['entity_id','period_year','metric_code','value_std','unit_std'];normalized=[]
    for row in rows:
        mapped={norm(k):v for k,v in row.items()};mapped.update({original:row[k] for k in row if (original:=origin.get(norm(k))) and original not in mapped})
        def cell(k):
            for a in (k,*ALIASES.get(k,())):
                if norm(a) in mapped:return mapped[norm(a)]
            if k=='unit_std' and is_fact:
                named=[(token,code) for token,code in UNIT_NAMES.items() if any(token in str(label) for label in row if origin.get(norm(label))=='value_std')]
                if len({code for _,code in named})==1:return named[0][1]
            # Constants may only be recovered from an explicit predicate in the model's executed SQL.
            if is_fact and k in ('entity_id','period_year','metric_code'):
                names='period_year|year' if k=='period_year' else k
                m=re.search(r'\b(?:'+names+r''')\s*=\s*(?:'([^']+)'|(\d+)\b)''',sql,re.I)
                if m:
                    val=m[1] or m[2];return int(val) if k=='period_year' and str(val).isdigit() else val
            raise KeyError(k)
        try:
            if is_fact and 'am_annual_panel' in sql.lower() and 'fact_observations' not in sql.lower():
                panel_keys=[k for k in PANEL if k in mapped and PANEL[k][0] in {r['metric_code'] for r in expected}]
                if not panel_keys:raise KeyError('具体数值指标')
                for key in panel_keys:
                    metric,unit=PANEL[key];one=[cell('entity_id'),cell('period_year'),metric,mapped[key],unit];normalized.append(tuple(canonical(k,v,terms) for k,v in zip(cols,one)))
            else:normalized.append(tuple(canonical(k,cell(k),terms) for k in cols))
        except KeyError as exc:return False,'缺少可核验的返回字段 '+str(exc.args[0])
    target=[tuple(canonical(k,r[k],terms) for k in cols) for r in expected]
    if len(normalized)!=len(target):return False,f'结果行数不符，应有 {len(target)} 行，实际核对 {len(normalized)} 行'
    if Counter(normalized)!=Counter(target):return False,'完整记录的维度、字段或数值不一致'
    if spec['ordered'] and normalized!=target:return False,'排名或顺序不一致'
    return True,'所有要求字段和完整记录一致'

def warning_ok(case,res):
    if not case['requires_caliber_warning']:return True
    notes=res.get('caliber_warnings',res.get('warnings',[])) or []
    if case['is_unanswerable_guard']:return bool(notes or res.get('natural_answer') or res.get('answer'))
    if not notes:return False
    words = json.loads(case['expected_caliber_keywords'] or '[]')
    text = ' '.join(str(v) for v in notes).casefold()
    if '口径' in words and '总额法' in text and '净额法' in text:
        return True
    return not words or any(str(word).casefold() in text for word in words)
