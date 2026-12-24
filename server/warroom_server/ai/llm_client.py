"""Single-attempt DeepSeek JSON requests. Never expose provider bodies or headers."""

import asyncio
import configparser
import http.client
import json
import os
from decimal import DecimalException
from pathlib import Path
import sys

from .billing import Settings, YUAN, _amount


def _default_config_path() -> Path:
    env_dir = os.environ.get("WARROOM_AI_DIR", "").strip()
    if env_dir:
        return Path(env_dir) / "deepseek.ini"
    return (Path(sys.executable).parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[2]) / "deepseek.ini"


CONFIG_PATH = _default_config_path()


class ModelError(Exception):
    """Only fixed, user-safe error codes may cross the client boundary."""


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def offline_logging_enabled():
    config = configparser.ConfigParser(interpolation=None)
    try:
        config.read(CONFIG_PATH, encoding="utf-8-sig")
        return config.getboolean("deepseek", "log_ai_io", fallback=True)
    except (ValueError, configparser.Error):
        return False


def load_settings():
    config = configparser.ConfigParser(interpolation=None)
    try:
        with CONFIG_PATH.open(encoding="utf-8-sig") as source:
            config.read_file(source)
        if not config.get("deepseek", "api_key", fallback="").strip():
            raise ModelError("missing_key")
        return Settings(config)
    except FileNotFoundError:
        raise ModelError("missing_key") from None
    except (OSError, UnicodeError, KeyError, ValueError, OverflowError, DecimalException, configparser.Error):
        raise ModelError("bad_config") from None


def _request(cfg, method, path, body=None):
    conn = http.client.HTTPSConnection(cfg.host, timeout=cfg.timeout)
    try:
        conn.request(method, path, body,
                     {"Authorization": "Bearer " + cfg.key, "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ModelError({401: "authentication", 402: "balance", 429: "rate_limit"}
                             .get(response.status, "provider"))
        raw = response.read(cfg.max_response_bytes + 1)
        if len(raw) > cfg.max_response_bytes:
            raise ModelError("invalid_reply")
        return json.loads(raw, object_pairs_hook=_unique)

    except (KeyError, IndexError, TypeError, ValueError, RecursionError):
        raise ModelError("invalid_reply") from None
    except TimeoutError:
        raise ModelError("timeout") from None
    except (OSError, http.client.HTTPException):
        raise ModelError("network") from None
    finally:
        conn.close()


def _read_balance(cfg):
    data = _request(cfg, "GET", cfg.balance_path)
    try:
        info = next(item for item in data["balance_infos"] if item["currency"] == "CNY")
        amount = _amount(info["total_balance"], YUAN)
        return amount, data["is_available"] is True and amount > 0
    except (KeyError, TypeError, StopIteration, ValueError, DecimalException):
        raise ModelError("balance_query") from None


def _post(messages, cfg, details=None):
    payload = {
        "model": cfg.model,
        "messages": messages,
        "thinking": {"type": cfg.thinking},
        "response_format": {"type": "json_object"},
        "stream": False,
    }
    if cfg.output_limit is not None:
        payload["max_tokens"] = cfg.output_limit
    if cfg.thinking == "enabled" and cfg.reasoning_effort:
        payload["reasoning_effort"] = cfg.reasoning_effort
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    envelope = _request(cfg, "POST", cfg.path, body)
    usage = envelope.get("usage") if isinstance(envelope, dict) else None
    try:
        choice = envelope["choices"][0]
        if details is not None and isinstance(choice, dict):
            if choice.get("finish_reason") in ("stop", "length", "content_filter", "insufficient_system_resource"):
                details["finish_reason"] = choice["finish_reason"]
            message = choice.get("message")
            if cfg.log_ai_io and isinstance(message, dict):
                for field in ("content", "reasoning_content"):
                    if isinstance(message.get(field), str):
                        details[field] = message[field]
        if choice["finish_reason"] != "stop":
            return None, usage
        return json.loads(choice["message"]["content"], object_pairs_hook=_unique), usage
    except (KeyError, IndexError, TypeError, ValueError, RecursionError):
        return None, usage


async def balance(cfg):
    try:
        return await asyncio.wait_for(asyncio.to_thread(_read_balance, cfg), cfg.timeout)
    except asyncio.TimeoutError:
        raise ModelError("balance_query") from None


async def choose(messages, cfg, *, details=None):
    try:
        # Keep the socket inactivity timeout. A long, active response may include
        # heartbeat lines while DeepSeek queues or generates the completion.
        return await asyncio.to_thread(_post, messages, cfg, details)
    except asyncio.TimeoutError:
        raise ModelError("timeout") from None
