import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from openpyxl import Workbook

from app import research_documents as docs
from app.chart_planning import requested_limit
from app.collection_support import CollectionRejected, source_scope
from app.p4_pipeline import _infer_and_prune_tabular_rows


class PublicResearchDocuments(unittest.TestCase):
    def test_landing_table_with_links_and_a_title(self):
        raw="""<table><tr><td>公告入口</td><td>发布日期</td></tr><tr><td><a href="/">规则</a></td><td>2019</td></tr></table>
        <table><tr><th colspan="2">某基金历史净值</th></tr><tr><td>日期</td><td>单位净值(元)</td></tr>
        <tr><td><a href="/detail">2025/1/2</a></td><td>1.3015</td></tr><tr><td>更多</td><td>--</td></tr></table>"""
        result=docs.html_records(BeautifulSoup(raw,"html.parser"),"采集历史净值")
        self.assertEqual(result,[{"日期":"2025/1/2","单位净值(元)":"1.3015"}])

    def test_asset_balance_cannot_be_holding_ratio(self):
        self.assertFalse(docs.table_matches([{"行业":"能源","占基金资产净值比例(%)":"2.7","公允价值":"72100"}],"季度报告期末基金资产净值"))
        self.assertEqual(docs.topics("基金资产净值"),{"assets"})

    def test_assets_carry_source_period_unit_and_page(self):
        text="某基金第1季度报告\n单位：人民币元\n(2025 年1 月1 日-2025 年3 月31 日)\n4.期末基金资产净值 11,452.36\n5.期末基金份额净值 1.51"
        row,=docs.report_facts([(4,text)],"基金净资产")
        self.assertEqual((row["value"],row["page_loc"],row["unit"]),("11,452.36","Page 4","人民币元"))
        self.assertIn("3 月31 日",row["period"])

    def test_source_evidence_matches_both_value_and_page(self):
        row={"metric_name":"net flows","value":12.4,"verbatim_quote":"Net flows were 12.4 million.","page_loc":"Page 3"}
        pages=["[Page 8]\nNet flows were 12.4 million."]
        with self.assertRaises(CollectionRejected):docs.evidence_records([row],pages,"基金净流入")
        self.assertEqual(docs.evidence_records([dict(row,page_loc="Page 8")],pages,"基金净流入")[0]["value"],12.4)

    def test_years_cross_page_headers(self):
        pages=[(6,"单位：人民币元\n期末数据 2025 年末 2024 年末"),(7,"某基金年度报告\n期末基金资产净值 12,345.34 14,912.01")]
        result=docs.report_facts(pages,"2024年基金净资产")
        self.assertEqual([(r["period"],r["value"]) for r in result],[("2024年末","14,912.01")])

    def test_workbook_empty_margins_and_multiple_headers(self):
        w=Workbook();s=w.active
        for row in [(None,"Monthly assets"),(None,None,"单位：百万元"),(None,None,"项目","Assets"),(None,None,"End of Month"),(None,None,"2025年1月",42),(None,None,"2025年2月",39)]:s.append(row)
        result=docs.worksheet_records(w,"基金行业规模")
        self.assertEqual([(r["End of Month"],r["Assets"]) for r in result],[("2025年1月",42),("2025年2月",39)])
        self.assertEqual(result[0]["source_unit"],"单位:百万元")

    def test_column_evidence_preserves_ids_and_missing_values(self):
        raw=[{"Scheme Code":"001234","date":"30-04-2025","nav":"1.9852"},{"Scheme Code":"001234","date":"01-05-2025","nav":"--"}]
        with patch("app.p4_pipeline.gateway.resolve_active_backend",return_value="local_semantic"):
            _,_,rows=_infer_and_prune_tabular_rows(raw,"https://example.com","历史净值","净值")
        self.assertEqual((rows[1]["scheme_code"],rows[1]["date"],rows[1]["nav"]),("001234","2025-05-01",None))
        self.assertEqual(docs.date_series(["05/06/2025"])("05/06/2025"),"05/06/2025")

    def test_explicit_nav_change_uses_observed_endpoints(self):
        records=[{"日期":"2025-01-02","单位净值":"1.00"},{"日期":"2025-01-06","单位净值":"1.05"}]
        q="根据单位净值计算2025-01-02到2025-01-06的变动率"
        self.assertEqual(docs.compute_nav_change(records,q)[0]["单位净值区间变动率(%)"],5)
        with self.assertRaises(CollectionRejected): docs.compute_nav_change(records,q.replace("01-06","01-05"))

    def test_xml_requires_a_complete_document(self):
        raw=b"<root><holdings><holding><name>A</name><value>100</value></holding><holding><name>B</name><value>90</value></holding></holdings></root>"
        self.assertEqual(len(docs.xml_records(raw,"基金持仓")),2)
        with self.assertRaises(CollectionRejected):docs.xml_records(raw[:-3],"基金持仓")

    def test_public_suffix_respects_hosted_tenant_boundary(self):
        self.assertEqual(source_scope("https://research.provider.co.uk/a"),"provider.co.uk")
        self.assertNotEqual(source_scope("https://one.github.io"),source_scope("https://two.github.io"))

    def test_explicit_or_absent_ranking(self):
        self.assertEqual(requested_limit("对比各机构资产规模"),60)
        self.assertEqual(requested_limit("排名前五家"),5)
        self.assertEqual(requested_limit("最近12期"),12)
