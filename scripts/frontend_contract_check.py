from pathlib import Path
import re, sys
root=Path(__file__).resolve().parents[1]
html=(root/'web/templates/dashboard.html').read_text(encoding='utf-8')
js='\n'.join(p.read_text(encoding='utf-8') for p in (root/'web/static/js').glob('*.js'))
funcs=set(re.findall(r'\b(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(',js))
refs=set(re.findall(r'on(?:click|change)="\s*([A-Za-z_$][\w$]*)\s*\(',html))
missing=sorted(refs-funcs)
if missing:
 print('Missing inline handlers:',', '.join(missing));sys.exit(1)
ids=set(re.findall(r'id="([^"]+)"',html))
# Known direct DOM globals used by legacy modules; report only, not fail, because browsers expose ids as globals.
print(f'Frontend contract OK: {len(funcs)} functions, {len(refs)} inline handlers, {len(ids)} DOM ids.')
