"""Regression tests for user-visible approvals, data lineage and the independent benchmark."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing, ExitStack
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.governance_history import clean_legacy, link_derived_facts
from scripts import run_dq_checks as checks
from scripts.strict_answers import read_result, dictionaries


class GovernanceReleaseTests(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        work = self.resources.enter_context(tempfile.TemporaryDirectory())
        path = str(Path(work) / 'qa.sqlite')
        shutil.copyfile(db.DB_PATH, path)
        self.resources.enter_context(patch.object(db, 'DB_PATH', path))
        self.resources.enter_context(patch.object(checks, 'DB_PATH', path))
        self.conn = self.resources.enter_context(closing(db.get_rw_conn()))
        self.client = self.resources.enter_context(TestClient(app))

    def first(self, sql, params=()):
        return self.conn.execute(sql, params).fetchone()[0]

    def test_approve_mapping_and_retry_with_comment(self):
        mid = self.first("SELECT mapping_id FROM field_mappings WHERE review_status='PENDING_REVIEW' LIMIT 1")
        payload = dict(mapping_id=mid, review_status='APPROVED', reviewer='功能验收', comment='隔离测试库验证')
        for _ in range(2):
            self.assertEqual(self.client.post('/api/mappings/review', json=payload).status_code, 200)
        self.assertEqual(self.first('SELECT review_status FROM field_mappings WHERE mapping_id=?', (mid,)), 'APPROVED')
        logs = list(self.conn.execute("SELECT reviewer,created_at FROM audit_review_logs WHERE target_type='FIELD_MAPPING' AND target_id=?", (str(mid),)))
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0][0], '功能验收')
        self.assertTrue(logs[0][1])
        with self.conn:
            clean_legacy(self.conn)
        self.assertEqual(self.first('SELECT count(*) FROM audit_review_logs WHERE reviewer=?', ('功能验收',)), 1)

    def test_observation_publish_and_missing_evidence(self):
        selected = self.first("""SELECT o.obs_id FROM p4_extracted_observations o JOIN field_mappings m
            ON o.raw_metric_label=m.source_field_name AND o.source_code=m.source_id AND o.metric_code=m.metric_code
            WHERE m.review_status IN ('APPROVED','VERIFIED') AND o.value_raw IS NOT NULL LIMIT 1""")
        with self.conn:
            self.conn.execute("UPDATE p4_extracted_observations SET review_status='PENDING_REVIEW' WHERE obs_id=?", (selected,))
        payload = dict(obs_id=selected, review_status='PUBLISHED')
        self.assertEqual(self.client.post('/api/governance/review-obs', json=payload).status_code, 200)
        self.assertFalse(self.client.post('/api/governance/review-obs', json=payload).json()['changed'])
        self.assertEqual(self.first('SELECT review_status FROM p4_extracted_observations WHERE obs_id=?',(selected,)), 'PUBLISHED')
        missing = self.first("SELECT obs_id FROM p4_extracted_observations WHERE value_raw IS NULL LIMIT 1")
        self.assertEqual(self.client.post('/api/governance/review-obs', json=dict(payload, obs_id=missing)).status_code, 400)

    def test_quality_rerun_keeps_manual_status_and_history(self):
        with patch.object(checks, 'maybe_enhance_with_llm', side_effect=lambda rule, context: rule):
            checks.run_quality_checks()
            issue = self.first("SELECT issue_id FROM dq_issues WHERE rule_code='DQ_05_STRUCTURAL_MISSING_OP_INCOME' ORDER BY issue_id DESC LIMIT 1")
            unchanged = self.first("SELECT COUNT(*) FROM dq_issues WHERE source_reference LIKE 'OBS_UID::%'")
            before = self.first('SELECT COUNT(*) FROM dq_check_events WHERE issue_id=?', (issue,))
            self.assertEqual(self.client.post('/api/governance/review-dq', json={'issue_id':issue,'review_status':'CONFIRMED_HANDLED'}).status_code,200)
            checks.run_quality_checks()
            checks.run_quality_checks()
        self.assertEqual(self.first('SELECT review_status FROM dq_issues WHERE issue_id=?',(issue,)), 'CONFIRMED_HANDLED')
        self.assertEqual(self.first("SELECT COUNT(*) FROM dq_issues WHERE source_reference LIKE 'OBS_UID::%'"), unchanged)
        self.assertEqual(self.first('SELECT COUNT(*) FROM dq_check_events WHERE issue_id=?',(issue,)), before+2)
        last=json.loads(self.first('SELECT observation_json FROM dq_check_events WHERE issue_id=? ORDER BY rowid DESC LIMIT 1',(issue,)))
        self.assertEqual(last['review_status'],'CONFIRMED_HANDLED')

    def test_every_derived_fact_recomputes_from_both_links(self):
        sql = """SELECT d.obs_id,d.entity_id,d.period_year,d.unit_std,d.value_std,d.source_url,d.source_field,
             n.entity_id,n.period_year,n.metric_code,n.value_std,n.source_url,b.entity_id,b.period_year,b.metric_code,b.value_std,b.source_url
             FROM fact_observations d JOIN fact_lineage x ON d.obs_id=x.derived_obs_id AND x.role='numerator'
             JOIN fact_lineage y ON d.obs_id=y.derived_obs_id AND y.role='denominator'
             JOIN fact_observations n ON n.obs_id=x.parent_obs_id JOIN fact_observations b ON b.obs_id=y.parent_obs_id"""
        with self.conn: link_derived_facts(self.conn)
        records=self.conn.execute(sql).fetchall()
        self.assertEqual(len(records),self.first("SELECT count(*) FROM fact_observations WHERE extraction_method='DERIVED_CALC'"))
        for oid,entity,year,unit,val,url,formula,ne,ny,ncode,n,nurl,be,by,bcode,b,burl in records:
            self.assertEqual((entity,year),(ne,ny))
            self.assertEqual((entity,year),(be,by))
            self.assertEqual(formula,f'DERIVED({ncode}/{bcode})')
            self.assertEqual(url,nurl)
            self.assertTrue(all(u.startswith('https://') for u in (nurl,burl)))
            self.assertAlmostEqual(val,round(n/b*(10 if unit=='BPS' else 100),2), places=6)
        data=self.client.get(f'/api/observations/{records[0][0]}/lineage').json()
        self.assertEqual({r['role'] for r in data['inputs']},{'numerator','denominator'})

    def test_every_reference_and_snapshot(self):
        cases=self.conn.execute('SELECT * FROM golden_qa_cases').fetchall()
        terms=dictionaries(self.conn)
        self.assertEqual(sum(c['is_unanswerable_guard'] for c in cases),30)
        self.assertEqual(len(cases),400)
        for case in cases:
            if case['is_unanswerable_guard']:continue
            facts=list(map(dict,self.conn.execute(case['reference_sql'])))
            result={'ok':True,'facts':facts,'sql':case['reference_sql'],'answer':'当前没有该产品对应记录' if not facts else '已查到'}
            ok,detail=read_result(self.conn,case,result,terms)
            self.assertTrue(ok,(case['case_id'],detail))

    def test_complete_answer_rejects_wrong_entity_date_metric_unit_and_value(self):
        case=self.conn.execute("SELECT * FROM golden_qa_cases WHERE case_id='QA-002'").fetchone()
        row=dict(self.conn.execute(case['reference_sql']).fetchone())
        for field,wrong in [('entity_id','BX'),('period_year',2001),('metric_code','AUM_TOTAL'),('unit_std','USD_B'),('value_std',row['value_std']+.01)]:
            with self.subTest(field=field):
                res=dict(ok=True,sql=case['reference_sql'],facts=[dict(row,**{field:wrong})])
                self.assertFalse(read_result(self.conn,case,res)[0])

    def test_ranking_rejects_subset_extra_duplicates_or_wrong_order(self):
        case=self.conn.execute("SELECT * FROM golden_qa_cases WHERE case_id='QA-089'").fetchone()
        rows=list(map(dict,self.conn.execute(case['reference_sql'])))
        for candidate in [rows[:1],rows+[rows[-1]],rows[:-1]+[rows[0]],list(reversed(rows))]:
            self.assertFalse(read_result(self.conn,case,dict(ok=True,sql=case['reference_sql'],facts=candidate))[0])

    def test_refusal_must_explain_source_boundary(self):
        case=self.conn.execute("SELECT * FROM golden_qa_cases WHERE is_unanswerable_guard LIMIT 1").fetchone()
        res={'ok':True,'refusal':True,'facts':[],'answer':'暂时出错'}
        self.assertFalse(read_result(self.conn,case,res)[0])
        self.assertTrue(read_result(self.conn,case,dict(res,answer='该机构未收录在本库的财务报表范围内。'))[0])
        self.assertFalse(read_result(self.conn,case,dict(res,facts=[{'value':1}]))[0])

    def test_internal_reader_and_editor_identity(self):
        settings=dict(DRC_ACCESS_MODE='internal',DRC_ALLOWED_HOSTS='research.example',
                      DRC_EDITOR_USER='editor',DRC_EDITOR_PASSWORD='test-editor',DRC_VIEWER_USER='reader',DRC_VIEWER_PASSWORD='test-reader')
        with patch.dict(os.environ,settings), TestClient(app,base_url='https://research.example') as client:
            payload=dict(mapping_id=self.first("SELECT mapping_id FROM field_mappings WHERE review_status='PENDING_REVIEW' LIMIT 1"),review_status='APPROVED')
            self.assertEqual(client.get('/',auth=('reader','test-reader')).status_code,200)
            self.assertEqual(client.post('/api/mappings/review',json=payload,auth=('reader','test-reader')).status_code,403)
            self.assertEqual(client.post('/api/mappings/review',json=payload,auth=('editor','test-editor')).status_code,200)
            self.assertEqual(self.first('SELECT reviewer FROM audit_review_logs ORDER BY log_id DESC LIMIT 1'),'editor')
