"""Migrate known demo seeds, preserve actual decisions, and trace multi-input derived facts."""
import hashlib
import json
import re

LEGACY_DEMO = {'e3cfb2ebed81fe1ddf073e8a6d6353317dfc81aa52c627af858f0d9856bfcd9d', '4a2a136f2b859ae76d122c37204e762be310c9a80d3b4c986197274547df4177', '65df3b69cf45983c0bfd0fadb049ecac89b9586ceb7cb9abc4a729666fff114a', '8a06db8b80d0f520b4091308a8128246c81e3ff3672ee72ab53c54e140a03014'}
PUBLIC = {'FRED_MACRO','SEC_10K_TEXT','SEC_13F_XML','SEC_XBRL'}

def initial_mapping_status(source,status):
    if status in ('CAUTION_APPROVED','PENDING_REVIEW'):return 'PENDING_REVIEW'
    return 'VERIFIED' if source in PUBLIC else 'CATALOG_ONLY'

def clean_legacy(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS governance_migrations(version TEXT PRIMARY KEY)')
    if not conn.execute("SELECT 1 FROM governance_migrations WHERE version='metric-seed-attribution-1'").fetchone():
        conn.execute("""UPDATE metric_dictionary SET reviewed_by=NULL
            WHERE reviewed_by='DRC数据治理组' AND metric_code IN
            ('ORGANIC_GROWTH_PCT','HOLDINGS_13F_CONSENSUS','CN_NON_MONETARY_NAV','CN_ETF_SCALE')
            AND NOT EXISTS (SELECT 1 FROM audit_review_logs a WHERE a.target_type='METRIC_DICT'
                            AND a.target_id=metric_dictionary.metric_code)""")
        conn.execute("INSERT INTO governance_migrations VALUES ('metric-seed-attribution-1')")
    if conn.execute("SELECT 1 FROM governance_migrations WHERE version='review-origin-1'").fetchone():return
    for row in conn.execute('SELECT log_id,target_type,target_id,action,reviewer,comment FROM audit_review_logs').fetchall():
        digest=hashlib.sha256(json.dumps(list(row[1:]),ensure_ascii=False).encode()).hexdigest()
        if digest in LEGACY_DEMO:conn.execute('DELETE FROM audit_review_logs WHERE log_id=?',(row[0],))
    for mid,source,status in conn.execute("SELECT mapping_id,source_id,review_status FROM field_mappings WHERE reviewed_by='Iris' AND mapping_method='AI_SEMANTIC+RULE_VERIFIED' AND NOT EXISTS (SELECT 1 FROM audit_review_logs a WHERE a.target_type='FIELD_MAPPING' AND a.target_id=CAST(field_mappings.mapping_id AS TEXT))").fetchall():
        conn.execute('UPDATE field_mappings SET review_status=?,reviewed_by=NULL,reviewed_at=NULL WHERE mapping_id=?',(initial_mapping_status(source,status),mid))
    conn.execute("UPDATE metric_dictionary SET reviewed_by=NULL WHERE reviewed_by='Iris' AND NOT EXISTS (SELECT 1 FROM audit_review_logs a WHERE a.target_type='METRIC_DICT' AND a.target_id=metric_dictionary.metric_code)")
    conn.execute("INSERT INTO governance_migrations VALUES ('review-origin-1')")

def link_derived_facts(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS fact_lineage(derived_obs_id INTEGER NOT NULL,role TEXT NOT NULL,parent_obs_id INTEGER NOT NULL,PRIMARY KEY(derived_obs_id,role))')
    rows=conn.execute("SELECT obs_id,entity_id,period_year,source_field FROM fact_observations WHERE extraction_method='DERIVED_CALC'").fetchall()
    for oid,entity,year,field in rows:
        parsed=re.fullmatch(r'DERIVED\(([A-Z_0-9]+)/([A-Z_0-9]+)\)',field or '')
        if not parsed:continue
        parents=[]
        for metric in parsed.groups():
            matched=conn.execute("SELECT obs_id,source_url FROM fact_observations WHERE entity_id=? AND period_year=? AND metric_code=? AND value_std IS NOT NULL AND source_url LIKE 'https://%'",(entity,year,metric)).fetchall()
            if len(matched)!=1:break
            parents.append(matched[0])
        if len(parents)!=2:continue
        for role,(pid,url) in zip(('numerator','denominator'),parents):
            conn.execute('INSERT INTO fact_lineage VALUES (?,?,?) ON CONFLICT(derived_obs_id,role) DO UPDATE SET parent_obs_id=excluded.parent_obs_id',(oid,role,pid))
        conn.execute('UPDATE fact_observations SET source_url=? WHERE obs_id=? AND IFNULL(source_url, char(0))<>?',(parents[0][1],oid,parents[0][1]))
