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
    (Ollama / LM Studio / llama.cpp) and split routing between conversation
    and tool-calling models.
    """

    def __init__(self):
        self.model_config = load_model_config()
        self.logger = EventLogger()
        self._clients = {}

        self.providers = self.model_config.get("providers", {})
        self.routing = self.model_config.get("routing", {})
        self.default_model = self.model_config.get("default_model", "huihui_ai/qwen2.5-abliterate:7b")
        self.fallback_model = self.model_config.get("fallback_model", "dolphin-llama3:8b")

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
        return (
            route.get("provider", "ollama"),
            route.get("model", self.default_model),
            route.get("fallback_provider", "ollama"),
            route.get("fallback_model", self.fallback_model),
        )

    def _model_params(self, model_name: str) -> dict:
        defaults = {"temperature": 0.6, "max_tokens": 600, "top_p": 1.0}
        return {**defaults, **self.model_config.get("models", {}).get(model_name, {})}

    def call_model(self, provider_name: str, model_name: str, messages: list, tools: list = None):
        client = self._get_client(provider_name)
        config = self._model_params(model_name)

        kwargs = {
            "model": model_name,
            "messages": messages,
            "temperature": config["temperature"],
            "max_tokens": config["max_tokens"],
            "top_p": config["top_p"],
            "timeout": 45,
        }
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
                stream = client.chat.completions.create(
                    model=mod,
                    messages=messages,
                    temperature=config["temperature"],
                    max_tokens=config["max_tokens"],
                    top_p=config["top_p"],
                    timeout=45,
                    stream=True,
                )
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
                    "Make sure Ollama is running (e.g. `ollama serve`) or configure an API key."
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
