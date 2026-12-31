from pathlib import Path
s=(Path(__file__).resolve().parents[1]/'agent_server.py').read_text(encoding='utf-8')
checks={
 'version':'SERVER_VERSION = "1.10.2"' in s and 'SERVICE_VERSION = "1.10.2"' in s,
 'planner alternatives':'EXACT_VARIANT|SYNONYM|RELATED_CONCEPT' in s,
 'progressive rounds':"out['query_rounds']=rounds[:3]" in s,
 'executor rounds':"for round_idx,round_query in enumerate(query_rounds[:3],1):" in s,
 'early stop':'Primary wording wins. Expand only when recall is still clearly thin.' in s,
 'local uncertainty window':'pos+len(value)+18' in s,
 'related not auto':"kind=='RELATED_CONCEPT'" in s,
}
for k,v in checks.items():
    if not v: raise AssertionError(k)
print('search progressive expansion contract: OK')
