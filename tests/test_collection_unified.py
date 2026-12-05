"""Network-isolated integration tests: real SQLite and FastAPI; external responses are fixtures, not live calls."""
import json, shutil, tempfile, unittest, hashlib
from pathlib import Path
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from app import db,p4_pipeline as p, custom_bi as bi, nl2sql_engine as nl
from app.main import app
from app.collection_support import json_rows, CollectionRejected, next_page_url

class UnifiedCollectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        shutil.copy2(db.DB_PATH,self.root/'db.sqlite'); (self.root/'raw').mkdir()
        self.stack=[]
        for obj,key,val in [(db,'DB_PATH',str(self.root/'db.sqlite')),(p,'P4_DOC_DIR',str(self.root/'raw')),(p,'_validate_public_url',lambda u:u),(p.gateway,'resolve_active_backend',lambda:'local_semantic')]:
            pa=patch.object(obj,key,val);pa.start();self.stack.append(pa)
        self.client=TestClient(app)
        self.url='https://example.org/research.csv'
    def tearDown(self):
        self.client.close()
        for pa in reversed(self.stack):pa.stop()
        self.tmp.cleanup()
    def test_newer_batch_cannot_be_overwritten_or_audited_twice(self):
        url='https://example.org/research-history.csv'
        first=self.collect(url,self.response(url,b'period,assets\n2024,80\n','text/csv'))
        second=self.collect(url,self.response(url,b'period,assets\n2024,90\n','text/csv'))
        self.assertNotEqual(first['pending_id'],second['pending_id'])
        review='/api/collection/review'
        approved=self.client.post(review,json={'dataset_id':second['pending_id'],'approve':True}).json()
        self.assertTrue(approved['ok'],approved)
        replay=self.client.post(review,json={'dataset_id':second['pending_id'],'approve':True}).json()
        self.assertEqual(replay['status'],'NO_UPDATE')
        self.assertEqual(self.client.post(review,json={'dataset_id':first['pending_id'],'approve':True}).status_code,400)
        with db.get_ro_conn() as con:
            count=con.execute("SELECT COUNT(*) FROM audit_review_logs WHERE target_type='COLLECTION_BATCH' AND target_id=?",(second['pending_id'],)).fetchone()[0]
            self.assertEqual(count,1)
        values=db.execute_safe_readonly_sql('SELECT assets FROM '+approved['target_dataset_id'])['rows']
        self.assertEqual(values,[{'assets':90.0}])

    def response(self,url,content,ctype='application/json',status=200):
        return httpx.Response(status,content=content if isinstance(content,bytes) else json.dumps(content).encode(),headers={'content-type':ctype},request=httpx.Request('GET',url))
    def collect(self,url,resp):
        with patch.object(p,'_fetch_public_document',return_value=resp):
            return self.client.post('/api/collection/nl',json={'instruction':url}).json()
    def counts(self):
        with db.get_ro_conn() as c:return [c.execute('select count(*) from '+t).fetchone()[0] for t in ('bi_datasets_dynamic','metric_dictionary','data_sources')]
    def test_01_blank_fund_code(self):
        before=self.counts();u='http://api.fund.eastmoney.com/f10/lsjz?fundCode='
        with patch.object(p,'_fetch_public_document',return_value=self.response(u,{'data':None,'errcode':4,'errmsg':'404'})) as f,patch.object(p,'company_search',return_value=[]) as search:
            r=self.client.post('/api/collection/nl',json={'instruction':u}).json();f.assert_called_once_with(u);search.assert_called_once()
        self.assertEqual(r['status'],'NEEDS_INPUT');self.assertEqual(before,self.counts())
    def test_02_business_404(self):
        before=self.counts();u='https://example.org/api'
        r=self.collect(u,self.response(u,{'data':None,'errcode':4,'errmsg':'404','totalcount':0,'pagesize':0,'pageindex':0}));self.assertEqual(r['status'],'FAILED',r);self.assertEqual(before,self.counts());self.assertFalse(r.get('target_dataset_id'))
    def test_03_empty_and_http_error(self):
        before=self.counts();u='https://example.org/api'
        for payload,status in [({'data':[],'errcode':0},200),({'success':False,'data':[]},200),({'message':'forbidden'},403),({'message':'not found'},404)]:
            r=self.collect(u,self.response(u,payload,status=status));self.assertFalse(r['ok'],r);self.assertFalse(r.get('target_dataset_id'))
        self.assertEqual(before,self.counts())
    def test_04_nested_and_control(self):
        x=json_rows({'errcode':0,'data':{'LSJZList':[{'FSRQ':'2026-01-01','DWJZ':'1.05','LJJZ':'1.20','errcode':0}]},'totalcount':1});self.assertEqual(x,[{'FSRQ':'2026-01-01','DWJZ':'1.05','LJJZ':'1.20'}]);self.assertRaises(CollectionRejected,json_rows,{'data':{'errcode':4,'data':[]}})
    def test_05_increment_chart_query(self):
        u=self.url
        r=self.collect(u,self.response(u,b'period,return_pct\n2024,1.2\n2025,2.5\n','text/csv'));self.assertTrue(r['ok'],r);self.assertEqual(r['summary']['inserted'],2);key=r['target_dataset_id']
        r=self.collect(u,self.response(u,b'period,return_pct\n2025,2.5\n2026,3.1\n','text/csv'));self.assertTrue(r['ok'],r);self.assertEqual(r['summary']['inserted'],1);self.assertEqual(r['summary']['deduped'],1)
        r=self.collect(u,self.response(u,b'period,return_pct\n2025,2.5\n2026,3.1\n','text/csv'));self.assertEqual(r['status'],'NO_UPDATE',r)
        ds=next(d for d in bi.discover_all_datasets() if d['id']==key);self.assertEqual(ds['row_count'],3)
        chart=bi.execute_bi_spec_query({'dataset':key,'kind':'line','x':'period','measures':['return_pct'],'aggregation':'avg'});self.assertEqual(len(chart['rows']),3)
        with db.get_ro_conn() as c:
            ctx,_=nl._build_dynamic_schema_context(c);self.assertIn(key,ctx);self.assertEqual(c.execute(f'SELECT COUNT(*) FROM "{key}"').fetchone()[0],3)
        self.assertEqual(db.execute_safe_readonly_sql(f'SELECT return_pct FROM {key} WHERE period=\'2026\'')['rows'][0]['return_pct'],3.1)
        spec={'title':'测试采集图表','binding':{'dataset':key,'kind':'line','x':'period','measures':['return_pct'],'aggregation':'avg'}}
        chart=bi.save_chart_spec(spec);cid=chart.get('chart_id') or chart.get('id') or chart.get('chart',{}).get('chart_id');self.assertTrue(cid,chart)
    def test_06_review_isolation(self):
        u='https://example.org/unknown.csv';r=self.collect(u,self.response(u,b'period,assets\n2024,100\n2025,120\n','text/csv'));self.assertEqual(r['status'],'NEEDS_REVIEW',r);key=r['pending_id'];self.assertNotIn(key,[x['id'] for x in bi.discover_all_datasets()]);self.assertFalse(db.execute_safe_readonly_sql('SELECT payload FROM p4_pending_custom')['ok'])
        r=self.client.post('/api/collection/review',json={'dataset_id':key,'approve':True}).json();self.assertTrue(r['ok'],r);self.assertIn(key,[x['id'] for x in bi.discover_all_datasets()])
    def test_07_reject_candidate(self):
        u='https://example.org/reject.csv';r=self.collect(u,self.response(u,b'period,assets\n2024,100\n','text/csv'));self.assertEqual(r['status'],'NEEDS_REVIEW',r);key=r['pending_id'];r=self.client.post('/api/collection/review',json={'dataset_id':key,'approve':False}).json();self.assertEqual(r['status'],'REJECTED');self.assertNotIn(key,[x['id'] for x in bi.discover_all_datasets()])
    def test_08_pagination(self):
        u='https://example.org/data?page=1';v='https://example.org/data?page=2'
        a={'data':[{'period':'2024','return_pct':1}],'links':{'next':v},'totalcount':2};b={'data':[{'period':'2025','return_pct':2}],'links':{'next':None},'totalcount':2}
        with patch.object(p,'_fetch_public_document',side_effect=lambda url:self.response(url,a if url==u else b)) as f:
            r=self.client.post('/api/collection/nl',json={'instruction':u}).json();self.assertEqual(f.call_count,2);self.assertTrue(r['ok'],r);self.assertEqual(r['summary']['inserted'],2)
    def test_09_unresolved_pagination(self):
        u='https://example.org/partial';r=self.collect(u,self.response(u,{'data':[{'period':'2024','return_pct':1}],'totalcount':40}));self.assertFalse(r['ok'],r);self.assertFalse(r.get('target_dataset_id'))
    def test_10_nl_search_and_discovery(self):
        url='https://example.org/official.csv';resp=self.response(url,b'period,return_pct\n2024,1\n','text/csv')
        with patch.object(p,'company_search',return_value=[{'url':url,'title':'official'}]) as search,patch.object(p,'choose_links',return_value=[url]),patch.object(p,'_fetch_public_document',return_value=resp):
            r=self.client.post('/api/collection/nl',json={'instruction':'采集某机构的年度收益率'}).json();self.assertTrue(r['ok'],r);search.assert_called_once()
    def test_11_website_discovery(self):
        url='https://example.org/';link=url+'file.csv';html=self.response(url,b'<html><a href="file.csv">Research data</a></html>','text/html');csv=self.response(link,b'period,return_pct\n2024,1\n','text/csv')
        with patch.object(p.gateway,'resolve_active_backend',return_value='efund'),patch.object(p.gateway,'generate',return_value={'ok':False}),patch.object(p,'choose_links',return_value=[link]),patch.object(p,'_fetch_public_document',side_effect=lambda u:html if u==url else csv):
            r=self.client.post('/api/collection/nl',json={'instruction':url+' 采集年度收益率'}).json();self.assertTrue(r['ok'],r)
    def test_12_schema_change_no_data_loss(self):
        u=self.url;r=self.collect(u,self.response(u,b'period,return_pct\n2024,1\n','text/csv'));key=r['target_dataset_id'];r=self.collect(u,self.response(u,b'period,another_pct\n2025,2\n','text/csv'));self.assertFalse(r['ok'],r);self.assertEqual(next(d for d in bi.discover_all_datasets() if d['id']==key)['row_count'],1)
    def test_13_evidence(self):
        r={'value':12.3,'verbatim_quote':'Fund net assets 12.3 billion'};self.assertEqual(p._evidence_records([r],['Fund net assets 12.3 billion']),[r]);self.assertRaises(CollectionRejected,p._evidence_records,[{**r,'value':999}],['Fund net assets 12.3 billion'])
    def test_14_historical_archive(self):
        file=Path(__file__).resolve().parents[1]/'data/p4_raw_docs/ext_data_api_ecb_europa_eu_ca05a6.csv';u='https://example.org/archived-ecb.csv';r=self.collect(u,self.response(u,file.read_bytes(),'text/csv'));self.assertEqual(r['status'],'NEEDS_REVIEW',r);r=self.client.post('/api/collection/review',json={'dataset_id':r['pending_id'],'approve':True}).json();self.assertTrue(r['ok'],r);self.assertGreater(r['summary']['inserted'],0)
    def test_15_relative_pagination(self):
        self.assertIn('page%5Bnumber%5D=2',next_page_url({'links':{'next':'&page%5Bnumber%5D=2'}},'https://example.org/data?filter=x&page%5Bnumber%5D=1'))
    def test_16_conflicting_revision_preserves_old(self):
        u=self.url;r=self.collect(u,self.response(u,b'period,return_pct\n2024,1\n','text/csv'));self.assertTrue(r['ok'],r);key=r['target_dataset_id']
        r=self.collect(u,self.response(u,b'period,return_pct\n2024,2\n2025,3\n','text/csv'));self.assertFalse(r['ok'],r)
        self.assertEqual(db.execute_safe_readonly_sql(f'SELECT return_pct FROM {key}')['rows'],[{'return_pct':1.0}])
    def test_17_resume_pending(self):
        u='https://example.org/review.csv';r=self.collect(u,self.response(u,b'period,assets\n2024,100\n','text/csv'));self.assertEqual(r['status'],'NEEDS_REVIEW',r)
        pending=self.client.get('/api/collection/overview').json()['pending'];self.assertIn(r['pending_id'],[x['pending_id'] for x in pending])
    def test_18_chart_board(self):
        r=self.collect(self.url,self.response(self.url,b'period,return_pct\n2024,1\n2025,2\n','text/csv'));key=r['target_dataset_id']
        chart=bi.save_chart_spec({'title':'采集图表','binding':{'dataset':key,'kind':'line','x':'period','measures':['return_pct'],'aggregation':'avg'}})
        board=bi.create_board('测试看板',charts=[{'chart_id':chart['id'],'width':1}]);self.assertTrue(board['charts']);self.assertIn(chart['id'],str(board['charts']))
    def test_19_blank_optional_parameter_valid(self):
        u='https://example.org/data?fundCode='
        r=self.collect(u,self.response(u,{'data':[{'period':'2024','return_pct':1}]}));self.assertTrue(r['ok'],r)
    def test_20_blank_parameter_discover_same_source(self):
        u='https://api.example.org/data?fundCode='; v='https://api.example.org/data?fundCode=000001'
        with patch.object(p,'_fetch_public_document',side_effect=lambda url:self.response(url,{'errcode':4,'data':None} if url==u else {'data':[{'period':'2024','return_pct':1}]})) as f,patch.object(p,'company_search',return_value=[{'url':v,'title':'published query'}]) as search,patch.object(p,'choose_links',return_value=[v]):
            r=self.client.post('/api/collection/nl',json={'instruction':u}).json();self.assertTrue(r['ok'],r);self.assertEqual(r['resolved_url'],v);self.assertEqual(f.call_count,2);self.assertEqual(search.call_args.args[1],'example.org')
    def test_21_explicit_code_no_guess(self):
        u='https://example.org/data?fundCode='; v=u+'000001'
        with patch.object(p,'_fetch_public_document',return_value=self.response(v,{'data':[{'period':'2024','return_pct':1}]})) as f:
            r=self.client.post('/api/collection/nl',json={'instruction':u+' 基金代码000001'}).json();self.assertTrue(r['ok'],r);f.assert_called_once_with(v)
    def test_22_reject_unrelated_search_link(self):
        u='https://example.org/data?fundCode='; v='https://other.org/data?fundCode=000001';before=self.counts()
        with patch.object(p,'_fetch_public_document',return_value=self.response(u,{'errcode':4,'data':None})) as f,patch.object(p,'company_search',return_value=[{'url':v,'title':'unrelated'}]),patch.object(p,'choose_links',return_value=[v]):
            r=self.client.post('/api/collection/nl',json={'instruction':u}).json();self.assertEqual(r['status'],'NEEDS_INPUT');self.assertEqual(before,self.counts());f.assert_called_once_with(u)
    def test_23_numeric_only_is_retained_for_review(self):
        u='https://example.org/numbers.csv';r=self.collect(u,self.response(u,b'assets,flows\n100,10\n200,20\n','text/csv'))
        self.assertEqual(r['status'],'NEEDS_REVIEW',r);self.assertEqual(r['summary']['extracted'],2)
    def test_24_text_only_reference_data(self):
        u='https://example.org/funds.csv';r=self.collect(u,self.response(u,'fund_name,country\n基金甲,中国\n基金乙,日本\n'.encode(),'text/csv'))
        self.assertEqual(r['status'],'NEEDS_REVIEW',r);self.assertEqual(r['summary']['extracted'],2)
        approved=self.client.post('/api/collection/review',json={'dataset_id':r['pending_id'],'approve':True}).json();self.assertTrue(approved['ok'],approved)
    def test_25_parameter_recovery_from_evidence(self):
        u='https://example.org/api?instrument=';v=u+'ABC';doc='https://example.org/docs';quote='The public instrument code is ABC.'
        def response(url):
            if url==u:return self.response(url,{'errcode':4,'data':None})
            if url==doc:return self.response(url,('<html>'+quote+'</html>').encode(),'text/html')
            self.assertEqual(url,v);return self.response(url,{'data':[{'period':'2024','return_pct':1}]})
        def gen(system,user,**kw):
            if 'candidates' in system:return {'ok':True,'text':json.dumps({'candidates':[{'values':{'instrument':'ABC'},'quote':quote}]})}
            return {'ok':False,'reason':'no extraction'}
        with patch.object(p.gateway,'resolve_active_backend',return_value='efund'),patch.object(p.gateway,'generate',side_effect=gen),patch.object(p,'company_search',return_value=[{'url':doc,'title':'public docs','snippet':quote}]),patch.object(p,'choose_links',side_effect=lambda candidates,*a,**kw: [x['url'] for x in candidates]),patch.object(p,'company_read',return_value=quote),patch.object(p,'_fetch_public_document',side_effect=response):
            r=self.client.post('/api/collection/nl',json={'instruction':u}).json();self.assertTrue(r['ok'],r);self.assertEqual(r['resolved_url'],v)
    def test_26_parameter_guess_rejected(self):
        from app.collection_support import plan_parameter_recovery
        with patch.object(p.gateway,'resolve_active_backend',return_value='efund'),patch.object(p.gateway,'generate',return_value={'ok':True,'text':json.dumps({'candidates':[{'values':{'instrument':'NOTREAL'},'quote':'Public code ABC'}]})}):
            self.assertEqual(plan_parameter_recovery('https://example.org/api?instrument=','',['Public code ABC'],'example.org'),[])
    def test_27_reader_extracts_rendered_data(self):
        u='https://example.org/page';quote='Fund assets reached 20 billion in 2025.'
        def gen(system,user,**kw):
            if quote in user and 'records' in system:return {'ok':True,'text':json.dumps({'records':[{'entity_or_item':'Fund','period':'2025','metric_name':'assets','value':20,'unit':'billion','verbatim_quote':quote}]})}
            return {'ok':False,'reason':'no records'}
        with patch.object(p.gateway,'resolve_active_backend',return_value='efund'),patch.object(p.gateway,'generate',side_effect=gen),patch.object(p,'company_search',return_value=[]),patch.object(p,'company_read',return_value=quote) as reader,patch.object(p,'_fetch_public_document',return_value=self.response(u,b'<html><body>Loading...</body></html>','text/html')):
            r=self.client.post('/api/collection/nl',json={'instruction':u}).json();self.assertEqual(r['status'],'NEEDS_REVIEW',r);reader.assert_called_once_with(u)
    def test_28_smart_chart_real_sql_preview_and_repair(self):
        spec={'title':'中国公募基金规模','dataset':'cn_fund_market_annual','kind':'line','x':'period','measures':['total_nav_trn_rmb'],'aggregation':'avg','match':{},'sort_dir':'asc','top_n':12}
        with patch.object(bi.gateway,'resolve_active_backend',return_value='efund'),patch.object(bi.gateway,'generate',side_effect=[{'ok':True,'text':json.dumps({**spec,'dataset':'nonexistent'})},{'ok':True,'text':json.dumps(spec)}]) as model:
            resp=self.client.post('/api/bi/ai-recommend',json={'prompt':'绘制中国公募基金资产规模趋势'});self.assertEqual(resp.status_code,200,resp.text);data=resp.json();self.assertTrue(data['preview']['rows']);self.assertEqual(model.call_count,2);self.assertEqual(data['spec']['binding']['series_config'][0]['field'],'total_nav_trn_rmb');self.assertEqual(data['preview']['rows'][0]['metric'],'total_nav_trn_rmb')
    def test_29_model_failure_is_visible(self):
        with patch.object(bi.gateway,'resolve_active_backend',return_value='efund'),patch.object(bi.gateway,'generate',return_value={'ok':False,'reason':'HTTP 401 认证失败'}):
            r=self.client.post('/api/bi/ai-recommend',json={'prompt':'基金规模'});self.assertEqual(r.status_code,400);self.assertIn('401',r.json()['detail'])
if __name__=='__main__': unittest.main(verbosity=2)
