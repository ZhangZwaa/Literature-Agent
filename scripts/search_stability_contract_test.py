from pathlib import Path
import ast, re
root=Path(__file__).resolve().parents[1]
s=(root/'agent_server.py').read_text(encoding='utf-8')
assert 'def _basic_quick_search_fallback' in s
assert "return jsonify(ok=False,message='Local semantic planner failed'" not in s
assert 'Planner unavailable; conservative basic interpretation' in s
assert 'min(max(n*2,20),60)' in s
assert "source_errors['screening']" in s
for k in ('SERVER_VERSION','SERVICE_VERSION','APP_VERSION'):
    m=re.search(rf'^{k}\s*=\s*"([^"]+)"',s,re.M); assert m and m.group(1)=='1.9.8',(k,m.group(1) if m else None)
ast.parse(s)
j=(root/'web/static/js/watch.js').read_text(encoding='utf-8')
assert 'For broad searches, ordinary words' not in j
assert 'Search syntax examples' not in j
print('search stability contracts: OK')
