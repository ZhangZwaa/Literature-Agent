/* Dashboard controls and Task Queue modal. No Library/Watch/Paper feature logic belongs here. */
let _taskQueueTimer=null;
async function dashboardAnalyzeNew(){const b=document.querySelector('[data-dashboard-action="analyze-new"]');if(b){b.disabled=true;b.textContent='Starting…'}try{let r=await api('/scan',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});if(typeof msg!=='undefined'&&msg)msg.textContent='';showToast(r.message||'Analysis started',r.queued?'info':'ok');if(typeof refreshStatus==='function')refreshStatus()}catch(e){showToast('Analyze failed: '+e.message,'err')}finally{if(b){b.disabled=false;b.textContent='Analyze New Papers'}}}
async function dashboardSync(){const b=document.querySelector('[data-dashboard-action="sync"]');if(b){b.disabled=true;b.textContent='Refreshing…'}try{let r=await api('/cache/sync',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});await dashboardRefresh(true);if(typeof msg!=='undefined'&&msg)msg.textContent='';showToast(r.message||'Local index refreshed','ok');api('/local/index/auto',{method:'POST'}).catch(()=>{})}catch(e){showToast('Refresh failed: '+e.message,'err')}finally{if(b){b.disabled=false;b.textContent='Refresh Index'}}}
async function dashboardRefresh(silent=false){const b=document.querySelector('[data-dashboard-action="refresh"]');if(b){b.disabled=true;b.textContent='Refreshing…'}try{await Promise.allSettled([refreshStatus(),refreshCounts(),refreshTrees(),refreshNeedsAttention(),refreshComparisonHistoryCount(),typeof refreshRoadmapHistoryCount==='function'?refreshRoadmapHistoryCount():Promise.resolve(),loadCandidates()]);if(typeof msg!=='undefined'&&msg)msg.textContent='';if(!silent)showToast('View refreshed','ok')}finally{if(b){b.disabled=false;b.textContent='Refresh View'}}}
function initDashboardControls(){document.addEventListener('click',e=>{let b=e.target.closest('[data-dashboard-action]');if(!b)return;let a=b.dataset.dashboardAction;if(a==='analyze-new')dashboardAnalyzeNew();else if(a==='sync')dashboardSync();else if(a==='refresh')dashboardRefresh(false)})}

function _stopTaskQueuePoll(){if(_taskQueueTimer){clearInterval(_taskQueueTimer);_taskQueueTimer=null}}
function closeTaskQueueModal(){_stopTaskQueuePoll();const el=document.getElementById('taskQueueModal');if(el)el.style.display='none'}
function openTaskQueueModal(){openModal('taskQueueModal');refreshTaskQueue();_stopTaskQueuePoll();_taskQueueTimer=setInterval(()=>{const el=document.getElementById('taskQueueModal');if(!el||el.style.display==='none'){_stopTaskQueuePoll();return}refreshTaskQueue()},2000)}
function _renderTaskQueue(q){
  const body=document.getElementById('taskQueueBody');if(!body)return;
  const runningList=(Array.isArray(q.running_jobs)&&q.running_jobs.length)?q.running_jobs:(q.running?[q.running]:[]);
  const queued=q.queued||[],recent=q.recent||[],cap=Number(q.recent_limit||25);
  let html=`<div class="queueSection"><h3>Running (${runningList.length})</h3>`;
  if(runningList.length){
    html+=runningList.map(r=>`<div class="queueRow"><div class="queueRowMain"><div class="queueRowTitle">${esc(r.label||r.kind)} <span class="queueBadge running">Running</span></div><div class="muted">${esc(r.stage_message||r.stage||'Working…')}${r.started_at?' · started '+esc(formatLocalTimestamp(r.started_at)):''}</div></div></div>`).join('');
  }else{
    html+='<div class="muted">No job currently running.</div>';
  }
  html+='</div>';

  html+=`<div class="queueSection"><h3>Queued (${queued.length})</h3>`;
  if(queued.length){
    html+=queued.map((j,idx)=>{
      const safeId=esc(j.id).replaceAll("'",'&#39;');
      const topDis=idx===0?'disabled':'';
      const upDis=idx===0?'disabled':'';
      const dnDis=idx===queued.length-1?'disabled':'';
      return `<div class="queueRow"><div class="queueRowMain"><div class="queueRowTitle">#${idx+(runningList.length?2:1)} ${esc(j.label||j.kind)} <span class="queueBadge">Queued</span></div><div class="muted">${esc(j.kind)}${j.created_at?' · added '+esc(formatLocalTimestamp(j.created_at)):''}</div></div><div class="queueRowActions"><button type="button" class="secondary smallbtn" ${topDis} onclick="reorderQueuedJob('${safeId}','top')" title="Move to front">Top</button><button type="button" class="secondary smallbtn" ${upDis} onclick="reorderQueuedJob('${safeId}','up')" title="Move up">↑</button><button type="button" class="secondary smallbtn" ${dnDis} onclick="reorderQueuedJob('${safeId}','down')" title="Move down">↓</button><button type="button" class="dangerbtn smallbtn" onclick="cancelQueuedJob('${safeId}')">Cancel</button></div></div>`;
    }).join('');
  }else{
    html+='<div class="muted">Queue is empty.</div>';
  }
  html+='</div>';

  html+=`<div class="queueSection"><h3>Recent (${recent.length} · last ${cap})</h3>`;
  if(recent.length){
    html+=recent.map(j=>{
      const st=String(j.status||'done');
      const detail=st==='failed'?(j.error||'Failed'):(j.result||st);
      return `<div class="queueRow"><div class="queueRowMain"><div class="queueRowTitle">${esc(j.label||j.kind)} <span class="queueBadge ${esc(st)}">${esc(st)}</span></div><div class="muted">${esc(detail)}${j.finished_at?' · '+esc(formatLocalTimestamp(j.finished_at)):''}</div></div></div>`;
    }).join('');
  }else{
    html+='<div class="muted">No completed jobs yet.</div>';
  }
  html+='</div>';
  body.innerHTML=html;
}
async function refreshTaskQueue(){try{const x=await api('/jobs/queue');_renderTaskQueue(x);if(typeof refreshStatus==='function')refreshStatus()}catch(e){const body=document.getElementById('taskQueueBody');if(body)body.innerHTML='<div class="err">Queue error: '+esc(e.message)+'</div>'}}
async function reorderQueuedJob(jobId,direction){try{const x=await api('/jobs/reorder',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({job_id:jobId,direction})});_renderTaskQueue(x);showToast(x.message||'Queue order updated','ok');if(typeof refreshStatus==='function')refreshStatus()}catch(e){showToast('Reorder failed: '+e.message,'err')}}
async function cancelQueuedJob(jobId){try{const x=await api('/jobs/cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({job_id:jobId})});_renderTaskQueue(x);showToast(x.message||'Queued job cancelled','ok');if(typeof refreshStatus==='function')refreshStatus()}catch(e){showToast('Cancel failed: '+e.message,'err')}}
