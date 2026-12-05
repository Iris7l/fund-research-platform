"""Safe live SQL indicator definitions, explicit period/key alignment and immutable versions."""
import ast, json, math, re, uuid, sqlite3
from types import SimpleNamespace
from app.db import get_rw_conn, get_ro_conn
from app.custom_bi import discover_all_datasets, _now_iso
from app.indicator_expression import expand_expression

POINT={'ABS':1,'IF':3,'COALESCE':2,'LOG':1,'SQRT':1,'PERCENT':1,'RATIO':1,'POWER':2}
TIME={'SHIFT':2,'DIFF':2,'PCT_CHANGE':2,'MA':2,'STD':2,'MIN':2,'MAX':2,'SUM':2,'YOY':1,'MOM':1,'QOQ':1,'CORR':3,'BETA':3,'CAGR':2}
FUNCTIONS={**POINT,**TIME}
FREQUENCIES={'annual':1,'quarterly':4,'monthly':12,'daily':365}

def qi(s): return '"'+str(s).replace('"','""')+'"'
def lit(s): return "'"+str(s).replace("'","''")+"'"
def fail(s): raise ValueError(s)
def num(x):
    if type(x) not in (int,float) or not math.isfinite(x) or abs(x)>1e12: fail('数值参数必须有限且绝对值不超过1e12')
    return x

def period_sql(col,freq):
    s=f'TRIM(CAST({qi(col)} AS TEXT))'; y=f'CAST(SUBSTR({s},1,4) AS INTEGER)'; m=f'CAST(SUBSTR({s},6,2) AS INTEGER)'; q=f'CAST(SUBSTR({s},7,1) AS INTEGER)'
    yr=f'({s} GLOB "[0-9][0-9][0-9][0-9]" AND {y} BETWEEN 1900 AND 2200)'
    month=f'({s} GLOB "[0-9][0-9][0-9][0-9]-[0-9][0-9]" AND {m} BETWEEN 1 AND 12 AND {y} BETWEEN 1900 AND 2200)'
    day=f'({s} GLOB "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]" AND DATE({s},"+0 days")={s} AND {y} BETWEEN 1900 AND 2200)'
    quarter=f'({s} GLOB "[0-9][0-9][0-9][0-9]-Q[1-4]" AND {y} BETWEEN 1900 AND 2200)'
    if freq=='annual': return f'CASE WHEN {yr} OR ({day} AND SUBSTR({s},6,5)="12-31") THEN {y} END'
    if freq=='quarterly': return f'CASE WHEN {quarter} THEN {y}*4+{q}-1 WHEN {day} AND {m} IN (3,6,9,12) AND DATE({s},"start of month","+1 month","-1 day")={s} THEN {y}*4+{m}/3-1 END'
    if freq=='monthly': return f'CASE WHEN {month} OR ({day} AND DATE({s},"start of month","+1 month","-1 day")={s}) THEN {y}*12+{m}-1 END'
    return f'CASE WHEN {day} THEN CAST(JULIANDAY({s}) AS INTEGER) END'

def period_label(freq):
    return {'annual':'CAST(_p AS TEXT)','quarterly':"PRINTF('%04d-Q%d',_p/4,_p%4+1)",'monthly':"PRINTF('%04d-%02d',_p/12,_p%12+1)",'daily':"DATE(_p+0.5)"}[freq]

def compile_indicator(spec):
    if not isinstance(spec,dict): fail('指标定义无效')
    datasets={d['id']:d for d in discover_all_datasets()}; ds=datasets.get(spec.get('dataset'))
    if not ds: fail('请选择数据集')
    name=str(spec.get('name','')).strip(); unit=str(spec.get('unit','')).strip(); expression=str(spec.get('expression','')).strip()
    if not name or len(name)>80 or not unit or len(unit)>40 or not expression or len(expression)>2000: fail('请填写指标名称、单位及公式')
    inputs=spec.get('inputs') or {}; params=spec.get('parameters') or {}; funcs=spec.get('functions') or {}
    if not all(isinstance(x,dict) for x in (inputs,params,funcs)) or not 1<=len(inputs)<=12 or len(params)>12 or len(funcs)>8: fail('最多12个输入、12个参数、8个组合函数')
    names=[*inputs,*params,*funcs]
    if len(names)!=len(set(names)) or any(not re.fullmatch(r'[A-Z][A-Z0-9_]{0,29}',a) or a in FUNCTIONS for a in names): fail('变量、参数、组合函数须为互不重名的大写标识符')
    for v in params.values(): num(v)
    functions={}
    for k,v in funcs.items():
        if not isinstance(v,dict): fail('组合函数定义无效')
        args=v.get('arguments'); expr=v.get('expression')
        if not isinstance(args,list) or not 1<=len(args)<=8 or any(not isinstance(a,str) or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,29}',a) or a in FUNCTIONS for a in args) or len(set(args))!=len(args) or not isinstance(expr,str) or not 1<=len(expr)<=1000: fail('组合函数参数或公式不合法')
        functions[k]=SimpleNamespace(arguments=args,expression=expr)
    try: tree=ast.parse(expand_expression(SimpleNamespace(inputs=inputs,parameters=params,functions=functions,expression=expression),FUNCTIONS,fail),mode='eval')
    except (SyntaxError,RecursionError,OverflowError): fail('公式格式错误或过于复杂')
    if len(list(ast.walk(tree)))>180: fail('公式过长')
    freq=spec.get('frequency') or ''; groups=spec.get('groups') or []; timefield=spec.get('time_field') or ''; advanced=bool(freq or spec.get('aligned'))
    if not isinstance(groups,list) or len(groups)>8 or len(set(groups))!=len(groups): fail('对齐维度无效')
    if freq and freq not in FREQUENCIES: fail('统计频率无效')
    basefields={f['key']:f for f in ds['fields']}; dims=[]; ctes=[]; units={}; used=set(); checks=[]; notes=[]
    def field(d,k,kind=None):
        f=next((f for f in d['fields'] if f['key']==k),None)
        if not f or (kind and f['kind']!=kind): fail('请选择有效字段：'+str(k))
        return f
    def bindings(a,v):
        b={'field':v} if isinstance(v,str) else v
        if not isinstance(b,dict): fail('输入定义无效')
        d=datasets.get(b.get('dataset',ds['id']))
        if not d: fail('输入数据集不存在')
        f=field(d,b.get('field'),'number'); factor=num(b.get('factor',1)); target=str(b.get('unit') or f.get('unit') or '')
        if factor==0: fail('单位转换系数不能为0')
        if (factor!=1 or target!=(f.get('unit') or '')) and not str(b.get('conversion_note') or '').strip(): fail('修改单位或换算系数时请填写依据')
        units[a]=target or None
        return b,d,f,factor
    bs={a:bindings(a,v) for a,v in inputs.items()}
    if not advanced:
        if any(d['id']!=ds['id'] or b.get('filters') or b.get('aggregate') for b,d,f,factor in bs.values()): fail('跨数据集、过滤或汇总需启用对齐计算')
        dims=[dict(f) for f in ds['fields'] if f['kind']!='number' and f['key']!='derived_value']
        dimsql=[qi(f['key']) for f in dims]
        cols=[f'CASE WHEN TYPEOF({qi(f["key"])}) IN ("integer","real") THEN CAST({qi(f["key"])} AS REAL)*{factor!r} END AS {qi(a)}' for a,(b,d,f,factor) in bs.items()]
        ctes.append('s0 AS (SELECT '+','.join(dimsql+cols)+' FROM '+qi(ds['table_name'])+')')
        partition=[]; keys=[]
    else:
        for k in groups:
            f=field(ds,k)
            if f['kind']=='number' or k==timefield: fail('分组维度必须为非数值且不能与时间重复')
            dims.append(dict(f))
        if freq:
            field(ds,timefield,'date'); dims.append(dict(basefields[timefield]))
        if not groups and not freq: fail('请选择至少一个对齐维度')
        partition=[f'_g{i}' for i in range(len(groups))]; keys=partition+(['_p'] if freq else [])
        for i,(a,(b,d,f,factor)) in enumerate(bs.items()):
            mapping=b.get('keys') or {}; filters=b.get('filters') or {}; agg=b.get('aggregate') or ''
            if not isinstance(mapping,dict) or not isinstance(filters,dict) or len(filters)>12: fail('对齐或筛选配置无效')
            if agg not in ('','SUM','AVG','MIN','MAX','COUNT'): fail('不支持的汇总方式')
            if agg and not str(b.get('aggregation_note') or '').strip(): fail('汇总前请填写统计口径依据')
            if agg=='COUNT': units[a]='条'
            projections=[]
            for j,k in enumerate(groups):
                other=mapping.get(k,k); fdim=field(d,other);
                if fdim["kind"]=="number": fail("关联维度不可使用数值指标")
                projections.append(f'CAST({qi(other)} AS TEXT) AS _g{j}')
            if freq:
                other=b.get('time_field') or timefield;field(d,other,'date');projections.append(period_sql(other,freq)+' AS _p')
            cond=[]
            for k,v in filters.items():
                field(d,k)
                if not isinstance(v,(str,int,float)) or len(str(v))>400: fail('筛选值无效')
                cond.append(f'CAST({qi(k)} AS TEXT)={lit(v)}')
            # Long-form data must have a single metric and currency/unit scope per input.
            if d['id']=='v_p4_published' and (f['key'] in ('value_raw','value_native_bn','value_std_usd_bn','fx_rate_to_usd')):
                for required in ('metric_code','source_code','currency_raw'):
                    if required not in filters and required not in [mapping.get(k,k) for k in groups]: fail('多源长表输入需筛选或分组 '+required+'，避免混算')
            if d['id']=='fact_observations' and f['key'] in ('value_std','value_raw'):
                for required in ('metric_code','source_id','unit_std'):
                    if required not in filters and required not in [mapping.get(k,k) for k in groups]: fail('标准事实表输入需筛选或分组 '+required)
            if d['id']=='warehouse_product_master' and f['key'] in ('net_assets_mn','net_flow_1y_mn') and 'currency' not in filters and 'currency' not in [mapping.get(k,k) for k in groups]: fail('基金金额输入需筛选或分组币种')
            if d['id']=='v_p4_published' and freq and 'period_freq' not in filters:
                # Only select the requested disclosed frequency; never treat a quarter end as a monthly observation.
                cond.append(f'UPPER({qi("period_freq")})={lit(freq.upper())}')
            raw=f'r{i}'; prep=f'b{i}'; where=(' WHERE '+' AND '.join(cond)) if cond else ''
            projections.append(f'CASE WHEN TYPEOF({qi(f["key"])}) IN ("integer","real") THEN CAST({qi(f["key"])} AS REAL)*{factor!r} END AS _v')
            ctes.append(raw+' AS (SELECT '+','.join(projections)+' FROM '+qi(d['table_name'])+where+')')
            keystr=','.join(keys); valid=' AND '.join(k+' IS NOT NULL AND CAST('+k+" AS TEXT)<>''" for k in keys)
            checks.append((raw,'SELECT COUNT(*) FROM '+raw+' WHERE NOT ('+valid+')',a+' 有不符合时间频率或为空的对齐键'))
            if not agg: checks.append((raw,'SELECT COUNT(*) FROM (SELECT 1 FROM '+raw+' GROUP BY '+keystr+' HAVING COUNT(*)>1)',a+' 同一对齐键有多条记录，请增加分组/筛选或明确汇总方式'))
            value=f'{agg}(_v)' if agg else 'CASE WHEN COUNT(*)=1 THEN MAX(_v) END'
            ctes.append(prep+' AS (SELECT '+keystr+','+value+' AS '+qi(a)+' FROM '+raw+' WHERE '+valid+' GROUP BY '+keystr+')')
        join='b0'; al=list(bs)
        for i in range(1,len(bs)):
            join+=' INNER JOIN b'+str(i)+' ON '+' AND '.join('b0.'+k+'=b'+str(i)+'.'+k for k in keys)
        ctes.append('s0 AS (SELECT '+','.join(['b0.'+k+' AS '+k for k in keys]+['b'+str(i)+'.'+qi(a)+' AS '+qi(a) for i,a in enumerate(al)])+' FROM '+join+')')
        notes.append('仅匹配完全相同的对齐键；不同频率不自动填充或外推。')
    stage='s0'; counter=0
    def advance(expr):
        nonlocal stage,counter
        counter+=1
        if counter>45: fail('公式计算步骤过多')
        col=f'_f{counter}'; new=f's{counter}'; ctes.append(f'{new} AS (SELECT *, {expr} AS {col} FROM {stage})');stage=new;return col
    def compat(a,b):
        if '__bool__' in (a,b): fail('条件不能直接作为数值')
        if a and b and a!=b: fail('加减、比较或分支要求相同单位；请先换算')
        return a or b
    def window(n=None):
        return ('PARTITION BY '+','.join(partition)+' ' if partition else '')+'ORDER BY _p'+(f' ROWS BETWEEN {n-1} PRECEDING AND CURRENT ROW' if n else '')
    def lag(x,n,exact=True):
        w=window(); prev=f'LAG({x},{n}) OVER ({w})'
        if exact and freq!='daily': return f'CASE WHEN _p-LAG(_p,{n}) OVER ({w})={n} THEN {prev} END'
        return prev
    def walk(n,depth=0):
        nonlocal stage,counter
        if depth>24: fail('公式嵌套过深')
        if isinstance(n,ast.Name) and n.id in bs: used.add(n.id);return qi(n.id),units[n.id]
        if isinstance(n,ast.Constant): return repr(num(n.value)),None
        if isinstance(n,ast.UnaryOp) and type(n.op) in (ast.UAdd,ast.USub):
            a,u=walk(n.operand,depth+1);compat(u,None);return ('(-' if isinstance(n.op,ast.USub) else '(+')+a+')',u
        if isinstance(n,ast.BinOp) and type(n.op) in (ast.Add,ast.Sub,ast.Mult,ast.Div):
            a,ua=walk(n.left,depth+1);b,ub=walk(n.right,depth+1);op={ast.Add:'+',ast.Sub:'-',ast.Mult:'*',ast.Div:'/'}[type(n.op)]
            if '__bool__' in (ua,ub): fail('条件不能直接作为数值')
            if op in '+-': u=compat(ua,ub)
            elif op=='/': u=None if ua==ub else (f'{ua or "1"}/{ub}' if ub else ua)
            else: u=f'{ua}×{ub}' if ua and ub else ua or ub
            return (f'({a}/NULLIF({b},0))' if op=='/' else f'({a}{op}{b})'),u
        if isinstance(n,ast.Compare) and len(n.ops)==1 and type(n.ops[0]) in (ast.Gt,ast.GtE,ast.Lt,ast.LtE,ast.Eq,ast.NotEq):
            a,ua=walk(n.left,depth+1);b,ub=walk(n.comparators[0],depth+1);compat(ua,ub);op={ast.Gt:'>',ast.GtE:'>=',ast.Lt:'<',ast.LtE:'<=',ast.Eq:'=',ast.NotEq:'!='}[type(n.ops[0])];return f'({a}{op}{b})','__bool__'
        if not isinstance(n,ast.Call) or not isinstance(n.func,ast.Name) or n.keywords or n.func.id not in FUNCTIONS or len(n.args)!=FUNCTIONS[n.func.id]: fail('函数或参数数量不正确')
        fn=n.func.id
        if fn in POINT:
            args=[walk(a,depth+1) for a in n.args];a,u=args[0]
            if fn=='IF':
                if u!='__bool__': fail('IF 首个参数必须是条件')
                (b,ub),(c,uc)=args[1:];return f'CASE WHEN {a} IS NULL THEN NULL WHEN {a} THEN {b} ELSE {c} END',compat(ub,uc)
            compat(u,None)
            if fn=='COALESCE': b,ub=args[1];return f'COALESCE({a},{b})',compat(u,ub)
            if fn in ('LOG','SQRT','POWER'):
                if fn=='POWER':
                    b,ub=args[1];compat(ub,None)
                    if ub: fail('指数必须无量纲')
                    return f'POWER({a},{b})',u
                return (f'LN({a})' if fn=='LOG' else f'SQRT({a})'),None if fn=='LOG' else u
            return {'ABS':f'ABS({a})','PERCENT':f'({a}*100)','RATIO':f'({a}/100.0)'}[fn],('%' if fn=='PERCENT' else None if fn=='RATIO' else u)
        if not freq: fail(fn+' 需要启用时间对齐并选择频率')
        a,u=walk(n.args[0],depth+1);compat(u,None);a=advance(a)
        if fn in ('YOY','MOM','QOQ'):
            if freq=='daily' or (fn=='MOM' and freq!='monthly') or (fn=='QOQ' and freq!='quarterly'): fail('YOY适用于年/季/月频，MOM仅月频，QOQ仅季频')
            size=FREQUENCIES[freq] if fn=='YOY' else 1
        else:
            z=n.args[-1]
            if not isinstance(z,ast.Constant) or type(z.value)!=int or not 1<=z.value<=366: fail('窗口必须为1—366的整数')
            size=z.value
        if fn in ('SHIFT','DIFF','PCT_CHANGE','YOY','MOM','QOQ','CAGR'):
            if fn=='CAGR' and freq=='daily': fail('CAGR仅用于年、季、月频')
            if freq!='daily':
                # Match the exact calendar period even when intervening observations are absent.
                counter+=1
                if counter>45: fail('公式计算步骤过多')
                prev=f'_f{counter}'; new=f's{counter}'
                condition=' AND '.join(['cur.'+k+'=prior.'+k for k in partition]+[f'prior._p=cur._p-{size}'])
                ctes.append(f'{new} AS (SELECT cur.*,prior.{a} AS {prev} FROM {stage} cur LEFT JOIN {stage} prior ON {condition})');stage=new
            else: prev=advance(lag(a,size))
            if fn=='SHIFT': return prev,u
            if fn=='DIFF': return f'({a}-{prev})',u
            if fn=='CAGR': return f'CASE WHEN {a}>0 AND {prev}>0 THEN (POWER({a}/{prev},{FREQUENCIES[freq]}/{size}.0)-1)*100 END','%'
            return f'({a}/NULLIF({prev},0)-1)*100','%'
        b=None
        if fn in ('CORR','BETA'):
            if size<2: fail('相关系数与Beta窗口至少为2')
            b,ub=walk(n.args[1],depth+1);compat(ub,None);b=advance(b)
        if fn in ('STD','CORR','BETA'):
            anchor=advance(f'FIRST_VALUE({a}) OVER ({window()})')
            a=advance(f'{a}-COALESCE({anchor},0)')
            if b:
                anchor_b=advance(f'FIRST_VALUE({b}) OVER ({window()})')
                b=advance(f'{b}-COALESCE({anchor_b},0)')
        w=window(size); over=lambda expr:f'{expr} OVER ({w})'
        good=f'{over("COUNT("+a+")")}={size}'
        if freq!='daily': good+=f' AND _p-{over("MIN(_p)")}={size-1}'
        if fn in ('MA','MIN','MAX','SUM'): val=over(('AVG' if fn=='MA' else fn)+'('+a+')');result=u
        else:
            ax=over('AVG('+a+')'); vx=f'({over("AVG("+a+"*"+a+")")}-{ax}*{ax})'
            if fn=='STD': val=f'SQRT(MAX(0,{vx}))';result=u
            else:
                by=over('AVG('+b+')');vy=f'({over("AVG("+b+"*"+b+")")}-{by}*{by})';cov=f'({over("AVG("+a+"*"+b+")")}-{ax}*{by})';good+=f' AND {over("COUNT("+b+")")}={size}'
                val=f'CASE WHEN {vx}>0 AND {vy}>0 THEN MAX(-1,MIN(1,{cov}/SQRT({vx}*{vy}))) END' if fn=='CORR' else f'CASE WHEN {vy}>0 THEN {cov}/{vy} END';result=None
        return advance(f'CASE WHEN {good} THEN {val} END'),result
    sql,result_unit=walk(tree.body)
    if result_unit=='__bool__' or not used: fail('公式必须引用数据并产生数值')
    if used!=set(bs): fail('请移除未使用的输入字段：'+','.join(sorted(set(bs)-used)))
    if advanced:
        dimsql=[f'{k} AS {qi(f["key"])}' for k,f in zip(partition,dims)]
        if freq: dimsql.append(period_label(freq)+' AS '+qi(timefield))
    else: dimsql=[qi(f['key']) for f in dims]
    fields_out=dims+[{'key':'derived_value','label':name,'unit':unit,'kind':'number','role':'measure'}]
    prefix='WITH '+','.join(ctes)+' '
    # Validate source keys before preview/save. Views remain live; ambiguous future keys yield NULL rather than multiply rows.
    conn=get_ro_conn()
    try:
        for raw,check,msg in checks:
            if conn.execute(prefix+check).fetchone()[0]: fail(msg)
    except sqlite3.Error as e: fail('对齐检查失败：'+str(e))
    finally: conn.close()
    expr=advance(sql);prefix='WITH '+','.join(ctes)+' '
    select=prefix+'SELECT '+','.join(dimsql+[f'CASE WHEN ABS({expr})<=1e100 THEN {expr} END AS derived_value'])+' FROM '+stage
    if advanced: select+=' ORDER BY '+','.join(keys)
    return name,unit,fields_out,select,ds

def preview_indicator(spec):
    name,unit,fields,select,ds=compile_indicator(spec)
    conn=get_ro_conn()
    try:
        rows=[dict(r) for r in conn.execute('SELECT * FROM ('+select+') WHERE derived_value IS NOT NULL LIMIT 12')]
        total,valid=conn.execute('SELECT COUNT(*),COUNT(derived_value) FROM ('+select+')').fetchone()
    except sqlite3.Error as e: fail('计算失败：'+str(e))
    finally: conn.close()
    if not rows: fail('没有可计算数据，请检查对齐、窗口、缺失值或分母')
    return {'rows':rows,'fields':fields,'name':name,'unit':unit,'row_count':total,'valid_count':valid}

def list_indicators():
    conn=get_ro_conn()
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='bi_indicator_definitions'").fetchone(): return []
        cols={r[1] for r in conn.execute('PRAGMA table_info(bi_indicator_definitions)')}
        out=[]
        for r in conn.execute('SELECT * FROM bi_indicator_definitions ORDER BY created_at DESC'):
            out.append({'dataset_id':r['indicator_id'],'root_id':(r['root_id'] if 'root_id' in cols else None) or r['indicator_id'],'version':(r['version'] if 'version' in cols else 1) or 1,'definition':json.loads(r['definition_json']),'created_at':r['created_at']})
        return out
    finally: conn.close()

def save_indicator(spec):
    preview_indicator(spec)
    name,unit,fields,select,ds=compile_indicator(spec)
    key='indicator_'+uuid.uuid4().hex[:12];now=_now_iso();parent=spec.get('previous_version');root=key;version=1
    conn=get_rw_conn()
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute('CREATE TABLE IF NOT EXISTS bi_indicator_definitions (indicator_id TEXT PRIMARY KEY, definition_json TEXT NOT NULL, created_at TEXT NOT NULL)')
            cols={r[1] for r in conn.execute('PRAGMA table_info(bi_indicator_definitions)')}
            if 'root_id' not in cols: conn.execute('ALTER TABLE bi_indicator_definitions ADD COLUMN root_id TEXT')
            if 'version' not in cols: conn.execute('ALTER TABLE bi_indicator_definitions ADD COLUMN version INTEGER DEFAULT 1')
            conn.execute('UPDATE bi_indicator_definitions SET root_id=indicator_id WHERE root_id IS NULL')
            if parent:
                p=conn.execute('SELECT root_id,version FROM bi_indicator_definitions WHERE indicator_id=?',(parent,)).fetchone()
                if not p: fail('上一版本不存在')
                root=p[0];latest=conn.execute('SELECT MAX(version) FROM bi_indicator_definitions WHERE root_id=?',(root,)).fetchone()[0]
                if latest!=p[1]: fail('请选择最新版本后再修订')
                version=latest+1
            label=name+(f' · v{version}' if version>1 else '')
            conn.execute('CREATE VIEW '+qi(key)+' AS '+select)
            count=conn.execute('SELECT COUNT(*) FROM '+qi(key)).fetchone()[0]
            conn.execute('INSERT INTO bi_indicator_definitions(indicator_id,definition_json,created_at,root_id,version) VALUES (?,?,?,?,?)',(key,json.dumps(spec,ensure_ascii=False),now,root,version))
            conn.execute('INSERT INTO bi_datasets_dynamic (dataset_id,name,source_id,table_name,description,fields_json,row_count,updated_at) VALUES (?,?,?,?,?,?,?,?)',(key,label,ds['source'],key,'自定义指标：'+str(spec['expression'])+'；来源：'+ds['name']+'；'+str(spec.get('description','')),json.dumps(fields,ensure_ascii=False),count,now))
            scope='；精确键对齐计算' if spec.get('frequency') or spec.get('aligned') else '；同一行计算'
            conn.execute("INSERT INTO metric_dictionary (metric_code,metric_name_cn,metric_name_en,domain_category,standard_unit,standard_unit_cn,frequency,is_derived,formula_expr,definition_cn,statistical_scope,comparability_level,incomparability_warning,review_status,reviewed_by) VALUES (?,?,?,?,?,?,?,1,?,?,?,?,?,?,?)",(key.upper(),label,key,'自定义指标',unit,unit,spec.get('frequency','').upper() or 'DYNAMIC',str(spec['expression']),str(spec.get('description') or name),ds['name']+scope,'CONDITIONAL','公式、对齐与单位由创建者定义，不自动认定跨源可比','APPROVED','用户保存'))
    except sqlite3.Error as e: fail('保存失败：'+str(e))
    finally: conn.close()
    return {'ok':True,'dataset_id':key,'name':label,'version':version,'root_id':root}
