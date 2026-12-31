import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from core.metadata_reconciliation import reconcile_records
rows=[
 {'source':'pubmed','external_id':'1','title':'Example Paper','doi':'10.1/ABC','year':'2026','published':'2026-09-01','authors':['A One','B Two'],'abstract':''},
 {'source':'europe_pmc','external_id':'2','title':'Example paper','doi':'https://doi.org/10.1/abc','year':'2026','published':'2026-09-01','authors':['A One','B Two'],'abstract':'full abstract'},
 {'source':'openalex','external_id':'W3','title':'Example Paper','doi':'10.1/abc','year':'2027','published':'2026-09-01','authors':['A One','B Two'],'journal':'Journal X'}]
out=reconcile_records(rows)
assert len(out)==1, out
r=out[0]
assert r['metadata_source_count']==3
assert r['abstract']=='full abstract'
assert set(r['metadata_sources'])=={'pubmed','europe_pmc','openalex'}
assert 'year' in r['metadata_conflicts']
assert r['metadata_provenance']['doi']
print('metadata reconciliation contract: OK')
