"""Offline integration against a fresh copy of the shipped database."""
import math, statistics, shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import db
from app.main import app
from app.derived_indicators import preview_indicator, save_indicator, list_indicators
from app.custom_bi import discover_all_datasets

class AdvancedIndicator(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); path=Path(self.tmp.name)/'research.db';shutil.copy2(db.DB_PATH,path);self.p=patch.object(db,'DB_PATH',str(path));self.p.start()
        self.base=dict(name='研究测试',unit='%',dataset='am_annual_panel',frequency='annual',time_field='year',groups=['entity_id'],inputs={'A':'rev_total_mn'})
        with db.get_ro_conn() as c:self.am=[tuple(r) for r in c.execute("SELECT year,rev_total_mn,net_income_mn FROM am_annual_panel WHERE entity_id='AMG' ORDER BY year")]
    def tearDown(self):self.p.stop();self.tmp.cleanup()
    def actual(self,expression,**kw):
        spec={**self.base,'expression':expression,**kw};return preview_indicator(spec)
    def am_values(self,expr,expected,**kw):
        r=self.actual(expr,**kw);rows=[x for x in r['rows'] if x['entity_id']=='AMG'];self.assertTrue(rows,expr)
        for row in rows:
            i=next(i for i,a in enumerate(self.am) if a[0]==int(row['year']));self.assertAlmostEqual(row['derived_value'],expected(i),places=6,msg=expr)
    def test_yoy(self): self.am_values('YOY(A)',lambda i:(self.am[i][1]/self.am[i-1][1]-1)*100)
    def test_shift_diff(self):
        self.am_values('SHIFT(A,1)',lambda i:self.am[i-1][1]);self.am_values('DIFF(A,1)',lambda i:self.am[i][1]-self.am[i-1][1]);self.am_values('PCT_CHANGE(A,1)',lambda i:(self.am[i][1]/self.am[i-1][1]-1)*100)
    def test_rolling(self):
        for fn,calc in [('MA',statistics.mean),('STD',statistics.pstdev),('SUM',sum),('MIN',min),('MAX',max)]:self.am_values(fn+'(A,3)',lambda i:calc([x[1] for x in self.am[i-2:i+1]]))
    def test_cagr(self):self.am_values('CAGR(A,3)',lambda i:((self.am[i][1]/self.am[i-3][1])**(1/3)-1)*100)
    def test_corr_beta(self):
        inputs={'A':'rev_total_mn','B':'net_income_mn'}
        def xs(i):return [r[1] for r in self.am[i-2:i+1]]
        def ys(i):return [r[2] for r in self.am[i-2:i+1]]
        self.am_values('CORR(A,B,3)',lambda i:statistics.correlation(xs(i),ys(i)),inputs=inputs)
        self.am_values('BETA(A,B,3)',lambda i:statistics.covariance(xs(i),ys(i))/statistics.variance(ys(i)),inputs=inputs)
    def test_composition(self):
        self.am_values('MA(FLOW(A,B),N)',lambda i:statistics.mean([r[1]/r[2]*100 for r in self.am[i-2:i+1]]),inputs={'A':'rev_total_mn','B':'net_income_mn'},parameters={'N':3},functions={'DIVIDE':{'arguments':['X','Y'],'expression':'X/Y'},'FLOW':{'arguments':['X','Y'],'expression':'DIVIDE(X,Y)*100'}})
    def test_quarter_and_month(self):
        with db.get_ro_conn() as c:
            q=dict(c.execute('SELECT time_period,obs_value FROM ext_data_api_ecb_europa_eu_ca05a6'))
            m={(r[0][:7],r[1]):r[2] for r in c.execute('SELECT record_date,security_desc,avg_interest_rate_amt FROM ext_api_fiscaldata_treasur_6975ea')}
        qspec=dict(name='季度',unit='%',dataset='ext_data_api_ecb_europa_eu_ca05a6',frequency='quarterly',time_field='time_period',groups=[],inputs={'A':'obs_value'})
        for r in preview_indicator({**qspec,'expression':'YOY(A)'})['rows']:
            year,quarter=r['time_period'].split('-');prior=f'{int(year)-1}-{quarter}';self.assertAlmostEqual(r['derived_value'],(q[r['time_period']]/q[prior]-1)*100,places=7)
        for r in preview_indicator({**qspec,'expression':'QOQ(A)'})['rows']:
            year,quarter=r['time_period'].split('-Q');prior=f'{year}-Q{int(quarter)-1}' if quarter!='1' else f'{int(year)-1}-Q4';self.assertAlmostEqual(r['derived_value'],(q[r['time_period']]/q[prior]-1)*100,places=7)
        mspec=dict(name='月度',unit='%',dataset='ext_api_fiscaldata_treasur_6975ea',frequency='monthly',time_field='record_date',groups=['security_desc'],inputs={'A':'avg_interest_rate_amt'},expression='MOM(A)')
        for r in preview_indicator(mspec)['rows']:
            y,mo=map(int,r['record_date'].split('-'));prev=f'{y:04d}-{mo-1:02d}' if mo>1 else f'{y-1:04d}-12';k=r['security_desc'];self.assertAlmostEqual(r['derived_value'],(m[(r['record_date'],k)]/m[(prev,k)]-1)*100,places=7)
    def cross_spec(self):return dict(name='跨表比例',unit='%',dataset='global_fund_market_flows',frequency='annual',time_field='year',groups=[],inputs={'A':{'field':'net_assets_usd_bn','filters':{'market_code':'US','fund_type':'全部开放式与ETF合计'}},'B':{'dataset':'ltc_asset_allocation','field':'total_assets_usd_bn','time_field':'year','filters':{'inst_code':'OECD_US'}}},expression='A/B*100')
    def test_cross_and_versions(self):
        spec=self.cross_spec();r=preview_indicator(spec);self.assertGreater(r['valid_count'],0)
        with db.get_ro_conn() as c:
            actual=dict(c.execute("SELECT f.year,f.net_assets_usd_bn/l.total_assets_usd_bn*100 FROM global_fund_market_flows f JOIN ltc_asset_allocation l ON f.year=l.year WHERE f.market_code='US' AND f.fund_type='全部开放式与ETF合计' AND l.inst_code='OECD_US'"))
        for row in r['rows']:self.assertAlmostEqual(row['derived_value'],actual[int(row['year'])])
        a=save_indicator(spec);b=save_indicator({**spec,'expression':'A/B','unit':'倍','previous_version':a['dataset_id']});self.assertEqual(b['version'],2);self.assertEqual(a['root_id'],b['root_id']);self.assertEqual(len(list_indicators()),2)
        with db.get_ro_conn() as c:
            old=c.execute('SELECT derived_value FROM '+a['dataset_id']).fetchone()[0];new=c.execute('SELECT derived_value FROM '+b['dataset_id']).fetchone()[0];self.assertAlmostEqual(old,new*100)
        with self.assertRaises(ValueError):save_indicator({**spec,'previous_version':a['dataset_id']})
        self.assertTrue(any(x['id']==b['dataset_id'] for x in discover_all_datasets()))
        with TestClient(app) as client:
            self.assertEqual(client.get('/api/bi/indicators').status_code,200)
            self.assertIn(b['dataset_id'],[x['table_name'] for x in client.get('/api/schema').json()['tables']])
            p=client.post('/api/sql',json={'sql':'SELECT * FROM '+b['dataset_id']});self.assertEqual(p.status_code,200,p.text);self.assertTrue(p.json()['rows'])
    def test_no_implicit_duplicate_alignment(self):
        with self.assertRaisesRegex(ValueError,'多条记录'):self.actual('YOY(A)',groups=[])
    def test_gap_and_daily(self):
        # Add isolated synthetic daily/missing-period test fixture, never persist in shipped DB.
        import json
        with db.get_rw_conn() as c:
            c.execute('CREATE TABLE test_calendar (entity TEXT, period TEXT, value REAL)');c.executemany('INSERT INTO test_calendar VALUES (?,?,?)',[('X','2023-Q1',10),('X','2024-Q1',20),('X','2024-Q2',30),('Y','2024-Q1',999)])
            f=[dict(key='entity',label='主体',kind='text'),dict(key='period',label='期间',kind='date'),dict(key='value',label='数值',kind='number',unit='')];c.execute('INSERT INTO bi_datasets_dynamic(dataset_id,name,source_id,table_name,description,fields_json,row_count,updated_at) VALUES (?,?,?,?,?,?,?,?)',('test_calendar','测试','test','test_calendar','',json.dumps(f),4,'2026'))
        spec=dict(name='gap',unit='%',dataset='test_calendar',frequency='quarterly',time_field='period',groups=['entity'],inputs={'A':'value'},expression='YOY(A)');r=preview_indicator(spec);self.assertEqual(r['valid_count'],1);self.assertEqual(r['rows'][0]['derived_value'],100)
        with db.get_rw_conn() as c:c.execute('DELETE FROM test_calendar');c.executemany('INSERT INTO test_calendar VALUES (?,?,?)',[('X','2026-01-02',10),('X','2026-01-05',20),('X','2026-01-06',30)])
        r=preview_indicator({**spec,'frequency':'daily','expression':'PCT_CHANGE(A,1)'});self.assertEqual(r['rows'][0]['period'],'2026-01-05');self.assertAlmostEqual(r['rows'][0]['derived_value'],100)
    def test_key_aggregation(self):
        spec=dict(name='按机构汇总',unit='百万美元',dataset='sec_13f_holdings',aligned=True,groups=['entity_id'],inputs={'A':{'field':'value_usd_mn','aggregate':'SUM','aggregation_note':'样本内持仓市值合计'}},expression='A');r=preview_indicator(spec)
        with db.get_ro_conn() as c:expected=dict(c.execute('SELECT entity_id,SUM(value_usd_mn) FROM sec_13f_holdings GROUP BY entity_id'))
        for x in r['rows']:self.assertAlmostEqual(x['derived_value'],expected[x['entity_id']],places=6)
    def test_all_registered_datasets(self):
        for ds in discover_all_datasets():
            fields=[f for f in ds['fields'] if f['kind']=='number'];self.assertTrue(fields,ds['id']);ok=False
            for f in fields:
                try: preview_indicator(dict(name='覆盖',unit=f.get('unit') or '原单位',dataset=ds['id'],inputs={'A':f['key']},expression='A'));ok=True;break
                except ValueError:pass
            self.assertTrue(ok,ds['id'])
    def test_invalid(self):
        for expr in ['__import__("os")','A/0','MA(A,0)','MA(A,999)','CORR(A,A,1)','IF(A,A,0)','A.__class__','A>0']:
            with self.subTest(expr=expr), self.assertRaises(ValueError):self.actual(expr)
        with self.assertRaises(ValueError):self.actual('F(A)',functions={'F':{'arguments':['X'],'expression':'F(X)'}})
        with self.assertRaises(ValueError):self.actual('A+B',inputs={'A':'rev_total_mn','B':'aum_total_bn'})
        with self.assertRaises(ValueError):self.actual('A',inputs={'A':{'field':'rev_total_mn','factor':.001}})

if __name__=='__main__': unittest.main()
