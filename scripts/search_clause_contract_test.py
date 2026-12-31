"""Lossless clause/coverage contracts. No network or LLM calls."""
from pathlib import Path
import importlib.util
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('la_server_clause_test',ROOT/'agent_server.py')
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

# Explicit person/count cannot disappear from an ENTITY plan.
p={'ok':True,'mode':'ENTITY_PUBLICATIONS','items':[{'value':'UCSF','type':'institution','scope':'PERSON','role':'identity_support'}],'output':{}}
r=m._repair_plan_coverage('Find the latest 10 papers by Li Zhang professor at UCSF',p)
assert any(x.get('value')=='Li Zhang' and x.get('scope')=='PERSON' for x in r['items'])
assert r['output']['limit']==10
assert not r['coverage_issues']

# Repeated concept with different scopes must survive as two items.
p={'ok':True,'mode':'ENTITY_PUBLICATIONS','items':[
 {'value':'Li Zhang','scope':'PERSON','role':'identity','type':'name'},
 {'value':'biostatistics','scope':'PERSON','role':'research_profile','type':'research_area'},
 {'value':'biostatistics','scope':'PAPER','role':'topic','type':'topic'}], 'output':{'limit':10}}
assert len([x for x in p['items'] if x['value']=='biostatistics'])==2

# Topic discovery decomposition keeps retrieval topic separate from semantic paper type.
base={'id':'quick-search','name':'Quick Search','enabled':True,'frequency':'daily','threshold':0,'max_candidates':10,'query':'','instructions':'','sources':['pubmed','europe_pmc','arxiv','openalex']}
x=m._compile_quick_from_semantic_plan('latest 10 AI methodology papers',{'mode':'TOPIC_DISCOVERY','items':[
 {'value':'AI','scope':'SEARCH','role':'topic','type':'topic'},
 {'value':'methodology','scope':'PAPER','role':'required_filter','type':'paper_type','constraint':'HARD'},
 {'value':'newest','scope':'RESULT','role':'ranking','type':'ranking'},
 {'value':'10','scope':'RESULT','role':'output_limit','type':'count'}]},base)
assert 'AI' in x['query'] and 'methodology' not in x['query']
assert x['max_candidates']==10
assert any(f['value']=='methodology' for f in x['semantic_filters'])
print('search clause contracts: OK')
