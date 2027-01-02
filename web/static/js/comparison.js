/* Paper selection and comparison workflow only. */
function toggleLibrarySelected(k,on){on?librarySelected.add(k):librarySelected.delete(k);updateLibraryBatch();scheduleComparisonMatch()}
let comparisonMatchTimer=null,comparisonMatchSeq=0,comparisonHistoryCache=[];
let currentComparisonId=null,currentComparisonData=null,currentComparisonKeys=[],currentComparisonResult=null,currentComparisonSources=[],comparisonRequestSeq=0,_comparisonRenameCancelTimer=null;

function _cmpEscAttr(s){return esc(String(s||'')).replaceAll("'",'&#39;')}
function _comparisonEvidenceModeLabel(mode){
  const m=String(mode||'abstract').toLowerCase();
  if(m==='research_card')return 'Research Card-based';
  if(m==='mixed')return 'Research Card + Abstract';
  if(m==='metadata')return 'Metadata only';
  return 'Abstract-based';
}
function _comparisonSourceEvidenceLabel(ev){
  const m=String(ev||'abstract').toLowerCase();
  if(m==='research_card')return 'Research Card';
  if(m==='abstract')return 'Abstract';
  return 'Metadata only';
}
function updateLibraryBatch(){let b=document.getElementById('libraryBatch');if(!b)return;b.style.display=librarySelected.size?'flex':'none';document.getElementById('librarySelectedCount').textContent=librarySelected.size+' selected';let cb=document.getElementById('compareSelectedBtn');if(cb){cb.textContent='Compare selected';cb.dataset.matchId='';cb.disabled=librarySelected.size<2||librarySelected.size>5}let rb=document.getElementById('roadmapSelectedBtn');if(rb){rb.disabled=librarySelected.size<3||librarySelected.size>25}}
function clearLibrarySelection(){librarySelected.clear();renderLibrary();updateLibraryBatch();comparisonMatchSeq++}
function resetComparisonView(hide=false){
  comparisonMatchSeq++;
  currentComparisonId=null;currentComparisonData=null;currentComparisonKeys=[];currentComparisonResult=null;currentComparisonSources=[];
  cancelComparisonRename();
  comparisonLabel.textContent='Comparison';
  comparisonMeta.textContent='';
  comparisonBody.innerHTML='';
  comparisonSources.innerHTML='';
  comparisonHistory.style.display='none';
  comparisonHistory.innerHTML='';
  const vs=document.getElementById('comparisonVersionSelect');
  if(vs){vs.style.display='none';vs.innerHTML=''}
  if(hide)comparisonPanel.style.display='none';
}
function closeComparison(){resetComparisonView(true)}
async function refreshComparisonHistoryCount(){try{let x=await api('/library/comparisons');comparisonHistoryCache=x.comparisons||[];let e=document.getElementById('comparisonHistoryCount');if(e)e.textContent='('+comparisonHistoryCache.length+')';updateAnalysesCount()}catch(e){}}
let currentAnalysesTab='roadmaps';
function updateAnalysesCount(){const rc=(typeof roadmapHistoryCache!=='undefined'&&Array.isArray(roadmapHistoryCache))?roadmapHistoryCache.length:0;const cc=Array.isArray(comparisonHistoryCache)?comparisonHistoryCache.length:0;const tot=document.getElementById('analysesHistoryCount');if(tot)tot.textContent='('+(rc+cc)+')';const rt=document.getElementById('analysesRoadmapsTabCount');if(rt)rt.textContent=String(rc);const ct=document.getElementById('analysesComparisonsTabCount');if(ct)ct.textContent=String(cc)}
function _renderAnalysesModalBody(){
  const body=document.getElementById('analysesModalBody');if(!body)return;
  if(currentAnalysesTab==='comparisons'){
    const rows=comparisonHistoryCache||[];
    body.innerHTML=rows.length?rows.map(c=>{const sid=_cmpEscAttr(c.id);return `<div class="knowledgeHistoryRow roadmapHistoryRow"><div style="flex:1;min-width:0;cursor:pointer" onclick="closeModal('analysesModal');openSavedComparison('${sid}')"><b>${esc(c.label||'Paper comparison')}</b><br><span class="muted">${Number(c.paper_count||0)} papers · ${Number(c.version_count||1)} version${Number(c.version_count||1)===1?'':'s'}${c.updated_at?' · '+esc(formatLocalTimestamp(c.updated_at)):''}</span></div><button type="button" class="dangerbtn smallbtn" onclick="deleteSavedComparison('${sid}',event)">Delete</button></div>`}).join(''):'<span class="muted">No saved comparisons yet. Select 2-5 papers in the Library to compare.</span>';
  }else{
    const picker=(typeof _roadmapRenderFolderPicker==='function')?_roadmapRenderFolderPicker():'';
    const rows=(typeof roadmapHistoryCache!=='undefined'&&Array.isArray(roadmapHistoryCache))?roadmapHistoryCache:[];
    const html=rows.length?rows.map(r=>{const sid=_cmpEscAttr(r.id);return `<div class="knowledgeHistoryRow roadmapHistoryRow"><div style="flex:1;min-width:0;cursor:pointer" onclick="closeModal('analysesModal');openSavedRoadmap('${sid}')"><b>${esc(r.title||'Research Roadmap')}</b><br><span class="muted">${Number(r.paper_count||0)} papers · ${Number(r.version_count||1)} version${Number(r.version_count||1)===1?'':'s'}${r.updated_at?' · '+esc(formatLocalTimestamp(r.updated_at)):''}</span></div><button type="button" class="dangerbtn smallbtn" onclick="deleteSavedRoadmap('${sid}',event)">Delete</button></div>`}).join(''):'<span class="muted">No saved roadmaps yet. Select 3-25 papers or pick a folder above.</span>';
    body.innerHTML=picker+html;
  }
}
function setAnalysesTab(tab){
  currentAnalysesTab=(tab==='comparisons')?'comparisons':'roadmaps';
  const rb=document.getElementById('analysesTabRoadmaps'),cb=document.getElementById('analysesTabComparisons');
  if(rb)rb.className=currentAnalysesTab==='roadmaps'?'smallbtn':'secondary smallbtn';
  if(cb)cb.className=currentAnalysesTab==='comparisons'?'smallbtn':'secondary smallbtn';
  _renderAnalysesModalBody();
}
async function openAnalysesModal(tab='roadmaps'){
  openModal('analysesModal');
  setAnalysesTab(tab);
  await Promise.allSettled([refreshComparisonHistoryCount(),typeof refreshRoadmapHistoryCount==='function'?refreshRoadmapHistoryCount():Promise.resolve()]);
  updateAnalysesCount();
  _renderAnalysesModalBody();
}
function scheduleComparisonMatch(){clearTimeout(comparisonMatchTimer);let keys=[...librarySelected],seq=++comparisonMatchSeq,btn=document.getElementById('compareSelectedBtn');if(btn){btn.textContent='Compare selected';btn.dataset.matchId=''}if(keys.length<2||keys.length>5)return;comparisonMatchTimer=setTimeout(async()=>{try{let x=await api('/library/comparison-match',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_keys:keys})});if(seq!==comparisonMatchSeq)return;let b=document.getElementById('compareSelectedBtn');if(!b)return;if(x.matched){b.textContent='Open comparison';b.dataset.matchId=x.id||''}else{b.textContent='Compare selected';b.dataset.matchId=''}}catch(e){}},180)}
async function showPaperDetails(){if(!selectedKey)return;let x=await api('/item/'+selectedKey+'/details'),r=x.item||{},d=document.getElementById('paperDetails');d.style.display='block';d.innerHTML=`<b>Published:</b> ${esc(dateOnly(r.published||r.year||'Unknown'))}<br><b>DOI:</b> ${esc(r.doi||'Unavailable')}<br><b>PDF:</b> ${r.has_pdf?'Available':'Missing'} · <b>Research Card:</b> ${x.has_card?'Available':'Missing'}<br><b>Collections:</b> ${esc((x.locations||[]).join(' · ')||'Unfiled')}<div class="abstract"><b>Abstract</b><br>${esc(r.abstract||'No abstract available.')}</div>`}

function _applyComparisonVersionSelect(data){
  const vs=document.getElementById('comparisonVersionSelect');
  const versions=(data&&data.versions)||[];
  if(!vs)return;
  if(versions.length>1){
    vs.style.display='inline-block';
    vs.innerHTML=versions.map(v=>`<option value="${v.version}" ${Number(v.version)===Number(data.version)?'selected':''}>v${v.version}${v.created_at?' · '+esc(formatLocalTimestamp(v.created_at)):''}</option>`).join('');
  }else{
    vs.style.display='none';
    vs.innerHTML='';
  }
}
function renderComparison(result,sources){
  currentComparisonResult=result||{};currentComparisonSources=sources||[];
  comparisonLabel.textContent=result.label||'Paper comparison';
  let html='';if(result.overview)html+=`<div class="cmpOverview">${renderRichText(result.overview)}</div>`;
  let ds=result.dimensions||[];if(ds.length){html+='<div class="cmpSection"><h3>Comparison</h3><div class="cmpTableWrap"><table class="cmpTable"><thead><tr><th>Dimension</th>'+currentComparisonSources.map(s=>`<th>${esc(s.title)}</th>`).join('')+'</tr></thead><tbody>'+ds.map(d=>`<tr><th>${esc(d.name)}</th>`+(d.values||[]).map(v=>`<td>${renderRichText(v)}</td>`).join('')+'</tr>').join('')+'</tbody></table></div></div>'}
  const sec=(name,vals)=>{if(!(vals||[]).length)return '';return `<div class="cmpSection"><h3>${name}</h3>`+vals.map((v,i)=>`<div class="cmpPaper"><b>[${i+1}] ${esc((currentComparisonSources[i]||{}).title||'Paper')}</b><div>${renderRichText(v)}</div></div>`).join('')+'</div>'};
  html+=sec('Methods',result.methods)+sec('Reported Results',result.results)+sec('Limitations',result.limitations);if(result.takeaway)html+=`<div class="cmpSection"><h3>Takeaway</h3><div>${renderRichText(result.takeaway)}</div></div>`;
  comparisonBody.innerHTML=html;comparisonSources.innerHTML='<b>Sources</b>'+currentComparisonSources.map(s=>`<div class="knowledgeSource">[${s.n}] <a onclick="selectItem('${_cmpEscAttr(s.key)}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">${esc(s.title)}</a> <span class="muted">${esc(s.year||'')} · ${_comparisonSourceEvidenceLabel(s.evidence)}</span></div>`).join('');
}
function _applyComparisonPayload(x){
  currentComparisonId=x.id;
  currentComparisonData=x;
  currentComparisonKeys=(x.sources||[]).map(s=>s.key);
  const res=Object.assign({},x.result||{});
  if(x.label)res.label=x.label;
  renderComparison(res,x.sources||[]);
  const parts=[
    `${currentComparisonKeys.length} papers`,
    _comparisonEvidenceModeLabel(x.evidence_mode),
    `v${x.version||1}/${x.version_count||1}`,
  ];
  if(x.llm_model)parts.push(x.llm_model);
  comparisonMeta.textContent=parts.join(' · ');
  _applyComparisonVersionSelect(x);
  if(comparisonHistory.style.display==='block')renderComparisonVersionHistory();
}
function renderRichText(v){let s=mathEsc(String(v||''));s=s.replace(/&lt;br\s*\/?&gt;/gi,' ');s=s.replace(/^\s*---+\s*$/gm,'');s=applyInlineEmphasis(s);s=s.replace(/\n{3,}/g,'\n\n').replace(/\n/g,'<br>');return s}

function startComparisonRename(){
  if(!currentComparisonId)return;
  if(_comparisonRenameCancelTimer){clearTimeout(_comparisonRenameCancelTimer);_comparisonRenameCancelTimer=null}
  const f=document.getElementById('comparisonRenameForm'),inp=document.getElementById('comparisonRenameInput'),btn=document.getElementById('comparisonRenameBtn');
  if(!f||!inp)return;
  comparisonLabel.style.display='none';
  if(btn)btn.style.display='none';
  f.style.display='flex';
  inp.value=(currentComparisonData&&currentComparisonData.label)||comparisonLabel.textContent||'';
  setTimeout(()=>{inp.focus();inp.select()},0);
}
function cancelComparisonRename(){
  if(_comparisonRenameCancelTimer){clearTimeout(_comparisonRenameCancelTimer);_comparisonRenameCancelTimer=null}
  const f=document.getElementById('comparisonRenameForm'),btn=document.getElementById('comparisonRenameBtn');
  if(f)f.style.display='none';
  comparisonLabel.style.display='';
  if(btn)btn.style.display='';
}
function cancelComparisonRenameLater(){
  if(_comparisonRenameCancelTimer)clearTimeout(_comparisonRenameCancelTimer);
  _comparisonRenameCancelTimer=setTimeout(()=>cancelComparisonRename(),180);
}
function comparisonRenameKey(e){
  if(e.key==='Enter'){e.preventDefault();commitComparisonRename()}
  else if(e.key==='Escape'){e.stopPropagation();cancelComparisonRename()}
}
async function commitComparisonRename(){
  if(!currentComparisonId)return;
  const inp=document.getElementById('comparisonRenameInput');
  const next=(inp?inp.value:'').trim();
  if(!next){showToast('Enter a comparison title','warn');return}
  try{
    await api('/library/comparison/'+encodeURIComponent(currentComparisonId),{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({label:next})});
    if(currentComparisonData)currentComparisonData.label=next;
    if(currentComparisonResult)currentComparisonResult.label=next;
    comparisonLabel.textContent=next;
    cancelComparisonRename();
    await refreshComparisonHistoryCount();
    _renderAnalysesModalBody();
    showToast('Comparison renamed','ok');
  }catch(e){showToast('Rename failed: '+e.message,'err')}
}

function renderComparisonVersionHistory(){
  if(!currentComparisonData||!Array.isArray(currentComparisonData.versions)||!currentComparisonData.versions.length){
    comparisonHistory.innerHTML='<span class="muted">No saved versions for this comparison.</span>';
    return;
  }
  const activeVer=Number(currentComparisonData.version||1);
  const rows=currentComparisonData.versions.slice().reverse().map(v=>{
    const vn=Number(v.version||1);
    const cls=vn===activeVer?'analysisVersionRow active':'analysisVersionRow';
    const meta=[v.created_at?formatLocalTimestamp(v.created_at):'',v.model||'',_comparisonEvidenceModeLabel(v.evidence_mode)].filter(Boolean).join(' · ');
    return `<div class="${cls}"><div class="analysisVersionMain" onclick="switchComparisonVersion(${vn})"><b>v${vn}</b>${vn===activeVer?' <span class="roadmapBadge">Viewing</span>':''}<br><span class="muted">${esc(meta||'Saved version')}</span></div><button type="button" class="dangerbtn smallbtn" onclick="deleteComparisonVersion(${vn},event)">Delete</button></div>`;
  }).join('');
  comparisonHistory.innerHTML=`<div class="muted" style="padding:4px 6px">Versions of this comparison (saved analyses are in Library → Analyses):</div>`+rows;
}
async function toggleComparisonHistory(){
  if(!currentComparisonId)return;
  comparisonPanel.style.display='block';
  const open=comparisonHistory.style.display==='none';
  comparisonHistory.style.display=open?'block':'none';
  if(open)renderComparisonVersionHistory();
}
async function switchComparisonVersion(ver){
  if(!currentComparisonId||!ver)return;
  try{
    const x=await api('/library/comparison/'+encodeURIComponent(currentComparisonId)+'?version='+encodeURIComponent(ver));
    _applyComparisonPayload(x);
  }catch(e){showToast('Could not switch version: '+e.message,'err')}
}
async function deleteComparisonVersion(ver,ev){
  if(ev&&ev.stopPropagation)ev.stopPropagation();
  if(!currentComparisonId||!ver)return;
  const total=(currentComparisonData&&currentComparisonData.version_count)||1;
  const msg=total<=1?'Delete the last version and remove this saved comparison?':`Delete version v${ver} of this comparison?`;
  if(!confirm(msg))return;
  const cid=currentComparisonId;
  const activeVer=Number((currentComparisonData&&currentComparisonData.version)||1);
  try{
    const x=await api('/library/comparison/'+encodeURIComponent(cid)+'/version/'+encodeURIComponent(ver),{method:'DELETE'});
    if(x.deleted_comparison){
      resetComparisonView(true);
      await refreshComparisonHistoryCount();
      _renderAnalysesModalBody();
      scheduleComparisonMatch();
      showToast('Comparison deleted','ok');
      return;
    }
    const targetVer=(ver===activeVer)?x.remaining_versions:Math.min(activeVer,x.remaining_versions);
    const next=await api('/library/comparison/'+encodeURIComponent(cid)+'?version='+encodeURIComponent(targetVer));
    _applyComparisonPayload(next);
    await refreshComparisonHistoryCount();
    _renderAnalysesModalBody();
    showToast(x.message||`Deleted v${ver}`,'ok');
  }catch(e){showToast('Delete version failed: '+e.message,'err')}
}
async function deleteSavedComparison(cid,ev){
  if(ev&&ev.stopPropagation)ev.stopPropagation();
  if(!cid||!confirm('Delete this saved comparison and all its versions?'))return;
  try{
    await api('/library/comparison/'+encodeURIComponent(cid),{method:'DELETE'});
    if(currentComparisonId===cid)resetComparisonView(true);
    await refreshComparisonHistoryCount();
    _renderAnalysesModalBody();
    scheduleComparisonMatch();
    showToast('Comparison deleted','ok');
  }catch(e){showToast('Delete failed: '+e.message,'err')}
}
async function deleteCurrentComparison(){if(currentComparisonId)await deleteSavedComparison(currentComparisonId)}

async function compareSelectedPapers(force=false){
  let keys=[...librarySelected];
  if(keys.length<2||keys.length>5){showToast('Select 2 to 5 papers to compare','warn');return}
  let btn=document.getElementById('compareSelectedBtn');
  if(!force&&btn&&btn.dataset.matchId){await openSavedComparison(btn.dataset.matchId);return}
  let req=++comparisonRequestSeq;
  resetComparisonView(false);
  comparisonRequestSeq=req;
  currentComparisonKeys=keys.slice();
  comparisonPanel.style.display='block';
  comparisonLabel.textContent='Comparing…';
  comparisonMeta.textContent=`${keys.length} papers · Checking history…`;
  comparisonBody.innerHTML='<div class="muted">Synthesizing comparison (tracked in Task Queue)…</div>';
  comparisonSources.innerHTML='';
  comparisonPanel.scrollIntoView({behavior:'smooth',block:'start'});
  try{
    let x=await api('/library/compare',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_keys:keys,force})});
    if(req!==comparisonRequestSeq)return;
    _applyComparisonPayload(x);
    await refreshComparisonHistoryCount();
    scheduleComparisonMatch();
    showToast(x.cached?'Loaded saved comparison':'Comparison generated','ok');
  }catch(e){
    if(req!==comparisonRequestSeq)return;
    comparisonLabel.textContent='Comparison failed';
    comparisonMeta.textContent='';
    comparisonBody.textContent='Error: '+e.message;
    comparisonSources.innerHTML='';
    showToast('Comparison failed: '+e.message,'err');
  }
}
async function regenerateComparison(){if(!currentComparisonKeys.length)return;librarySelected=new Set(currentComparisonKeys);renderLibrary();updateLibraryBatch();await compareSelectedPapers(true)}
async function openComparisonHistoryFromLibrary(){await openAnalysesModal('comparisons')}
async function openSavedComparison(id){
  let req=++comparisonRequestSeq;
  resetComparisonView(false);
  comparisonRequestSeq=req;
  comparisonPanel.style.display='block';
  comparisonLabel.textContent='Loading comparison…';
  comparisonMeta.textContent='Saved result';
  comparisonBody.innerHTML='<div class="muted">Loading saved comparison…</div>';
  comparisonSources.innerHTML='';
  try{
    let x=await api('/library/comparison/'+encodeURIComponent(id));
    if(req!==comparisonRequestSeq)return;
    _applyComparisonPayload(x);
    comparisonHistory.style.display='none';
    comparisonPanel.scrollIntoView({behavior:'smooth',block:'start'});
  }catch(e){
    if(req!==comparisonRequestSeq)return;
    comparisonLabel.textContent='Comparison failed';
    comparisonBody.textContent='Error: '+e.message;
    showToast('Could not load comparison: '+e.message,'err');
  }
}
function exportComparisonMarkdown(){if(!currentComparisonResult)return;let r=currentComparisonResult,s=currentComparisonSources||[],lines=['# '+(r.label||'Paper comparison'),''];if(r.overview)lines.push(r.overview,'');for(const d of (r.dimensions||[])){lines.push('## '+d.name);(d.values||[]).forEach((v,i)=>lines.push(`- [${i+1}] ${v}`));lines.push('')}[['Methods',r.methods],['Reported Results',r.results],['Limitations',r.limitations]].forEach(([n,a])=>{if((a||[]).length){lines.push('## '+n);a.forEach((v,i)=>lines.push(`- [${i+1}] ${v}`));lines.push('')}});if(r.takeaway)lines.push('## Takeaway',r.takeaway,'');lines.push('## Sources');s.forEach(x=>lines.push(`[${x.n}] ${x.title} (${x.year||''})`));let blob=new Blob([lines.join('\n')],{type:'text/markdown'}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=(r.label||'comparison').replace(/[^a-z0-9_-]+/gi,'_')+'.md';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),500);showToast('Exported Markdown comparison','ok')}
function askSelectedPapers(){if(!librarySelected.size)return;resetComparisonView(true);comparisonRequestSeq++;knowledgeQuestion.focus();knowledgeQuestion.placeholder='Ask only the '+librarySelected.size+' selected papers…';knowledgeMsg.textContent=librarySelected.size+' selected papers locked as scope'}
