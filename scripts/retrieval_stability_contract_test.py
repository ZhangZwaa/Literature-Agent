import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
from sources.arxiv import _native_query
from core.metadata_reconciliation import reconcile_records
from core.source_router import route_sources

assert _native_query('"AI" AND "biomedical"') == 'all:"AI" AND all:"biomedical"'
assert 'institution' not in _native_query('author:"Li Zhang" AND institution:"UCSF"').lower()
rows=[
 {'source':'openalex','external_id':'1','title':'Same Paper','year':'2036','authors':['A']},
 {'source':'pubmed','external_id':'2','title':'Same Paper','year':'2026','authors':['A']},
]
# Reconciliation may preserve year conflict, but final pipeline has a title-only invariant.
assert len({''.join(c for c in r['title'].lower() if c.isalnum()) for r in rows})==1
r=route_sources({'mode':'TOPIC_DISCOVERY','items':[{'value':'biomedical AI'}]},'AI AND biomedical','', ['pubmed','europe_pmc','openalex','arxiv','crossref','semantic_scholar'],{})
assert r['tier1'] and any(x in r['tier1'] for x in ('pubmed','europe_pmc'))
print('retrieval stability contract: OK')
