"""Provider-agnostic free-tier multi-provider adapters with strict $0.00 spend guard."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
import json
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple
import urllib.error
import urllib.request


class ProviderAdapterError(Exception):
    """Base exception for free provider adapter failures."""


class SpendGuardViolationError(ProviderAdapterError):
    """Raised when any configuration, request, or response violates the $0.00 spend limit."""


class BillingVerificationError(ProviderAdapterError):
    """Raised when zero-cost / payment-method-absent eligibility cannot be verified."""


class MissingCredentialsError(ProviderAdapterError):
    """Raised when a required environment variable credential is missing or empty."""


class ProviderNotFoundError(ProviderAdapterError):
    """Raised when a requested provider is not registered."""


class ProviderRequestError(ProviderAdapterError):
    """Raised when an HTTP/transport or payload parsing error occurs."""

    def __init__(
        self,
        message: str,
        *,
        provider_name: str = "",
        status_code: Optional[int] = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider_name = provider_name
        self.status_code = status_code
        self.retryable = retryable


class ProviderType(str, Enum):
    """Supported free-tier provider backends."""

    GROQ = "groq"
    CEREBRAS = "cerebras"
    OPENROUTER = "openrouter"
    GEMINI = "gemini"
    OLLAMA = "ollama"


@dataclass(frozen=True)
class ProviderConfig:
    """Configuration for a free-tier provider adapter."""

    name: str
    provider_type: ProviderType
    base_url: str
    default_model: str
    api_key_env_var: Optional[str] = None
    timeout_seconds: float = 30.0
    max_spend_usd: float = 0.0
    extra_headers: Dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("ProviderConfig.name must be non-empty.")
        if not self.base_url or not self.base_url.strip():
            raise ValueError("ProviderConfig.base_url must be non-empty.")
        if not self.default_model or not self.default_model.strip():
            raise ValueError("ProviderConfig.default_model must be non-empty.")
        if self.timeout_seconds <= 0:
            raise ValueError("ProviderConfig.timeout_seconds must be positive.")
        if self.max_spend_usd != 0.0:
            raise SpendGuardViolationError(
                f"Provider '{self.name}' violates $0.00 spend guard: max_spend_usd={self.max_spend_usd}"
            )
        if self.provider_type == ProviderType.OPENROUTER and not self.default_model.endswith(":free"):
            raise SpendGuardViolationError(
                f"OpenRouter default_model '{self.default_model}' must end with ':free'."
            )


@dataclass(frozen=True)
class ChatMessage:
    """Normalized chat message."""

    role: str
    content: str

    def __post_init__(self) -> None:
        if self.role not in {"system", "user", "assistant"}:
            raise ValueError(f"Unsupported chat role: {self.role!r}")

    def to_dict(self) -> Dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass
class AdapterRequest:
    """Provider-agnostic chat completion request."""

    messages: List[ChatMessage]
    model: Optional[str] = None
    temperature: float = 0.2
    max_tokens: Optional[int] = None
    estimated_cost_usd: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AdapterResponse:
    """Normalized chat completion response."""

    provider_name: str
    model: str
    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    raw_response: Dict[str, Any] = field(default_factory=dict)


class ZeroSpendGuard:
    """Enforces the strict $0.00 spend policy across configs, requests, and responses."""

    @staticmethod
    def validate_request(config: ProviderConfig, request: AdapterRequest) -> str:
        if config.max_spend_usd != 0.0:
            raise SpendGuardViolationError(
                f"Provider '{config.name}' max_spend_usd must be 0.00, got {config.max_spend_usd}."
            )
        if request.estimated_cost_usd != 0.0:
            raise SpendGuardViolationError(
                f"Request estimated_cost_usd must be 0.00, got {request.estimated_cost_usd}."
            )
        model = (request.model or config.default_model).strip()
        if not model:
            raise ValueError("Resolved model name must be non-empty.")
        if config.provider_type == ProviderType.OPENROUTER and not model.endswith(":free"):
            raise SpendGuardViolationError(
                f"OpenRouter model '{model}' is not a ':free' tier model."
            )
        return model

    @staticmethod
    def validate_response_cost(raw_response: Dict[str, Any]) -> float:
        candidates: List[Any] = [raw_response.get("cost")]
        usage = raw_response.get("usage")
        if isinstance(usage, dict):
            candidates.append(usage.get("cost"))
        for value in candidates:
            if value is not None:
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    continue
                if numeric > 0.0:
                    raise SpendGuardViolationError(
                        f"Provider reported non-zero cost: {numeric:.6f} USD."
                    )
        return 0.0


HttpTransport = Callable[[str, Dict[str, str], bytes, float], Tuple[int, Dict[str, Any]]]


def urllib_transport(
    url: str,
    headers: Dict[str, str],
    body: bytes,
    timeout_seconds: float,
) -> Tuple[int, Dict[str, Any]]:
    """Default HTTP JSON POST transport using Python standard library urllib."""
    req = urllib.request.Request(url=url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            status = int(getattr(resp, "status", 200))
            raw_text = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        retryable = exc.code in {429, 500, 502, 503, 504}
        raise ProviderRequestError(
            f"HTTP error {exc.code} from {url}: {exc.reason}",
            status_code=exc.code,
            retryable=retryable,
        ) from exc
    except urllib.error.URLError as exc:
        raise ProviderRequestError(
            f"Network error reaching {url}: {exc.reason}",
            status_code=None,
            retryable=True,
        ) from exc
    except UnicodeDecodeError as exc:
        raise ProviderRequestError(
            f"Invalid UTF-8 response from {url}: {exc}",
            retryable=False,
        ) from exc

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ProviderRequestError(
            f"Invalid JSON response from {url}: {exc}",
            status_code=status,
            retryable=False,
        ) from exc

    if not isinstance(parsed, dict):
        raise ProviderRequestError(
            f"Expected JSON object from {url}, got {type(parsed).__name__}.",
            status_code=status,
            retryable=False,
        )
    return status, parsed


class FreeProviderAdapter(ABC):
    """Abstract base class for provider-agnostic free-tier adapters."""

    def __init__(
        self,
        config: ProviderConfig,
        transport: Optional[HttpTransport] = None,
        environ: Optional[Mapping[str, str]] = None,
        credential_lookup: Optional[Callable[[str], Optional[str]]] = None,
    ) -> None:
        self.config = config
        self._transport: HttpTransport = transport or urllib_transport
        self._environ = environ
        self._credential_lookup = credential_lookup

    def get_api_key(self) -> Optional[str]:
        """Fetch API key from injected lookup, environment, or HKCU\\Environment without hardcoded secrets."""
        env_var = self.config.api_key_env_var
        if env_var is None:
            return None
        if self._credential_lookup is not None:
            looked = (self._credential_lookup(self.config.name) or "").strip()
            if looked:
                return looked
        env = self._environ if self._environ is not None else os.environ
        value = env.get(env_var, "").strip()
        if not value and self._environ is None and os.name == "nt":
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                    reg_val, _ = winreg.QueryValueEx(key, env_var)
                    value = str(reg_val).strip()
            except OSError:
                value = ""
        if not value:
            raise MissingCredentialsError(
                f"Missing required credential in environment variable '{env_var}' for provider '{self.config.name}'."
            )
        return value

    @abstractmethod
    def build_endpoint_url(self) -> str:
        """Return full completion endpoint URL."""

    @abstractmethod
    def build_headers(self) -> Dict[str, str]:
        """Return HTTP headers including auth when required."""

    @abstractmethod
    def build_payload(self, request: AdapterRequest, model: str) -> Dict[str, Any]:
        """Return provider-specific JSON request payload."""

    @abstractmethod
    def parse_response(
        self,
        raw: Dict[str, Any],
        model: str,
        latency_ms: float,
    ) -> AdapterResponse:
        """Normalize provider JSON response into AdapterResponse."""

    def health_check(self) -> bool:
        """Verify spend guard compliance and credential availability without making paid calls."""
        if self.config.max_spend_usd != 0.0:
            return False
        try:
            self.get_api_key()
        except MissingCredentialsError:
            return False
        return True

    def invoke(self, request: AdapterRequest) -> AdapterResponse:
        """Validate spend guard, dispatch request, and return normalized response."""
        if not request.messages:
            raise ValueError("AdapterRequest.messages must contain at least one message.")
        model = ZeroSpendGuard.validate_request(self.config, request)
        url = self.build_endpoint_url()
        headers = self.build_headers()
        payload = self.build_payload(request, model)
        body = json.dumps(payload).encode("utf-8")

        start = time.monotonic()
        try:
            _status, raw = self._transport(url, headers, body, self.config.timeout_seconds)
        except ProviderRequestError as exc:
            if not exc.provider_name:
                raise ProviderRequestError(
                    str(exc),
                    provider_name=self.config.name,
                    status_code=exc.status_code,
                    retryable=exc.retryable,
                ) from exc
            raise
        latency_ms = (time.monotonic() - start) * 1000.0

        ZeroSpendGuard.validate_response_cost(raw)
        return self.parse_response(raw, model, latency_ms)


class OpenAICompatibleFreeAdapter(FreeProviderAdapter):
    """Base adapter for OpenAI-compatible free-tier endpoints."""

    def build_endpoint_url(self) -> str:
        return f"{self.config.base_url.rstrip('/')}/chat/completions"

    def build_headers(self) -> Dict[str, str]:
        api_key = self.get_api_key()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "MILO-Council-Client/1.0",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        headers.update(self.config.extra_headers)
        return headers

    def build_payload(self, request: AdapterRequest, model: str) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model,
            "messages": [m.to_dict() for m in request.messages],
            "temperature": request.temperature,
        }
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if isinstance(request.metadata, dict):
            if request.metadata.get("response_format"):
                payload["response_format"] = request.metadata["response_format"]
            if request.metadata.get("reasoning_effort"):
                payload["reasoning_effort"] = request.metadata["reasoning_effort"]
        return payload

    def parse_response(
        self,
        raw: Dict[str, Any],
        model: str,
        latency_ms: float,
    ) -> AdapterResponse:
        choices = raw.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ProviderRequestError(
                f"Provider '{self.config.name}' returned no choices.",
                provider_name=self.config.name,
                retryable=False,
            )
        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise ProviderRequestError(
                f"Provider '{self.config.name}' returned malformed message content.",
                provider_name=self.config.name,
                retryable=False,
            )

        usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
        prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage.get("completion_tokens", 0) or 0)
        total_tokens = int(usage.get("total_tokens", prompt_tokens + completion_tokens) or 0)
        resolved_model = str(raw.get("model") or model)
        return AdapterResponse(
            provider_name=self.config.name,
            model=resolved_model,
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=0.0,
            latency_ms=latency_ms,
            raw_response=raw,
        )


class GroqFreeAdapter(OpenAICompatibleFreeAdapter):
    """Groq free-tier adapter with account-specific model discovery & strict allowlist."""

    FREE_TIER_LIMITS: Dict[str, int] = {
        "rpm": 30,
        "tpm": 8000,
        "rpd": 1000,
        "tpd": 200000,
    }
    CONSERVATIVE_CEILINGS: Dict[str, int] = {
        "rpm": 24,
        "tpm": 6400,
        "rpd": 800,
        "tpd": 160000,
    }
    ALLOWED_MODELS: Tuple[str, ...] = (
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "qwen/qwen3.8-27b",
    )
    ENTERPRISE_ONLY_MODELS: Tuple[str, ...] = ("llama-3.3-70b-versatile",)

    @classmethod
    def default_config(
        cls,
        name: str = "groq",
        default_model: str = "openai/gpt-oss-120b",
        api_key_env_var: str = "GROQ_API_KEY",
    ) -> ProviderConfig:
        return ProviderConfig(
            name=name,
            provider_type=ProviderType.GROQ,
            base_url="https://api.groq.com/openai/v1",
            default_model=default_model,
            api_key_env_var=api_key_env_var,
            timeout_seconds=20.0,
        )

    def validate_model_allowlist(self, model: str) -> str:
        """Fail closed if model is enterprise-only or outside the free-tier allowlist."""
        cleaned = model.strip()
        if cleaned in self.ENTERPRISE_ONLY_MODELS or cleaned not in self.ALLOWED_MODELS:
            raise SpendGuardViolationError(
                f"Groq model '{cleaned}' is not in the approved free-tier allowlist {self.ALLOWED_MODELS}."
            )
        return cleaned

    def invoke(self, request: AdapterRequest) -> AdapterResponse:
        target = (request.model or self.config.default_model).strip()
        self.validate_model_allowlist(target)
        return super().invoke(request)

    def discover_available_models(
        self,
        get_transport: Optional[Callable[[str, Dict[str, str], float], Tuple[int, Dict[str, Any]]]] = None,
    ) -> List[str]:
        """Discover models actually enabled on the configured Groq account."""
        headers = self.build_headers()
        url = f"{self.config.base_url.rstrip('/')}/models"
        if get_transport is not None:
            _status, raw = get_transport(url, headers, self.config.timeout_seconds)
        else:
            req = urllib.request.Request(url=url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        data = raw.get("data") if isinstance(raw, dict) else []
        models = [
            str(item.get("id"))
            for item in data
            if isinstance(item, dict) and item.get("id")
        ]
        return models

    def select_free_tier_model(
        self,
        discovered_models: Optional[List[str]] = None,
        preferred_order: Tuple[str, ...] = (
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
            "qwen/qwen3.8-27b",
        ),
    ) -> str:
        """Select the best account-available allowlisted free-tier model."""
        available = [
            m
            for m in (discovered_models or [])
            if m in self.ALLOWED_MODELS and m not in self.ENTERPRISE_ONLY_MODELS
        ]
        for candidate in preferred_order:
            if candidate in available:
                return candidate
        if available:
            return available[0]
        return self.validate_model_allowlist(self.config.default_model)


class CerebrasFreeAdapter(OpenAICompatibleFreeAdapter):
    """Cerebras free-tier adapter."""

    @classmethod
    def default_config(
        cls,
        name: str = "cerebras",
        default_model: str = "llama-3.3-70b",
        api_key_env_var: str = "CEREBRAS_API_KEY",
    ) -> ProviderConfig:
        return ProviderConfig(
            name=name,
            provider_type=ProviderType.CEREBRAS,
            base_url="https://api.cerebras.ai/v1",
            default_model=default_model,
            api_key_env_var=api_key_env_var,
        )


class OpenRouterFreeAdapter(OpenAICompatibleFreeAdapter):
    """OpenRouter ':free' tier adapter."""

    @classmethod
    def default_config(
        cls,
        name: str = "openrouter",
        default_model: str = "meta-llama/llama-3.3-70b-instruct:free",
        api_key_env_var: str = "OPENROUTER_API_KEY",
    ) -> ProviderConfig:
        return ProviderConfig(
            name=name,
            provider_type=ProviderType.OPENROUTER,
            base_url="https://openrouter.ai/api/v1",
            default_model=default_model,
            api_key_env_var=api_key_env_var,
        )


class GeminiFreeAdapter(FreeProviderAdapter):
    """Google Gemini API free-tier adapter ($0.00 spend guard, public/non-sensitive routes only)."""

    ALLOWED_FREE_MODELS: Tuple[str, ...] = (
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
    )

    @classmethod
    def default_config(
        cls,
        name: str = "gemini_api",
        default_model: str = "gemini-2.5-flash",
        api_key_env_var: str = "GEMINI_API_KEY",
    ) -> ProviderConfig:
        return ProviderConfig(
            name=name,
            provider_type=ProviderType.GEMINI,
            base_url="https://generativelanguage.googleapis.com/v1beta",
            default_model=default_model,
            api_key_env_var=api_key_env_var,
            timeout_seconds=25.0,
        )

    def _validate_free_model(self, model: str) -> str:
        cleaned = model.strip()
        if cleaned not in self.ALLOWED_FREE_MODELS:
            raise SpendGuardViolationError(
                f"Gemini model '{cleaned}' is not in the approved free-tier allowlist {self.ALLOWED_FREE_MODELS}."
            )
        return cleaned

    def invoke(self, request: AdapterRequest) -> AdapterResponse:
        target = (request.model or self.config.default_model).strip()
        self._validate_free_model(target)
        self._last_requested_model = target
        return super().invoke(request)

    def build_endpoint_url(self) -> str:
        model = getattr(self, "_last_requested_model", None) or self.config.default_model
        return f"{self.config.base_url.rstrip('/')}/models/{model}:generateContent"

    def build_headers(self) -> Dict[str, str]:
        api_key = self.get_api_key()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "MILO-Council-Client/1.0",
        }
        if api_key:
            headers["x-goog-api-key"] = api_key
        headers.update(self.config.extra_headers)
        return headers

    def build_payload(self, request: AdapterRequest, model: str) -> Dict[str, Any]:
        system_parts = [m.content for m in request.messages if m.role == "system"]
        contents = [
            {
                "role": "model" if m.role == "assistant" else "user",
                "parts": [{"text": m.content}],
            }
            for m in request.messages
            if m.role != "system"
        ]
        gen_cfg: Dict[str, Any] = {"temperature": request.temperature}
        if request.max_tokens is not None:
            gen_cfg["maxOutputTokens"] = request.max_tokens
        payload: Dict[str, Any] = {"contents": contents, "generationConfig": gen_cfg}
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        return payload

    def parse_response(
        self,
        raw: Dict[str, Any],
        model: str,
        latency_ms: float,
    ) -> AdapterResponse:
        candidates = raw.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise ProviderRequestError(
                f"Provider '{self.config.name}' returned no candidates.",
                provider_name=self.config.name,
                retryable=False,
            )
        content_obj = (candidates[0] or {}).get("content") if isinstance(candidates[0], dict) else None
        parts = content_obj.get("parts") if isinstance(content_obj, dict) else None
        text_chunks = [
            str(p.get("text"))
            for p in (parts or [])
            if isinstance(p, dict) and isinstance(p.get("text"), str)
        ]
        if not text_chunks:
            raise ProviderRequestError(
                f"Provider '{self.config.name}' returned empty candidate content.",
                provider_name=self.config.name,
                retryable=False,
            )
        usage = raw.get("usageMetadata") if isinstance(raw.get("usageMetadata"), dict) else {}
        prompt_tokens = int(usage.get("promptTokenCount", 0) or 0)
        completion_tokens = int(usage.get("candidatesTokenCount", 0) or 0)
        total_tokens = int(usage.get("totalTokenCount", prompt_tokens + completion_tokens) or 0)
        return AdapterResponse(
            provider_name=self.config.name,
            model=str(raw.get("modelVersion") or model),
            content="".join(text_chunks),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=0.0,
            latency_ms=latency_ms,
            raw_response=raw,
        )


class OllamaLocalAdapter(FreeProviderAdapter):
    """Local Ollama adapter (no API key required, $0.00 local compute)."""

    @classmethod
    def default_config(
        cls,
        name: str = "ollama",
        default_model: str = "llama3.2",
        base_url: str = "http://localhost:11434",
    ) -> ProviderConfig:
        return ProviderConfig(
            name=name,
            provider_type=ProviderType.OLLAMA,
            base_url=base_url,
            default_model=default_model,
            api_key_env_var=None,
        )

    def build_endpoint_url(self) -> str:
        return f"{self.config.base_url.rstrip('/')}/api/chat"

    def build_headers(self) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "MILO-Council-Client/1.0",
        }
        headers.update(self.config.extra_headers)
        return headers

    def build_payload(self, request: AdapterRequest, model: str) -> Dict[str, Any]:
        options: Dict[str, Any] = {"temperature": request.temperature}
        if request.max_tokens is not None:
            options["num_predict"] = request.max_tokens
        return {
            "model": model,
            "messages": [m.to_dict() for m in request.messages],
            "stream": False,
            "options": options,
        }

    def parse_response(
        self,
        raw: Dict[str, Any],
        model: str,
        latency_ms: float,
    ) -> AdapterResponse:
        message = raw.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise ProviderRequestError(
                f"Provider '{self.config.name}' returned malformed Ollama message content.",
                provider_name=self.config.name,
                retryable=False,
            )
        prompt_tokens = int(raw.get("prompt_eval_count", 0) or 0)
        completion_tokens = int(raw.get("eval_count", 0) or 0)
        total_tokens = prompt_tokens + completion_tokens
        resolved_model = str(raw.get("model") or model)
        return AdapterResponse(
            provider_name=self.config.name,
            model=resolved_model,
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=0.0,
            latency_ms=latency_ms,
            raw_response=raw,
        )


class FreeProviderRegistry:
    """Registry and fallback router for free-tier provider adapters."""

    def __init__(self) -> None:
        self._adapters: Dict[str, FreeProviderAdapter] = {}
        self._order: List[str] = []

    def register(self, adapter: FreeProviderAdapter, priority: Optional[int] = None) -> None:
        name = adapter.config.name
        if adapter.config.max_spend_usd != 0.0:
            raise SpendGuardViolationError(
                f"Cannot register '{name}' with non-zero spend limit."
            )
        self._adapters[name] = adapter
        if name in self._order:
            self._order.remove(name)
        if priority is None or priority >= len(self._order):
            self._order.append(name)
        elif priority <= 0:
            self._order.insert(0, name)
        else:
            self._order.insert(priority, name)

    def unregister(self, name: str) -> None:
        if name not in self._adapters:
            raise ProviderNotFoundError(f"Provider '{name}' is not registered.")
        del self._adapters[name]
        self._order.remove(name)

    def get(self, name: str) -> FreeProviderAdapter:
        if name not in self._adapters:
            raise ProviderNotFoundError(f"Provider '{name}' is not registered.")
        return self._adapters[name]

    def list_providers(self) -> List[str]:
        return list(self._order)

    @classmethod
    def create_default_registry(
        cls,
        transport: Optional[HttpTransport] = None,
        environ: Optional[Mapping[str, str]] = None,
        credential_lookup: Optional[Callable[[str], Optional[str]]] = None,
    ) -> FreeProviderRegistry:
        registry = cls()
        registry.register(OllamaLocalAdapter(OllamaLocalAdapter.default_config(), transport=transport, environ=environ))
        registry.register(
            GeminiFreeAdapter(
                GeminiFreeAdapter.default_config(),
                transport=transport,
                environ=environ,
                credential_lookup=credential_lookup,
            )
        )
        registry.register(
            OpenRouterFreeAdapter(
                OpenRouterFreeAdapter.default_config(),
                transport=transport,
                environ=environ,
                credential_lookup=credential_lookup,
            )
        )
        registry.register(
            CerebrasFreeAdapter(
                CerebrasFreeAdapter.default_config(),
                transport=transport,
                environ=environ,
                credential_lookup=credential_lookup,
            )
        )
        registry.register(
            GroqFreeAdapter(
                GroqFreeAdapter.default_config(),
                transport=transport,
                environ=environ,
                credential_lookup=credential_lookup,
            )
        )
        return registry

    def invoke_with_fallback(
        self,
        request: AdapterRequest,
        preferred_providers: Optional[List[str]] = None,
    ) -> AdapterResponse:
        targets = preferred_providers if preferred_providers is not None else list(self._order)
        if not targets:
            raise ProviderNotFoundError("No providers available in registry.")

        errors: List[str] = []
        for name in targets:
            adapter = self.get(name)
            try:
                return adapter.invoke(request)
            except SpendGuardViolationError:
                raise
            except (MissingCredentialsError, ProviderRequestError) as exc:
                errors.append(f"{name}: {exc}")

        raise ProviderAdapterError(
            "All free-tier providers failed: " + "; ".join(errors)
        )


@dataclass(frozen=True)
class SanitizedRequestReceipt:
    """Credential-free structured receipt for an independent review attempt."""

    provider_name: str
    model: str
    status: str
    http_status: Optional[int]
    latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float
    error_message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider_name": self.provider_name,
            "model": self.model,
            "status": self.status,
            "http_status": self.http_status,
            "latency_ms": round(self.latency_ms, 2),
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": self.cost_usd,
            "error_message": self.error_message,
        }


@dataclass
class ReviewQuotaState:
    """Concurrency-safe, persistent organization-level free-tier quota tracker."""

    rpm_used: int = 0
    tpm_used: int = 0
    rpd_used: int = 0
    tpd_used: int = 0
    rpm_limit: int = 24
    tpm_limit: int = 6400
    rpd_limit: int = 800
    tpd_limit: int = 160000
    mission_requests_used: int = 0
    mission_tokens_used: int = 0
    max_mission_requests: int = 5
    max_mission_tokens: int = 20000
    headroom_ratio: float = 0.20
    provider_remaining_requests: Optional[int] = None
    provider_remaining_tokens: Optional[int] = None
    rpm_window_started_at: float = 0.0
    rpd_window_started_at: float = 0.0
    provider_limit_reset_at: float = 0.0
    reset_mission_daily: bool = False
    state_path: Optional[Path] = None
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        now_ts = time.time()
        loaded = False
        file_mtime = now_ts
        if self.state_path is not None and self.state_path.exists():
            try:
                file_mtime = float(self.state_path.stat().st_mtime)
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                loaded = isinstance(raw, dict)
                for key in (
                    "rpm_used",
                    "tpm_used",
                    "rpd_used",
                    "tpd_used",
                    "mission_requests_used",
                    "mission_tokens_used",
                ):
                    if key in raw:
                        setattr(self, key, int(raw[key]))
                for opt_key in ("provider_remaining_requests", "provider_remaining_tokens"):
                    if raw.get(opt_key) is not None:
                        setattr(self, opt_key, int(raw[opt_key]))
                for ts_key in ("rpm_window_started_at", "rpd_window_started_at", "provider_limit_reset_at"):
                    if raw.get(ts_key) is not None:
                        setattr(self, ts_key, float(raw[ts_key]))
            except (OSError, ValueError, TypeError):
                pass
        if loaded:
            if self.rpm_window_started_at <= 0.0:
                self.rpm_window_started_at = file_mtime
            if self.rpd_window_started_at <= 0.0:
                self.rpd_window_started_at = file_mtime
            if (
                (self.provider_remaining_requests is not None or self.provider_remaining_tokens is not None)
                and self.provider_limit_reset_at <= 0.0
            ):
                self.provider_limit_reset_at = file_mtime + 180.0
            with self._lock:
                if self._refresh_windows_locked(now=now_ts):
                    self._persist_locked()
        else:
            if self.rpm_window_started_at <= 0.0:
                self.rpm_window_started_at = now_ts
            if self.rpd_window_started_at <= 0.0:
                self.rpd_window_started_at = now_ts

    def _refresh_windows_locked(self, now: Optional[float] = None) -> bool:
        """Reset expired 1-minute, 24-hour, and transient header cooldown windows."""
        ts = time.time() if now is None else float(now)
        changed = False
        if self.rpm_window_started_at <= 0.0:
            self.rpm_window_started_at = ts
        elif (ts - self.rpm_window_started_at) >= 60.0:
            if self.rpm_used or self.tpm_used:
                changed = True
            self.rpm_used = 0
            self.tpm_used = 0
            self.rpm_window_started_at = ts

        if self.rpd_window_started_at <= 0.0:
            self.rpd_window_started_at = ts
        elif (ts - self.rpd_window_started_at) >= 86400.0:
            if self.rpd_used or self.tpd_used or (self.reset_mission_daily and (self.mission_requests_used or self.mission_tokens_used)):
                changed = True
            self.rpd_used = 0
            self.tpd_used = 0
            if self.reset_mission_daily:
                self.mission_requests_used = 0
                self.mission_tokens_used = 0
            self.rpd_window_started_at = ts

        if (self.provider_remaining_requests is not None or self.provider_remaining_tokens is not None) and (
            self.provider_limit_reset_at > 0.0 and ts >= self.provider_limit_reset_at
        ):
            self.provider_remaining_requests = None
            self.provider_remaining_tokens = None
            self.provider_limit_reset_at = 0.0
            changed = True
        return changed

    def _persist_locked(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "rpm_used": self.rpm_used,
            "tpm_used": self.tpm_used,
            "rpd_used": self.rpd_used,
            "tpd_used": self.tpd_used,
            "mission_requests_used": self.mission_requests_used,
            "mission_tokens_used": self.mission_tokens_used,
            "provider_remaining_requests": self.provider_remaining_requests,
            "provider_remaining_tokens": self.provider_remaining_tokens,
            "rpm_window_started_at": self.rpm_window_started_at,
            "rpd_window_started_at": self.rpd_window_started_at,
            "provider_limit_reset_at": self.provider_limit_reset_at,
        }
        fd, tmp_name = tempfile.mkstemp(dir=str(self.state_path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            os.replace(tmp_name, self.state_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    def can_consume(self, estimated_tokens: int) -> bool:
        with self._lock:
            if self._refresh_windows_locked():
                self._persist_locked()
            return self._can_consume_locked(estimated_tokens)

    def _can_consume_locked(self, estimated_tokens: int) -> bool:
        if (self.mission_requests_used + 1) > self.max_mission_requests:
            return False
        if (self.mission_tokens_used + estimated_tokens) > self.max_mission_tokens:
            return False
        if (self.rpm_used + 1) > self.rpm_limit or (self.rpd_used + 1) > self.rpd_limit:
            return False
        if (self.tpm_used + estimated_tokens) > self.tpm_limit or (self.tpd_used + estimated_tokens) > self.tpd_limit:
            return False
        if self.provider_remaining_requests is not None and self.provider_remaining_requests <= 1:
            return False
        if self.provider_remaining_tokens is not None and self.provider_remaining_tokens < estimated_tokens:
            return False
        return True

    def reserve(self, estimated_tokens: int) -> bool:
        """Atomically reserve request + estimated token capacity before dispatch."""
        with self._lock:
            windows_changed = self._refresh_windows_locked()
            if not self._can_consume_locked(estimated_tokens):
                if windows_changed:
                    self._persist_locked()
                return False
            self.rpm_used += 1
            self.rpd_used += 1
            self.mission_requests_used += 1
            self.tpm_used += max(0, estimated_tokens)
            self.tpd_used += max(0, estimated_tokens)
            self.mission_tokens_used += max(0, estimated_tokens)
            self._persist_locked()
            return True

    def reconcile(self, estimated_tokens: int, actual_tokens: int, headers: Optional[Mapping[str, str]] = None) -> None:
        """Reconcile reserved estimate against actual usage & provider rate-limit headers."""
        delta = max(0, actual_tokens) - max(0, estimated_tokens)
        with self._lock:
            self._refresh_windows_locked()
            self.tpm_used = max(0, self.tpm_used + delta)
            self.tpd_used = max(0, self.tpd_used + delta)
            self.mission_tokens_used = max(0, self.mission_tokens_used + delta)
            if headers:
                lower = {k.lower(): v for k, v in headers.items()}
                reset_sec = 180.0
                for rk in ("retry-after", "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens"):
                    if rk in lower:
                        try:
                            reset_sec = max(15.0, min(3600.0, float(lower[rk])))
                            break
                        except ValueError:
                            pass
                if "x-ratelimit-remaining-requests" in lower:
                    try:
                        self.provider_remaining_requests = int(lower["x-ratelimit-remaining-requests"])
                        self.provider_limit_reset_at = time.time() + reset_sec
                    except ValueError:
                        pass
                if "x-ratelimit-remaining-tokens" in lower:
                    try:
                        self.provider_remaining_tokens = int(lower["x-ratelimit-remaining-tokens"])
                        self.provider_limit_reset_at = time.time() + reset_sec
                    except ValueError:
                        pass
            self._persist_locked()

    def record(self, total_tokens: int) -> None:
        with self._lock:
            self._refresh_windows_locked()
            self.rpm_used += 1
            self.rpd_used += 1
            self.mission_requests_used += 1
            self.tpm_used += max(0, total_tokens)
            self.tpd_used += max(0, total_tokens)
            self.mission_tokens_used += max(0, total_tokens)
            self._persist_locked()


class QuotaAwareIndependentReviewer:
    """Runs $0.00 quota-aware cross-provider review on non-sensitive/synthetic payloads."""

    SENSITIVE_MARKERS: Tuple[str, ...] = (
        "GROQ_API_KEY",
        "gsk_",
        "ghp_",
        "BEGIN PRIVATE KEY",
        "password=",
        "secret=",
        "Authorization:",
        "E:\\MILO\\",
    )
    ALLOWED_VERDICTS: Tuple[str, ...] = ("PASS", "REVISE", "REJECT", "ESCALATE")

    def __init__(
        self,
        adapter: FreeProviderAdapter,
        quota_state: Optional[ReviewQuotaState] = None,
        *,
        billing_verified: bool = False,
        policy_path: Optional[Path] = None,
        max_retries: int = 1,
    ) -> None:
        if adapter.config.max_spend_usd != 0.0:
            raise SpendGuardViolationError("Independent reviewer requires max_spend_usd == 0.0.")
        self.adapter = adapter
        self.quota_state = quota_state or ReviewQuotaState()
        self.billing_verified = billing_verified
        self.billing_block_reason = ""
        if not self.billing_verified and policy_path is not None and policy_path.exists():
            self.billing_verified, self.billing_block_reason = self._evaluate_policy_eligibility(policy_path)
        elif not self.billing_verified:
            self.billing_block_reason = "Zero-cost eligibility evidence not provided."
        self.max_retries = max(0, max_retries)
        self.receipts: List[SanitizedRequestReceipt] = []

    @staticmethod
    def _evaluate_policy_eligibility(policy_path: Path) -> Tuple[bool, str]:
        """Evaluate evidence-based zero-cost eligibility from policy JSON; fail closed."""
        try:
            pol = json.loads(policy_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return False, f"Invalid policy file: {exc}"

        ctrl = pol.get("privacy_and_billing_controls", {})
        evid = pol.get("zero_cost_eligibility_evidence", {})

        if float(ctrl.get("configured_budget_limit_usd", -1.0)) != 0.0:
            return False, "configured_budget_limit_usd must be 0.00."
        if not ctrl.get("zero_data_retention") or not ctrl.get("no_training_on_customer_data"):
            return False, "ZDR and no-training controls must be enabled."
        if not ctrl.get("no_automatic_paid_fallback") or not ctrl.get("no_subscription_upgrade"):
            return False, "No automatic paid fallback and no subscription upgrade must be enforced."
        if ctrl.get("no_billing_method_attached") and not ctrl.get("payment_method_verified_absent"):
            return False, "Payment method absence is required by policy but unverified."

        required_evid = (
            "free_plan_verified",
            "no_active_paid_subscription",
            "model_free_tier_entitlement_verified",
            "provider_billing_behavior_verified",
            "zdr_enabled_verified",
            "explicit_founder_authorization",
        )
        missing = [k for k in required_evid if not evid.get(k)]
        if missing:
            return False, f"Missing/false zero-cost eligibility evidence: {missing}"

        verified_at_raw = evid.get("evidence_verified_at")
        max_age_hours = float(evid.get("evidence_max_age_hours", 168))
        if not verified_at_raw:
            return False, "Missing evidence_verified_at timestamp."
        try:
            verified_dt = datetime.fromisoformat(str(verified_at_raw))
            if verified_dt.tzinfo is None:
                verified_dt = verified_dt.replace(tzinfo=timezone.utc)
            age_hours = (datetime.now(timezone.utc) - verified_dt).total_seconds() / 3600.0
            if age_hours < -1.0 or age_hours > max_age_hours:
                return False, f"Zero-cost eligibility evidence stale ({age_hours:.1f}h > {max_age_hours}h)."
        except ValueError as exc:
            return False, f"Invalid evidence_verified_at timestamp: {exc}"

        return True, ""

    def validate_billing_eligibility(self) -> None:
        """Fail closed unless evidence-based zero-cost eligibility is verified."""
        if not self.billing_verified:
            raise BillingVerificationError(
                f"BLOCKED_BILLING_VERIFICATION: {self.billing_block_reason or 'Zero-cost eligibility unverified.'}"
            )

    def validate_non_sensitive(self, text: str) -> None:
        for marker in self.SENSITIVE_MARKERS:
            if marker in text:
                raise ProviderAdapterError(
                    f"Outbound review payload blocked due to sensitive marker: {marker}"
                )

    @classmethod
    def extract_verdict(cls, content: str) -> str:
        upper = content.upper()
        for verdict in cls.ALLOWED_VERDICTS:
            if verdict in upper:
                return verdict
        if "APPROVE" in upper:
            return "PASS"
        return "ESCALATE"

    def review(
        self,
        prompt_text: str,
        *,
        discovered_models: Optional[List[str]] = None,
        estimated_tokens: int = 600,
    ) -> AdapterResponse:
        self.validate_billing_eligibility()
        self.validate_non_sensitive(prompt_text)

        selected_model: Optional[str] = None
        if isinstance(self.adapter, GroqFreeAdapter):
            if discovered_models is not None:
                selected_model = self.adapter.select_free_tier_model(discovered_models)
            else:
                selected_model = self.adapter.validate_model_allowlist(self.adapter.config.default_model)

        attempts = 0
        last_exc: Optional[Exception] = None
        while attempts <= self.max_retries:
            attempts += 1
            if not self.quota_state.reserve(estimated_tokens):
                raise ProviderRequestError(
                    "Free-tier review quota or mission budget limit reached; deferring independent review.",
                    provider_name=self.adapter.config.name,
                    status_code=429,
                    retryable=True,
                )
            req = AdapterRequest(
                messages=[
                    ChatMessage(
                        role="system",
                        content="You are an independent $0.00 architecture reviewer. Return PASS, REVISE, REJECT, or ESCALATE based only on the synthetic input.",
                    ),
                    ChatMessage(role="user", content=prompt_text),
                ],
                model=selected_model,
                max_tokens=256,
                estimated_cost_usd=0.0,
            )
            try:
                resp = self.adapter.invoke(req)
                self.quota_state.reconcile(estimated_tokens, resp.total_tokens or estimated_tokens)
                self.receipts.append(
                    SanitizedRequestReceipt(
                        provider_name=resp.provider_name,
                        model=resp.model,
                        status="SUCCESS",
                        http_status=200,
                        latency_ms=resp.latency_ms,
                        prompt_tokens=resp.prompt_tokens,
                        completion_tokens=resp.completion_tokens,
                        total_tokens=resp.total_tokens,
                        cost_usd=resp.cost_usd,
                    )
                )
                return resp
            except ProviderRequestError as exc:
                self.quota_state.reconcile(estimated_tokens, 0)
                self.receipts.append(
                    SanitizedRequestReceipt(
                        provider_name=self.adapter.config.name,
                        model=selected_model or self.adapter.config.default_model,
                        status="FAILED",
                        http_status=exc.status_code,
                        latency_ms=0.0,
                        prompt_tokens=0,
                        completion_tokens=0,
                        total_tokens=0,
                        cost_usd=0.0,
                        error_message=str(exc),
                    )
                )
                last_exc = exc
                if not exc.retryable or attempts > self.max_retries:
                    raise
        assert last_exc is not None
        raise last_exc