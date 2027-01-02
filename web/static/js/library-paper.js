
function ensurePaperExpandButton(){let a=document.getElementById('paperActions');if(!a||document.getElementById('paperExpandBtn'))return;let b=document.createElement('button');b.id='paperExpandBtn';b.className='secondary smallbtn';b.textContent='Expand';b.title='Expand Paper / Research Card';b.onclick=togglePaperReadingMode;a.appendChild(b)}
function exitLibraryExpandMode(){if(!document.body.classList.contains('library-expanded-mode'))return;document.body.classList.remove('library-expanded-mode');let b=document.getElementById('libraryExpandBtn');if(b)b.textContent='Expand';document.removeEventListener('keydown',libraryExpandEsc)}
function exitPaperReadingMode(){if(!document.body.classList.contains('paper-reading-mode'))return;document.body.classList.remove('paper-reading-mode');let b=document.getElementById('paperExpandBtn');if(b)b.textContent='Expand';document.removeEventListener('keydown',paperReadingEsc)}
function togglePaperReadingMode(){let turningOn=!document.body.classList.contains('paper-reading-mode');if(turningOn)exitLibraryExpandMode();let on=document.body.classList.toggle('paper-reading-mode');let b=document.getElementById('paperExpandBtn');if(b)b.textContent=on?'Collapse':'Expand';if(on)document.addEventListener('keydown',paperReadingEsc);else document.removeEventListener('keydown',paperReadingEsc)}
function toggleLibraryExpandMode(){let turningOn=!document.body.classList.contains('library-expanded-mode');if(turningOn)exitPaperReadingMode();let on=document.body.classList.toggle('library-expanded-mode');let b=document.getElementById('libraryExpandBtn');if(b)b.textContent=on?'Collapse':'Expand';if(on)document.addEventListener('keydown',libraryExpandEsc);else document.removeEventListener('keydown',libraryExpandEsc)}
function paperReadingEsc(e){if(e.key==='Escape'&&document.body.classList.contains('paper-reading-mode'))exitPaperReadingMode()}
function libraryExpandEsc(e){if(e.key!=='Escape'||!document.body.classList.contains('library-expanded-mode'))return;let tag=((e.target||{}).tagName||'').toUpperCase();if(tag==='INPUT'||tag==='TEXTAREA'||tag==='SELECT')return;exitLibraryExpandMode()}
/* Library tree, Paper View, filing, PDF recovery, Related and Needs Attention. */
let libraryItemsMap={};
function _getFilterState(){
  let q=((document.getElementById('libFilterQuery')||{}).value||'').trim().toLowerCase();
  let tag=((document.getElementById('libFilterTag')||{}).value||'').trim().toLowerCase();
  let status=((document.getElementById('libFilterStatus')||{}).value||'all').trim().toLowerCase();
  return {q,tag,status,active:!!(q||tag||(status&&status!=='all'))};
}
function _itemMatchesFilter(mini,st){
  if(!st.active)return true;
  let full=libraryItemsMap[mini.key]||mini;
  if(st.status==='no_pdf'&&full.has_pdf)return false;
  if(st.status==='unanalyzed'&&full.summarized)return false;
  if(st.status==='summarized'&&!full.summarized)return false;
  if(st.tag){
    let tags=(full.tags||[]).map(t=>String(typeof t==='string'?t:(t.tag||'')).toLowerCase());
    if(!tags.includes(st.tag))return false;
  }
  if(st.q){
    let auth=(full.authors||[]).map(a=>typeof a==='string'?a:(a.name||'')).join(' ');
    let hay=[full.title,auth,full.year,full.doi,full.arxiv_id,full.pmid,full.journal].filter(Boolean).join(' ').toLowerCase();
    if(!hay.includes(st.q))return false;
  }
  return true;
}
function _filterTreeNodes(nodes,st){
  let out=[];
  for(const n of (nodes||[])){
    let items=(n.items||[]).filter(p=>_itemMatchesFilter(p,st));
    let children=_filterTreeNodes(n.children||[],st);
    if(!st.active||items.length||children.length){
      out.push(Object.assign({},n,{items,children}));
    }
  }
  return out;
}
function _countUniqueFiltered(nodes){
  let seen=new Set();
  function walk(ns){for(const n of ns){for(const p of (n.items||[]))seen.add(p.key);walk(n.children||[])}}
  walk(nodes||[]);
  return seen.size;
}
function _populateLibFilterTags(){
  let sel=document.getElementById('libFilterTag');if(!sel)return;
  let prev=sel.value,set=new Set();
  for(const row of Object.values(libraryItemsMap||{})){
    for(const t of (row.tags||[])){
      let val=String(typeof t==='string'?t:(t.tag||'')).trim();
      if(val)set.add(val);
    }
  }
  let sorted=[...set].sort((a,b)=>a.toLowerCase().localeCompare(b.toLowerCase()));
  sel.innerHTML='<option value="">All tags</option>'+sorted.map(t=>`<option value="${esc(t)}">${esc(t)}</option>`).join('');
  if([...sel.options].some(o=>o.value===prev))sel.value=prev;
}
function applyLibraryFilter(){renderLibrary()}
function clearLibraryFilter(){
  let q=document.getElementById('libFilterQuery'),t=document.getElementById('libFilterTag'),s=document.getElementById('libFilterStatus');
  if(q)q.value='';if(t)t.value='';if(s)s.value='all';
  renderLibrary();
}
let libNewFolderParent=null;
function startLibNewFolder(k,e){
  if(e)e.stopPropagation();
  libNewFolderParent=k;
  libOpen.add(k);
  renderLibrary();
  setTimeout(()=>{let i=document.getElementById('libNewFolderInput');if(i){i.focus();i.select()}},0);
}
function libNewFolderKey(e,k){
  if(e.key==='Enter'){e.preventDefault();commitLibNewFolder(k)}
  else if(e.key==='Escape'){e.stopPropagation();cancelLibNewFolder()}
}
function cancelLibNewFolder(){if(libNewFolderParent){libNewFolderParent=null;renderLibrary()}}
function cancelLibNewFolderLater(){setTimeout(()=>{if(libNewFolderParent){libNewFolderParent=null;renderLibrary()}},180)}
async function commitLibNewFolder(parentKey){
  let i=document.getElementById('libNewFolderInput');if(!i)return;
  let name=i.value.trim();if(!name){showToast('Enter a subfolder name.','warn');return}
  libNewFolderParent=null;
  try{
    let r=await api('/collections/create',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,parent_key:parentKey})});
    libOpen.add(parentKey);
    await refreshTrees();
    showToast(r.message||('Created subfolder: '+name),'ok');
  }catch(e){showToast('Could not create subfolder: '+e.message,'err');renderLibrary()}
}
function libraryFolder(n,depth=0,forceOpen=false,inProjects=false){
  let open=forceOpen||libOpen.has(n.key);
  let has=(n.children||[]).length||(n.items||[]).length;
  let isProjRoot=depth===0&&(n.role==='projects'||/^04(?:[_\-\s]|$)/.test(String(n.name||'')));
  let underProjects=inProjects||isProjRoot;
  let wbBtn='';
  if(depth>=1&&inProjects){
    wbBtn=`<button type="button" class="secondary smallbtn treeWorkbenchBtn" title="Open Project Workbench" onclick="event.stopPropagation();openProjectWorkbench('${n.key}')">Workbench</button>`;
  }else if(isProjRoot&&!(n.children||[]).length){
    wbBtn=`<button type="button" class="secondary smallbtn treeWorkbenchBtn" title="Open Project Workbench" onclick="event.stopPropagation();openProjectWorkbench('')">Workbench</button>`;
  }
  let plusBtn=n.key==='__unfiled__'?'':`<button type="button" class="plus" title="New subfolder" onclick="startLibNewFolder('${n.key}',event)">+</button>`;
  let inline=libNewFolderParent===n.key?`<div class="newfolder libnewfolder">📁 <input id="libNewFolderInput" placeholder="Subfolder name" onkeydown="libNewFolderKey(event,'${n.key}')" onblur="cancelLibNewFolderLater()"><button type="button" class="smallbtn" onmousedown="event.preventDefault()" onclick="commitLibNewFolder('${n.key}')">Create</button><button type="button" class="secondary smallbtn" onmousedown="event.preventDefault()" onclick="cancelLibNewFolder()">Cancel</button></div>`:'';
  let kids='';
  if(open){
    kids+=(n.items||[]).map(p=>`<div class="paperline ${selectedKey===p.key?'selected':''}"><input class="librarySelect" type="checkbox" ${librarySelected.has(p.key)?'checked':''} onclick="event.stopPropagation()" onchange="toggleLibrarySelected('${p.key}',this.checked)"><span class="paperTitle" onclick="selectItem('${p.key}',this)">📄 ${esc(p.title)}</span><span class="${p.summarized?'ok':(p.has_pdf?'warn':'err')}">●</span></div>`).join('');
    kids+=(n.children||[]).map(c=>libraryFolder(c,depth+1,forceOpen,underProjects)).join('');
  }
  return `<div><div class="folderline"><span class="twisty" onclick="toggleLib('${n.key}')">${has?(open?'⌄':'›'):''}</span><span class="folder" onclick="toggleLib('${n.key}')">📁 ${esc(n.name)}</span>${wbBtn}${plusBtn}</div>${inline}${open?`<div class="children">${kids}</div>`:''}</div>`;
}
function toggleLib(k){libOpen.has(k)?libOpen.delete(k):libOpen.add(k);renderLibrary()}
function renderLibrary(){
  let st=_getFilterState();
  let view=_filterTreeNodes(treeData,st);
  let sumEl=document.getElementById('libFilterSummary');
  if(sumEl)sumEl.textContent=st.active?`${_countUniqueFiltered(view)} match(es)`:'';
  libraryTree.innerHTML=view.map(n=>libraryFolder(n,0,st.active)).join('')||(st.active?'<div class="muted" style="padding:8px">No matching papers. Click Reset to show all.</div>':'No folders yet.');
}
function renameFolderTree(nodes,parts=[]){return nodes.filter(n=>n.key!=='__unfiled__').map(n=>{let p=[...parts,n.name];let safeName=esc(n.name).replaceAll("'","&#39;");let rmBtn=n.role==='inbox'?'':`<button class="secondary smallbtn" onclick="closeModal('renameModal');generateRoadmapFromFolder('${n.key}','${safeName}')">Roadmap</button>`;let delBtn=n.role==='inbox'?'':`<button class="dangerbtn smallbtn" onclick="deleteFolder('${n.key}','${safeName}')">Delete</button>`;return `<div><div class="locrow"><span class="twisty">${(n.children||[]).length?'⌄':''}</span><span class="locname">📁 ${esc(n.name)} <span class="muted">${esc(p.join(' -> '))}</span></span><span class="folderActions">${rmBtn}<button class="secondary smallbtn" onclick="exportFolderBibtex('${n.key}','${safeName}')">Export .bib</button><button class="secondary smallbtn" onclick="renameFolder('${n.key}','${safeName}')">Rename</button>${delBtn}</span></div><div class="locchildren">${renameFolderTree(n.children||[],p)}</div></div>`}).join('')}
function openRenameManager(){renameTree.innerHTML=renameFolderTree(treeData);renameMsg.textContent='';openModal('renameModal')}
async function renameFolder(key,oldName){let name=prompt('New folder name:',oldName);if(name===null)return;name=name.trim();if(!name||name===oldName)return;try{renameMsg.textContent='Renaming…';let x=await api('/collections/rename',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key,name})});renameMsg.textContent=x.message+' ✓';showToast(x.message||('Renamed to '+name),'ok');await waitForCache();await refreshTrees();renameTree.innerHTML=renameFolderTree(treeData)}catch(e){renameMsg.textContent='Error: '+e.message;showToast('Rename failed: '+e.message,'err')}}
let missingPdfRows=[],missingPdfSelected=new Set();
async function openPdfRecovery(){openModal('pdfRecoveryModal');await loadMissingPdfs()}
async function loadMissingPdfs(){missingPdfList.innerHTML='Loading missing-PDF papers…';pdfRecoveryMsg.textContent='';try{let x=await api('/pdf-recovery/missing');missingPdfRows=x.items||[];missingPdfSelected.clear();renderMissingPdfs()}catch(e){missingPdfList.textContent='Error: '+e.message}}
function renderMissingPdfs(){
  let groups=new Map();
  for(const r of missingPdfRows){let loc=(r.locations&&r.locations[0])||'Unfiled';if(!groups.has(loc))groups.set(loc,[]);groups.get(loc).push(r)}
  let html=''; let gi=0;
  for(const [loc,rows] of groups){
    let gid='pdfGroup'+(gi++), keys=rows.map(r=>r.key);
    html+=`<div style="margin:10px 0 4px;font-weight:700;display:flex;align-items:center;gap:8px"><input class="missingGroupCheck" id="${gid}" type="checkbox" onchange='selectMissingGroup(${JSON.stringify(keys)},this.checked)'>📁 ${esc(loc)}</div>`+
      rows.map(r=>`<div class="paperline" style="margin-left:20px;align-items:flex-start"><input class="missingCheck" data-key="${r.key}" type="checkbox" ${missingPdfSelected.has(r.key)?'checked':''} onchange="toggleMissing('${r.key}',this.checked)" style="margin-top:7px"><div style="margin-left:7px;min-width:0"><div style="white-space:normal">📄 ${esc(r.title)}</div><div class="muted">${esc(r.year||'')} ${r.doi?'· DOI '+esc(r.doi):'· DOI unavailable'} ${r.has_card?'· Research Card preserved':''}${r.pmc_url?` · <a href="${esc(r.pmc_url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">Open on PMC</a>`:''}</div></div></div>`).join('');
  }
  missingPdfList.innerHTML=html||'<span class="ok">No missing PDFs.</span>';
  updateMissingCount(); updateMissingCheckboxStates();
}
function selectMissingGroup(keys,on){for(const k of keys){on?missingPdfSelected.add(k):missingPdfSelected.delete(k)};document.querySelectorAll('.missingCheck').forEach(c=>c.checked=missingPdfSelected.has(c.dataset.key));updateMissingCount();updateMissingCheckboxStates()}
function updateMissingCheckboxStates(){
  let allKeys=missingPdfRows.map(r=>r.key), selected=allKeys.filter(k=>missingPdfSelected.has(k)).length;
  pdfSelectAll.checked=allKeys.length>0&&selected===allKeys.length; pdfSelectAll.indeterminate=selected>0&&selected<allKeys.length;
  let groups=new Map();for(const r of missingPdfRows){let loc=(r.locations&&r.locations[0])||'Unfiled';if(!groups.has(loc))groups.set(loc,[]);groups.get(loc).push(r.key)}
  let i=0;for(const keys of groups.values()){let el=document.getElementById('pdfGroup'+(i++));if(!el)continue;let n=keys.filter(k=>missingPdfSelected.has(k)).length;el.checked=n===keys.length&&keys.length>0;el.indeterminate=n>0&&n<keys.length}
}
function toggleMissing(k,on){on?missingPdfSelected.add(k):missingPdfSelected.delete(k);updateMissingCount();updateMissingCheckboxStates()}
function selectAllMissing(on){missingPdfSelected.clear();document.querySelectorAll('.missingCheck').forEach(c=>{c.checked=on;if(on)missingPdfSelected.add(c.dataset.key)});updateMissingCount();updateMissingCheckboxStates()}
function updateMissingCount(){pdfSelectedCount.textContent=missingPdfSelected.size+' selected'}
async function recoverSelectedPdfs(){if(!missingPdfSelected.size)return;let keys=[...missingPdfSelected];pdfRecoveryMsg.textContent='Checking legal open-access sources for '+keys.length+' paper(s)…';try{let x=await api('/pdf-recovery/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_keys:keys})});let foundCount=(x.results||[]).filter(r=>r.ok).length;let resultHtml=x.results.map(r=>`${r.ok?'✓':'○'} ${esc(r.title||r.key)} — ${esc(r.message)}${r.pmc_url?` · <a href="${esc(r.pmc_url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">Open on PMC</a>`:''}`).join('<br>');await refreshCounts();await refreshTrees();let y=await api('/pdf-recovery/missing');missingPdfRows=y.items||[];missingPdfSelected.clear();renderMissingPdfs();pdfRecoveryMsg.innerHTML=resultHtml;showToast(`PDF recovery finished: ${foundCount}/${keys.length} found`,foundCount?'ok':'info')}catch(e){pdfRecoveryMsg.textContent='Error: '+e.message;showToast('PDF recovery failed: '+e.message,'err')}}

async function refreshCounts(){try{let l=await api('/cache');let np=document.getElementById('nopdf');if(!l.ready){total.textContent=summarized.textContent=pending.textContent='–';if(np)np.textContent='–';return}total.textContent=l.total;summarized.textContent=l.summarized;pending.textContent=l.pending;if(np)np.textContent=l.no_pdf}catch(e){}}
async function refreshTrees(){let x=await api('/cache');libraryItemsMap=x.items||{};treeData=x.tree||[];collectionRows=[];function rows(nodes,parts=[]){for(const n of nodes){let p=[...parts,n.name];collectionRows.push({key:n.key,name:n.name,path:p.join(' -> '),parts:p});rows(n.children||[],p)}}rows(treeData);treeData.forEach(n=>libOpen.add(n.key));_populateLibFilterTags();renderLibrary();let ks=document.getElementById('knowledgeScope');if(ks){let prev=ks.value;ks.innerHTML='<option value="">Entire Library</option>'+collectionRows.map(r=>`<option value="${esc(r.key)}">${esc(r.path)}</option>`).join('');if([...ks.options].some(o=>o.value===prev))ks.value=prev}}
async function selectItem(k){
selectedKey=k;renderLibrary();
let title='';for(const root of treeData){const q=[root];while(q.length){const n=q.shift(),hit=(n.items||[]).find(p=>p.key===k);if(hit){title=hit.title;break}q.push(...(n.children||[]))}if(title)break}
selectedTitleText=title||'Selected paper';locPaperTitle.textContent=selectedTitleText;inlineCardTitle.textContent=selectedTitleText;
paperActions.style.display='flex';paperOverview.innerHTML='<span class="muted">Loading paper memory…</span>';let nb=document.getElementById('paperNotesBox');if(nb)nb.style.display='none';paperActivity.style.display='none';inlineCard.innerHTML='';
try{let x=await api('/item/'+k+'/memory');if(selectedKey!==k)return;renderPaperMemory(x)}catch(e){if(selectedKey===k)paperOverview.innerHTML='<span class="err">Could not load paper: '+esc(e.message)+'</span>'}
}
function paperAuthorsHtml(authors){
  let a=(authors||[]).map(x=>typeof x==='string'?x:(x.name||'')).filter(Boolean);if(!a.length)return '<span class="muted">Unavailable</span>';
  let shown=a.slice(0,5),more=a.length>5?` <details style="display:inline"><summary style="display:inline;cursor:pointer">+${a.length-5} more</summary><span> · ${a.slice(5).map(esc).join(' · ')}</span></details>`:'';
  return shown.map(esc).join(' · ')+more;
}
function paperTagsHtml(tags){let a=(tags||[]).map(x=>typeof x==='string'?x:(x.tag||'')).filter(Boolean);return `<div class="paperTags">${a.map(t=>`<span class="paperTag">${esc(t)} <button title="Remove tag" onclick='removePaperTag(${JSON.stringify(t)})'>×</button></span>`).join('')}<button class="secondary smallbtn" onclick="addPaperTag()">+ Tag</button></div>`}
async function addPaperTag(){if(!selectedKey)return;let t=prompt('Add tag:');if(t===null||!t.trim())return;try{await api('/item/'+encodeURIComponent(selectedKey)+'/tag',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'add',tag:t.trim()})});showToast('Added tag: '+t.trim(),'ok');await selectItem(selectedKey)}catch(e){showToast('Could not add tag: '+e.message,'err')}}
async function removePaperTag(t){if(!selectedKey||!t)return;try{await api('/item/'+encodeURIComponent(selectedKey)+'/tag',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'remove',tag:t})});showToast('Removed tag: '+t,'ok');await selectItem(selectedKey)}catch(e){showToast('Could not remove tag: '+e.message,'err')}}

function renderPaperMemory(x){ensurePaperExpandButton();let r=x.item||{},c=r.card||{},cl=r.classifications||{},na=x.next_action||{};let docType=String(r.doc_type||'published').toLowerCase();let isLocalDoc=(docType==='manuscript'||docType==='local_doc');selectedTitleText=r.title||selectedTitleText;locPaperTitle.textContent=selectedTitleText;inlineCardTitle.textContent=selectedTitleText;window._currentPaperMeta={published:r.published||'',date_added:r.date_added||'',year:r.year||''};window._currentPaperPmcUrl=r.pmc_url||'';window._paperNextAction=na;window._currentPaperHasPdfOrPmc=!!(r.has_pdf||r.pmcid);window._currentPaperCanAnalyze=!!(r.has_pdf||r.pmcid||String(r.abstract||'').trim().length>=80);
let docBadge=docType==='manuscript'?'<span class="paperBadge manuscriptBadge">Manuscript</span>':(docType==='local_doc'?'<span class="paperBadge localDocBadge">Local Doc</span>':'');
let badges=docBadge+[r.year||'',r.has_pdf?'PDF':'No PDF',r.has_card?(r.card_evidence==='abstract'?'Abstract Card':(r.card_evidence==='full_text_xml'?'PMC XML Card':'Research Card')):'No Card',Number(r.duplicate_count||1)>1?('Possible duplicate · '+r.duplicate_count+' records'):''].filter(Boolean).map(v=>`<span class="paperBadge">${esc(v)}</span>`).join('');
let cls=[cl.paper_type,cl.research_area].filter(Boolean).map(v=>`<span class="paperBadge subtle">${esc(v)}</span>`).join('');
let doiFact=(isLocalDoc&&!r.doi)?'':`<div><b>DOI</b> ${esc(r.doi||'Unavailable')}</div>`;
let pmcFact=r.pmcid?`<div><b>PMC</b> ${esc(r.pmcid)}${r.pmc_url?` · <a href="${esc(r.pmc_url)}" target="_blank" rel="noopener noreferrer">Open on PMC</a>`:''}</div>`:'';
paperOverview.innerHTML=`<div class="paperBadges">${badges}${cls}</div><div class="paperFacts"><div><b>Authors</b> ${paperAuthorsHtml(r.authors||[])}</div>${doiFact}${pmcFact}<div><b>Location</b> ${esc((r.locations||[]).join(' · ')||'Unfiled')}</div><div><b>Tags</b> ${paperTagsHtml(r.tags||[])}</div></div><details class="paperAbstract"><summary><b>Abstract</b></summary><div>${mathEsc(r.abstract||'No abstract available.')}</div></details>`;
let nb=document.getElementById('paperNotesBox'),ni=document.getElementById('paperNotesInput'),nm=document.getElementById('paperNotesMsg');
if(nb&&ni){nb.style.display='block';ni.value=r.user_notes||'';if(nm)nm.textContent=''}
let acts=x.activity||[], comps=x.comparisons||[];paperActivity.style.display='block';paperActivity.innerHTML=`<div class="paperSectionTitle">Activity</div>${acts.length?acts.map(a=>`<div class="paperActivityRow">✓ ${esc(a.label)}</div>`).join(''):'<div class="muted">No saved analyses yet.</div>'}${comps.length?`<div class="paperComparisonLinks">${comps.map(q=>`<a onclick="openSavedComparison('${q.id}')">${esc(q.label)}</a>`).join('')}</div>`:''}<div class="paperNext"><b>Next</b> ${esc(na.reason||'')}</div>`;
let b=document.getElementById('paperPrimaryBtn');if(b){b.disabled=false;if(na.kind==='ready'){b.textContent='Re-analyze';b.className='secondary smallbtn'}else{b.textContent=na.label||'Analyze';b.className='smallbtn'}}let rbn=document.getElementById('paperReanalyzeBtn');if(rbn){rbn.disabled=false;rbn.textContent='Re-analyze';rbn.style.display=(r.has_card&&window._currentPaperCanAnalyze&&na.kind!=='ready'&&na.kind!=='upgrade')?'inline-block':'none'}let fb=document.getElementById('paperFileBtn');if(fb)fb.style.display=(na.kind==='file')?'none':'inline-block';let pb=document.getElementById('paperPdfBtn');if(pb)pb.style.display=(!r.has_pdf&&na.kind!=='find_pdf')?'inline-block':'none';let opb=document.getElementById('paperOpenPdfBtn');if(opb)opb.style.display=r.has_pdf?'inline-block':'none';let pmcb=document.getElementById('paperPmcBtn');if(pmcb)pmcb.style.display=window._currentPaperPmcUrl?'inline-block':'none';let upb=document.getElementById('paperUploadPdfBtn');if(upb)upb.textContent=r.has_pdf?'Replace PDF':'Upload PDF';
if(c){renderResearchCard(c);showRecommendation(x.filing_recommendations||null,c.recommended_collection||'')}else{inlineCard.innerHTML='<div class="paperNoCard"><b>Research Card</b><br><span class="muted">No Research Card yet.</span></div>';recommend.classList.add('hidden')}
}
async function reanalyzeCurrentPaper(){if(!selectedKey)return;let b=document.getElementById('paperReanalyzeBtn'),keyAtStart=selectedKey;if(b){b.disabled=true;b.textContent='Queueing…'}try{let endpoint=window._currentPaperHasPdfOrPmc?'/process/manual':'/process/abstract';let r=await api(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_key:keyAtStart,force:true})});let msgTxt=r.message||((r.queued||r.already_queued)?('Queued (#'+(r.position||2)+')'):'Re-analysis started');if(selectedKey===keyAtStart){paperActivity.style.display='block';paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="paperActivityRow">🕒 '+esc(msgTxt)+' — click Pending to monitor queue</div>'}showToast(msgTxt,'info');if(typeof refreshStatus==='function')refreshStatus()}catch(e){if(selectedKey===keyAtStart){paperActivity.style.display='block';paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="err">Re-analysis failed: '+esc(e.message)+'</div>'}showToast('Re-analysis failed: '+e.message,'err')}finally{if(b){b.disabled=false;b.textContent='Re-analyze'}}}
async function runPaperPrimaryAction(){if(!selectedKey)return;let a=(window._paperNextAction||{}).kind;if(a==='find_pdf'){await openPdfRecovery();missingPdfSelected.clear();missingPdfSelected.add(selectedKey);renderMissingPdfs();return}if(a==='file'){openLocation();return}let b=document.getElementById('paperPrimaryBtn'),keyAtStart=selectedKey;if(b){b.disabled=true;b.textContent='Queueing…'}try{let endpoint=a==='analyze_abstract'?'/process/abstract':'/process/manual';let force=(a==='ready'||a==='upgrade');let r=await api(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_key:keyAtStart,force})});let msgTxt=r.message||((r.queued||r.already_queued)?('Queued (#'+(r.position||2)+')'):'Analysis started');if(selectedKey===keyAtStart){paperActivity.style.display='block';paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="paperActivityRow">🕒 '+esc(msgTxt)+' — click Pending to monitor queue</div>'}showToast(msgTxt,'info');if(typeof refreshStatus==='function')refreshStatus()}catch(e){if(selectedKey===keyAtStart){paperActivity.style.display='block';paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="err">Analysis failed: '+esc(e.message)+'</div>'}showToast('Analysis failed: '+e.message,'err')}finally{if(b){let na=window._paperNextAction||{};b.disabled=false;if(na.kind==='ready'){b.textContent='Re-analyze';b.className='secondary smallbtn'}else{b.textContent=na.label||'Analyze';b.className='smallbtn'}}}}
async function waitForManualJob(jobId,itemKey){if(jobId){let lastStage='';for(let i=0;i<480;i++){await new Promise(r=>setTimeout(r,500));let q=await api('/jobs/queue');let run=q.running;if(run&&run.id===jobId){if(run.stage_message&&run.stage_message!==lastStage){lastStage=run.stage_message;if(selectedKey===itemKey){paperActivity.style.display='block';paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="paperActivityRow">⏳ '+esc(run.stage_message)+'</div>'}}continue}let inQ=(q.queued||[]).find(j=>j.id===jobId);if(inQ){if(selectedKey===itemKey){paperActivity.style.display='block';paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="paperActivityRow">🕒 Waiting in queue…</div>'}continue}let done=(q.recent||[]).find(j=>j.id===jobId);if(done){if(done.status==='failed'){markJobToastHandled(done.id);throw Error(done.error||'Analysis failed')}if(done.status==='cancelled'){markJobToastHandled(done.id);throw Error('Analysis cancelled')}return done}}throw Error('Analysis status polling timed out')}let seen=false,lastStage='';for(let i=0;i<420;i++){await new Promise(r=>setTimeout(r,500));let s=await api('/status');if(s.stage_message&&s.stage_message!==lastStage){lastStage=s.stage_message;paperActivity.style.display='block';paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="paperActivityRow">⏳ '+esc(s.stage_message)+'</div>'}if(s.running){seen=true;continue}if(seen||s.finished_at){if(s.last_error){markJobToastHandled(s.finished_at);throw Error(s.last_error)}return s}}throw Error('Analysis status polling timed out')}
function openCard(){if(!selectedKey)return;openModal('cardModal')}
async function renderResearchCard(c){
  const section=(title,body)=>body?`<div class="rcSection"><h3><strong>${esc(title)}</strong></h3><div class="body">${formatCardBody(body)}</div></div>`:'';
  const renderKeywordsBlock=(raw)=>{
    const items=String(raw||'').split(/[,;·|\n]+/).map(s=>s.trim()).filter(Boolean);
    if(!items.length)return '';
    const pills=items.map(kw=>`<span class="rcKeywordPill">${mathEsc(kw)}</span>`).join('');
    return `<div class="rcSection rcKeywords"><h3><strong>KEYWORDS</strong></h3><div class="rcKeywordPills">${pills}</div></div>`;
  };
  if(c.quick_meta||c.problem||c.approach||c.results){
    let pm=window._currentPaperMeta||{};let pub=dateOnly(pm.published||pm.year||'');let added=pm.date_added||'';let addedLocal=formatLocalTimestamp(added);let metaPrefix=pub?`<div style="font-weight:700;margin-bottom:5px">Published: ${esc(pub)}</div>`:'';let addedLine=addedLocal?`<div class="muted" style="margin:-7px 0 12px">Added to library: ${esc(addedLocal)}</div>`:'';inlineCard.innerHTML=metaPrefix+(c.quick_meta?`<div class="rcMetaStrong">${mathEsc(stripPriority(c.quick_meta)).replace(/^(Line\s*[123]\s*:\s*)/gim,'')}</div>`:'')+addedLine+
      renderKeywordsBlock(c.keywords)+
      section('PROBLEM',c.problem)+section('APPROACH',c.approach)+section('RESULTS',c.results)+
      section('LIMITATIONS',c.limitations)+section('REPRODUCIBILITY',c.reproducibility);
    inlineCard.scrollTop=0; return;
  }
  // Legacy cards: emphasize structure only. No keyword guessing and no re-analysis required.
  const splitRationale=(value)=>{
    let t=String(value||'').trim();
    let m=t.match(/^(.*?)(?:\n|\s+)Rationale:\s*([\s\S]*)$/i);
    return m?{main:m[1].trim(),rationale:m[2].trim()}:{main:t,rationale:''};
  };
  let pr=splitRationale(c.priority), ev=splitRationale(c.evidence), mv=splitRationale(c.methodological_value), nv=splitRationale(c.novelty);
  let first=[c.paper_type,c.research_area,ev.main?('Evidence '+ev.main):''].filter(Boolean).join(' · ');
  let html=`<div class="rcMetaStrong">${mathEsc(first)}${c.methodology?'\n'+mathEsc(c.methodology):''}</div>`;
  html+=renderKeywordsBlock(c.keywords);
  const labeled=(label,text)=>text?`<div class="rcLabel">${esc(label)}</div><div class="rcText">${formatCardBody(text)}</div>`:'';
  html+=labeled('EVIDENCE RATIONALE',ev.rationale);
  html+=labeled('METHODOLOGICAL VALUE',mv.main)+(mv.rationale?labeled('RATIONALE',mv.rationale):'');
  html+=labeled('NOVELTY',nv.main)+(nv.rationale?labeled('RATIONALE',nv.rationale):'');
  html+=labeled('WHY IT MATTERS',c.why_it_matters);
  html+=labeled('CITATION',c.citation_role);
  inlineCard.innerHTML=html||'<div class="rcLegacy">Legacy Research Card.</div>';
  inlineCard.scrollTop=0;
}
async function openLocation(){if(!selectedKey)return;await loadLocations();openModal('locationModal')}
function locFolder(n,depth=0){let open=locOpen.has(n.key);let has=(n.children||[]).length;let inline=newFolderParent===n.key?`<div class="newfolder">📁 <input id="newFolderInput" value="New folder" onkeydown="newFolderKey(event,'${n.key}')" onblur="cancelNewFolderLater()"><button class="smallbtn" onmousedown="event.preventDefault()" onclick="commitNewFolder('${n.key}')">Create</button></div>`:'';let kids=open?(n.children||[]).map(c=>locFolder(c,depth+1)).join(''):'';return `<div><div class="locrow"><input type="checkbox" ${locationSet.has(n.key)?'checked':''} onchange="toggleLocation('${n.key}',this.checked)"><span class="twisty" onclick="toggleLoc('${n.key}')">${has?(open?'⌄':'›'):''}</span><span class="locname" onclick="toggleLoc('${n.key}')">📁 ${esc(n.name)}</span><button class="locplus" title="New subfolder" onclick="startNewFolder('${n.key}',event)">+</button></div>${inline}${open?`<div class="locchildren">${kids}</div>`:''}</div>`}
function renderLocation(){locationTree.innerHTML=`<div class="locrow"><span class="twisty">⌄</span><span class="locname" style="font-weight:650">💻 My Library</span></div><div class="locchildren">${treeData.map(n=>locFolder(n)).join('')}</div>`;if(newFolderParent){setTimeout(()=>{let i=document.getElementById('newFolderInput');if(i){i.focus();i.select()}},0)}}
function toggleLoc(k){locOpen.has(k)?locOpen.delete(k):locOpen.add(k);renderLocation()}
function toggleLocation(k,v){v?locationSet.add(k):locationSet.delete(k)}
function startNewFolder(k,e){e.stopPropagation();newFolderParent=k;locOpen.add(k);renderLocation()}
function newFolderKey(e,k){if(e.key==='Enter'){e.preventDefault();commitNewFolder(k)}else if(e.key==='Escape'){newFolderParent=null;renderLocation()}}
function cancelNewFolderLater(){setTimeout(()=>{if(newFolderParent){newFolderParent=null;renderLocation()}},180)}
async function commitNewFolder(parentKey){let i=document.getElementById('newFolderInput');if(!i)return;let name=i.value.trim();if(!name)return;newFolderParent=null;try{let r=await api('/collections/create',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,parent_key:parentKey})});filingMsg.textContent=r.message;showToast(r.message||('Created folder: '+name),'ok');await refreshTrees();locOpen.add(parentKey);await loadLocations()}catch(e){filingMsg.textContent=e.message;showToast('Could not create folder: '+e.message,'err')}}
function norm(p){return String(p||'').replaceAll('→','->').replaceAll('/','->').split('->').map(x=>x.trim()).filter(Boolean).join(' -> ')}
function recommendationPaths(raw){
  let t=String(raw||'').replaceAll('→','->').trim();
  if(!t)return [];
  // Split concatenated recommendations whenever another numeric top-level collection starts.
  let chunks=t.split(/\s+(?=\d{2}_[A-Za-z0-9])/g);
  return chunks.map(norm).filter(Boolean);
}
function resolveRecommendationRoot(path){
  let parts=String(path||'').split(' -> ').filter(Boolean);if(!parts.length)return path;
  if(collectionRows.some(x=>x.path===path))return path;
  let m=parts[0].match(/^(\d{2})(?:[_\- &]|$)/);if(!m)return path;
  let roots=collectionRows.filter(x=>x.parts&&x.parts.length===1&&String(x.name||'').startsWith(m[1]));
  if(roots.length===1){parts[0]=roots[0].name;return parts.join(' -> ')}
  return path;
}
function showRecommendation(recData,rawFallback=''){
  const isSubfolder=p=>String(p||'').split(' -> ').map(s=>s.trim()).filter(Boolean).length>=2;
  const sortDesc=arr=>arr.slice().sort((a,b)=>{
    const sa=(a.score!==undefined&&a.score!==null)?Number(a.score):-1;
    const sb=(b.score!==undefined&&b.score!==null)?Number(b.score):-1;
    return sb-sa;
  });
  const scoreBadge=sc=>(sc!==undefined&&sc!==null&&Number.isFinite(Number(sc)))?`<span class="recScoreBadge">${Math.round(Number(sc))}%</span>`:'';
  let existing=[],suggestedNew=[];
  if(recData&&typeof recData==='object'&&(Array.isArray(recData.existing)||Array.isArray(recData.suggested_new)||Array.isArray(recData.suggested_new_scored))){
    existing=(recData.existing||[]).filter(ex=>ex&&isSubfolder(ex.path));
    if(Array.isArray(recData.suggested_new_scored)&&recData.suggested_new_scored.length){
      suggestedNew=recData.suggested_new_scored.filter(x=>x&&isSubfolder(x.path)).map(x=>({path:x.path,score:x.score}));
    }else{
      suggestedNew=(recData.suggested_new||[]).filter(isSubfolder).map(p=>({path:p,score:null}));
    }
  }else{
    let raw=typeof recData==='string'?recData:rawFallback;
    let paths=recommendationPaths(raw).map(resolveRecommendationRoot).filter(isSubfolder);
    for(const p of paths){
      let ex=collectionRows.find(x=>x.path.toLowerCase()===p.toLowerCase());
      if(ex)existing.push({key:ex.key,path:ex.path,score:null});
      else if(!/^(?:none|n\/a|na|-)$/i.test(p))suggestedNew.push({path:p,score:null});
    }
  }
  existing=sortDesc(existing);
  suggestedNew=sortDesc(suggestedNew);
  if(!existing.length&&!suggestedNew.length){recommend.classList.add('hidden');return}
  recommend.classList.remove('hidden');
  window._recNewPaths=suggestedNew.map(x=>x.path);
  let html='<b>★ AI Filing Recommendations</b>';
  html+='<div class="recGroup"><div class="muted" style="font-weight:600;margin-bottom:4px">Matching Existing Subfolders</div>';
  if(existing.length){
    html+=existing.map(ex=>`<div style="margin-top:5px"><span class="recBadgeExisting">Existing</span>${scoreBadge(ex.score)}${esc(ex.path)} <button class="smallbtn" onclick="addRec('${ex.key}')">Select</button></div>`).join('');
  }else{
    html+='<div class="muted" style="margin-top:3px">No closely matching existing subfolder.</div>';
  }
  html+='</div>';
  if(suggestedNew.length){
    let newLabel=existing.length?'Optional New Suggestions':'Suggested New Subfolders';
    html+=`<div class="recGroup" style="border-top:1px solid #f2dfb3;padding-top:6px"><div class="muted" style="font-weight:600;margin-bottom:4px">${newLabel}</div>`;
    html+=suggestedNew.map((item,i)=>`<div style="margin-top:5px"><span class="recBadgeNew">New</span>${scoreBadge(item.score)}${esc(item.path)} <button class="smallbtn" onclick="createRecByIndex(${i})">Create &amp; select</button></div>`).join('');
    html+='</div>';
  }
  recommend.innerHTML=html;
}
function createRecByIndex(i){let p=(window._recNewPaths||[])[i];if(p)createRec(p)}
function addRec(k){locationSet.add(k);renderLocation();filingMsg.textContent='Selected. Click Save locations.'}
async function createRec(p){try{filingMsg.textContent='Creating folder…';let r=await api('/collections/create-path',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:p})});if(!r.key)throw Error('Folder was created but no collection key was returned');await refreshTrees();locationSet.add(r.key);treeData.forEach(n=>locOpen.add(n.key));renderLocation();filingMsg.textContent=(r.message||'Folder ready')+' · selected. Click Save locations.';showToast(r.message||('Created folder: '+p),'ok')}catch(e){filingMsg.textContent='Error: '+e.message;showToast('Could not create folder: '+e.message,'err')}}
async function loadLocations(){let x=await api('/item/'+selectedKey+'/locations');locationSet=new Set(x.collection_keys||[]);removeInbox.checked=false;removeInboxWrap.style.display=x.in_inbox?'block':'none';treeData.forEach(n=>locOpen.add(n.key));renderLocation()}
async function applyFiling(){if(!selectedKey)return;try{filingMsg.textContent='Saving…';let r=await api('/filing',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_key:selectedKey,collection_keys:[...locationSet],remove_inbox:removeInbox.checked})});filingMsg.textContent=r.message;closeModal('locationModal');await refreshTrees();await refreshCounts();if(selectedKey)await selectItem(selectedKey);showToast(r.message||'Paper locations updated','ok')}catch(e){filingMsg.textContent=e.message;showToast('Filing failed: '+e.message,'err')}}
async function reanalyzeSelected(){if(!selectedKey)return;let b=document.getElementById('reanalyzeBtn');let old=b.textContent;b.disabled=true;b.textContent='Analyzing… ⏳';try{let r=await api('/process',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_key:selectedKey,force:true})});msg.textContent=r.message;await waitForJob(selectedKey);await refreshCounts();await refreshTrees();await selectItem(selectedKey)}catch(e){msg.textContent=e.message}finally{b.disabled=false;b.textContent=old}}
async function waitForJob(k){for(let i=0;i<240;i++){await new Promise(r=>setTimeout(r,1000));let s=await api('/status');if(!s.running){if(s.last_error)throw Error(s.last_error);return}}throw Error('Analysis timed out')}
async function waitForCache(){for(let i=0;i<120;i++){await new Promise(r=>setTimeout(r,500));let x=await api('/cache');if(!x.syncing)return}}
async function scan(){try{let r=await api('/scan',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});msg.textContent=r.message}catch(e){msg.textContent=e.message}}
let relatedRequestId=0;
async function findRelated(force=false){
  if(!selectedKey)return;
  const rid=++relatedRequestId, key=selectedKey;
  let b=document.getElementById('relatedBtn'),old=b?b.textContent:'Related';if(b){b.disabled=true;b.textContent=force?'Refreshing…':'Finding Related…';}
  relatedPanel.style.display='block';related.innerHTML='<div class="muted">Screening the local Library…</div>';
  const controller=new AbortController(); const timer=setTimeout(()=>controller.abort(),35000);
  // Show useful phase feedback even though the endpoint remains a single request.
  const phaseTimer=setTimeout(()=>{if(rid===relatedRequestId)related.innerHTML='<div class="muted">Local candidates found or being checked · labeling scientific relationships…</div>'},700);
  try{
    let r=await fetch('/related/'+encodeURIComponent(key)+(force?'?refresh=1':''),{signal:controller.signal});
    let text=await r.text(),x;try{x=JSON.parse(text)}catch(_){throw Error('Expected JSON from Related Papers, got '+text.slice(0,180))}
    if(!r.ok)throw Error(x.message||x.error||r.status); if(rid!==relatedRequestId)return;
    let meta=`Entire Library · ${esc(x.screened_locally||0)} papers screened locally · ${esc(x.candidates||0)} candidates${x.cached?' · saved result':''}`;
    if(x.degraded)meta+=' · local fallback';
    let notice=x.degraded&&x.degradation_reason?`<div class="warn" style="margin:7px 0">${esc(x.degradation_reason)}</div>`:'';
    let rows=(x.related||[]).map(r=>`<div class="relatedRow" onclick="selectItem('${r.key}')"><div><b>${esc(r.title)}</b> ${esc(r.year||'')}</div><div class="muted">${esc(String(r.relationship||'').replaceAll('-',' '))} · ${esc(r.score)}/100 · ${esc(r.evidence||'metadata')}</div><div>${esc(r.reason||'')}</div></div>`).join('');
    related.innerHTML=`<div class="relatedMeta">${meta}</div>${notice}${rows||'<div class="muted">No sufficiently related papers found.</div>'}`;
    let rb=document.getElementById('refreshRelatedBtn');if(rb)rb.style.display='inline-block';relatedPanel.scrollIntoView({behavior:'smooth',block:'start'});
  }catch(e){if(rid!==relatedRequestId)return;related.innerHTML=e.name==='AbortError'?'<div class="warn">Related Papers timed out. The server will no longer wait indefinitely; try Refresh related once.</div>':'<div class="err">Error: '+esc(e.message)+'</div>'}
  finally{clearTimeout(timer);clearTimeout(phaseTimer);if(rid===relatedRequestId&&b){b.disabled=false;b.textContent=old}}
}
function closeRelated(){relatedRequestId++;relatedPanel.style.display='none';related.innerHTML=''}
async function openAttentionFindPdf(k){closeModal('attentionModal');await openPdfRecovery();missingPdfSelected.clear();missingPdfSelected.add(k);renderMissingPdfs()}
async function openAttentionUploadPdf(k){closeModal('attentionModal');selectedKey=k;triggerUploadPaperPdf()}
async function openAttentionFiling(k){closeModal('attentionModal');await selectItem(k);await openLocation()}
async function openAttentionAnalyze(k,kind,btn){
  if(btn){btn.disabled=true;btn.textContent='Queueing…'}
  try{
    let r=await api('/process/manual',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_key:k,force:kind==='upgrade'})});
    showToast(r.message||((r.queued||r.already_queued)?('Queued (#'+(r.position||2)+')'):'Analysis started'),'info');
    if(btn){btn.textContent='Queued';btn.disabled=true}
    if(typeof refreshStatus==='function')refreshStatus();
    if(typeof refreshCounts==='function')refreshCounts();
  }catch(e){
    if(btn){btn.disabled=false;btn.textContent=kind==='upgrade'?'Upgrade':'Analyze'}
    showToast('Could not queue analysis: '+e.message,'err');
  }
}
async function openNeedsAttention(){
  let x=await api('/library/needs-attention');
  let g=x.groups||{},labels={pdf:'Missing PDF',analysis:'Needs Analysis',filing:'Needs Filing',upgrade:'Upgrade Available'};
  let html='';
  for(const k of ['pdf','analysis','filing','upgrade']){
    let rows=g[k]||[];if(!rows.length)continue;
    let headAction=k==='pdf'?`<button type="button" class="secondary smallbtn" onclick="closeModal('attentionModal');openPdfRecovery()">Recover Missing PDFs</button>`:'';
    html+=`<div class="attentionGroup"><div class="attentionGroupHead"><b>${labels[k]} · ${rows.length}</b>${headAction}</div>`+rows.map(r=>{
      let sk=esc(r.key).replaceAll("'",'&#39;');
      let btns='';
      if(k==='pdf'){
        btns=`<button type="button" class="secondary smallbtn" onclick="event.stopPropagation();openAttentionFindPdf('${sk}')">Find PDF</button><button type="button" class="secondary smallbtn" onclick="event.stopPropagation();openAttentionUploadPdf('${sk}')">Upload PDF</button>`;
      }else if(k==='filing'){
        btns=`<button type="button" class="secondary smallbtn" onclick="event.stopPropagation();openAttentionFiling('${sk}')">File / Move</button>`;
      }else if(k==='analysis'){
        btns=`<button type="button" class="secondary smallbtn" onclick="event.stopPropagation();openAttentionAnalyze('${sk}','analysis',this)">Analyze</button>`;
      }else if(k==='upgrade'){
        btns=`<button type="button" class="secondary smallbtn" onclick="event.stopPropagation();openAttentionAnalyze('${sk}','upgrade',this)">Upgrade</button>`;
      }
      return `<div class="attentionRow attentionRowFlex"><div class="attentionRowMain" onclick="closeModal('attentionModal');selectItem('${sk}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">${esc(r.title)} <span class="muted">${esc(r.year||'')}</span></div><div class="attentionRowActions">${btns}</div></div>`;
    }).join('')+'</div>';
  }
  attentionList.innerHTML=html||'<span class="ok">Everything is ready.</span>';
  openModal('attentionModal');
}
async function refreshNeedsAttention(){try{let x=await api('/library/needs-attention'),e=document.getElementById('needsAttentionCount');if(e)e.textContent=String(x.count??0)}catch(e){}}


/* Local-first library CRUD, PDF upload/preview, and folder management. */
function _populateAddFolderSelect(){
  let sel=document.getElementById('addPaperFolder');
  if(!sel)return;
  let prev=sel.value;
  sel.innerHTML='<option value="">Default Inbox</option>'+collectionRows.filter(r=>r.key!=='__unfiled__').map(r=>`<option value="${esc(r.key)}">${esc(r.path)}</option>`).join('');
  if([...sel.options].some(o=>o.value===prev))sel.value=prev;
}
function toggleUploadManuscriptMode(){
  let ms=!!(document.getElementById('addPdfManuscript')||{}).checked;
  let onlineEl=document.getElementById('addPdfOnline');
  let overrideRow=document.getElementById('addPdfTitleOverrideRow');
  if(onlineEl){
    if(ms){
      if(onlineEl.dataset.prevChecked===undefined)onlineEl.dataset.prevChecked=onlineEl.checked?'1':'0';
      onlineEl.checked=false;
      onlineEl.disabled=true;
    }else{
      onlineEl.disabled=false;
      if(onlineEl.dataset.prevChecked!==undefined){
        onlineEl.checked=(onlineEl.dataset.prevChecked==='1');
        delete onlineEl.dataset.prevChecked;
      }
    }
  }
  if(overrideRow)overrideRow.style.display=ms?'grid':'none';
}
function openAddPaperModal(opts=null){
  _populateAddFolderSelect();
  let m=document.getElementById('addPaperMsg');if(m)m.textContent='';
  let msEl=document.getElementById('addPdfManuscript');if(msEl)msEl.checked=false;
  let ovEl=document.getElementById('addPdfTitleOverride');if(ovEl)ovEl.value='';
  let onEl=document.getElementById('addPdfOnline');if(onEl){delete onEl.dataset.prevChecked;onEl.disabled=false;onEl.checked=true}
  if(opts&&typeof opts==='object'){
    window._postUploadProjectKey=String(opts.projectKey||'');
    if(opts.folderKey){
      let fsel=document.getElementById('addPaperFolder');
      if(fsel&&[...fsel.options].some(o=>o.value===opts.folderKey))fsel.value=opts.folderKey;
    }
    if(opts.manuscript&&msEl)msEl.checked=true;
  }else{
    window._postUploadProjectKey='';
  }
  toggleUploadManuscriptMode();
  setAddPaperTab('pdf');
  openModal('addPaperModal');
}
function setAddPaperTab(tab){
  const map={pdf:['addTabPdf','addPanePdf'],id:['addTabId','addPaneId'],manual:['addTabManual','addPaneManual'],bib:['addTabBib','addPaneBib']};
  for(const [k,[bid,pid]] of Object.entries(map)){
    let b=document.getElementById(bid),p=document.getElementById(pid);
    if(b)b.className=(k===tab?'smallbtn':'secondary smallbtn');
    if(p)p.style.display=(k===tab?'block':'none');
  }
}
async function submitUploadPdfs(){
  let inp=document.getElementById('addPdfFiles'),m=document.getElementById('addPaperMsg');
  if(!inp||!inp.files||!inp.files.length){if(m)m.textContent='Select at least one PDF file.';return}
  let fd=new FormData();
  for(const f of inp.files)fd.append('files',f);
  let onlineEl=document.getElementById('addPdfOnline');
  let msEl=document.getElementById('addPdfManuscript');
  let ovEl=document.getElementById('addPdfTitleOverride');
  let isMs=!!(msEl&&msEl.checked);
  fd.append('online_lookup',(!isMs&&(!onlineEl||onlineEl.checked))?'true':'false');
  if(isMs){
    fd.append('is_manuscript','true');
    fd.append('doc_type','manuscript');
    let ov=ovEl?ovEl.value.trim():'';
    if(ov)fd.append('title_override',ov);
  }
  let folder=(document.getElementById('addPaperFolder')||{}).value||'';
  if(folder)fd.append('collection_keys',folder);
  if(m)m.textContent=isMs?'Uploading unpublished manuscript(s)...':'Uploading and extracting metadata from PDF(s)...';
  try{
    let r=await fetch('/library/upload-pdf',{method:'POST',body:fd});
    let x=await r.json();
    if(!r.ok||x.ok===false)throw Error(x.message||x.error||('HTTP '+r.status));
    let warn=(x.warnings||[])[0]||'';
    let note=(x.notes||[])[0]||'';
    let summaryText=warn?((x.message||'Uploaded')+' · '+warn):(note?((x.message||'Uploaded')+' · '+note):(x.message||'Uploaded'));
    if(m)m.textContent=summaryText;
    inp.value='';
    if(msEl)msEl.checked=false;
    if(ovEl)ovEl.value='';
    let onEl=document.getElementById('addPdfOnline');if(onEl){delete onEl.dataset.prevChecked;onEl.disabled=false;onEl.checked=true}
    toggleUploadManuscriptMode();
    await refreshCounts();await refreshTrees();await refreshNeedsAttention();
    let postProjKey=window._postUploadProjectKey||'';
    window._postUploadProjectKey='';
    if(postProjKey&&typeof refreshActiveProjectWorkbench==='function'){await refreshActiveProjectWorkbench(postProjKey)}
    showToast(summaryText,warn?'warn':(note?'info':'ok'));
    if((x.results||[]).length===1&&x.results[0].item_key){closeModal('addPaperModal');await selectItem(x.results[0].item_key)}
  }catch(e){if(m)m.textContent='Error: '+e.message;showToast('PDF upload failed: '+e.message,'err')}
}
async function submitAddByIdentifier(){
  let inp=document.getElementById('addIdInput'),m=document.getElementById('addPaperMsg');
  let raw=inp?inp.value.trim():'';
  if(!raw){if(m)m.textContent='Enter a DOI, arXiv ID, or PMID.';return}
  let folder=(document.getElementById('addPaperFolder')||{}).value||'';
  let fetchPdf=!!(document.getElementById('addIdFetchPdf')||{}).checked;
  if(m)m.textContent='Looking up metadata...';
  try{
    let x=await api('/library/add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({identifier:raw,fetch_metadata:true,fetch_pdf:fetchPdf,collection_keys:folder?[folder]:[]})});
    if(m)m.textContent=x.message||'Added';
    if(inp)inp.value='';
    await refreshCounts();await refreshTrees();await refreshNeedsAttention();
    showToast(x.message||'Paper added','ok');
    if(x.item_key){closeModal('addPaperModal');await selectItem(x.item_key)}
  }catch(e){if(m)m.textContent='Error: '+e.message;showToast('Add paper failed: '+e.message,'err')}
}
async function submitAddManual(){
  let m=document.getElementById('addPaperMsg');
  let title=(document.getElementById('addManTitle')||{}).value?.trim()||'';
  if(!title){if(m)m.textContent='Title is required.';return}
  let folder=(document.getElementById('addPaperFolder')||{}).value||'';
  let authorsRaw=(document.getElementById('addManAuthors')||{}).value?.trim()||'';
  let tagsRaw=(document.getElementById('addManTags')||{}).value?.trim()||'';
  let payload={
    title,
    authors:authorsRaw?authorsRaw.split(/[;\n]+/).map(s=>s.trim()).filter(Boolean):[],
    year:(document.getElementById('addManYear')||{}).value?.trim()||'',
    journal:(document.getElementById('addManJournal')||{}).value?.trim()||'',
    doi:(document.getElementById('addManDoi')||{}).value?.trim()||'',
    arxiv_id:(document.getElementById('addManArxiv')||{}).value?.trim()||'',
    pmid:(document.getElementById('addManPmid')||{}).value?.trim()||'',
    url:(document.getElementById('addManUrl')||{}).value?.trim()||'',
    abstract:(document.getElementById('addManAbstract')||{}).value?.trim()||'',
    tags:tagsRaw?tagsRaw.split(',').map(s=>s.trim()).filter(Boolean):[],
    collection_keys:folder?[folder]:[],
    fetch_metadata:false
  };
  if(m)m.textContent='Creating paper...';
  try{
    let x=await api('/library/add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    if(m)m.textContent=x.message||'Added';
    ['addManTitle','addManAuthors','addManYear','addManJournal','addManDoi','addManArxiv','addManPmid','addManUrl','addManAbstract','addManTags'].forEach(id=>{let el=document.getElementById(id);if(el)el.value=''});
    await refreshCounts();await refreshTrees();await refreshNeedsAttention();
    showToast(x.message||'Paper created','ok');
    if(x.item_key){closeModal('addPaperModal');await selectItem(x.item_key)}
  }catch(e){if(m)m.textContent='Error: '+e.message;showToast('Create failed: '+e.message,'err')}
}
async function createTopLevelFolder(){
  let name=prompt('New top-level folder name:');
  if(name===null)return;
  name=name.trim();
  if(!name)return;
  try{
    let x=await api('/collections/create',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,parent_key:null})});
    if(typeof msg!=='undefined'&&msg)msg.textContent='';
    await refreshTrees();
    let rt=document.getElementById('renameTree');
    if(rt&&document.getElementById('renameModal').style.display==='flex'){rt.innerHTML=renameFolderTree(treeData);let rm=document.getElementById('renameMsg');if(rm)rm.textContent=x.message||''}
    showToast(x.message||'Folder created','ok');
  }catch(e){showToast('Could not create folder: '+e.message,'err')}
}
async function deleteFolder(key,name){
  if(!confirm(`Delete folder "${name}" and any subfolders?\n\nPapers will NOT be deleted. Any paper left without a folder will be moved to Inbox.`))return;
  let rm=document.getElementById('renameMsg');
  try{
    if(rm)rm.textContent='Deleting...';
    let x=await api('/collections/'+encodeURIComponent(key),{method:'DELETE'});
    if(rm)rm.textContent=x.message||'Deleted';
    await refreshCounts();await refreshTrees();await refreshNeedsAttention();
    let rt=document.getElementById('renameTree');if(rt)rt.innerHTML=renameFolderTree(treeData);
    showToast(x.message||'Folder deleted','ok');
  }catch(e){if(rm)rm.textContent='Error: '+e.message;showToast('Delete folder failed: '+e.message,'err')}
}
function openCurrentPaperPdf(){
  if(!selectedKey)return;
  window.open('/item/'+encodeURIComponent(selectedKey)+'/pdf','_blank');
}
function triggerUploadPaperPdf(){
  if(!selectedKey)return;
  let inp=document.getElementById('paperPdfFileInput');
  if(inp){inp.value='';inp.click()}
}
let pendingPdfMismatch=null;
function _mismatchMetaHtml(obj){
  const rows=[
    ['Title',obj.title||'Untitled'],
    ['Year',obj.year||'—'],
    ['DOI',obj.doi||'—'],
    ['arXiv',obj.arxiv_id||'—'],
    ['PMID',obj.pmid||'—'],
  ];
  if(obj.filename)rows.push(['File',obj.filename]);
  if(obj.page_count)rows.push(['Pages',String(obj.page_count)]);
  return rows.map(([k,v])=>`<div><b>${esc(k)}:</b> ${esc(v)}</div>`).join('');
}
function openPdfMismatchModal(data){
  pendingPdfMismatch=data;
  const rEl=document.getElementById('mismatchReason');
  const cEl=document.getElementById('mismatchCurrentBody');
  const dEl=document.getElementById('mismatchDetectedBody');
  const bEl=document.getElementById('mismatchMatchedBanner');
  const aBtn=document.getElementById('mismatchAttachBtn');
  const mEl=document.getElementById('mismatchMsg');
  if(rEl)rEl.textContent=data.reason||'Uploaded PDF does not appear to match the current paper.';
  if(cEl)cEl.innerHTML=_mismatchMetaHtml(data.current_paper||{});
  if(dEl)dEl.innerHTML=_mismatchMetaHtml(data.detected_pdf||{});
  if(mEl)mEl.textContent='';
  const mp=data.matched_paper||null;
  if(mp&&mp.key){
    if(bEl){
      bEl.style.display='block';
      bEl.innerHTML=`<b>Match found in library:</b> ${esc(mp.title||'Untitled')}${mp.year?' ('+esc(mp.year)+')':''} · ${mp.has_pdf?'already has PDF':'missing PDF'}`;
    }
    if(aBtn)aBtn.style.display='inline-block';
  }else{
    if(bEl){bEl.style.display='none';bEl.textContent=''}
    if(aBtn)aBtn.style.display='none';
  }
  openModal('pdfMismatchModal');
}
async function resolvePdfMismatch(action){
  if(!pendingPdfMismatch){closeModal('pdfMismatchModal');return}
  const data=pendingPdfMismatch;
  const targetKey=(data.current_paper||{}).key||selectedKey;
  const mEl=document.getElementById('mismatchMsg');
  if(action==='cancel'){
    pendingPdfMismatch=null;
    closeModal('pdfMismatchModal');
    try{await fetch('/item/'+encodeURIComponent(targetKey)+'/pdf/resolve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({upload_token:data.upload_token,action:'cancel'})})}catch(_){}
    if(paperActivity)paperActivity.style.display='block';
    showToast('PDF upload cancelled','info');
    return;
  }
  if(mEl)mEl.textContent='Applying action…';
  try{
    const payload={upload_token:data.upload_token,action};
    if(action==='attach_matched'&&data.matched_paper&&data.matched_paper.key){
      payload.matched_item_key=data.matched_paper.key;
    }
    const x=await api('/item/'+encodeURIComponent(targetKey)+'/pdf/resolve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    pendingPdfMismatch=null;
    closeModal('pdfMismatchModal');
    await refreshCounts();await refreshTrees();await refreshNeedsAttention();
    const nextKey=x.item_key||targetKey;
    if(nextKey)await selectItem(nextKey);
    const warn=x.metadata_warning||'';
    showToast(warn?((x.message||'Done')+' · '+warn):(x.message||'PDF updated'),warn?'warn':'ok');
  }catch(e){
    if(mEl)mEl.textContent='Error: '+e.message;
    showToast('Action failed: '+e.message,'err');
  }
}
async function uploadPaperPdfFile(inp){
  if(!selectedKey||!inp||!inp.files||!inp.files.length)return;
  let key=selectedKey,fd=new FormData();
  fd.append('file',inp.files[0]);
  paperActivity.style.display='block';
  paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="paperActivityRow">Checking and uploading PDF...</div>';
  try{
    let r=await fetch('/item/'+encodeURIComponent(key)+'/pdf',{method:'POST',body:fd});
    let x=await r.json();
    if(r.status===409&&x.mismatch){
      paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="warn">PDF mismatch detected — awaiting confirmation.</div>';
      openPdfMismatchModal(x);
      return;
    }
    if(!r.ok||x.ok===false)throw Error(x.message||x.error||('HTTP '+r.status));
    await refreshCounts();await refreshTrees();await refreshNeedsAttention();
    if(selectedKey===key)await selectItem(key);
    showToast(x.message||'PDF attached','ok');
  }catch(e){
    paperActivity.innerHTML='<div class="paperSectionTitle">Activity</div><div class="err">PDF upload failed: '+esc(e.message)+'</div>';
    showToast('PDF upload failed: '+e.message,'err');
  }finally{inp.value=''}
}
async function openEditPaperModal(){
  if(!selectedKey)return;
  let m=document.getElementById('editPaperMsg');if(m)m.textContent='';
  try{
    let x=await api('/item/'+encodeURIComponent(selectedKey)+'/details');
    let r=x.item||{};
    document.getElementById('editTitle').value=r.title||'';
    let dtEl=document.getElementById('editDocType');if(dtEl)dtEl.value=r.doc_type||'published';
    document.getElementById('editAuthors').value=(r.authors||[]).map(a=>typeof a==='string'?a:(a.name||'')).filter(Boolean).join('; ');
    document.getElementById('editYear').value=r.year||'';
    document.getElementById('editPublished').value=r.published||'';
    document.getElementById('editJournal').value=r.journal||'';
    document.getElementById('editDoi').value=r.doi||'';
    document.getElementById('editArxiv').value=r.arxiv_id||'';
    document.getElementById('editPmid').value=r.pmid||'';
    document.getElementById('editUrl').value=r.url||'';
    document.getElementById('editAbstract').value=r.abstract||'';
    document.getElementById('editNotes').value=r.user_notes||'';
    openModal('editPaperModal');
  }catch(e){showToast('Could not load paper details: '+e.message,'err')}
}
async function submitEditPaper(){
  if(!selectedKey)return;
  let key=selectedKey,m=document.getElementById('editPaperMsg');
  let title=document.getElementById('editTitle').value.trim();
  if(!title){if(m)m.textContent='Title is required.';return}
  let authorsRaw=document.getElementById('editAuthors').value.trim();
  let dtEl=document.getElementById('editDocType');
  let payload={
    title,
    doc_type:dtEl?dtEl.value:'published',
    authors:authorsRaw?authorsRaw.split(/[;\n]+/).map(s=>s.trim()).filter(Boolean):[],
    year:document.getElementById('editYear').value.trim(),
    published:document.getElementById('editPublished').value.trim(),
    journal:document.getElementById('editJournal').value.trim(),
    doi:document.getElementById('editDoi').value.trim(),
    arxiv_id:document.getElementById('editArxiv').value.trim(),
    pmid:document.getElementById('editPmid').value.trim(),
    url:document.getElementById('editUrl').value.trim(),
    abstract:document.getElementById('editAbstract').value.trim(),
    user_notes:document.getElementById('editNotes').value.trim()
  };
  if(m)m.textContent='Saving...';
  try{
    await api('/item/'+encodeURIComponent(key),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    closeModal('editPaperModal');
    await refreshCounts();await refreshTrees();
    if(selectedKey===key)await selectItem(key);
    showToast('Paper metadata saved','ok');
  }catch(e){if(m)m.textContent='Error: '+e.message;showToast('Save failed: '+e.message,'err')}
}
async function deleteCurrentPaper(){
  if(!selectedKey)return;
  let label=selectedTitleText||selectedKey;
  if(!confirm(`Delete "${label}" from the local library?\n\nIts metadata, tags, folder links, and Research Card will be removed.`))return;
  let key=selectedKey;
  try{
    await api('/item/'+encodeURIComponent(key),{method:'DELETE'});
    selectedKey=null;selectedTitleText='';
    librarySelected.delete(key);
    paperActions.style.display='none';
    inlineCardTitle.textContent='';
    paperOverview.innerHTML='<span class="muted">Select a paper.</span>';
    let nb=document.getElementById('paperNotesBox');if(nb)nb.style.display='none';
    paperActivity.style.display='none';
    inlineCard.innerHTML='';
    await refreshCounts();await refreshTrees();await refreshNeedsAttention();
    showToast('Paper deleted','ok');
  }catch(e){showToast('Could not delete paper: '+e.message,'err')}
}
async function syncLocalMirror(){
  try{
    let x=await api('/library/mirror/sync',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
    if(typeof msg!=='undefined'&&msg)msg.textContent='';
    showToast(x.message||'Mirror synced','ok');
  }catch(e){
    showToast('Mirror sync failed: '+e.message,'err');
  }
}

/* Stage 2: .bib/.ris import, citation/library export, and editable My Notes. */
async function submitImportBib(){
  let inp=document.getElementById('addBibFile'),m=document.getElementById('addPaperMsg');
  if(!inp||!inp.files||!inp.files.length){if(m)m.textContent='Select at least one .bib or .ris file.';return}
  let fd=new FormData();
  for(const f of inp.files)fd.append('files',f);
  let folder=(document.getElementById('addPaperFolder')||{}).value||'';
  if(folder)fd.append('collection_keys',folder);
  let impLocal=document.getElementById('addBibImportPdfs');
  fd.append('import_local_pdfs',(impLocal&&!impLocal.checked)?'false':'true');
  let fetchOa=document.getElementById('addBibFetchPdf');
  fd.append('auto_oa_pdf',(fetchOa&&fetchOa.checked)?'true':'false');
  if(m)m.textContent='Importing references...';
  try{
    let r=await fetch('/library/import-bib',{method:'POST',body:fd});
    let x=await r.json();
    if(!r.ok||x.ok===false)throw Error(x.message||x.error||('HTTP '+r.status));
    if(m)m.textContent=x.message||'Imported';
    inp.value='';
    await refreshCounts();await refreshTrees();await refreshNeedsAttention();
    showToast(x.message||'References imported',(x.errors&&x.errors.length)?'warn':'ok');
  }catch(e){if(m)m.textContent='Error: '+e.message;showToast('Import failed: '+e.message,'err')}
}
async function copyCurrentPaperBibtex(){
  if(!selectedKey)return;
  try{
    let x=await api('/item/'+encodeURIComponent(selectedKey)+'/export?format=bibtex');
    let text=x.content||'';
    if(!text)throw Error('Empty BibTeX output');
    try{
      await navigator.clipboard.writeText(text);
      if(typeof msg!=='undefined'&&msg)msg.textContent='';
      showToast('BibTeX copied to clipboard','ok');
    }catch(_){
      window.prompt('Copy BibTeX:',text);
      showToast('BibTeX ready to copy','info');
    }
  }catch(e){showToast('Could not export BibTeX: '+e.message,'err')}
}
async function _downloadLibraryExport(payload,fallbackName){
  let r=await fetch('/library/export',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  if(!r.ok){
    let errText=await r.text();
    try{let j=JSON.parse(errText);throw Error(j.message||j.error||('HTTP '+r.status))}catch(e){throw Error(e.message||('HTTP '+r.status))}
  }
  let disp=r.headers.get('Content-Disposition')||'';
  let m=disp.match(/filename="?([^";]+)"?/i);
  let fname=m?m[1]:(fallbackName||'literature_library.bib');
  let blob=await r.blob();
  let url=URL.createObjectURL(blob);
  let a=document.createElement('a');
  a.href=url;a.download=fname;
  document.body.appendChild(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
  return fname;
}
async function exportSelectedBibtex(){
  let keys=[...librarySelected];
  if(!keys.length){showToast('Select at least one paper first.','warn');return}
  try{
    let fname=await _downloadLibraryExport({format:'bibtex',item_keys:keys},'selected_papers.bib');
    if(typeof msg!=='undefined'&&msg)msg.textContent='';
    showToast(`Exported ${keys.length} paper(s) to ${fname}`,'ok');
  }catch(e){showToast('Export failed: '+e.message,'err')}
}
async function exportLibraryBibtex(){
  try{
    let fname=await _downloadLibraryExport({format:'bibtex'},'literature_library.bib');
    if(typeof msg!=='undefined'&&msg)msg.textContent='';
    showToast(`Exported library to ${fname}`,'ok');
  }catch(e){showToast('Export failed: '+e.message,'err')}
}
async function exportFolderBibtex(key,name){
  try{
    let fname=await _downloadLibraryExport({format:'bibtex',collection_key:key,include_subcollections:true},(name||'folder')+'.bib');
    let rm=document.getElementById('renameMsg');
    if(rm)rm.textContent=`Exported "${name}" to ${fname}`;
    showToast(`Exported "${name}" to ${fname}`,'ok');
  }catch(e){
    let rm=document.getElementById('renameMsg');
    if(rm)rm.textContent='Export failed: '+e.message;
    showToast('Export failed: '+e.message,'err');
  }
}
async function savePaperNotes(){
  if(!selectedKey)return;
  let ni=document.getElementById('paperNotesInput'),nm=document.getElementById('paperNotesMsg');
  let key=selectedKey,notes=ni?ni.value:'';
  if(nm)nm.textContent='Saving…';
  try{
    await api('/item/'+encodeURIComponent(key)+'/notes',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({user_notes:notes})});
    if(libraryItemsMap[key])libraryItemsMap[key].user_notes=notes;
    if(nm)nm.textContent='Saved ✓';
    showToast('Notes saved','ok');
  }catch(e){if(nm)nm.textContent='Save failed: '+e.message;showToast('Save notes failed: '+e.message,'err')}
}

/* Stage 4A: Open on PMC and OpenAlex Citation Snowballing modal. */
function openCurrentPaperPmc(){
  if(window._currentPaperPmcUrl){
    window.open(window._currentPaperPmcUrl,'_blank','noopener,noreferrer');
  }
}
let _citationsState={tab:'references',data:null,itemKey:null};
async function openCitationsModal(){
  if(!selectedKey)return;
  _citationsState={tab:'references',data:null,itemKey:selectedKey};
  let t=document.getElementById('citationsModalTitle');
  if(t)t.textContent='Citations · '+(selectedTitleText||'Paper');
  let rb=document.getElementById('citTabRefs'),cb=document.getElementById('citTabCited');
  if(rb)rb.className='smallbtn';
  if(cb)cb.className='secondary smallbtn';
  openModal('citationsModal');
  await loadCitations();
}
function setCitationsTab(tab){
  _citationsState.tab=(tab==='cited_by')?'cited_by':'references';
  let rb=document.getElementById('citTabRefs'),cb=document.getElementById('citTabCited');
  if(rb)rb.className=(_citationsState.tab==='references'?'smallbtn':'secondary smallbtn');
  if(cb)cb.className=(_citationsState.tab==='cited_by'?'smallbtn':'secondary smallbtn');
  renderCitationsList();
}
async function loadCitations(){
  if(!_citationsState.itemKey)return;
  let sortEl=document.getElementById('citationsSort');
  let sortVal=sortEl?sortEl.value:'citations';
  let mEl=document.getElementById('citationsMsg'),lEl=document.getElementById('citationsList');
  if(mEl)mEl.textContent='Fetching citations from OpenAlex…';
  if(lEl)lEl.innerHTML='';
  try{
    let x=await api('/item/'+encodeURIComponent(_citationsState.itemKey)+'/citations?sort='+encodeURIComponent(sortVal)+'&limit=30');
    _citationsState.data=x;
    if(!x.resolved){
      if(x.skipped_reason==='manuscript'){
        if(mEl)mEl.textContent='Citation lookup skipped for unpublished manuscript / local document.';
        if(lEl)lEl.innerHTML='<div class="muted" style="padding:10px">Add a DOI, PMID, or arXiv ID (or switch Document Type to Published Paper) to look up OpenAlex citations.</div>';
        return;
      }
      if(mEl)mEl.textContent='Could not match this paper in OpenAlex.';
      if(lEl)lEl.innerHTML='<div class="muted" style="padding:10px">Try enriching DOI / metadata first.</div>';
      return;
    }
    let refs=(x.references||[]).length,cited=(x.cited_by||[]).length;
    if(mEl)mEl.textContent=`${refs} reference(s) · ${cited} citing paper(s)`;
    renderCitationsList();
  }catch(e){
    if(mEl)mEl.textContent='Failed to load citations: '+e.message;
    if(lEl)lEl.innerHTML='<div class="err" style="padding:10px">'+esc(e.message)+'</div>';
    showToast('Citations lookup failed: '+e.message,'err');
  }
}
function renderCitationsList(){
  let lEl=document.getElementById('citationsList');if(!lEl)return;
  let data=_citationsState.data;
  if(!data||!data.resolved)return;
  let rows=(_citationsState.tab==='cited_by'?data.cited_by:data.references)||[];
  if(!rows.length){
    lEl.innerHTML=`<div class="muted" style="padding:10px">No ${_citationsState.tab==='cited_by'?'citing papers':'references'} returned.</div>`;
    return;
  }
  lEl.innerHTML=rows.map((r,idx)=>{
    let auth=(r.authors||[]).slice(0,3).join(', ')+((r.authors||[]).length>3?' et al.':'');
    let metaParts=[r.year||'',auth,r.journal||'',(Number(r.cited_by_count||0)>0?`${r.cited_by_count} citations`:'')].filter(Boolean);
    let actHtml=r.in_library
      ?`<span class="inLibBadge" title="Open in Paper View" onclick="closeModal('citationsModal');selectItem('${esc(r.library_key)}')">In Library</span>`
      :`<button type="button" class="secondary smallbtn" onclick="addCitationToInbox(${idx})">+ Add to Inbox</button>`;
    let linkHtml=r.url?`<a href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">Open</a>`:'';
    return `<div class="citationRow"><div class="citationMain"><div class="citationTitle">${esc(r.title||'Untitled')}</div><div class="citationMeta">${esc(metaParts.join(' · '))}${linkHtml?' · '+linkHtml:''}</div></div><div class="citationActions">${actHtml}</div></div>`;
  }).join('');
}
async function addCitationToInbox(idx){
  let data=_citationsState.data;if(!data)return;
  let rows=(_citationsState.tab==='cited_by'?data.cited_by:data.references)||[];
  let r=rows[idx];if(!r)return;
  try{
    let payload={
      title:r.title||'Untitled',
      authors:r.authors||[],
      year:String(r.year||''),
      journal:r.journal||'',
      doi:r.doi||'',
      pmid:r.pmid||'',
      pmcid:r.pmcid||'',
      url:r.url||'',
      abstract:r.abstract||'',
      fetch_metadata:!!(r.doi||r.pmid),
      fetch_pdf:false,
    };
    let x=await api('/library/add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    r.in_library=true;
    r.library_key=x.item_key||'';
    renderCitationsList();
    await refreshCounts();await refreshTrees();await refreshNeedsAttention();
    showToast(x.message||'Added to Inbox','ok');
  }catch(e){
    showToast('Could not add paper: '+e.message,'err');
  }
}
