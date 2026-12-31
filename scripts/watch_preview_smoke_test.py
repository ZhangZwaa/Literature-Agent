"""Offline smoke tests for Watch Preview branches. No source retrieval is performed."""
from agent_server import app

CASES = [
    "find recent papers about spatial transcriptomics",
    "find papers by Li Zhang, ORCID 0000-0001-9242-0763, newest first",
    "find papers by Li Zhang at UCSF in 2026",
]

app.testing = True
client = app.test_client()
failed = False
for text in CASES:
    try:
        response = client.post('/watch/quick/preview', json={'instructions': text})
        ctype = response.headers.get('Content-Type', '')
        ok = response.status_code == 200 and 'application/json' in ctype
        print(('PASS' if ok else 'FAIL'), response.status_code, text)
        if not ok:
            print(response.get_data(as_text=True)[:800])
            failed = True
    except Exception as exc:
        print('FAIL', type(exc).__name__, exc, text)
        failed = True
raise SystemExit(1 if failed else 0)
