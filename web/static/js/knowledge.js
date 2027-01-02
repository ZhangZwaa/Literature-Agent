/* Knowledge Agent only. */
let knowledgeSessionId=null,knowledgeLastAnswer='',knowledgeLastSources=[];
function renderKnowledgeMarkdown(text){
  let s=mathEsc(text||'');s=s.replace(/^###\s+(.+)$/gm,'<h3>$1</h3>').replace(/^##\s+(.+)$/gm,'<h3>$1</h3>').replace(/^#\s+(.+)$/gm,'<h3>$1</h3>');s=s.replace(/^\s*[-*]\s+(.+)$/gm,'<div class="knowledgeBullet">• $1</div>');s=applyInlineEmphasis(s);s=s.replace(/\n{2,}/g,'<br><br>').replace(/\n/g,'<br>');return s;
}
function _evidenceBadge(ev){if(ev==='research_card')return 'Research Card';if(ev==='abstract')return 'Abstract';if(ev==='author metadata')return 'Author metadata';return 'Metadata only';}
function renderKnowledgeSources(rows){knowledgeLastSources=rows||[];knowledgeSources.style.display=rows.length?'block':'none';knowledgeSources.className='knowledgeSources';knowledgeSources.innerHTML=rows.length?'<b>Library sources</b>'+rows.map(r=>`<div class="knowledgeSource">[${r.n}] <a onclick="selectItem('${r.key}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">${esc(r.title)}</a> <span class="muted">${esc(r.year||'')} · ${_evidenceBadge(r.evidence)} · Local relevance: ${esc(r.relevance||'')}${r.has_pdf?' · PDF available':''}</span></div>`).join(''):''}
async function askKnowledge(){let q=knowledgeQuestion.value.trim();if(!q)return;resetComparisonView(true);comparisonRequestSeq++;let mode=knowledgeMode.value,b=knowledgeAskBtn,old=b.textContent;b.disabled=true;b.textContent=mode==='find'?'Finding…':'Thinking…';knowledgeAnswer.style.display='block';knowledgeAnswer.textContent='Working…';knowledgeSources.style.display='none';try{let scope=knowledgeScope,subs=knowledgeSubfolders;if(mode==='find'){knowledgeMsg.textContent='Searching local library…';let x=await api('/knowledge/find',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question:q,top_k:12,collection_key:scope.value,include_subcollections:subs.checked})});knowledgeLastAnswer=`Find Papers: ${q}`;knowledgeAnswer.innerHTML=`<b>${x.retrieved||0} relevant paper(s)</b>`;renderKnowledgeSources(x.sources||[]);knowledgeMsg.textContent=`${x.screened||0} locally screened · ${x.prefiltered||0} candidates · ${x.retrieved||0} returned`;}else{knowledgeMsg.textContent='Retrieving evidence and synthesizing…';let x=await api('/knowledge/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question:q,top_k:6,collection_key:scope.value,include_subcollections:subs.checked,session_id:knowledgeSessionId,item_keys:[...librarySelected]})});knowledgeSessionId=x.session_id||knowledgeSessionId;knowledgeLastAnswer=x.answer||'';knowledgeAnswer.innerHTML=renderKnowledgeMarkdown(knowledgeLastAnswer);renderKnowledgeSources(x.sources||[]);knowledgeMsg.textContent=`${x.screened||0} locally screened · ${x.prefiltered||0} candidates · ${x.retrieved||0} used as sources`;await loadKnowledgeSessions();}knowledgeQuestion.value='';}catch(e){knowledgeAnswer.textContent='Error: '+e.message;knowledgeMsg.textContent='Knowledge Agent failed'}finally{b.disabled=false;b.textContent=old}}
async function enrichKnowledgeMetadata(){knowledgeMsg.textContent='Checking metadata APIs…';try{let x=await api('/knowledge/enrich-metadata',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({collection_key:knowledgeScope.value,include_subcollections:knowledgeSubfolders.checked})});knowledgeMsg.textContent=x.message;if(x.updated){await waitForCache();await refreshCounts();await refreshTrees()}}catch(e){knowledgeMsg.textContent='Metadata enrichment failed: '+e.message}}
function clearKnowledge(){knowledgeQuestion.value='';knowledgeAnswer.textContent='';knowledgeAnswer.style.display='none';knowledgeSources.innerHTML='';knowledgeSources.style.display='none';knowledgeMsg.textContent=''}
async function newKnowledgeSession(){resetComparisonView(true);comparisonRequestSeq++;knowledgeSessionId=null;clearKnowledge();knowledgeMsg.textContent='New conversation';}
async function loadKnowledgeSessions(){
  try{
    let x=await api('/knowledge/sessions');
    let rows=x.sessions||[];
    let titleEl=document.getElementById('knowledgeHistoryTitle');
    let clearBtn=document.getElementById('knowledgeClearAllBtn');
    let listEl=document.getElementById('knowledgeHistoryList')||knowledgeHistory;
    if(titleEl)titleEl.textContent=`Saved Conversations (${rows.length})`;
    if(clearBtn){clearBtn.disabled=rows.length===0;clearBtn.style.display=rows.length?'inline-block':'none'}
    listEl.innerHTML=rows.map(s=>`<div class="knowledgeHistoryRow"><a onclick="openKnowledgeSession('${s.id}')">${esc(s.title)}</a><span class="muted">${s.turns} turn(s) · ${esc((s.updated_at||'').replace('T',' '))}</span><button class="secondary smallbtn" onclick="deleteKnowledgeSession('${s.id}')">Delete</button></div>`).join('')||'<span class="muted">No saved conversations.</span>';
  }catch(e){
    let listEl=document.getElementById('knowledgeHistoryList')||knowledgeHistory;
    listEl.textContent=e.message;
  }
}
async function toggleKnowledgeHistory(){knowledgeHistory.style.display=knowledgeHistory.style.display==='none'?'block':'none';if(knowledgeHistory.style.display==='block')await loadKnowledgeSessions()}
async function openKnowledgeSession(id){let x=await api('/knowledge/session/'+id);knowledgeSessionId=id;let turns=(x.session.turns||[]);knowledgeConversation.innerHTML=turns.map(t=>`<div class="knowledgeTurn"><div class="muted">${esc((t.ts||'').replace('T',' '))}</div><b>Q:</b> ${esc(t.question)}<div class="knowledgeTurnAnswer">${renderKnowledgeMarkdown(t.answer||'')}</div></div>`).join('');knowledgeHistory.style.display='none';knowledgeMsg.textContent=`Loaded ${turns.length} turn(s). Follow-up context stays compact.`}
async function deleteKnowledgeSession(id){if(!confirm('Delete this Knowledge conversation?'))return;await api('/knowledge/session/'+id,{method:'DELETE'});if(knowledgeSessionId===id){knowledgeSessionId=null;knowledgeConversation.innerHTML=''}await loadKnowledgeSessions()}
async function clearAllKnowledgeSessions(){
  if(!confirm('Clear all saved Knowledge Agent conversations?'))return;
  try{
    let x=await api('/knowledge/sessions',{method:'DELETE'});
    knowledgeSessionId=null;
    knowledgeConversation.innerHTML='';
    clearKnowledge();
    await loadKnowledgeSessions();
    showToast(x.message||'All conversations cleared','ok');
  }catch(e){
    showToast('Could not clear conversations: '+e.message,'err');
  }
}
function exportKnowledgeMarkdown(){if(!knowledgeLastAnswer&&!knowledgeLastSources.length)return;let md='# Knowledge Agent\n\n'+knowledgeLastAnswer+'\n\n## Library sources\n'+knowledgeLastSources.map(r=>`- [${r.n}] ${r.title} (${r.year||''}) — ${_evidenceBadge(r.evidence)}, local relevance ${r.relevance||''}`).join('\n');let blob=new Blob([md],{type:'text/markdown;charset=utf-8'}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='knowledge-answer.md';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),500)}
document.addEventListener('keydown',e=>{if(e.ctrlKey&&e.key==='Enter'&&document.activeElement===knowledgeQuestion)askKnowledge()});

