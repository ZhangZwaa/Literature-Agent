"""Deterministic compiler contract tests. No network and no LLM calls."""
from pathlib import Path
import importlib.util, sys, types
ROOT=Path(__file__).resolve().parents[1]
# Importing agent_server needs project dependencies; this test is intended to run in the normal app environment.
spec=importlib.util.spec_from_file_location('la_server_test', ROOT/'agent_server.py')
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
base={'id':'quick-search','name':'Quick Search','enabled':True,'frequency':'daily','threshold':0,'max_candidates':10,'query':'','instructions':'','sources':['pubmed','europe_pmc','arxiv','openalex']}

def c(text, mode, items, output=None):
    return m._compile_quick_from_semantic_plan(text,{'mode':mode,'items':items,'output':output or {}},base)

# Person research profile must not become paper filter.
x=c('UCSF biostatistician Li Zhang latest 10 papers','ENTITY_PUBLICATIONS',[
 {'value':'Li Zhang','type':'name','scope':'PERSON','role':'identity'},
 {'value':'UCSF School of Medicine','type':'institution','scope':'PERSON','role':'identity_support'},
 {'value':'biostatistics','type':'research_area','scope':'PERSON','role':'research_profile'},
 {'value':'newest first','scope':'RESULT','role':'ranking'},
 {'value':'10','scope':'RESULT','role':'output_limit'}])
assert 'author:"Li Zhang"' in x['query'] and 'institution:' in x['query'] and 'biostatistics' not in x['query']
assert x['max_candidates']==10

# Topic must survive when methodology is a semantic paper filter.
x=c('latest AI papers, 5 methodology papers','TOPIC_DISCOVERY',[
 {'value':'AI','type':'topic','scope':'SEARCH','role':'topic'},
 {'value':'methodology','type':'paper_type','scope':'PAPER','role':'required_filter','constraint':'HARD'},
 {'value':'latest','scope':'RESULT','role':'ranking'}])
assert 'AI' in x['query'] and 'methodology' not in x['query']
assert x['max_candidates']==5
assert x['semantic_filters'][0]['value']=='methodology'

# Same term may be a real paper topic when scoped as PAPER/topic.
x=c('Li Zhang biostatistics papers','ENTITY_PUBLICATIONS',[
 {'value':'Li Zhang','type':'name','scope':'PERSON','role':'identity'},
 {'value':'biostatistics','type':'topic','scope':'PAPER','role':'topic'}])
assert 'biostatistics' in x['query']
print('search planner compiler contracts: OK')
