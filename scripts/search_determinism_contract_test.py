import ast,re,json,hashlib,tempfile
from pathlib import Path
p=Path(__file__).resolve().parents[1]/'agent_server.py'; s=p.read_text(encoding='utf-8'); tree=ast.parse(s)
names={'_uncertainty_for_evidence','_apply_uncertainty_guard','_canonicalize_semantic_plan'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
ns={'re':re,'json':json,'hashlib':hashlib}
exec(compile(ast.Module(body=nodes,type_ignores=[]),'<det-test>','exec'),ns)
f=ns['_canonicalize_semantic_plan']
text='这个人好像叫Lee Zhang，在UCSF做生物统计，找她最近的论文'
a={'items':[{'label':'name','value':'Lee Zhang','source_text':'好像叫Lee Zhang','scope':'PERSON','modifies':'PERSON','role':'identity','certainty':'CERTAIN','constraint':'HARD','required':True,'importance':100},{'label':'ranking','value':'newest','source_text':'最近','scope':'RESULT','modifies':'RESULT','role':'ranking','certainty':'CERTAIN','constraint':'HARD','required':True,'importance':100},{'label':'output','value':'10','scope':'RESULT','role':'output_limit','certainty':'CERTAIN','constraint':'HARD','required':True,'importance':100}], 'output':{'limit':10,'ranking':'newest'}}
b={'items':[{'label':'output','value':'10','scope':'RESULT','role':'output_limit','certainty':'CERTAIN','constraint':'NONE','required':False,'importance':10},{'label':'name','value':'Lee Zhang','source_text':'好像叫Lee Zhang','scope':'PERSON','modifies':'PERSON','role':'identity','certainty':'UNCERTAIN','constraint':'SOFT','required':False,'importance':65},{'label':'ranking','value':'newest','source_text':'最近','scope':'SEARCH','role':'ranking','certainty':'CERTAIN','constraint':'SOFT','required':False,'importance':10}], 'output':{'limit':10,'ranking':'newest'}}
ca=f(text,a); cb=f(text,b)
# Operational and uncertainty policies must converge despite model score/constraint drift.
def sig(x): return [(i['value'],i['scope'],i['role'],i['certainty'],i['constraint'],i.get('importance')) for i in x['items']]
assert sig(ca)==sig(cb),(sig(ca),sig(cb))
assert ca['output']==cb['output']
print('search determinism contract: OK')
