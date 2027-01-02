/* Independent dashboard startup. One module failure must not block another. */
function safeRun(fn){Promise.resolve().then(fn).catch(()=>{})}
function refreshAll(){safeRun(refreshStatus);safeRun(refreshSettings);safeRun(refreshCounts);safeRun(refreshTrees)}
safeRun(initDashboardControls);
// Every panel initializes independently. A failure in one panel can never block the rest of the dashboard.
refreshAll();safeRun(refreshNeedsAttention);safeRun(refreshComparisonHistoryCount);safeRun(()=>typeof refreshRoadmapHistoryCount==='function'&&refreshRoadmapHistoryCount());safeRun(loadWatch);safeRun(loadCandidates);setInterval(()=>safeRun(refreshStatus),3000);
