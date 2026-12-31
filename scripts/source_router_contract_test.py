from core.source_router import route_sources
all_sources=['pubmed','europe_pmc','arxiv','openalex','crossref','semantic_scholar']
a=route_sources({'mode':'TOPIC_DISCOVERY','items':[{'value':'biomedical AI','scope':'SEARCH','role':'topic'}]},'biomedical AI','',all_sources,{})
assert 'openalex' in a['tier1'] and ('pubmed' in a['tier1'] or 'europe_pmc' in a['tier1'])
b=route_sources({'mode':'TOPIC_DISCOVERY','items':[{'value':'AI methods','scope':'SEARCH','role':'topic'}]},'AI methods','prefer preprints',all_sources,{})
assert 'arxiv' in b['tier1']
c=route_sources({'mode':'ENTITY_PUBLICATIONS','items':[{'value':'Li Zhang','scope':'PERSON','role':'identity'}]},'author:"Li Zhang"','',all_sources,{})
assert 'openalex' in c['tier1']
d=route_sources({'mode':'TOPIC_DISCOVERY'},'AI','reduce requests',all_sources,{})
assert len(d['tier1'])<=2
print('source router contract: OK')
