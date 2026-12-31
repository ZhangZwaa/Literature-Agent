import ast, re
from pathlib import Path
p=Path(__file__).resolve().parents[1]/'agent_server.py'
s=p.read_text(encoding='utf-8')
tree=ast.parse(s)
names={'_uncertainty_for_evidence','_apply_uncertainty_guard'}
nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
ns={'re':re}
exec(compile(ast.Module(body=nodes,type_ignores=[]),'<uncertainty-test>','exec'),ns)
f=ns['_uncertainty_for_evidence']
assert f('这个人好像叫Lee Zhang，在UCSF做生物统计','Lee Zhang','Lee Zhang')=='UNCERTAIN'
assert f('Her name is Li Zhang; I am not sure she is at UCSF','Li Zhang','Li Zhang') is None
assert f('Her name is Li Zhang; I am not sure she is at UCSF','UCSF','UCSF')=='UNCERTAIN'
assert f('I think the name is Lee Zhang at UCSF','Lee Zhang','Lee Zhang')=='UNCERTAIN'
x=ns['_apply_uncertainty_guard']('这个人好像叫Lee Zhang，在UCSF做生物统计',{'value':'Lee Zhang','source_text':'好像叫Lee Zhang','role':'identity','constraint':'HARD','required':True,'certainty':'CERTAIN','importance':100,'reason':''})
assert x['certainty']=='UNCERTAIN' and x['constraint']=='SOFT' and not x['required'] and x['importance']<=65
assert 'certainty==\'CERTAIN\' and constraint==\'HARD\'' in s
print('search uncertainty contract: OK')
