"""Offline regression checks on a temporary copy. Does not call external providers."""
import json, shutil, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import db, p4_pipeline
from app.main import app
from app.derived_indicators import compile_indicator

class RevisionSmoke(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)
        shutil.copy2(db.DB_PATH,self.path/'test.db')
        self.db_patch=patch.object(db,'DB_PATH',str(self.path/'test.db'));self.db_patch.start()
        self.client=TestClient(app)
    def tearDown(self):
        self.client.close();self.db_patch.stop();self.tmp.cleanup()
    def test_chart_library_and_board_reuse(self):
        r=self.client.get('/api/bi/datasets');self.assertEqual(r.status_code,200);d=r.json();native=[x for x in d['charts'] if x['id'].startswith('native-svg-')];self.assertGreaterEqual(len(native),5)
        charts=[{'chart_id':x['id'],'width':1} for x in native[:5]]
        ids=[]
        for name in ['验收A','验收B']:
            r=self.client.post('/api/custom-boards',json={'title':name,'charts':[]});self.assertEqual(r.status_code,200);bid=r.json()['board']['board_id'];ids.append(bid)
            self.assertEqual(self.client.put('/api/custom-boards/'+bid,json={'charts':charts}).status_code,200)
        boards={b['board_id']:b for b in self.client.get('/api/custom-boards').json()['boards']};self.assertEqual(len(boards[ids[0]]['charts']),5)
        self.assertEqual(self.client.put('/api/custom-boards/'+ids[0],json={'charts':charts[1:]}).status_code,200)
        boards={b['board_id']:b for b in self.client.get('/api/custom-boards').json()['boards']};self.assertEqual(len(boards[ids[0]]['charts']),4);self.assertEqual(len(boards[ids[1]]['charts']),5);self.assertGreaterEqual(len(self.client.get('/api/bi/charts').json()['charts']),len(native))
    def test_indicator(self):
        datasets=self.client.get('/api/bi/datasets').json()['datasets'];ds=next(d for d in datasets if d['id']=='ltc_asset_allocation');field=next(f['key'] for f in ds['fields'] if f['kind']=='number')
        spec={'name':'测试指标','unit':'测试单位','dataset':ds['id'],'inputs':{'A':field},'expression':'A*2'}
        r=self.client.post('/api/bi/indicators/preview',json=spec);self.assertEqual(r.status_code,200,r.text);self.assertTrue(r.json()['rows'])
        r=self.client.post('/api/bi/indicators',json=spec);self.assertEqual(r.status_code,200,r.text);key=r.json()['dataset_id'];self.assertIn(key,[d['id'] for d in self.client.get('/api/bi/datasets').json()['datasets']]);self.assertEqual(self.client.post('/api/bi/indicators/preview',json={**spec,'expression':'__import__("os")'}).status_code,400)
        with db.get_ro_conn() as c:self.assertEqual(c.execute('SELECT count(*) FROM metric_dictionary WHERE metric_code=?',(key.upper(),)).fetchone()[0],1)
    def test_core_and_review_guards(self):
        for endpoint in ['/api/health','/api/llm/status','/api/collection/overview','/api/governance/overview']:
            self.assertEqual(self.client.get(endpoint).status_code,200,endpoint)
        self.assertEqual(self.client.post('/api/mappings/review',json={'mapping_id':-1,'review_status':'APPROVED'}).status_code,404)
        self.assertEqual(self.client.post('/api/governance/review-obs',json={'obs_id':-1,'review_status':'PUBLISHED'}).status_code,404)
        with patch.object(p4_pipeline.gateway,'resolve_active_backend',return_value='local_semantic'):
            r=self.client.post('/api/collection/nl',json={'instruction':'采集某个未指定机构的全新专题'});self.assertEqual(r.status_code,200);self.assertEqual(r.json()['status'],'NEEDS_INPUT')
if __name__=='__main__':unittest.main(verbosity=2)
