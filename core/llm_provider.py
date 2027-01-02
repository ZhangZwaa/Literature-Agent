from pathlib import Path
import json, os, urllib.request
try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

TASK_ROUTING_SPEC = [
    ("research_card", "Research Card", "online"),
    ("knowledge_ask", "Knowledge Agent", "online"),
    ("comparison", "Paper Comparison", "online"),
    ("roadmap", "Research Roadmap & Gaps", "online"),
    ("project_workbench", "Project Workbench", "online"),
    ("related_papers", "Related Papers", "local"),
    ("watch_planner", "Watch Query Planner", "local"),
    ("watch_screening", "Watch Candidate Screening", "local"),
]
TASK_ROUTING_DEFAULTS = {k: d for k, _, d in TASK_ROUTING_SPEC}


def normalize_task_routing(raw):
    """Return a clean dict covering all 8 tasks with values restricted to online/local."""
    src = raw if isinstance(raw, dict) else {}
    out = {}
    for task_id, _, default_side in TASK_ROUTING_SPEC:
        val = str(src.get(task_id) or default_side).strip().lower()
        out[task_id] = val if val in ("online", "local") else default_side
    return out


DEFAULT = {
    "provider": "gemini",
    "model": "gemini-4-hydrogen",
    "endpoint": "",
    "api_key_env": "GEMINI_API_KEY",
    "timeout_seconds": 90,
}

class _Result:
    def __init__(self, text): self.output_text = str(text or "")

class _Interactions:
    def __init__(self, owner): self.owner = owner
    def create(self, model=None, input=None, **kwargs):
        return _Result(self.owner.generate(str(input or ""), model=model, **kwargs))

class PrimaryLLM:
    """Small provider adapter used by every cloud/full-capability LLM feature.

    Secrets are never stored in llm.json. api_key_env names an environment variable
    in .env (or the process environment). Supported providers:
      - gemini: Google GenAI SDK
      - openai_compatible: /v1/chat/completions API (OpenAI, Groq, compatible gateways, etc.)
      - ollama: local /api/generate
    """
    def __init__(self, path, base_dir=None):
        self.path = Path(path)
        self.base_dir = Path(base_dir or self.path.parent.parent)
        # Load local secrets without ever persisting them in provider settings.
        load_dotenv(self.base_dir / ".env", override=False)
        self.config = self._read()
        self.provider = self.config["provider"]
        self.model = self.config["model"]
        self.interactions = _Interactions(self)  # compatibility with existing call sites

    def _read(self):
        x = dict(DEFAULT)
        saved_routing = None
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    x.update({k: raw[k] for k in DEFAULT if k in raw})
                    if "model" in raw and raw["model"] is not None:
                        x["model"] = str(raw["model"]).strip()
                    if isinstance(raw.get("task_routing"), dict):
                        saved_routing = raw.get("task_routing")
        except Exception:
            pass
        x["provider"] = str(x.get("provider") or "gemini").strip().lower()
        if x["provider"] not in ("gemini", "openai_compatible", "ollama"):
            x["provider"] = "gemini"
        if not self.path.exists():
            x["model"] = str(x.get("model") or DEFAULT["model"]).strip()
        x["endpoint"] = str(x.get("endpoint") or "").strip().rstrip("/")
        x["api_key_env"] = str(x.get("api_key_env") or "").strip()
        x["timeout_seconds"] = max(5, min(600, int(x.get("timeout_seconds") or 90)))
        x["task_routing"] = normalize_task_routing(saved_routing)
        return x

    def public_config(self):
        return dict(self.config, secret_stored=False)

    def save_config(self, data, allow_empty_model=False):
        x = dict(self.config)
        for k in DEFAULT:
            if k in data:
                x[k] = data[k]
        if "task_routing" in data and isinstance(data["task_routing"], dict):
            merged_routing = normalize_task_routing(x.get("task_routing"))
            for task_id, val in data["task_routing"].items():
                if task_id in TASK_ROUTING_DEFAULTS:
                    side = str(val or "").strip().lower()
                    if side in ("online", "local"):
                        merged_routing[task_id] = side
            x["task_routing"] = merged_routing
        else:
            x["task_routing"] = normalize_task_routing(x.get("task_routing"))
        provider = str(x.get("provider") or "").strip().lower()
        if provider not in ("gemini", "openai_compatible", "ollama"):
            raise ValueError("provider must be gemini, openai_compatible, or ollama")
        x["provider"] = provider
        x["model"] = str(x.get("model") if x.get("model") is not None else "").strip()
        if not x["model"] and not allow_empty_model:
            raise ValueError("model is required")
        x["endpoint"] = str(x.get("endpoint") or "").strip().rstrip("/")
        x["api_key_env"] = str(x.get("api_key_env") or "").strip()
        x["timeout_seconds"] = max(5, min(600, int(x.get("timeout_seconds") or 90)))
        # Store only provider metadata. Never write an API key/token to disk here.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(x, ensure_ascii=False, indent=2), encoding="utf-8")
        self.config = x
        self.provider = provider
        self.model = x["model"]
        return self.public_config()

    def _key(self):
        name = self.config.get("api_key_env", "")
        return os.getenv(name, "") if name else ""

    def _json_request(self, url, payload, headers=None, timeout=None):
        data = json.dumps(payload).encode("utf-8")
        h = {"Content-Type": "application/json"}; h.update(headers or {})
        req = urllib.request.Request(url, data=data, method="POST", headers=h)
        with urllib.request.urlopen(req, timeout=timeout or self.config["timeout_seconds"]) as r:
            return json.loads(r.read().decode("utf-8"))

    def generate(self, prompt, model=None, timeout=None, **_):
        provider = self.config["provider"]; model = model or self.config["model"]
        if not model:
            raise RuntimeError("Online LLM model is not configured.")
        timeout = timeout or self.config["timeout_seconds"]
        if provider == "gemini":
            key = self._key()
            if not key: raise RuntimeError(f"Missing API key environment variable: {self.config.get('api_key_env') or 'GEMINI_API_KEY'}")
            from google import genai
            # google-genai expects HTTP timeout in milliseconds.
            client = genai.Client(api_key=key, http_options={"timeout": int(float(timeout) * 1000)})
            try:
                return (client.interactions.create(model=model, input=prompt).output_text or "").strip()
            finally:
                try: client.close()
                except Exception: pass
        if provider == "ollama":
            endpoint = self.config["endpoint"] or "http://127.0.0.1:11434"
            x = self._json_request(endpoint + "/api/generate", {"model": model, "prompt": prompt, "stream": False}, timeout=timeout)
            return str(x.get("response") or "").strip()
        endpoint = self.config["endpoint"] or "https://api.openai.com"
        if endpoint.endswith("/v1"): endpoint = endpoint[:-3]
        key = self._key()
        headers = {"Authorization": "Bearer " + key} if key else {}
        x = self._json_request(endpoint + "/v1/chat/completions", {"model": model, "messages": [{"role": "user", "content": prompt}]}, headers, timeout)
        return str(x["choices"][0]["message"]["content"] or "").strip()

    def health(self, probe=False):
        try:
            if not self.config.get("model"):
                return {"ok": False, "disabled": True, "provider": self.provider, "model": "", "error": "Online LLM disabled"}
            if self.config["provider"] != "ollama" and self.config.get("api_key_env") and not self._key():
                return {"ok": False, "provider": self.provider, "model": self.model, "error": "Missing environment variable " + self.config["api_key_env"]}
            if not probe:
                return {"ok": True, "provider": self.provider, "model": self.model, "configured": True}
            text = self.generate("Return exactly: OK", timeout=min(30, self.config["timeout_seconds"]))
            return {"ok": bool(text), "provider": self.provider, "model": self.model, "probe_response": text[:120]}
        except Exception as e:
            return {"ok": False, "provider": self.provider, "model": self.model, "error": f"{type(e).__name__}: {e}"}


class _RouterInteractions:
    def __init__(self, owner):
        self.owner = owner

    def create(self, model=None, input=None, **kwargs):
        text, _, _ = self.owner.generate_heavy(str(input or ""), model=model, **kwargs)
        return _Result(text)


class LLMRouter:
    """Unified router across Online (PrimaryLLM) and Local (LocalLLM) configurations.

    Supports persisted per-task routing (left=online, right=local) without losing saved
    preferences when one side is temporarily unavailable, and silently fails over to the
    other configured side at runtime.
    """

    EMPTY_MODELS_ERROR = "Configure at least one model: Online LLM or Local LLM."

    def __init__(self, primary_path, local_path, base_dir=None):
        from .local_llm import LocalLLM

        self.primary_path = Path(primary_path)
        self.local_path = Path(local_path)
        self.base_dir = Path(base_dir or self.primary_path.parent.parent)
        self.primary = PrimaryLLM(self.primary_path, self.base_dir)
        self.local = LocalLLM(self.local_path)
        self.interactions = _RouterInteractions(self)

    def is_online_configured(self):
        return bool(str(self.primary.config.get("model") or "").strip())

    def is_local_configured(self):
        return bool(self.local.config.get("enabled") and str(self.local.config.get("model") or "").strip())

    def get_task_routing(self):
        return normalize_task_routing(self.primary.config.get("task_routing"))

    def effective_task_routing(self, online_ok=None, local_ok=None):
        o_ok = self.is_online_configured() if online_ok is None else bool(online_ok)
        l_ok = self.is_local_configured() if local_ok is None else bool(local_ok)
        saved = self.get_task_routing()
        if o_ok and not l_ok:
            return {k: "online" for k in TASK_ROUTING_DEFAULTS}
        if l_ok and not o_ok:
            return {k: "local" for k in TASK_ROUTING_DEFAULTS}
        return saved

    def routing_mode(self, online_ok=None, local_ok=None):
        o_ok = self.is_online_configured() if online_ok is None else bool(online_ok)
        l_ok = self.is_local_configured() if local_ok is None else bool(local_ok)
        if o_ok and l_ok:
            eff = self.effective_task_routing(o_ok, l_ok)
            return "hybrid" if eff == TASK_ROUTING_DEFAULTS else "custom"
        if o_ok:
            return "online_only"
        if l_ok:
            return "local_only"
        return "unconfigured"

    def _side_info(self, side):
        if side == "online" and self.is_online_configured():
            return {"route": "online", "provider": self.primary.provider, "model": self.primary.model}
        if side == "local" and self.is_local_configured():
            return {
                "route": "local",
                "provider": str(self.local.config.get("provider") or "ollama"),
                "model": str(self.local.config.get("model") or ""),
            }
        return {"route": "none", "provider": "", "model": ""}

    def active_heavy_info(self):
        side = self.effective_task_routing().get("research_card", "online")
        info = self._side_info(side)
        if info["route"] != "none":
            return info
        return self._side_info("online") if self.is_online_configured() else self._side_info("local")

    def active_light_info(self):
        side = self.effective_task_routing().get("watch_planner", "local")
        info = self._side_info(side)
        if info["route"] != "none":
            return info
        return self._side_info("local") if self.is_local_configured() else self._side_info("online")

    @classmethod
    def validate_models(cls, online_model, local_enabled, local_model):
        has_online = bool(str(online_model or "").strip())
        has_local = bool(local_enabled) and bool(str(local_model or "").strip())
        if not has_online and not has_local:
            raise ValueError(cls.EMPTY_MODELS_ERROR)

    def save_models(self, online_data=None, local_data=None, task_routing=None):
        o = dict(online_data or {})
        l = dict(local_data or {})
        online_model = str(o.get("model", self.primary.config.get("model", "")) or "").strip()
        local_model = str(l.get("model", self.local.config.get("model", "")) or "").strip()
        if not local_model:
            local_enabled = False
        elif "enabled" in l:
            local_enabled = bool(l["enabled"])
        else:
            local_enabled = True
        self.validate_models(online_model, local_enabled, local_model)

        o["model"] = online_model
        l["model"] = local_model
        l["enabled"] = local_enabled
        # Preserve persisted user routing preferences even when one side is temporarily empty/disabled.
        if isinstance(task_routing, dict):
            o["task_routing"] = task_routing
        elif isinstance(o.get("task_routing"), dict):
            pass
        else:
            o.pop("task_routing", None)

        self.primary.save_config(o, allow_empty_model=True)
        self.local.save_config(l)
        return self.public_state()

    def public_state(self):
        online_status = self.primary.health(False)
        local_status = self.local.health(False)
        return {
            "online": self.primary.public_config(),
            "online_status": online_status,
            "local": self.local.public_config(),
            "local_status": local_status,
            "task_specs": [{"id": k, "label": lbl, "default": d} for k, lbl, d in TASK_ROUTING_SPEC],
            "task_routing": self.get_task_routing(),
            "effective_routing": self.effective_task_routing(),
            "routing_mode": self.routing_mode(),
            "active_heavy": self.active_heavy_info(),
            "active_light": self.active_light_info(),
        }

    def generate_for_task(self, task_id, prompt, expect_json=False, model=None, timeout=None):
        """Route a task to its configured side, silently failing over to the other side if available."""
        preferred = self.get_task_routing().get(task_id, TASK_ROUTING_DEFAULTS.get(task_id, "online"))
        other = "local" if preferred == "online" else "online"
        candidates = []
        for side in (preferred, other):
            if side == "online" and self.is_online_configured():
                candidates.append("online")
            elif side == "local" and self.is_local_configured():
                candidates.append("local")
        if not candidates:
            raise RuntimeError(self.EMPTY_MODELS_ERROR)

        last_exc = None
        for side in candidates:
            try:
                if side == "online":
                    target_model = model or self.primary.model
                    return self.primary.generate(prompt, model=target_model, timeout=timeout), "online", target_model
                local_model = str(self.local.config.get("model") or "")
                if expect_json:
                    return self.local.generate_json(prompt), "local", local_model
                return self.local.generate_text(prompt, timeout=timeout), "local", local_model
            except Exception as exc:
                last_exc = exc
                continue
        raise last_exc if last_exc is not None else RuntimeError(self.EMPTY_MODELS_ERROR)

    def generate_heavy(self, prompt, model=None, timeout=None, **_):
        return self.generate_for_task("research_card", prompt, expect_json=False, model=model, timeout=timeout)

    def generate_light_json(self, prompt, allow_fallback=True):
        if allow_fallback:
            return self.generate_for_task("watch_planner", prompt, expect_json=True)
        preferred = self.get_task_routing().get("watch_planner", "local")
        if preferred == "local" and self.is_local_configured():
            return self.local.generate_json(prompt), "local", str(self.local.config.get("model") or "")
        if preferred == "online" and self.is_online_configured():
            return self.primary.generate(prompt), "online", self.primary.model
        if self.is_online_configured():
            return self.primary.generate(prompt), "online", self.primary.model
        if self.is_local_configured():
            return self.local.generate_json(prompt), "local", str(self.local.config.get("model") or "")
        raise RuntimeError(self.EMPTY_MODELS_ERROR)

