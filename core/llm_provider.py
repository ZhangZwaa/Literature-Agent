from pathlib import Path
import json, os, urllib.request
try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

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
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    x.update({k: raw[k] for k in DEFAULT if k in raw})
                    if "model" in raw and raw["model"] is not None:
                        x["model"] = str(raw["model"]).strip()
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
        return x

    def public_config(self):
        return dict(self.config, secret_stored=False)

    def save_config(self, data, allow_empty_model=False):
        x = dict(self.config)
        for k in DEFAULT:
            if k in data:
                x[k] = data[k]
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

    Routing rules:
      - Online configured + Local empty -> route all heavy and light tasks to Online LLM.
      - Local configured + Online empty -> route all heavy and light tasks to Local LLM.
      - Both configured -> heavy tasks use Online LLM; light tasks use Local LLM first.
      - Both empty -> rejected on validation/save.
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

    def routing_mode(self):
        online = self.is_online_configured()
        local = self.is_local_configured()
        if online and local:
            return "hybrid"
        if online:
            return "online_only"
        if local:
            return "local_only"
        return "unconfigured"

    def active_heavy_info(self):
        if self.is_online_configured():
            return {"route": "online", "provider": self.primary.provider, "model": self.primary.model}
        if self.is_local_configured():
            return {
                "route": "local",
                "provider": str(self.local.config.get("provider") or "ollama"),
                "model": str(self.local.config.get("model") or ""),
            }
        return {"route": "none", "provider": "", "model": ""}

    def active_light_info(self):
        if self.is_local_configured() and self.local.config.get("use_for_watch_compile", True):
            return {
                "route": "local",
                "provider": str(self.local.config.get("provider") or "ollama"),
                "model": str(self.local.config.get("model") or ""),
            }
        if self.is_online_configured():
            return {"route": "online", "provider": self.primary.provider, "model": self.primary.model}
        if self.is_local_configured():
            return {
                "route": "local",
                "provider": str(self.local.config.get("provider") or "ollama"),
                "model": str(self.local.config.get("model") or ""),
            }
        return {"route": "none", "provider": "", "model": ""}

    @classmethod
    def validate_models(cls, online_model, local_enabled, local_model):
        has_online = bool(str(online_model or "").strip())
        has_local = bool(local_enabled) and bool(str(local_model or "").strip())
        if not has_online and not has_local:
            raise ValueError(cls.EMPTY_MODELS_ERROR)

    def save_models(self, online_data=None, local_data=None):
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

        self.primary.save_config(o, allow_empty_model=True)
        self.local.save_config(l)
        return self.public_state()

    def public_state(self):
        return {
            "online": self.primary.public_config(),
            "online_status": self.primary.health(False),
            "local": self.local.public_config(),
            "local_status": self.local.health(False),
            "routing_mode": self.routing_mode(),
            "active_heavy": self.active_heavy_info(),
            "active_light": self.active_light_info(),
        }

    def generate_heavy(self, prompt, model=None, timeout=None, **_):
        if self.is_online_configured():
            target_model = model or self.primary.model
            return self.primary.generate(prompt, model=target_model, timeout=timeout), "online", target_model
        if self.is_local_configured():
            local_model = str(self.local.config.get("model") or "")
            return self.local.generate_text(prompt, timeout=timeout), "local", local_model
        raise RuntimeError(self.EMPTY_MODELS_ERROR)

    def generate_light_json(self, prompt, allow_fallback=True):
        if self.is_local_configured() and self.local.config.get("use_for_watch_compile", True):
            try:
                return self.local.generate_json(prompt), "local", str(self.local.config.get("model") or "")
            except Exception:
                if allow_fallback and self.local.config.get("fallback_to_primary", True) and self.is_online_configured():
                    return self.primary.generate(prompt), "primary", self.primary.model
                raise
        if self.is_online_configured():
            return self.primary.generate(prompt), "primary", self.primary.model
        if self.is_local_configured():
            return self.local.generate_json(prompt), "local", str(self.local.config.get("model") or "")
        raise RuntimeError(self.EMPTY_MODELS_ERROR)

