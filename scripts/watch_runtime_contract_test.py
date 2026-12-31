"""Fast static/runtime contract checks for Watch regex and local planner JSON helpers."""
from pathlib import Path
import ast
import json

root=Path(__file__).resolve().parents[1]
server=root/'agent_server.py'
text=server.read_text(encoding='utf-8')
assert 'import re as _re' not in text and '_re.' not in text, 'Mixed regex aliases remain in agent_server.py'
mod=ast.parse(text)
imports={a.name for n in mod.body if isinstance(n,ast.Import) for a in n.names}
assert 're' in imports, 'agent_server.py must import re at module scope'
print('PASS regex module contract')

# Exercise JSON extraction helper without starting the server or making network calls.
ns={'json':json, 're':__import__('re')}
start=text.index('def _extract_json_object(')
end=text.index('def _quick_search_importance_debug(', start)
exec(text[start:end],ns)
extract=ns['_extract_json_object']
assert extract('{"target_type":"paper","items":[]}')['target_type']=='paper'
assert extract('```json\n{"target_type":"person","items":[]}\n```')['target_type']=='person'
assert extract('Result:\n{"target_type":"topic","items":[]}')['target_type']=='topic'
print('PASS local planner JSON extraction contract')
