from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from core import person_resolver as pr

def fake_get(url,timeout=15):
    if '/authors?' in url:
        return {'results':[{'id':'https://openalex.org/A1','display_name':'Li Zhang','last_known_institutions':[{'display_name':'University of California, San Francisco'}],'topics':[{'display_name':'Biostatistics'}]},{'id':'https://openalex.org/A2','display_name':'Li Zhang','last_known_institutions':[{'display_name':'University of Texas at Dallas'}],'topics':[{'display_name':'Neuroscience'}]}]}
    return {'results':[{'id':'https://openalex.org/W1','display_name':'Paper one','publication_year':2026,'publication_date':'2026-09-01','authorships':[{'author':{'display_name':'Li Zhang'}}]}]}
pr._get=fake_get
plan={'items':[{'scope':'PERSON','role':'identity','type':'name','value':'Li Zhang','certainty':'CERTAIN','constraint':'HARD'},{'scope':'PERSON','role':'identity_support','type':'institution','value':'UCSF','certainty':'CERTAIN','constraint':'HARD'},{'scope':'PERSON','role':'research_profile','type':'research_area','value':'biostatistics','certainty':'LIKELY','constraint':'SOFT'}]}
r=pr.resolve_person(plan)
assert r['resolved'] and r['openalex_author_id']=='A1',r
works=pr.fetch_author_works('A1',10)
assert len(works)==1 and works[0]['identity_provenance']['confirmed']
print('entity executor contract: OK')
