import base64
import json
import os
import re
import subprocess
import sys
import time
import httpx
import psutil
from openai import OpenAI

from services.config_loader import load_model_config
from utils.event_logger import EventLogger
from utils.logger import get_logger

_log = get_logger("llm_client")


class LLMClient:
    """
    OpenAI-compatible LLM client supporting local-first uncensored backends
    (Magnitude / LM Studio / llama.cpp) and split routing between conversation
    and tool-calling models.
    """

    def __init__(self):
        self.model_config = load_model_config()
        self.logger = EventLogger()
        self._clients = {}

        self.providers = self.model_config.get("providers", {})
        self.routing = self.model_config.get("routing", {})
        self.default_model = self.model_config.get(
            "default_model",
            "hf:mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF/Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf",
        )
        self.low_resource_model = self.model_config.get("low_resource_model")
        self.fallback_model = self.model_config.get("fallback_model", "gemini-3.1-flash-lite")
        self._override_route = None
        self._reasoning_effort_override = None
        self._turn_metrics = {
            "model_init_time_ms": 0.0,
            "ttft_ms": 0.0,
            "generation_time_ms": 0.0,
            "external_llm_calls": 0,
            "local_llm_calls": 0,
            "calls": [],
        }

    def reset_turn_metrics(self):
        self._turn_metrics = {
            "model_init_time_ms": 0.0,
            "ttft_ms": 0.0,
            "generation_time_ms": 0.0,
            "external_llm_calls": 0,
            "local_llm_calls": 0,
            "calls": [],
        }

    def get_turn_metrics(self) -> dict:
        return dict(self._turn_metrics)

    @staticmethod
    def is_external_provider(provider_name: str) -> bool:
        return (provider_name or "").lower() != "magnitude"

    def set_reasoning_effort(self, effort: str | None):
        """Override reasoning_effort (e.g. 'high' or 'none') for local Magnitude models."""
        self._reasoning_effort_override = effort

    def get_reasoning_effort(self) -> str | None:
        if self._reasoning_effort_override is not None:
            return self._reasoning_effort_override
        return self._model_params(self.default_model).get("reasoning_effort")

    def set_active_model(self, provider: str = None, model: str = None):
        """Pin all LLM roles (conversation, tool, factual) to a single provider/model, or clear for Auto."""
        if provider and model:
            self._override_route = (provider, model)
        else:
            self._override_route = None

    def get_active_model(self):
        return self._override_route

    def get_available_models(self) -> list:
        """Return selectable (provider, model) options from model_config.json."""
        options = [
            {"label": "Auto (Split-Brain)", "provider": None, "model": None},
            {"label": "Gemini 3.5 Flash (Unified)", "provider": "gemini", "model": "gemini-3.5-flash"},
            {"label": "Gemini 3.1 Flash Lite (Fast)", "provider": "gemini", "model": "gemini-3.1-flash-lite"},
            {"label": "Gemini 4 Hydrogen (Unified)", "provider": "gemini", "model": "gemini-4-hydrogen"},
            {
                "label": "Huihui Qwen 3.5 9B Abliterated (Magnitude)",
                "provider": "magnitude",
                "model": self.default_model,
            },
            {"label": "GPT-4o Mini (OpenAI)", "provider": "openai", "model": "gpt-4o-mini"},
            {"label": "GPT-4o (OpenAI)", "provider": "openai", "model": "gpt-4o"},
        ]
        seen = {(o["provider"], o["model"]) for o in options}
        for role_cfg in self.routing.values():
            prov = role_cfg.get("provider")
            mod = role_cfg.get("model")
            if prov and mod and (prov, mod) not in seen:
                seen.add((prov, mod))
                options.append({"label": f"{mod} ({prov})", "provider": prov, "model": mod})
        return options

    def _get_client(self, provider_name: str) -> OpenAI:
        if provider_name in self._clients:
            return self._clients[provider_name]

        t0 = time.perf_counter()
        provider = self.providers.get(provider_name, {})
        base_url = provider.get("base_url")
        api_key_env = provider.get("api_key_env", "OPENAI_API_KEY")
        api_key = os.getenv(api_key_env) or provider.get("default_api_key") or "not-needed"

        kwargs = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url

        client = OpenAI(**kwargs)
        self._clients[provider_name] = client
        init_ms = (time.perf_counter() - t0) * 1000.0
        self._turn_metrics["model_init_time_ms"] += init_ms
        return client

    def _get_route(self, tool_mode: bool = False, role: str = None):
        if role is None:
            role = "tool" if tool_mode else "conversation"
        route = self.routing.get(role, {})
        if self._override_route is not None:
            prov, mod = self._override_route
            return (
                prov,
                mod,
                route.get("fallback_provider", "magnitude"),
                route.get("fallback_model", self.fallback_model),
            )
        return (
            route.get("provider", "magnitude"),
            route.get("model", self.default_model),
            route.get("fallback_provider", "magnitude"),
            route.get("fallback_model", self.fallback_model),
        )

    def _model_params(self, model_name: str) -> dict:
        defaults = {"temperature": 0.6, "max_tokens": 600, "top_p": 1.0}
        params = {**defaults, **self.model_config.get("models", {}).get(model_name, {})}
        if self._reasoning_effort_override is not None and (
            model_name.startswith("hf:") or "reasoning_effort" in params
        ):
            params["reasoning_effort"] = self._reasoning_effort_override
        return params

    @staticmethod
    def _get_available_memory_mb() -> tuple[float, float | None]:
        """Return (free_system_ram_mb, free_vram_mb_or_none)."""
        free_ram_mb = psutil.virtual_memory().available / (1024 * 1024)
        free_vram_mb = None
        if "torch" in sys.modules:
            try:
                torch = sys.modules["torch"]
                if torch.cuda.is_available():
                    free_bytes, _ = torch.cuda.mem_get_info()
                    free_vram_mb = free_bytes / (1024 * 1024)
            except Exception:
                pass
        if free_vram_mb is None:
            try:
                out = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                    text=True,
                    timeout=1.5,
                ).strip()
                if out:
                    free_vram_mb = float(out.splitlines()[0].strip())
            except Exception:
                pass
        return free_ram_mb, free_vram_mb

    @staticmethod
    def _is_magnitude_worker_loaded() -> bool:
        """Return True if a Magnitude inference-worker already holds a model in RAM (>= 500 MB)."""
        try:
            for proc in psutil.process_iter(["name", "cmdline", "memory_info"]):
                name = (proc.info.get("name") or "").lower()
                if "magnitude-inference" not in name:
                    continue
                cmdline = " ".join(proc.info.get("cmdline") or []).lower()
                if "inference-worker" in cmdline:
                    rss_mb = (proc.info["memory_info"].rss if proc.info.get("memory_info") else 0) / (1024 * 1024)
                    if rss_mb >= 500:
                        return True
        except Exception:
            pass
        return False

    def _can_fit_magnitude_model(self, model_name: str, free_ram_mb: float, free_vram_mb: float | None) -> bool:
        """Pre-flight check whether free RAM and VRAM can accommodate the requested Magnitude model."""
        if self._is_magnitude_worker_loaded():
            # Worker already holds its model; only block if system RAM is critically exhausted.
            return free_ram_mb >= 1000

        min_ram_mb = 1000
        min_vram_mb = 4800

        if free_ram_mb < min_ram_mb:
            return False
        if free_vram_mb is not None and free_vram_mb < min_vram_mb:
            return False
        return True

    def _resolve_candidates(self, provider: str, model_name: str, fb_provider: str, fb_model: str) -> list[tuple[str, str]]:
        """
        Build an ordered list of (provider, model) candidates with pre-flight
        memory checks so low RAM/VRAM switches to the 9B model or fast-falls back to cloud.
        """
        candidates: list[tuple[str, str]] = []

        if provider == "magnitude":
            from services.magnitude_lifecycle import is_magnitude_running
            if not is_magnitude_running(timeout=0.5):
                _log.warning(
                    "Magnitude server not reachable at 127.0.0.1:10100 -> fast fallback to %s/%s",
                    fb_provider,
                    fb_model,
                )
            else:
                free_ram_mb, free_vram_mb = self._get_available_memory_mb()
                if self._can_fit_magnitude_model(model_name, free_ram_mb, free_vram_mb):
                    candidates.append((provider, model_name))
                    if self.low_resource_model and self.low_resource_model != model_name:
                        if self._can_fit_magnitude_model(self.low_resource_model, free_ram_mb, free_vram_mb):
                            candidates.append(("magnitude", self.low_resource_model))
                elif self.low_resource_model and self.low_resource_model != model_name and self._can_fit_magnitude_model(
                    self.low_resource_model, free_ram_mb, free_vram_mb
                ):
                    vram_str = f"{free_vram_mb:.0f} MB" if free_vram_mb is not None else "N/A"
                    _log.warning(
                        "Low memory (RAM=%.0f MB, VRAM=%s) for %s -> switching to %s",
                        free_ram_mb,
                        vram_str,
                        model_name,
                        self.low_resource_model,
                    )
                    candidates.append(("magnitude", self.low_resource_model))
                else:
                    vram_str = f"{free_vram_mb:.0f} MB" if free_vram_mb is not None else "N/A"
                    _log.warning(
                        "Low memory (RAM=%.0f MB, VRAM=%s) for local Magnitude -> fast fallback to %s/%s",
                        free_ram_mb,
                        vram_str,
                        fb_provider,
                        fb_model,
                    )
        else:
            candidates.append((provider, model_name))

        if (fb_provider, fb_model) not in candidates:
            candidates.append((fb_provider, fb_model))

        return candidates

    def _magnitude_timeout(self) -> httpx.Timeout:
        """Allow 120s for initial cold-load from disk, 45s once worker is warm, 2s connect."""
        read_sec = 45.0 if self._is_magnitude_worker_loaded() else 120.0
        return httpx.Timeout(read_sec, connect=2.0)

    def _record_call_metric(self, provider_name: str, model_name: str, role: str, ttft_ms: float, gen_ms: float):
        is_ext = self.is_external_provider(provider_name)
        if is_ext:
            self._turn_metrics["external_llm_calls"] += 1
        else:
            self._turn_metrics["local_llm_calls"] += 1
        if self._turn_metrics["ttft_ms"] == 0.0 and ttft_ms > 0.0:
            self._turn_metrics["ttft_ms"] = ttft_ms
        self._turn_metrics["generation_time_ms"] += gen_ms
        self._turn_metrics["calls"].append({
            "provider": provider_name,
            "model": model_name,
            "role": role,
            "external": is_ext,
            "ttft_ms": round(ttft_ms, 3),
            "generation_time_ms": round(gen_ms, 3),
        })

    def call_model(self, provider_name: str, model_name: str, messages: list, tools: list = None):
        client = self._get_client(provider_name)
        config = self._model_params(model_name)

        timeout = self._magnitude_timeout() if provider_name == "magnitude" else httpx.Timeout(45.0, connect=5.0)
        kwargs = {
            "model": model_name,
            "messages": messages,
            "temperature": config["temperature"],
            "max_tokens": config["max_tokens"],
            "top_p": config["top_p"],
            "timeout": timeout,
        }
        if config.get("reasoning_effort") is not None:
            kwargs["reasoning_effort"] = config["reasoning_effort"]
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        t0 = time.perf_counter()
        response = client.chat.completions.create(**kwargs)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self._record_call_metric(
            provider_name,
            model_name,
            "tool" if tools else "generation",
            ttft_ms=elapsed_ms,
            gen_ms=elapsed_ms,
        )
        return response.choices[0].message

    @staticmethod
    def _summarize_error(err: Exception) -> str:
        msg = str(err)
        if "memory_shortage" in msg or "Not enough system memory" in msg:
            return "not enough free system RAM for the local Magnitude model"
        if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower():
            return "API quota/rate limit exceeded (429)"
        if "10061" in msg or "Connection refused" in msg or "ConnectError" in msg:
            return "local server is not running"
        if "timed out" in msg.lower() or "timeout" in msg.lower():
            return "request timed out"
        return msg[:140]

    def generate_response_stream(self, messages, user_input="", tool_mode=False, role=None):
        """
        Yields text chunks as they arrive from the LLM so TTS can begin
        speaking the first sentence immediately.
        """
        provider, model_name, fb_provider, fb_model = self._get_route(tool_mode, role=role)
        candidates = self._resolve_candidates(provider, model_name, fb_provider, fb_model)
        print(f"[LLM stream] {role or ('tool' if tool_mode else 'conversation')} -> {candidates[0][0]}/{candidates[0][1]}")

        errors = []
        for prov, mod in candidates:
            try:
                client = self._get_client(prov)
                config = self._model_params(mod)
                timeout = self._magnitude_timeout() if prov == "magnitude" else httpx.Timeout(45.0, connect=5.0)
                stream_kwargs = {
                    "model": mod,
                    "messages": messages,
                    "temperature": config["temperature"],
                    "max_tokens": config["max_tokens"],
                    "top_p": config["top_p"],
                    "timeout": timeout,
                    "stream": True,
                }
                if config.get("reasoning_effort") is not None:
                    stream_kwargs["reasoning_effort"] = config["reasoning_effort"]
                t0 = time.perf_counter()
                stream = client.chat.completions.create(**stream_kwargs)
                yielded_any = False
                ttft_ms = 0.0
                for chunk in stream:
                    delta = chunk.choices[0].delta.content if chunk.choices else None
                    if delta:
                        if not yielded_any:
                            ttft_ms = (time.perf_counter() - t0) * 1000.0
                            yielded_any = True
                        yield delta
                if not yielded_any:
                    raise RuntimeError("Empty stream response from provider")
                gen_ms = (time.perf_counter() - t0) * 1000.0
                self._record_call_metric(
                    prov,
                    mod,
                    role or ("tool" if tool_mode else "conversation"),
                    ttft_ms=ttft_ms,
                    gen_ms=gen_ms,
                )
                return
            except Exception as e:
                errors.append(f"{prov}/{mod}: {self._summarize_error(e)}")
                self.logger.log_event({
                    "interaction_type": "llm_stream_error",
                    "provider": prov,
                    "model": mod,
                    "error": str(e),
                })

        yield "LLM unavailable — " + "; ".join(errors) + "."

    def generate_response(self, messages, user_input="", tool_mode=False, role=None):
        provider, model_name, fb_provider, fb_model = self._get_route(tool_mode, role=role)
        candidates = self._resolve_candidates(provider, model_name, fb_provider, fb_model)
        print(f"[LLM] {role or ('tool' if tool_mode else 'conversation')} -> {candidates[0][0]}/{candidates[0][1]}")

        for idx, (prov, mod) in enumerate(candidates):
            try:
                if idx > 0:
                    self.logger.log_event({
                        "interaction_type": "llm_fallback",
                        "provider": prov,
                        "model": mod,
                    })
                msg = self.call_model(prov, mod, messages)
                return (msg.content or "").strip()
            except Exception as e:
                self.logger.log_event({
                    "interaction_type": "llm_error",
                    "provider": prov,
                    "model": mod,
                    "error": str(e),
                })

        self.logger.log_event({
            "interaction_type": "llm_fatal",
            "error": "All LLM candidates failed",
        })
        return (
            "I couldn't reach the local or fallback LLM backend. "
            "Make sure Magnitude is running (e.g. `magnitude serve`) or configure an API key."
        )

    def analyze_image(self, image_path: str, prompt: str) -> str:
        """
        Sends a local image (e.g. desktop screenshot) to the multimodal factual
        model (Gemini) to describe or answer questions about what's on screen.
        """
        with open(image_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64}"},
                    },
                ],
            }
        ]
        return self.generate_response(messages, user_input=prompt, role="factual")

    def detect_tool_calls(self, messages: list, tools: list):
        """
        Uses the fast tool-routing model to decide whether to invoke one or more
        tools. Returns a list of {"name": str, "arguments": dict}, or [] if
        the input is purely conversational.
        """
        provider, model_name, fb_provider, fb_model = self._get_route(tool_mode=True)
        candidates = self._resolve_candidates(provider, model_name, fb_provider, fb_model)
        print(f"[LLM] tool_router -> {candidates[0][0]}/{candidates[0][1]}")

        for prov, mod in candidates:
            try:
                msg = self.call_model(prov, mod, messages, tools=tools)
                if getattr(msg, "tool_calls", None):
                    parsed = []
                    for tc in msg.tool_calls:
                        args = tc.function.arguments
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                args = {}
                        parsed.append({"name": tc.function.name, "arguments": args or {}})
                    return parsed

                # Fallback: if model returned JSON tool call in text
                content = (msg.content or "").strip()
                if content.startswith("{") or content.startswith("["):
                    match = re.search(r"(\[.*\]|\{.*\})", content, re.DOTALL)
                    if match:
                        data = json.loads(match.group(1))
                        if isinstance(data, dict) and "name" in data:
                            return [{"name": data["name"], "arguments": data.get("arguments", {})}]
                        if isinstance(data, list):
                            return [
                                {"name": item["name"], "arguments": item.get("arguments", {})}
                                for item in data
                                if isinstance(item, dict) and "name" in item
                            ]
                return []
            except Exception as e:
                self.logger.log_event({
                    "interaction_type": "tool_router_error",
                    "provider": prov,
                    "model": mod,
                    "error": str(e),
                })

        return []
