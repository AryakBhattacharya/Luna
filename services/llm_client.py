import base64
import json
import os
import re
from openai import OpenAI

from services.config_loader import load_model_config
from utils.event_logger import EventLogger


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
            "hf:mradermacher/Huihui-Qwen3.5-35B-A3B-abliterated-GGUF/Huihui-Qwen3.5-35B-A3B-abliterated.Q4_K_M.gguf",
        )
        self.fallback_model = self.model_config.get("fallback_model", "gemini-3.8-flash")
        self._override_route = None
        self._reasoning_effort_override = None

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
            {"label": "Gemini 3.8 Flash (Unified)", "provider": "gemini", "model": "gemini-3.8-flash"},
            {"label": "Gemini 4 Hydrogen (Unified)", "provider": "gemini", "model": "gemini-4-hydrogen"},
            {
                "label": "Huihui Qwen 3.5 35B-A3B Abliterated (Magnitude)",
                "provider": "magnitude",
                "model": "hf:mradermacher/Huihui-Qwen3.5-35B-A3B-abliterated-GGUF/Huihui-Qwen3.5-35B-A3B-abliterated.Q4_K_M.gguf",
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

        provider = self.providers.get(provider_name, {})
        base_url = provider.get("base_url")
        api_key_env = provider.get("api_key_env", "OPENAI_API_KEY")
        api_key = os.getenv(api_key_env) or provider.get("default_api_key") or "not-needed"

        kwargs = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url

        client = OpenAI(**kwargs)
        self._clients[provider_name] = client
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

    def call_model(self, provider_name: str, model_name: str, messages: list, tools: list = None):
        client = self._get_client(provider_name)
        config = self._model_params(model_name)

        kwargs = {
            "model": model_name,
            "messages": messages,
            "temperature": config["temperature"],
            "max_tokens": config["max_tokens"],
            "top_p": config["top_p"],
            "timeout": 120 if provider_name == "magnitude" else 45,
        }
        if config.get("reasoning_effort") is not None:
            kwargs["reasoning_effort"] = config["reasoning_effort"]
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        response = client.chat.completions.create(**kwargs)
        return response.choices[0].message

    def generate_response_stream(self, messages, user_input="", tool_mode=False, role=None):
        """
        Yields text chunks as they arrive from the LLM so TTS can begin
        speaking the first sentence immediately.
        """
        provider, model_name, fb_provider, fb_model = self._get_route(tool_mode, role=role)
        print(f"[LLM stream] {role or ('tool' if tool_mode else 'conversation')} -> {provider}/{model_name}")

        for prov, mod in [(provider, model_name), (fb_provider, fb_model)]:
            try:
                client = self._get_client(prov)
                config = self._model_params(mod)
                stream_kwargs = {
                    "model": mod,
                    "messages": messages,
                    "temperature": config["temperature"],
                    "max_tokens": config["max_tokens"],
                    "top_p": config["top_p"],
                    "timeout": 120 if prov == "magnitude" else 45,
                    "stream": True,
                }
                if config.get("reasoning_effort") is not None:
                    stream_kwargs["reasoning_effort"] = config["reasoning_effort"]
                stream = client.chat.completions.create(**stream_kwargs)
                for chunk in stream:
                    delta = chunk.choices[0].delta.content if chunk.choices else None
                    if delta:
                        yield delta
                return
            except Exception as e:
                self.logger.log_event({
                    "interaction_type": "llm_stream_error",
                    "provider": prov,
                    "model": mod,
                    "error": str(e),
                })

        yield "I couldn't reach the local or fallback LLM backend."

    def generate_response(self, messages, user_input="", tool_mode=False, role=None):
        provider, model_name, fb_provider, fb_model = self._get_route(tool_mode, role=role)
        print(f"[LLM] {role or ('tool' if tool_mode else 'conversation')} -> {provider}/{model_name}")

        try:
            msg = self.call_model(provider, model_name, messages)
            return (msg.content or "").strip()
        except Exception as e:
            self.logger.log_event({
                "interaction_type": "llm_error",
                "provider": provider,
                "model": model_name,
                "error": str(e),
            })

            try:
                self.logger.log_event({
                    "interaction_type": "llm_fallback",
                    "provider": fb_provider,
                    "model": fb_model,
                })
                msg = self.call_model(fb_provider, fb_model, messages)
                return (msg.content or "").strip()
            except Exception as e2:
                self.logger.log_event({
                    "interaction_type": "llm_fatal",
                    "error": str(e2),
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
        print(f"[LLM] tool_router -> {provider}/{model_name}")

        for prov, mod in [(provider, model_name), (fb_provider, fb_model)]:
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
