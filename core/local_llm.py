from pathlib import Path
import json, math, urllib.error, urllib.request, urllib.parse

DEFAULT={"enabled":False,"provider":"ollama","endpoint":"http://127.0.0.1:11434","model":"","embedding_model":"","use_for_watch_compile":True,"fallback_to_primary":True,"timeout_seconds":45,"num_ctx":16384}
ALLOWED_SOURCES={"pubmed","europe_pmc","arxiv","biorxiv","medrxiv"}
ALLOWED_FREQ={"daily","weekly","biweekly","monthly"}

def _clamp_num_ctx(val):
    try:
        n=int(val) if val not in (None,"") else 16384
    except (TypeError,ValueError):
        n=16384
    return max(2048,min(131072,n))

def normalize_ollama_model_name(name, provider='ollama'):
    """Canonicalize Ollama model names so e.g. 'bge-m3' and 'bge-m3:latest' match."""
    s = str(name or '').strip()
    if not s:
        return ''
    if str(provider or 'ollama').strip().lower() == 'ollama':
        if s.lower().endswith(':latest'):
            return s[:-7].strip()
    return s


def _l2_normalize(vec):
    vals=[float(v) for v in (vec or [])]
    norm=math.sqrt(sum(v*v for v in vals))
    if norm<=0.0:
        return vals
    return [v/norm for v in vals]

class LocalLLM:
    def __init__(self,path): self.path=Path(path); self.config=self._read()
    def _read(self):
        x=dict(DEFAULT)
        try:
            if self.path.exists(): x.update(json.loads(self.path.read_text(encoding="utf-8")))
        except Exception: pass
        x['embedding_model']=str(x.get('embedding_model') or '').strip()
        x['num_ctx']=_clamp_num_ctx(x.get('num_ctx'))
        return x
    def public_config(self): return dict(self.config)
    def save_config(self,data):
        x=dict(self.config); x.update({k:data[k] for k in DEFAULT if k in data})
        if x['provider'] not in ('ollama','openai_compatible'): raise ValueError('provider must be ollama or openai_compatible')
        x['endpoint']=str(x.get('endpoint') or '').rstrip('/'); x['model']=str(x.get('model') or '').strip(); x['embedding_model']=str(x.get('embedding_model') or '').strip(); x['timeout_seconds']=max(5,min(180,int(x.get('timeout_seconds') or 45)))
        x['num_ctx']=_clamp_num_ctx(x.get('num_ctx'))
        if not x['model']:
            x['enabled']=False
        elif 'enabled' not in data:
            x['enabled']=True
        self.path.parent.mkdir(parents=True,exist_ok=True); self.path.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8'); self.config=x; return x
    def health(self, ignore_enabled=False, probe_generate=False):
        if not ignore_enabled and not self.config.get('enabled'):
            return {'ok':False,'disabled':True,'model':self.config.get('model','')}
        try:
            if self.config['provider']=='ollama':
                data=self._request('/api/tags',None,'GET'); names=[m.get('name','') for m in data.get('models',[])]; model=self.config.get('model','')
                if not model:
                    return {'ok':False,'reachable':True,'model':'','available_models':names,'error':'No local model configured'}
                if model not in names:
                    return {'ok':False,'reachable':True,'model':model,'available_models':names,'error':'Configured model not found'}
                out={'ok':True,'reachable':True,'model':model,'available_models':names,'error':''}
                if probe_generate:
                    x=self._request('/api/generate',{'model':model,'prompt':'Return exactly: OK','stream':False,'options':{'temperature':0,'num_predict':8}})
                    out['probe_response']=str(x.get('response') or '').strip()[:120]
                return out
            return {'ok':True,'model':self.config.get('model',''),'note':'OpenAI-compatible endpoint is validated on first request'}
        except Exception as e:return {'ok':False,'model':self.config.get('model',''),'error':f'{type(e).__name__}: {e}'}
    def list_models(self, endpoint=None, provider=None, timeout=10):
        """Query available local model IDs from Ollama or an OpenAI-compatible endpoint."""
        prov = str(provider if provider is not None else self.config.get('provider') or 'ollama').strip().lower()
        ep = str(endpoint if endpoint is not None else self.config.get('endpoint') or 'http://127.0.0.1:11434').strip().rstrip('/')
        if not ep:
            return {'ok': False, 'provider': prov, 'endpoint': ep, 'models': [], 'error': 'Endpoint URL is required'}
        try:
            if prov == 'ollama':
                req = urllib.request.Request(ep + '/api/tags', method='GET', headers={'Accept': 'application/json'})
                with urllib.request.urlopen(req, timeout=max(3, int(timeout or 10))) as r:
                    data = json.loads(r.read().decode('utf-8', 'replace'))
                names = sorted({str(m.get('name') or '').strip() for m in (data.get('models') or []) if str(m.get('name') or '').strip()})
                return {'ok': True, 'provider': prov, 'endpoint': ep, 'models': names, 'error': ''}
            if prov == 'openai_compatible':
                url = ep + ('/models' if ep.endswith('/v1') else '/v1/models')
                req = urllib.request.Request(url, method='GET', headers={'Accept': 'application/json'})
                with urllib.request.urlopen(req, timeout=max(3, int(timeout or 10))) as r:
                    data = json.loads(r.read().decode('utf-8', 'replace'))
                names = sorted({str(m.get('id') or '').strip() for m in (data.get('data') or []) if str(m.get('id') or '').strip()})
                return {'ok': True, 'provider': prov, 'endpoint': ep, 'models': names, 'error': ''}
            return {'ok': False, 'provider': prov, 'endpoint': ep, 'models': [], 'error': f'Unsupported provider: {prov}'}
        except Exception as e:
            return {'ok': False, 'provider': prov, 'endpoint': ep, 'models': [], 'error': f'{type(e).__name__}: {e}'}

    def _request(self,path,payload=None,method='POST',timeout=None):
        url=self.config['endpoint']+path; data=None if payload is None else json.dumps(payload).encode('utf-8'); req=urllib.request.Request(url,data=data,method=method,headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=timeout or self.config['timeout_seconds']) as r:return json.loads(r.read().decode('utf-8'))
    def generate_text(self,prompt,timeout=None):
        model=self.config.get('model','')
        if not model: raise ValueError('Local model is not configured')
        if self.config['provider']=='ollama':
            num_ctx=_clamp_num_ctx(self.config.get('num_ctx'))
            x=self._request('/api/generate',{'model':model,'prompt':prompt,'stream':False,'options':{'num_ctx':num_ctx}},timeout=timeout); return str(x.get('response') or '').strip()
        x=self._request('/v1/chat/completions',{'model':model,'messages':[{'role':'user','content':prompt}]},timeout=timeout); return str(x['choices'][0]['message']['content']).strip()
    def generate_json(self,prompt):
        model=self.config.get('model','')
        if not model: raise ValueError('Local model is not configured')
        if self.config['provider']=='ollama':
            num_ctx=_clamp_num_ctx(self.config.get('num_ctx'))
            x=self._request('/api/generate',{'model':model,'prompt':prompt,'stream':False,'format':'json','options':{'temperature':0,'num_ctx':num_ctx}}); return str(x.get('response') or '').strip()
        x=self._request('/v1/chat/completions',{'model':model,'temperature':0,'response_format':{'type':'json_object'},'messages':[{'role':'user','content':prompt}]}); return str(x['choices'][0]['message']['content']).strip()
    def embed_text(self,text,model=None,timeout=None):
        emb_model=str(model or self.config.get('embedding_model') or '').strip()
        if not emb_model:
            raise ValueError('Local embedding model is not configured')
        payload_text=str(text or '')[:12000]
        req_timeout=timeout or 30
        if self.config['provider']=='ollama':
            candidates=[emb_model]
            if ':' not in emb_model:
                candidates.append(emb_model+':latest')
            elif emb_model.lower().endswith(':latest'):
                base_name=emb_model[:-7].strip()
                if base_name and base_name not in candidates:
                    candidates.append(base_name)
            last_exc=None
            for cand_model in candidates:
                saw_404=False
                for path, payload in (
                    ('/api/embed', {'model': cand_model, 'input': payload_text}),
                    ('/api/embeddings', {'model': cand_model, 'prompt': payload_text}),
                ):
                    try:
                        data=self._request(path, payload, timeout=req_timeout)
                        embs=data.get('embeddings')
                        if isinstance(embs,list) and embs and isinstance(embs[0],list) and embs[0]:
                            return _l2_normalize(embs[0])
                        emb=data.get('embedding')
                        if isinstance(emb,list) and emb:
                            return _l2_normalize(emb)
                        last_exc=RuntimeError(f'Ollama {path} returned an empty embedding vector for model {cand_model}')
                    except urllib.error.HTTPError as exc:
                        last_exc=exc
                        if exc.code==404:
                            saw_404=True
                        elif exc.code==400:
                            # Context-length or bad request error; surface directly for caller truncation retry.
                            raise
                    except Exception as exc:
                        last_exc=exc
                if not saw_404 and last_exc is not None:
                    break
            raise RuntimeError(f'Ollama embedding failed for {emb_model}: {last_exc}') from last_exc
        ep=str(self.config.get('endpoint') or '').rstrip('/')
        path='/embeddings' if ep.endswith('/v1') else '/v1/embeddings'
        data=self._request(path,{'model':emb_model,'input':payload_text},timeout=req_timeout)
        rows=data.get('data') or []
        emb=rows[0].get('embedding') if rows and isinstance(rows[0],dict) else None
        if not (isinstance(emb,list) and emb):
            raise RuntimeError('Embedding endpoint returned an empty vector')
        return _l2_normalize(emb)

def validate_watch_proposal(p,current,profile):
    if not isinstance(p,dict): raise ValueError('proposal must be a JSON object')
    out={}
    watch=p.get('watch')
    if watch is not None:
        if not isinstance(watch,dict): raise ValueError('watch must be an object')
        clean={}
        for cat in ('research','methods','review'):
            if cat not in watch: continue
            v=watch[cat]
            if not isinstance(v,dict): raise ValueError(f'watch.{cat} must be an object')
            q=dict(v)
            if 'frequency' in q and q['frequency'] not in ALLOWED_FREQ: raise ValueError(f'invalid frequency for {cat}')
            if 'threshold' in q: q['threshold']=max(0,min(100,int(q['threshold'])))
            if 'max_candidates' in q: q['max_candidates']=max(1,min(100,int(q['max_candidates'])))
            if 'sources' in q:
                if not isinstance(q['sources'],list): raise ValueError('sources must be a list')
                q['sources']=[str(s) for s in q['sources'] if str(s) in ALLOWED_SOURCES]
            if 'query' in q: q['query']=str(q['query'])[:2000]
            clean[cat]=q
        out['watch']=clean
    if 'limits' in p:
        v=p['limits'] if isinstance(p['limits'],dict) else {}; out['limits']={}
        if 'max_source_requests_per_day' in v: out['limits']['max_source_requests_per_day']=max(1,min(500,int(v['max_source_requests_per_day'])))
        if 'max_llm_screenings_per_day' in v: out['limits']['max_llm_screenings_per_day']=max(1,min(100,int(v['max_llm_screenings_per_day'])))
    if 'inbox_retention_days' in p: out['inbox_retention_days']=max(0,min(3650,int(p['inbox_retention_days'])))
    if 'profile' in p and isinstance(p['profile'],dict): out['profile']={k:str(v)[:5000] for k,v in p['profile'].items()}
    if not out: raise ValueError('proposal contains no supported configuration changes')
    return out
