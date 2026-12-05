"""Question-specific independent references for the research snapshot (as of 2026-12-05).
Only the evaluation and catalogue builders use this module. The answering engine never imports it.
"""
import json
import re


def quoted(values):
    return ','.join("'"+str(x).replace("'","''")+"'" for x in values)


def select(table,cols,where='',order=''):
    return 'SELECT '+cols+' FROM '+table+(' WHERE '+where if where else '')+(' ORDER BY '+order if order else '')


def governance(n):
    policy='source_id,access_status,license_and_ai_constraints'
    fields='source_id,source_field_name,metric_code,source_unit,unit_multiplier_to_std,caliber_diff_note'
    if n==194:return select('data_sources','source_id,access_status')
    if n in (195,198,208):return select('data_sources',policy+(',coverage_scope' if n==198 else ''),"source_id="+quoted([{195:'WIND',198:'MSCI',208:'BBG_DL'}[n]]))
    if n==197:return select('field_mappings f JOIN data_sources d USING(source_id)','f.source_id,f.source_field_name,f.metric_code,d.access_status,d.license_and_ai_constraints',"f.source_id='BBG_DL'")
    if n==203:return select('field_mappings',fields+',review_status',"review_status IN ('PENDING_REVIEW','CAUTION_APPROVED')")
    if n==204:return select('fact_observations','DISTINCT source_id,metric_code',"source_id IN ('SEC_XBRL','SEC_10K_TEXT','SEC_13F_XML','FRED_MACRO') AND extraction_method!='DERIVED_CALC'")
    filters={196:"source_id='MORNING_STAR' AND metric_code='AUM_TOTAL'",199:"source_id='REFINITIV' AND metric_code='REV_TOTAL'",200:"source_id='FACTSET'",201:"source_id='WIND' AND source_field_name='FA_TOT_REV'",202:"source_id='BBG_DL' AND source_field_name='TOTAL_EQUITY'",205:"source_id='MORNING_STAR' AND metric_code='NET_FLOWS'",206:"metric_code='REV_TOTAL' AND source_id IN ('BBG_DL','SEC_XBRL')",207:"metric_code='NET_INCOME' AND source_id IN ('REFINITIV','SEC_XBRL')"}
    return select('field_mappings',fields,filters[n])


def market(n,markets):
    subjects='market_code,year'; totals="fund_type='全部开放式与ETF合计'";where=['market_code IN ('+quoted(markets)+')'];metrics=[]
    assets={224,225,226,227,228,230,232,233,234,235,237,240,241,243,244,245,246,247,248,336,337,339,342,343,344,345,346,348}
    flow={224,225,226,232,236,238,239,242,246,336,338,341,347,350};share={227,229,231,237,240,244,247,340,349}
    if n == 336:
        return ("SELECT u.year,u.net_assets_usd_bn-e.net_assets_usd_bn AS asset_gap_usd_bn,"
                "u.net_flows_usd_bn-e.net_flows_usd_bn AS flow_gap_usd_bn "
                "FROM global_fund_market_flows u JOIN global_fund_market_flows e USING(year,fund_type) "
                "WHERE u.market_code='US' AND e.market_code='EU' AND u.year=2025 "
                "AND u.fund_type='全部开放式与ETF合计'")
    if n in assets:metrics.append('net_assets_usd_bn')
    if n in flow:metrics.append('net_flows_usd_bn')
    if n in share:metrics.append('market_share_pct')
    types={229:('股票','债券'),231:('货币','债券','股票'),244:('货币',),340:('货币','债券'),349:('股票',)}
    if n in types:where.append('('+' OR '.join("fund_type LIKE '"+x+"%'" for x in types[n])+')');subjects+=',fund_type'
    elif n in {227,232,233,237,240,246,247}:where.append('NOT ('+totals+')');subjects+=',fund_type'
    else:where.append(totals)
    yrs={228:(2021,2025),230:(2021,2025),235:(2024,2025),238:(2022,2022),239:(2024,2024),241:(2021,2025),242:(2021,2025),243:(2021,2025),248:(2023,2025),341:(2024,2024),342:(2023,2025),343:(2021,2025),344:(2023,2025),350:(2024,2025)}
    a,b=yrs.get(n,(2025,2025));where.append(f'year BETWEEN {a} AND {b}')
    return select('global_fund_market_flows',subjects+','+','.join(metrics),' AND '.join(where),'net_assets_usd_bn DESC' if n==348 else 'market_code,year,fund_type')


ALLOC={249:('JP_GPIF','equity_pct fixed_income_pct foreign_alloc_pct'),250:('JP_GPIF','total_assets_usd_bn annual_return_pct'),251:('NO_GPFG','equity_pct annual_return_pct'),252:('JP_GPIF NO_GPFG','equity_pct fixed_income_pct alternatives_pct cash_and_other_pct'),253:('US_CALPERS','alternatives_pct'),254:('CA_CPPIB','alternatives_pct foreign_alloc_pct'),255:('CN_NCSSF','annual_return_pct total_assets_usd_bn'),256:('CN_EAP','total_assets_usd_bn annual_return_pct'),257:('CN_INS','fixed_income_pct equity_pct alternatives_pct'),258:('CN_NCSSF CN_EAP CN_INS','equity_pct annual_return_pct'),259:('OECD_US CN_NCSSF CN_EAP','equity_pct'),260:('OECD','pct_of_gdp'),261:('OECD','equity_pct fixed_income_pct'),262:('OECD_NL OECD_UK','fixed_income_pct'),263:('OECD_AU','equity_pct cash_and_other_pct'),264:('OECD_CH OECD_CA','alternatives_pct'),265:('OECD_DE','fixed_income_pct equity_pct'),266:('JP_GPIF CN_NCSSF','equity_pct fixed_income_pct alternatives_pct cash_and_other_pct annual_return_pct'),267:('US_CALPERS CN_EAP','equity_pct alternatives_pct'),268:('US_CALPERS CA_CPPIB NO_GPFG JP_GPIF','total_assets_usd_bn annual_return_pct'),269:('CN_INS CN_NCSSF CN_EAP','total_assets_usd_bn equity_pct fixed_income_pct'),270:('JP_GPIF NO_GPFG CN_NCSSF','annual_return_pct'),273:('OECD_JP JP_GPIF','equity_pct fixed_income_pct alternatives_pct cash_and_other_pct'),274:('OECD_US','total_assets_usd_bn equity_pct'),275:('*','equity_pct'),276:('NO_GPFG CA_CPPIB US_CALPERS','alternatives_pct'),351:('JP_GPIF','equity_pct fixed_income_pct foreign_alloc_pct'),352:('JP_GPIF','equity_pct fixed_income_pct'),353:('JP_GPIF','annual_return_pct'),354:('CN_NCSSF CN_EAP','annual_return_pct'),355:('CN_INS','equity_pct fixed_income_pct'),356:('CN_NCSSF CN_EAP','fixed_income_pct'),357:('NO_GPFG','equity_pct'),358:('US_CALPERS','alternatives_pct'),359:('OECD_US OECD_JP','equity_pct'),360:('OECD_US CN_NCSSF CN_EAP','equity_pct')}

def allocation(n):
    if n in (249,351,253):
        # The disclosed breakdown lives in the source note; the aggregate alone cannot answer the split.
        code = 'US_CALPERS' if n == 253 else 'JP_GPIF'
        return select('ltc_asset_allocation','inst_code,year,caliber_note',
                      f"inst_code='{code}' AND year=(SELECT MAX(year) FROM ltc_asset_allocation WHERE inst_code='{code}')")
    if n in (271,272,361,362):return select('warehouse_holder_stats','report_period,avg_inst_holding_pct,avg_retail_holding_pct',"report_period=(SELECT MAX(report_period) FROM warehouse_holder_stats)" if n==361 else '', 'report_period')
    scope,cols=ALLOC[n];table='ltc_asset_allocation a';cond=[]
    if scope=='OECD':cond.append("inst_code LIKE 'OECD_%'")
    elif scope!='*':cond.append('inst_code IN ('+quoted(scope.split())+')')
    if n==260:cond.append('pct_of_gdp>100')
    if n==270:cond.append('year=2022')
    elif n in (268,269):cond.append('year BETWEEN 2024 AND 2025')
    elif n in (250,255,256):cond.append('year BETWEEN 2020 AND 2025')
    elif n not in (251,266,353,354):cond.append('year=(SELECT MAX(b.year) FROM ltc_asset_allocation b WHERE b.inst_code=a.inst_code)')
    if n==275:cond.append('equity_pct IS NOT NULL');order='equity_pct DESC,inst_code LIMIT 1'
    else:order='inst_code,year'
    return select(table,'inst_code,year,'+','.join(cols.split()),' AND '.join(cond),order)


def holdings(n):
    money='net_assets_usd_bn';flows='m1_net_flow_mn,m2_net_flow_mn,m3_net_flow_mn';nport={277:('Vanguard',money+','+flows),278:('Vanguard',money),279:('Fidelity',money+','+flows),280:('PIMCO',money+',qtr_net_flow_mn'),281:('iShares (BlackRock)',money+','+flows),282:('',money),290:('',money+','+flows),291:('Fidelity',flows),292:('PIMCO',flows),296:('',flows),373:('Vanguard',money),374:('Fidelity',flows),375:('iShares (BlackRock)',money),376:('PIMCO',flows)}
    if n in nport:
        manager,cols=nport[n];where=[]
        if manager:where.append('manager_group='+quoted([manager]))
        if n in (279,374):where.append("fund_name LIKE '%index%'")
        if n==290:where.append("UPPER(fund_name)='VANGUARD TOTAL STOCK MARKET INDEX FUND'")
        top={278:3,282:5,373:3,375:1}.get(n);order='net_assets_usd_bn DESC,fund_name' if top else 'fund_name,report_date';return select('sec_nport_fund_flows','fund_name,report_date,'+cols,' AND '.join(where),order+(f' LIMIT {top}' if top else ''))
    eids={283:'BX',284:'KKR',285:'APO',286:'ARES',287:'FHI',288:'BX KKR',293:'BX',294:'KKR',295:'APO',363:'BLK',364:'STT',365:'TROW',366:'IVZ',367:'BEN',368:'BX',369:'KKR'};ent=eids.get(n);where='entity_id IN ('+quoted(ent.split())+')' if ent else '1=1';top={284:10,287:10,293:1,294:1,364:10,365:1,366:10,370:1}.get(n)
    if n==288:return "WITH ranked AS (SELECT entity_id,weight_in_13f_pct,ROW_NUMBER() OVER (PARTITION BY entity_id ORDER BY value_usd_mn DESC,holding_id) AS pos FROM sec_13f_holdings WHERE entity_id IN ('BX','KKR')) SELECT entity_id,SUM(weight_in_13f_pct) AS top10_weight_pct FROM ranked WHERE pos<=10 GROUP BY entity_id"
    if n in (370,371,372):where+=' AND ticker IN ('+quoted({370:['NVDA'],371:['AAPL','MSFT'],372:['GOOG','GOOGL','AMZN']}[n])+')'
    cols='entity_id,issuer_name,value_usd_mn'+(',weight_in_13f_pct' if n in (284,294) else '')
    return select('sec_13f_holdings',cols,where,'value_usd_mn DESC,holding_id'+(f' LIMIT {top}' if top else ''))


def warehouse(n):
    tab='dw_raw_table_catalog';prod='warehouse_product_master'
    if n==297:return select(tab,'schema_name,COUNT(*) AS table_count,SUM(column_count) AS field_count','','schema_name').replace(' ORDER BY',' GROUP BY schema_name ORDER BY')
    if 298<=n<=301 or n in (381,382,383):
        cond={298:"domain_group LIKE '%养老%' OR table_comment_cn LIKE '%养老金%' OR table_comment_cn LIKE '%年金%' OR table_name LIKE '%PENSION%' OR table_name LIKE '%EAPFUND%'",299:"schema_name='MORNING_STAR' AND (table_name LIKE '%NETFLOW%' OR table_name LIKE '%FEE%' OR table_comment_cn LIKE '%费率%')",300:"schema_name='BBG_DL' AND (table_name LIKE '%BOND%' OR table_name LIKE '%INDEX%' OR table_comment_cn LIKE '%债券%' OR table_comment_cn LIKE '%指数%')",301:"schema_name='TYDW_FILESYNC' AND (table_name LIKE 'HK%' OR table_name LIKE '%OPTION%' OR table_comment_cn LIKE '%期权%')",381:"schema_name='MORNING_STAR'",382:"schema_name='BBG_DL'",383:"schema_name='TYDW_FILESYNC' AND (table_name LIKE '%FUND%' OR table_comment_cn LIKE '%基金%')"}[n]
        return select(tab,'COUNT(*) AS table_count' if n==382 else 'schema_name,table_name',cond)
    if 302<=n<=305:
        table=['MS_FUND_NETFLOW_QTR','CMFHOLDERSTRUCTURE','EAPFUNDINDUSTRYMOHRSS','IAMFUNDDESCRIPTION'][n-302];return select('dw_raw_column_dictionary','column_name,sample_type'+(',sample_value' if n==302 else ''),'table_name='+quoted([table]),'ordinal_pos')
    if n==306:return 'SELECT product_category,COUNT(*) AS product_count FROM warehouse_product_master GROUP BY product_category'
    if n==380:return select(prod,'COUNT(*) AS product_count')
    cat={307:'保险资管产品',308:'保险资管产品',309:'企业年金养老金产品',310:'香港交易所上市ETF',311:'香港交易所上市ETF',312:'香港交易所上市ETF',313:'中国公募基金(晨星分类)',314:'全球上市ETF与基金(彭博)',315:'保险资管产品',377:'保险资管产品',378:'保险资管产品',379:'香港交易所上市ETF'}[n];where=['product_category='+quoted([cat])];mgr={307:['平安'],308:['泰康'],311:['华夏'],312:['南方东英'],315:['太保'],377:['平安','泰康'],378:['人保','太保']}.get(n)
    if mgr:where.append('('+' OR '.join("manager_name LIKE '%"+m+"%'" for m in mgr)+')')
    if n==313:where.append("risk_or_rating LIKE '%R4%'")
    return select(prod,'product_code,product_name',' AND '.join(where),'product_code,product_name')


def reference(case):
    n=int(case['case_id'][3:]);ents=json.loads(case['expected_entities']);q=case['question'];sql=case['reference_sql'];metrics=json.loads(case['expected_metrics'])
    if case['is_unanswerable_guard']:return '-- REFUSAL GUARDRAIL'
    if n in (145,146):return select('entities','entity_id,subsidiary_13f_name,governance_note','entity_id='+quoted(ents))
    if 194<=n<=208:return governance(n)
    if 224<=n<=248 or 336<=n<=350:return market(n,ents)
    if 249<=n<=276 or 351<=n<=362:return allocation(n)
    if 277<=n<=296 or 363<=n<=376:return holdings(n)
    if 297<=n<=315 or 377<=n<=383:return warehouse(n)
    if n==384:return select('am_annual_panel','SUM(aum_total_bn) AS total_aum_usd_bn','year=2025')
    if n==385:return select('am_annual_panel','entity_id,year,aum_total_bn','year=2025 AND aum_total_bn>1000','aum_total_bn DESC')
    if not metrics:raise ValueError(f'Missing metric {n}')
    condition=sql[sql.upper().index(' WHERE ')+7:]
    if 119<=n<=136:condition=condition.replace(",'RATIO_13F_TO_AUM_PCT'",'')
    if 140<=n<=144:condition=condition.replace("metric_code='AUM_FEE_EARNING'","metric_code IN ('AUM_FEE_EARNING','AUM_TOTAL')")
    if n==184:
        return ("SELECT entity_id,period_year,metric_code,value_std,unit_std FROM fact_observations "
                "WHERE (entity_id='FHI' AND metric_code='AUM_TOTAL' AND period_year BETWEEN 2024 AND 2025) "
                "OR (entity_id='MACRO_US' AND metric_code='FED_FUNDS_RATE' AND period_year BETWEEN 2022 AND 2025) "
                "ORDER BY entity_id,period_year")
    if 184<=n<=193:
        years=re.findall(r'20\d\d',q);a,b=years[-2:];condition+=f' AND period_year BETWEEN {a} AND {b} ORDER BY period_year'
    if n in (332,333):condition=re.sub(r'period_year=\d{4}','period_year='+str(2024 if n==332 else 2025),condition)
    if '前三' in q:condition=condition.replace('LIMIT 5','LIMIT 3')
    return 'SELECT entity_id,period_year,metric_code,value_std,unit_std FROM fact_observations WHERE '+condition
