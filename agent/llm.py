"""Local LLM client (Ollama on localhost). No cloud API is called and no data leaves the machine.

- Structured output: the JSON schema is passed as Ollama's `format`, so decoding is grammar-constrained
  and the reply always parses against the schema (the plan validator still checks it).
- Deterministic decoding: temperature 0, fixed seed.
- Hardware-aware options from `agent.hardware`: threads = physical cores, GPU layers left to Ollama in
  auto mode (it fits as many as VRAM allows), num_gpu = 0 when CPU is forced.
- The model stays loaded between calls (keep_alive) so repeated questions skip the load step.
Configuration: config/llm.yaml, overridable with VATOPP_LLM_MODEL, VATOPP_OLLAMA_HOST, VATOPP_LLM_DEVICE,
VATOPP_DISABLE_LLM=1. Without a reachable server the agent uses its deterministic planner and text.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from functools import lru_cache

import yaml
from dotenv import load_dotenv

from agent.hardware import probe, recommend
from analytics.config import CONFIG_DIR, ROOT

load_dotenv(ROOT / ".env")


class LLMUnavailable(RuntimeError):
    pass


class LLMRefusal(RuntimeError):
    pass


class LLMBadOutput(RuntimeError):
    pass


@lru_cache(maxsize=1)
def llm_config() -> dict:
    cfg = yaml.safe_load((CONFIG_DIR / "llm.yaml").read_text(encoding="utf-8"))
    cfg["model"] = os.getenv("VATOPP_LLM_MODEL") or cfg["model"]
    cfg["host"] = (os.getenv("VATOPP_OLLAMA_HOST") or cfg["host"]).rstrip("/")
    cfg["device"] = os.getenv("VATOPP_LLM_DEVICE") or cfg["device"]
    return cfg


@dataclass
class LLMUsage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    load_ms: float = 0.0
    tokens_per_second: list[float] = field(default_factory=list)
    models: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _http(method: str, url: str, payload: dict | None = None, timeout: float = 60.0) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class LLMClient:
    def __init__(self, model: str | None = None, host: str | None = None, device: str | None = None):
        cfg = llm_config()
        self.cfg = cfg
        self.model = model or cfg["model"]
        self.host = (host or cfg["host"]).rstrip("/")
        self.device_pref = device or cfg["device"]
        self.recommendation = recommend(probe(), self.model, self.device_pref, cfg["num_ctx"])
        self.usage = LLMUsage()
        self._checked_at = -1e9
        self._available = False

    def reset_usage(self) -> None:
        self.usage = LLMUsage()

    # ---- availability -------------------------------------------------
    def installed_models(self) -> list[str]:
        try:
            tags = _http("GET", f"{self.host}/api/tags", timeout=1.5)
        except (urllib.error.URLError, OSError, ValueError):
            return []
        return [m.get("name", "") for m in tags.get("models", [])]

    def _has_model(self, names: list[str]) -> bool:
        return any(n == self.model or n == f"{self.model}:latest" for n in names)

    @property
    def available(self) -> bool:
        if os.getenv("VATOPP_DISABLE_LLM") == "1":
            return False
        if time.monotonic() - self._checked_at > 30:
            self._available = self._has_model(self.installed_models())
            self._checked_at = time.monotonic()
        return self._available

    def status(self) -> dict:
        names = self.installed_models()
        loaded = {}
        try:
            for m in _http("GET", f"{self.host}/api/ps", timeout=1.5).get("models", []):
                if m.get("name", "").startswith(self.model):
                    size, vram = m.get("size", 0) or 0, m.get("size_vram", 0) or 0
                    loaded = {"size_gb": round(size / 1024**3, 2), "vram_gb": round(vram / 1024**3, 2),
                              "gpu_share_pct": round(100 * vram / size) if size else 0}
        except (urllib.error.URLError, OSError, ValueError):
            pass
        return {"server_up": bool(names) or self._ping(), "host": self.host, "model": self.model,
                "model_installed": self._has_model(names), "loaded": loaded,
                "recommendation": self.recommendation.as_dict(), "hardware": probe().as_dict(),
                "disabled": os.getenv("VATOPP_DISABLE_LLM") == "1"}

    def _ping(self) -> bool:
        try:
            _http("GET", f"{self.host}/api/version", timeout=1.5)
            return True
        except (urllib.error.URLError, OSError, ValueError):
            return False

    # ---- inference ----------------------------------------------------
    def _options(self) -> dict:
        rec = self.recommendation
        opts = {"temperature": 0, "seed": 42, "num_ctx": rec.num_ctx, "num_thread": rec.num_thread,
                "num_batch": rec.num_batch, "num_predict": self.cfg["max_output_tokens"]}
        if rec.device == "cpu":
            opts["num_gpu"] = 0  # keep every layer on the CPU
        return opts

    def warmup(self) -> None:
        """Load the model into memory ahead of the first question."""
        try:
            _http("POST", f"{self.host}/api/generate",
                  {"model": self.model, "keep_alive": self.cfg["keep_alive"], "options": self._options()},
                  timeout=self.cfg["timeout_seconds"])
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise LLMUnavailable(f"Cannot load {self.model}: {exc}") from exc

    def structured(self, system: str, user: str, schema: dict, effort: str = "low",
                   max_tokens: int | None = None) -> dict:
        del effort
        if not self.available:
            raise LLMUnavailable(f"Ollama at {self.host} is not reachable or model {self.model} is not pulled.")
        payload = {"model": self.model, "stream": False, "format": schema, "keep_alive": self.cfg["keep_alive"],
                   "options": {**self._options(), "num_predict": max_tokens or self.cfg["max_output_tokens"]},
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        t0 = time.perf_counter()
        try:
            resp = _http("POST", f"{self.host}/api/chat", payload, timeout=self.cfg["timeout_seconds"])
        except urllib.error.HTTPError as exc:
            raise LLMUnavailable(f"Ollama HTTP {exc.code}: {exc.read().decode(errors='ignore')[:200]}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise LLMUnavailable(f"Ollama request failed: {exc}") from exc
        finally:
            self.usage.latency_ms += (time.perf_counter() - t0) * 1000
        self.usage.calls += 1
        self.usage.input_tokens += resp.get("prompt_eval_count", 0) or 0
        self.usage.output_tokens += resp.get("eval_count", 0) or 0
        self.usage.load_ms += (resp.get("load_duration", 0) or 0) / 1e6
        if resp.get("eval_duration"):
            self.usage.tokens_per_second.append(round(resp["eval_count"] / (resp["eval_duration"] / 1e9), 1))
        self.usage.models.append(resp.get("model", self.model))
        if resp.get("done_reason") == "length":
            raise LLMBadOutput("Output truncated at num_predict.")
        text = (resp.get("message") or {}).get("content", "")
        try:
            out = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMBadOutput(f"Invalid JSON: {exc}") from exc
        if not isinstance(out, dict):
            raise LLMBadOutput("Expected a JSON object.")
        return out
