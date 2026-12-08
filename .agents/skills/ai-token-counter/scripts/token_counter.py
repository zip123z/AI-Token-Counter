#!/usr/bin/env python3
"""Unified Authoritative AI Token Counter (Schema v1.0.0).

Zero mandatory external dependencies (Python 3 stdlib only).
Implements the 4-tier authoritative token calculation standard:
  - Tier 0 (tier0_usage): Post-flight billing usage normalization (100% exact).
  - Tier 1 (tier1_api): Official provider pre-flight token counting APIs (100% exact).
  - Tier 2 (tier2_local): Official local tokenizers (tiktoken, mistral-common, transformers).
  - Tier 3 (tier3_heuristic): Calibrated CJK/Latin/Code heuristic fallback.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = "2.0.0"
SCRIPT_DIR = Path(__file__).resolve().parent
MATRIX_PATH = SCRIPT_DIR.parent / "references" / "provider-matrix.json"
PRICING_PATH = SCRIPT_DIR.parent / "references" / "pricing-table.json"

CODE_PUNCTUATION = set("{}[]()<>=;:,./\\|+-*&^%$#@!~`\"'")


def load_provider_matrix() -> Dict[str, Any]:
    """Load the canonical provider-matrix.json."""
    with MATRIX_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_pricing_table() -> Dict[str, Any]:
    """Load the canonical pricing-table.json."""
    with PRICING_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _round6(value: float) -> float:
    v = max(0.0, float(value or 0.0))
    return math.floor(v * 1_000_000 + 0.5) / 1_000_000


def resolve_model_pricing(
    model: str,
    pricing_table: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve model pricing via exact match, prefix match, or vendor-prefixed suffix match."""
    pt = pricing_table or load_pricing_table()
    models = pt.get("models") or {}
    key = str(model or "").strip().lower()
    if not key:
        return None
    if key in models:
        return {"matched_model": key, **models[key]}
    sorted_keys = sorted(models.keys(), key=len, reverse=True)
    for k in sorted_keys:
        if (
            key.startswith(k + "-")
            or key.startswith(k + ":")
            or ("." + k) in key
            or ("/" + k) in key
        ):
            return {"matched_model": k, **models[k]}
    return None


def estimate_cost(
    model: str,
    tokens: Dict[str, int],
    *,
    provider: str = "generic",
    image_count: int = 0,
    usd_to_twd: Optional[float] = None,
    pricing_table: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Calculate USD/TWD estimated cost from normalized token counts."""
    pt = pricing_table or load_pricing_table()
    rate_twd = float(usd_to_twd) if usd_to_twd and usd_to_twd > 0 else float(pt.get("default_usd_to_twd", 32.5))
    effective_date = str(pt.get("effective_date", ""))
    rate = resolve_model_pricing(model, pt)
    if not rate:
        return {
            "priced": False,
            "matched_model": None,
            "pricing_effective_date": effective_date,
            "currency": "USD",
            "estimated_usd": 0.0,
            "usd_to_twd": rate_twd,
            "estimated_twd": 0.0,
            "breakdown": {
                "input_usd": 0.0,
                "cached_input_usd": 0.0,
                "cache_creation_usd": 0.0,
                "output_usd": 0.0,
                "image_fallback_usd": 0.0,
            },
        }

    prov = str(provider or rate.get("provider") or "generic").lower()
    includes_cached_map = pt.get("provider_input_includes_cached") or {}
    input_includes_cached = bool(includes_cached_map.get(prov, True))

    safe_input = max(0, _safe_int(tokens.get("input_tokens")))
    safe_cached = max(0, _safe_int(tokens.get("cached_input_tokens")))
    if input_includes_cached:
        safe_cached = min(safe_input, safe_cached)
        billable_input = max(0, safe_input - safe_cached)
    else:
        billable_input = safe_input
    safe_cache_create = max(0, _safe_int(tokens.get("cache_creation_tokens")))
    safe_output = max(0, _safe_int(tokens.get("output_tokens")))

    input_usd = (billable_input * float(rate.get("input", 0.0))) / 1_000_000
    cached_usd = (safe_cached * float(rate.get("cached_input", rate.get("input", 0.0)))) / 1_000_000
    cache_create_usd = (safe_cache_create * float(rate.get("cache_creation", rate.get("input", 0.0)))) / 1_000_000
    output_usd = (safe_output * float(rate.get("output", 0.0))) / 1_000_000
    image_fallback_usd = 0.0
    if image_count > 0 and safe_output == 0 and rate.get("per_image_usd"):
        image_fallback_usd = float(image_count) * float(rate["per_image_usd"])

    total_usd = _round6(input_usd + cached_usd + cache_create_usd + output_usd + image_fallback_usd)
    total_twd = _round6(total_usd * rate_twd)
    return {
        "priced": True,
        "matched_model": rate["matched_model"],
        "pricing_effective_date": effective_date,
        "currency": "USD",
        "estimated_usd": total_usd,
        "usd_to_twd": rate_twd,
        "estimated_twd": total_twd,
        "breakdown": {
            "input_usd": _round6(input_usd),
            "cached_input_usd": _round6(cached_usd),
            "cache_creation_usd": _round6(cache_create_usd),
            "output_usd": _round6(output_usd),
            "image_fallback_usd": _round6(image_fallback_usd),
        },
    }


def _is_cjk_char(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF  # CJK Unified Ideographs
        or 0x3400 <= code <= 0x4DBF  # CJK Extension A
        or 0xF900 <= code <= 0xFAFF  # CJK Compatibility Ideographs
        or 0x3000 <= code <= 0x303F  # CJK Symbols and Punctuation
        or 0x3040 <= code <= 0x309F  # Hiragana
        or 0x30A0 <= code <= 0x30FF  # Katakana
        or 0xAC00 <= code <= 0xD7AF  # Hangul Syllables
        or 0xFF00 <= code <= 0xFFEF  # Fullwidth Forms
    )


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _build_report(
    *,
    mode: str,
    provider: str,
    model: str,
    tier: str,
    authoritative: bool,
    confidence: str,
    input_tokens: int,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
    cache_creation_tokens: int = 0,
    reasoning_tokens: int = 0,
    total_tokens: Optional[int] = None,
    method: str,
    warnings: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    image_count: int = 0,
    usd_to_twd: Optional[float] = None,
    pricing_table: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if total_tokens is None:
        total_tokens = input_tokens + output_tokens
    tokens = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_input_tokens": cached_input_tokens,
        "cache_creation_tokens": cache_creation_tokens,
        "reasoning_tokens": reasoning_tokens,
        "total_tokens": total_tokens,
    }
    cost = estimate_cost(
        model,
        tokens,
        provider=provider,
        image_count=image_count,
        usd_to_twd=usd_to_twd,
        pricing_table=pricing_table,
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": mode,
        "provider": provider,
        "model": model,
        "tier": tier,
        "authoritative": authoritative,
        "confidence": confidence,
        "tokens": tokens,
        "cost": cost,
        "method": method,
        "warnings": warnings or [],
        "metadata": metadata or {},
    }


def _extract_text_from_content(content: Any) -> Tuple[str, bool]:
    """Extract text from message content; returns (text, has_multimodal)."""
    if content is None:
        return "", False
    if isinstance(content, str):
        return content, False
    if isinstance(content, list):
        parts: List[str] = []
        has_multimodal = False
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                item_type = str(item.get("type", "")).lower()
                if item_type in {"text", "input_text", "output_text"} and "text" in item:
                    parts.append(str(item["text"]))
                elif "text" in item and not item_type:
                    parts.append(str(item["text"]))
                else:
                    has_multimodal = True
        return "\n".join(parts), has_multimodal
    return json.dumps(content, ensure_ascii=False), False


def normalize_payload(
    *,
    text: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Normalize input into a canonical dict with system, messages, tools, text."""
    if payload is not None:
        data = dict(payload)
    else:
        data = {}
    if text is not None and "messages" not in data and "text" not in data:
        data["text"] = text
    if "messages" not in data and "text" in data:
        data["messages"] = [{"role": "user", "content": str(data["text"])}]
    return data


def flatten_payload_text(payload: Dict[str, Any]) -> Tuple[str, bool, int]:
    """Flatten payload into text for text-only tokenizers.

    Returns (flattened_text, has_multimodal, message_count).
    """
    chunks: List[str] = []
    has_multimodal = False
    msg_count = 0

    system = payload.get("system")
    if system:
        sys_text, mm = _extract_text_from_content(system)
        if sys_text:
            chunks.append(sys_text)
        has_multimodal = has_multimodal or mm

    messages = payload.get("messages") or []
    for msg in messages:
        msg_count += 1
        content_text, mm = _extract_text_from_content(msg.get("content"))
        if content_text:
            chunks.append(content_text)
        has_multimodal = has_multimodal or mm

    tools = payload.get("tools")
    if tools:
        chunks.append(json.dumps(tools, ensure_ascii=False, separators=(",", ":")))

    if not chunks and payload.get("text"):
        chunks.append(str(payload["text"]))

    return "\n".join(chunks), has_multimodal, msg_count


# ---------------------------------------------------------------------------
# Tier 0: Post-flight Billing Usage Normalization
# ---------------------------------------------------------------------------

def detect_provider_from_usage(raw: Dict[str, Any]) -> str:
    """Infer provider when --provider auto is used for normalize."""
    if "usageMetadata" in raw or "promptTokenCount" in raw:
        return "google"
    if "prompt_eval_count" in raw or "eval_count" in raw:
        return "ollama"
    if "meta" in raw and isinstance(raw["meta"], dict) and (
        "billed_units" in raw["meta"] or "tokens" in raw["meta"]
    ):
        return "cohere"
    usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else raw
    if "inputTokens" in usage or "outputTokens" in usage:
        return "bedrock"
    if "cache_creation_input_tokens" in usage or "cache_read_input_tokens" in usage:
        return "anthropic"
    if "prompt_cache_hit_tokens" in usage:
        return "deepseek"
    if "input_tokens" in usage or "prompt_tokens" in usage:
        return "openai"
    return "generic"


def normalize_usage(
    raw: Dict[str, Any],
    provider: str = "auto",
    model: str = "unknown",
    *,
    image_count: int = 0,
    usd_to_twd: Optional[float] = None,
    pricing_table: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Normalize raw provider inference response or usage dict into TokenReport (v2.0.0 with cost)."""
    resolved_provider = detect_provider_from_usage(raw) if provider == "auto" else provider.lower()
    resolved_model = model if model != "unknown" else str(raw.get("model", "unknown"))
    cost_kw: Dict[str, Any] = {
        "image_count": image_count,
        "usd_to_twd": usd_to_twd,
        "pricing_table": pricing_table,
    }

    if resolved_provider == "google":
        meta = raw.get("usageMetadata") if isinstance(raw.get("usageMetadata"), dict) else raw
        inp = _safe_int(meta.get("promptTokenCount"))
        out = _safe_int(meta.get("candidatesTokenCount"))
        cached = _safe_int(meta.get("cachedContentTokenCount"))
        reasoning = _safe_int(meta.get("thoughtsTokenCount"))
        total = _safe_int(meta.get("totalTokenCount"), inp + out + reasoning)
        return _build_report(
            mode="postflight",
            provider="google",
            model=resolved_model,
            tier="tier0_usage",
            authoritative=True,
            confidence="exact",
            input_tokens=inp,
            output_tokens=out,
            cached_input_tokens=cached,
            reasoning_tokens=reasoning,
            total_tokens=total,
            method="google.usageMetadata",
            metadata={"currency_basis": "billing_usage"},
            **cost_kw,
        )

    if resolved_provider == "anthropic":
        usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else raw
        inp = _safe_int(usage.get("input_tokens"))
        out = _safe_int(usage.get("output_tokens"))
        cache_read = _safe_int(usage.get("cache_read_input_tokens"))
        cache_create = _safe_int(usage.get("cache_creation_input_tokens"))
        total = inp + cache_read + cache_create + out
        return _build_report(
            mode="postflight",
            provider="anthropic",
            model=resolved_model,
            tier="tier0_usage",
            authoritative=True,
            confidence="exact",
            input_tokens=inp,
            output_tokens=out,
            cached_input_tokens=cache_read,
            cache_creation_tokens=cache_create,
            total_tokens=total,
            method="anthropic.usage",
            metadata={
                "currency_basis": "billing_usage",
                "note": "Anthropic input_tokens excludes cache_read and cache_creation; total_tokens sums all input and output buckets.",
            },
            **cost_kw,
        )

    if resolved_provider == "bedrock":
        usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else raw
        inp = _safe_int(usage.get("inputTokens"))
        out = _safe_int(usage.get("outputTokens"))
        cache_read = _safe_int(usage.get("cacheReadInputTokens"))
        cache_write = _safe_int(usage.get("cacheWriteInputTokens"))
        total = _safe_int(usage.get("totalTokens"), inp + out + cache_read + cache_write)
        return _build_report(
            mode="postflight",
            provider="bedrock",
            model=resolved_model,
            tier="tier0_usage",
            authoritative=True,
            confidence="exact",
            input_tokens=inp,
            output_tokens=out,
            cached_input_tokens=cache_read,
            cache_creation_tokens=cache_write,
            total_tokens=total,
            method="bedrock.usage",
            metadata={"currency_basis": "billing_usage"},
            **cost_kw,
        )

    if resolved_provider == "cohere":
        meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else raw
        units = meta.get("billed_units") or meta.get("tokens") or raw
        inp = _safe_int(units.get("input_tokens"))
        out = _safe_int(units.get("output_tokens"))
        return _build_report(
            mode="postflight",
            provider="cohere",
            model=resolved_model,
            tier="tier0_usage",
            authoritative=True,
            confidence="exact",
            input_tokens=inp,
            output_tokens=out,
            total_tokens=inp + out,
            method="cohere.meta.billed_units",
            metadata={"currency_basis": "billing_usage"},
            **cost_kw,
        )

    if resolved_provider == "ollama":
        inp = _safe_int(raw.get("prompt_eval_count"))
        out = _safe_int(raw.get("eval_count"))
        return _build_report(
            mode="postflight",
            provider="ollama",
            model=resolved_model,
            tier="tier0_usage",
            authoritative=True,
            confidence="exact",
            input_tokens=inp,
            output_tokens=out,
            total_tokens=inp + out,
            method="ollama.eval_counts",
            metadata={"currency_basis": "billing_usage"},
            **cost_kw,
        )

    # OpenAI Responses / Chat Completions / DeepSeek / xAI / Mistral / vLLM / Generic
    usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else raw
    if "input_tokens" in usage or "output_tokens" in usage:
        inp = _safe_int(usage.get("input_tokens"))
        out = _safe_int(usage.get("output_tokens"))
        in_details = usage.get("input_tokens_details") or {}
        out_details = usage.get("output_tokens_details") or {}
        cached = _safe_int(in_details.get("cached_tokens"))
        reasoning = _safe_int(out_details.get("reasoning_tokens"))
        total = _safe_int(usage.get("total_tokens"), inp + out)
        method = f"{resolved_provider}.responses.usage"
    else:
        inp = _safe_int(usage.get("prompt_tokens"))
        out = _safe_int(usage.get("completion_tokens"))
        in_details = usage.get("prompt_tokens_details") or {}
        out_details = usage.get("completion_tokens_details") or {}
        cached = _safe_int(
            in_details.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))
        )
        reasoning = _safe_int(out_details.get("reasoning_tokens"))
        total = _safe_int(usage.get("total_tokens"), inp + out)
        method = f"{resolved_provider}.chat.usage"

    return _build_report(
        mode="postflight",
        provider=resolved_provider,
        model=resolved_model,
        tier="tier0_usage",
        authoritative=True,
        confidence="exact",
        input_tokens=inp,
        output_tokens=out,
        cached_input_tokens=cached,
        reasoning_tokens=reasoning,
        total_tokens=total,
        method=method,
        metadata={"currency_basis": "billing_usage"},
        **cost_kw,
    )


def estimate_tts_usage(
    text: str,
    *,
    speed: float = 1.0,
    model: str = "gpt-4o-mini-tts",
    provider: str = "openai",
    usd_to_twd: Optional[float] = None,
    pricing_table: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Estimate text input and audio output tokens for binary TTS endpoints without usage JSON."""
    clean = str(text or "").strip()
    cjk = sum(1 for ch in clean if _is_cjk_char(ch))
    other = max(0, len(clean) - cjk)
    input_tokens = max(1, math.floor(cjk * 1.25 + other * 0.35 + 0.5))
    eff_speed = float(speed) if speed and float(speed) > 0 else 1.0
    est_seconds = max(1.0, (cjk / 3.8 + other / 14.0) / eff_speed)
    output_tokens = max(25, math.floor(est_seconds * 25.0 + 0.5))
    return _build_report(
        mode="postflight",
        provider=provider,
        model=model,
        tier="tier3_heuristic",
        authoritative=False,
        confidence="estimated",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        method="heuristic.tts_audio_stream_v1",
        warnings=["TTS audio stream endpoint does not return token usage JSON; tokens and cost are estimated from text length and speed."],
        metadata={"currency_basis": "heuristic_tts", "cjk_chars": cjk, "other_chars": other, "speed": eff_speed},
        usd_to_twd=usd_to_twd,
        pricing_table=pricing_table,
    )


# ---------------------------------------------------------------------------
# Tier 1: Official Pre-flight Token Counting APIs (Stdlib HTTP)
# ---------------------------------------------------------------------------

def build_tier1_request(
    provider: str,
    model: str,
    payload: Dict[str, Any],
    api_key: str,
    base_url: Optional[str] = None,
    matrix: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
    """Construct (url, headers, body) for official Tier 1 REST endpoints."""
    cfg = (matrix or load_provider_matrix())["providers"].get(provider, {})
    resolved_base = (base_url or cfg.get("default_base_url") or "").rstrip("/")

    if provider == "openai":
        url = f"{resolved_base}/v1/responses/input_tokens"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        body: Dict[str, Any] = {"model": model}
        if payload.get("system"):
            body["instructions"] = payload["system"]
        if payload.get("messages"):
            body["input"] = payload["messages"]
        else:
            body["input"] = str(payload.get("text", ""))
        if payload.get("tools"):
            body["tools"] = payload["tools"]
        return url, headers, body

    if provider == "anthropic":
        url = f"{resolved_base}/v1/messages/count_tokens"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": cfg.get("anthropic_version", "2023-06-01"),
            "content-type": "application/json",
        }
        messages = payload.get("messages") or [
            {"role": "user", "content": str(payload.get("text", ""))}
        ]
        body = {"model": model, "messages": messages}
        if payload.get("system"):
            body["system"] = payload["system"]
        if payload.get("tools"):
            body["tools"] = payload["tools"]
        return url, headers, body

    if provider == "google":
        encoded_model = urllib.parse.quote(model, safe="")
        url = f"{resolved_base}/v1beta/models/{encoded_model}:countTokens?key={urllib.parse.quote(api_key, safe='')}"
        headers = {"Content-Type": "application/json"}
        contents: List[Dict[str, Any]] = []
        for msg in payload.get("messages") or []:
            role = "model" if msg.get("role") == "assistant" else "user"
            msg_text, _ = _extract_text_from_content(msg.get("content"))
            contents.append({"role": role, "parts": [{"text": msg_text}]})
        if not contents:
            contents = [{"role": "user", "parts": [{"text": str(payload.get("text", ""))}]}]

        if payload.get("system") or payload.get("tools"):
            gen_req: Dict[str, Any] = {
                "model": f"models/{model}",
                "contents": contents,
            }
            if payload.get("system"):
                sys_text, _ = _extract_text_from_content(payload["system"])
                gen_req["systemInstruction"] = {"parts": [{"text": sys_text}]}
            if payload.get("tools"):
                gen_req["tools"] = payload["tools"]
            body = {"generateContentRequest": gen_req}
        else:
            body = {"contents": contents}
        return url, headers, body

    if provider == "xai":
        url = f"{resolved_base}/v1/tokenize-text"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        flat_text, _, _ = flatten_payload_text(payload)
        body = {"model": model, "text": flat_text}
        return url, headers, body

    if provider == "cohere":
        url = f"{resolved_base}/v1/tokenize"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        flat_text, _, _ = flatten_payload_text(payload)
        body = {"model": model, "text": flat_text}
        return url, headers, body

    if provider == "vllm":
        url = f"{resolved_base}/tokenize"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if payload.get("messages"):
            body = {"model": model, "messages": payload["messages"]}
        else:
            flat_text, _, _ = flatten_payload_text(payload)
            body = {"model": model, "prompt": flat_text}
        return url, headers, body

    raise ValueError(f"Provider '{provider}' does not support REST Tier 1 endpoint.")


def parse_tier1_response(provider: str, data: Dict[str, Any]) -> Tuple[int, str]:
    """Parse (input_tokens, method_name) from official Tier 1 JSON response."""
    if provider == "openai":
        return _safe_int(data.get("input_tokens")), "openai.responses.input_tokens"
    if provider == "anthropic":
        return _safe_int(data.get("input_tokens")), "anthropic.messages.count_tokens"
    if provider == "google":
        return _safe_int(data.get("totalTokens")), "google.models.countTokens"
    if provider == "xai":
        token_ids = data.get("token_ids") or []
        return len(token_ids), "xai.tokenize-text"
    if provider == "cohere":
        tokens = data.get("tokens") or []
        return len(tokens), "cohere.tokenize"
    if provider == "vllm":
        if "count" in data:
            return _safe_int(data["count"]), "vllm.tokenize"
        tokens = data.get("tokens") or []
        return len(tokens), "vllm.tokenize"
    raise ValueError(f"Unsupported Tier 1 response parser for provider '{provider}'.")


def _resolve_api_key(provider: str, cfg: Dict[str, Any]) -> Optional[str]:
    env_key = cfg.get("env_api_key")
    if env_key and os.environ.get(env_key):
        return os.environ[env_key]
    fallback = cfg.get("env_api_key_fallback")
    if fallback and os.environ.get(fallback):
        return os.environ[fallback]
    return None


def count_tier1_api(
    provider: str,
    model: str,
    payload: Dict[str, Any],
    timeout: int = 15,
    matrix: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute Tier 1 official provider pre-flight token counting."""
    mat = matrix or load_provider_matrix()
    cfg = mat["providers"].get(provider)
    if not cfg or not cfg.get("tier1_endpoint"):
        raise RuntimeError(f"Provider '{provider}' has no Tier 1 endpoint configured.")

    if provider == "bedrock":
        if importlib.util.find_spec("boto3") is None:
            raise RuntimeError("AWS Bedrock Tier 1 requires 'boto3' package.")
        import boto3  # type: ignore

        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
        client = boto3.client("bedrock-runtime", region_name=region)
        bedrock_msgs = []
        for msg in payload.get("messages") or []:
            msg_text, _ = _extract_text_from_content(msg.get("content"))
            bedrock_msgs.append({"role": msg.get("role", "user"), "content": [{"text": msg_text}]})
        kwargs: Dict[str, Any] = {
            "modelId": model,
            "input": {"converse": {"messages": bedrock_msgs}},
        }
        if payload.get("system"):
            sys_text, _ = _extract_text_from_content(payload["system"])
            kwargs["input"]["converse"]["system"] = [{"text": sys_text}]
        resp = client.count_tokens(**kwargs)
        inp = _safe_int(resp.get("inputTokens"))
        return _build_report(
            mode="preflight",
            provider="bedrock",
            model=model,
            tier="tier1_api",
            authoritative=True,
            confidence="exact",
            input_tokens=inp,
            method="bedrock.count_tokens",
            metadata={"currency_basis": "official_preflight"},
        )

    api_key = _resolve_api_key(provider, cfg)
    if not api_key and provider != "vllm":
        raise RuntimeError(f"Missing API key environment variable '{cfg.get('env_api_key')}' for Tier 1.")

    base_url = os.environ.get(cfg.get("env_base_url", "")) or cfg.get("default_base_url")
    url, headers, body = build_tier1_request(
        provider=provider,
        model=model,
        payload=payload,
        api_key=api_key or "",
        base_url=base_url,
        matrix=mat,
    )
    req = urllib.request.Request(
        url=url,
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Tier 1 HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Tier 1 network error: {exc.reason}") from exc

    input_tokens, method = parse_tier1_response(provider, resp_data)
    warnings: List[str] = []
    if not cfg.get("supports_tools_tier1") and payload.get("tools"):
        warnings.append(f"{provider} Tier 1 endpoint only tokenizes text; tool schema overhead may vary.")
    return _build_report(
        mode="preflight",
        provider=provider,
        model=model,
        tier="tier1_api",
        authoritative=True,
        confidence="exact",
        input_tokens=input_tokens,
        method=method,
        warnings=warnings,
        metadata={"currency_basis": "official_preflight"},
    )


# ---------------------------------------------------------------------------
# Tier 2: Official Local Tokenizers (Optional Packages)
# ---------------------------------------------------------------------------

def _resolve_tiktoken_encoding_name(model: str, cfg: Dict[str, Any]) -> str:
    lower = model.lower()
    for prefix, enc_name in (cfg.get("model_encodings") or {}).items():
        if lower.startswith(prefix):
            return enc_name
    return cfg.get("default_encoding", "o200k_base")


def count_tier2_local(
    provider: str,
    model: str,
    payload: Dict[str, Any],
    hf_model: Optional[str] = None,
    matrix: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute Tier 2 official local tokenizer if installed."""
    mat = matrix or load_provider_matrix()
    cfg = mat["providers"].get(provider, {})
    lib = cfg.get("tier2_library")
    warnings: List[str] = []

    if lib == "tiktoken":
        if importlib.util.find_spec("tiktoken") is None:
            raise RuntimeError("Tier 2 requires 'tiktoken' (pip install tiktoken).")
        import tiktoken  # type: ignore

        try:
            enc = tiktoken.encoding_for_model(model)
            enc_name = enc.name
        except KeyError:
            enc_name = _resolve_tiktoken_encoding_name(model, cfg)
            enc = tiktoken.get_encoding(enc_name)

        total = 0
        has_mm = False
        if payload.get("system"):
            sys_text, mm = _extract_text_from_content(payload["system"])
            has_mm = has_mm or mm
            total += 3 + len(enc.encode("system")) + len(enc.encode(sys_text))

        messages = payload.get("messages") or []
        if messages:
            for msg in messages:
                total += 3
                role = str(msg.get("role", "user"))
                total += len(enc.encode(role))
                content_text, mm = _extract_text_from_content(msg.get("content"))
                has_mm = has_mm or mm
                total += len(enc.encode(content_text))
                if msg.get("name"):
                    total += 1 + len(enc.encode(str(msg["name"])))
            total += 3  # assistant reply priming
        elif payload.get("text"):
            total += len(enc.encode(str(payload["text"])))

        if payload.get("tools"):
            tools_str = json.dumps(payload["tools"], ensure_ascii=False, separators=(",", ":"))
            total += len(enc.encode(tools_str))
            warnings.append("Tool definitions counted via JSON serialization; use Tier 1 for exact tool overhead.")

        if has_mm:
            warnings.append("Multimodal inputs detected; tiktoken cannot count image/file tokens accurately.")

        return _build_report(
            mode="preflight",
            provider=provider,
            model=model,
            tier="tier2_local",
            authoritative=False,
            confidence="high",
            input_tokens=total,
            method=f"tiktoken:{enc_name}",
            warnings=warnings,
            metadata={"currency_basis": "local_tokenizer", "encoding": enc_name},
        )

    if lib == "mistral_common":
        if importlib.util.find_spec("mistral_common") is None:
            raise RuntimeError("Tier 2 requires 'mistral-common' (pip install mistral-common).")
        from mistral_common.protocol.instruct.messages import UserMessage  # type: ignore
        from mistral_common.protocol.instruct.request import ChatCompletionRequest  # type: ignore
        from mistral_common.tokens.tokenizers.mistral import MistralTokenizer  # type: ignore

        tokenizer = MistralTokenizer.v3()
        flat_text, has_mm, _ = flatten_payload_text(payload)
        tokenized = tokenizer.encode_chat_completion(
            ChatCompletionRequest(messages=[UserMessage(content=flat_text)])
        )
        if has_mm:
            warnings.append("Multimodal blocks flattened; inspect visual token overhead separately.")
        return _build_report(
            mode="preflight",
            provider=provider,
            model=model,
            tier="tier2_local",
            authoritative=False,
            confidence="high",
            input_tokens=len(tokenized.tokens),
            method="mistral_common.v3",
            warnings=warnings,
            metadata={"currency_basis": "local_tokenizer"},
        )

    if lib == "transformers":
        if importlib.util.find_spec("transformers") is None:
            raise RuntimeError("Tier 2 requires 'transformers' (pip install transformers).")
        from transformers import AutoTokenizer  # type: ignore

        repo = hf_model or cfg.get("default_hf_repo") or model
        tokenizer = AutoTokenizer.from_pretrained(repo, local_files_only=True)
        messages = payload.get("messages")
        if messages and getattr(tokenizer, "chat_template", None):
            token_ids = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True)
            count = len(token_ids)
        else:
            flat_text, _, _ = flatten_payload_text(payload)
            count = len(tokenizer.encode(flat_text))
        return _build_report(
            mode="preflight",
            provider=provider,
            model=model,
            tier="tier2_local",
            authoritative=False,
            confidence="high",
            input_tokens=count,
            method=f"transformers:{repo}",
            warnings=warnings,
            metadata={"currency_basis": "local_tokenizer", "hf_repo": repo},
        )

    raise RuntimeError(f"Provider '{provider}' does not have an official Tier 2 local tokenizer.")


# ---------------------------------------------------------------------------
# Tier 3: Calibrated CJK / Latin / Code Heuristic Fallback
# ---------------------------------------------------------------------------

def count_tier3_heuristic(
    provider: str,
    model: str,
    payload: Dict[str, Any],
    fallback_reasons: Optional[List[str]] = None,
    matrix: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Deterministic script-aware heuristic fallback (never pretends to be exact)."""
    mat = matrix or load_provider_matrix()
    cfg = mat["providers"].get(provider, mat["providers"]["generic"])
    cjk_rate = float(cfg.get("default_cjk_tokens_per_char", 1.4))

    flat_text, has_mm, msg_count = flatten_payload_text(payload)
    cjk_chars = 0
    code_punct_chars = 0
    other_chars = 0

    for ch in flat_text:
        if _is_cjk_char(ch):
            cjk_chars += 1
        elif ch in CODE_PUNCTUATION:
            code_punct_chars += 1
        else:
            other_chars += 1

    text_estimate = (
        cjk_chars * cjk_rate
        + other_chars * 0.25
        + code_punct_chars * 0.35
    )
    overhead = (msg_count * 4) + (4 if payload.get("system") else 0)
    estimated_tokens = math.ceil(text_estimate + overhead)

    warnings = list(fallback_reasons or [])
    warnings.append(
        "Result is a Tier 3 heuristic estimate (not authoritative). Do not use for billing."
    )
    if has_mm:
        warnings.append(
            "Multimodal content (images/files) detected and excluded from text heuristic; use Tier 1 API."
        )

    return _build_report(
        mode="preflight",
        provider=provider,
        model=model,
        tier="tier3_heuristic",
        authoritative=False,
        confidence="estimated",
        input_tokens=estimated_tokens,
        method="heuristic.cjk_latin_code_v1",
        warnings=warnings,
        metadata={
            "currency_basis": "heuristic_cjk_latin",
            "cjk_chars": cjk_chars,
            "code_punct_chars": code_punct_chars,
            "other_chars": other_chars,
            "cjk_rate": cjk_rate,
            "message_overhead": overhead,
        },
    )


# ---------------------------------------------------------------------------
# Unified Orchestrator (Pre-flight)
# ---------------------------------------------------------------------------

def count_tokens(
    *,
    provider: str,
    model: str,
    text: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    mode: str = "auto",
    timeout: int = 15,
    hf_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Count pre-flight input tokens using the 4-tier authoritative policy.

    mode:
      - 'auto': Tier 1 -> Tier 2 -> Tier 3
      - 'strict-api': Tier 1 only (raises error on failure)
      - 'offline': Tier 2 -> Tier 3
    """
    prov = provider.lower()
    norm_payload = normalize_payload(text=text, payload=payload)
    mat = load_provider_matrix()
    reasons: List[str] = []

    if mode == "strict-api":
        return count_tier1_api(prov, model, norm_payload, timeout=timeout, matrix=mat)

    if mode == "auto":
        try:
            return count_tier1_api(prov, model, norm_payload, timeout=timeout, matrix=mat)
        except Exception as exc:
            reasons.append(f"Tier 1 skipped/failed: {exc}")

    try:
        report = count_tier2_local(prov, model, norm_payload, hf_model=hf_model, matrix=mat)
        if reasons:
            report["warnings"] = reasons + report["warnings"]
        return report
    except Exception as exc:
        reasons.append(f"Tier 2 skipped/failed: {exc}")

    return count_tier3_heuristic(prov, model, norm_payload, fallback_reasons=reasons, matrix=mat)


def check_environment() -> Dict[str, Any]:
    """Inspect host environment for Tier 1 API keys and Tier 2 local libraries."""
    mat = load_provider_matrix()
    tier1_ready: Dict[str, bool] = {}
    for prov, cfg in mat["providers"].items():
        if cfg.get("tier1_endpoint"):
            has_key = bool(_resolve_api_key(prov, cfg))
            if prov == "vllm":
                has_key = bool(os.environ.get("VLLM_BASE_URL"))
            tier1_ready[prov] = has_key

    tier2_libs = {
        lib: (importlib.util.find_spec(lib) is not None)
        for lib in ("tiktoken", "mistral_common", "transformers", "boto3")
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "python_version": sys.version.split()[0],
        "tier1_api_keys_configured": tier1_ready,
        "tier2_libraries_installed": tier2_libs,
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def _read_json_arg(path_str: Optional[str]) -> Dict[str, Any]:
    if path_str and path_str != "-":
        with open(path_str, "r", encoding="utf-8") as fh:
            return json.load(fh)
    raw_stdin = sys.stdin.read()
    if not raw_stdin.strip():
        raise ValueError("Expected JSON input from file or stdin.")
    return json.loads(raw_stdin)


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="token_counter.py",
        description="Unified Authoritative AI Token Counter (Tier 0 - Tier 3).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # count
    p_count = sub.add_parser("count", help="Pre-flight input token counting (Tier 1 -> 2 -> 3).")
    p_count.add_argument("--provider", required=True, help="Provider key (e.g. openai, anthropic, google).")
    p_count.add_argument("--model", required=True, help="Target model identifier.")
    p_count.add_argument("--text", help="Inline text to count.")
    p_count.add_argument("--file", help="Path to UTF-8 text file to count.")
    p_count.add_argument("--payload", help="Path to JSON payload (messages/system/tools), or '-' for stdin.")
    p_count.add_argument(
        "--mode",
        choices=("auto", "strict-api", "offline"),
        default="auto",
        help="Execution policy (default: auto).",
    )
    p_count.add_argument("--hf-model", help="Optional local Hugging Face tokenizer repo/path for Tier 2.")
    p_count.add_argument("--timeout", type=int, default=15, help="HTTP timeout in seconds (default: 15).")

    # normalize
    p_norm = sub.add_parser("normalize", help="Tier 0 post-flight billing usage normalization with cost estimation.")
    p_norm.add_argument("--provider", default="auto", help="Provider key or 'auto' (default: auto).")
    p_norm.add_argument("--model", default="unknown", help="Model identifier (overrides payload if set).")
    p_norm.add_argument("--input", dest="input_path", default="-", help="JSON file path or '-' for stdin.")
    p_norm.add_argument("--image-count", type=int, default=0, help="Generated image count for per-image fallback pricing.")
    p_norm.add_argument("--usd-to-twd", type=float, default=None, help="Optional USD to TWD exchange rate override.")

    # estimate-tts
    p_tts = sub.add_parser("estimate-tts", help="Estimate tokens and cost for binary TTS audio streams.")
    p_tts.add_argument("--text", required=True, help="Spoken text sent to TTS endpoint.")
    p_tts.add_argument("--model", default="gpt-4o-mini-tts", help="TTS model name (default: gpt-4o-mini-tts).")
    p_tts.add_argument("--speed", type=float, default=1.0, help="Speech speed multiplier (default: 1.0).")
    p_tts.add_argument("--usd-to-twd", type=float, default=None, help="Optional USD to TWD exchange rate override.")

    # check-env
    sub.add_parser("check-env", help="Inspect available Tier 1 API keys and Tier 2 local libraries.")

    # providers
    sub.add_parser("providers", help="Print the canonical provider-matrix.json.")

    # pricing
    sub.add_parser("pricing", help="Print the canonical pricing-table.json.")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_cli_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "check-env":
            result = check_environment()
        elif args.command == "providers":
            result = load_provider_matrix()
        elif args.command == "pricing":
            result = load_pricing_table()
        elif args.command == "estimate-tts":
            result = estimate_tts_usage(
                args.text,
                speed=args.speed,
                model=args.model,
                usd_to_twd=args.usd_to_twd,
            )
        elif args.command == "normalize":
            raw = _read_json_arg(args.input_path)
            result = normalize_usage(
                raw,
                provider=args.provider,
                model=args.model,
                image_count=args.image_count,
                usd_to_twd=args.usd_to_twd,
            )
        elif args.command == "count":
            text_val = args.text
            payload_val = None
            if args.payload:
                payload_val = _read_json_arg(args.payload)
            elif args.file:
                with open(args.file, "r", encoding="utf-8") as fh:
                    text_val = fh.read()
            elif text_val is None and not sys.stdin.isatty():
                text_val = sys.stdin.read()

            if text_val is None and payload_val is None:
                raise ValueError("Provide one of --text, --file, --payload, or piped stdin.")

            result = count_tokens(
                provider=args.provider,
                model=args.model,
                text=text_val,
                payload=payload_val,
                mode=args.mode,
                timeout=args.timeout,
                hf_model=args.hf_model,
            )
        else:
            raise ValueError(f"Unknown command: {args.command}")

        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        err = {"error": str(exc), "schema_version": SCHEMA_VERSION}
        print(json.dumps(err, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
