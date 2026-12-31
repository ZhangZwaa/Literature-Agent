from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sources.arxiv import _native_query, _portable_parts
assert 'all:' in _native_query('spatial transcriptomics')
q=_native_query('author:"Li Zhang" AND institution:"UCSF" AND "biomarker"')
assert 'au:"Li Zhang"' in q
assert 'institution:' not in q.lower()
assert 'UCSF' not in q
assert 'biomarker' in q
print('arXiv adapter import/query contract: OK')
