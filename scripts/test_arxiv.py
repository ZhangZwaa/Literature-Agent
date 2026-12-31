from sources.arxiv import smoke_test
try:
    rows=smoke_test()
    assert isinstance(rows,list)
    print('arXiv smoke test: OK ·',len(rows),'results')
except Exception as exc:
    print('arXiv smoke test: FAILED ·',type(exc).__name__+':',exc)
    raise
