"""Single-attempt DeepSeek JSON requests. Never expose provider bodies or headers."""

import asyncio
import configparser
import hashlib
import http.client
import json
import logging
import os
import re
import shutil
from decimal import DecimalException
from pathlib import Path
import sys

from .billing import GeminiCliSettings, Settings, YUAN, _amount, rate_limiter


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
        if config.has_section("deepseek"):
            return config.getboolean("deepseek", "log_ai_io", fallback=True)
        if config.has_section("gemini_cli"):
            return config.getboolean("gemini_cli", "log_ai_io", fallback=True)
        return False
    except (ValueError, configparser.Error):
        return False


def load_settings(provider: str = "deepseek"):
    config = configparser.ConfigParser(interpolation=None)
    try:
        with CONFIG_PATH.open(encoding="utf-8-sig") as source:
            config.read_file(source)
        if provider == "gemini_cli":
            if not config.has_section("gemini_cli"):
                raise ModelError("disabled")
            cfg = GeminiCliSettings(config)
            if not cfg.enabled:
                raise ModelError("disabled")
            return cfg
        if not config.get("deepseek", "api_key", fallback="").strip():
            raise ModelError("missing_key")
        return Settings(config)
    except ModelError:
        raise
    except FileNotFoundError:
        raise ModelError("disabled" if provider == "gemini_cli" else "missing_key") from None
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
    if getattr(cfg, "provider", "deepseek") == "gemini_cli":
        return None, True
    try:
        return await asyncio.wait_for(asyncio.to_thread(_read_balance, cfg), cfg.timeout)
    except asyncio.TimeoutError:
        raise ModelError("balance_query") from None


_GEMINI_SANDBOX_SETTINGS = {
    "tools": {"core": []},
    "coreTools": [],
    "excludeTools": [
        "run_shell_command",
        "write_file",
        "replace",
        "read_file",
        "list_directory",
        "glob",
        "grep_search",
        "web_fetch",
        "google_web_search",
    ],
}


def _ensure_cli_sandbox(system_text: str, cli_type: str) -> tuple[Path, Path | None]:
    """Create a content-addressed, tool-free sandbox directory containing only the phase system prompt."""
    digest = hashlib.sha256(system_text.encode("utf-8")).hexdigest()[:16] if system_text else "default"
    sandbox = CONFIG_PATH.parent / "gemini_sandbox" / f"{cli_type}_{digest}"
    cfg_dir = sandbox / ".gemini"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    settings_file = cfg_dir / "settings.json"
    desired = json.dumps(_GEMINI_SANDBOX_SETTINGS, indent=2) + "\n"
    try:
        if not settings_file.exists() or settings_file.read_text(encoding="utf-8") != desired:
            settings_file.write_text(desired, encoding="utf-8")
    except OSError:
        pass
    system_file: Path | None = None
    if system_text:
        fname = "GEMINI.md" if cli_type == "agy" else "system.md"
        system_file = sandbox / fname
        try:
            if not system_file.exists() or system_file.read_text(encoding="utf-8") != system_text:
                system_file.write_text(system_text, encoding="utf-8")
        except OSError:
            pass
    return sandbox, system_file


def _split_messages_for_cli(messages: list[dict]) -> tuple[str, str]:
    sys_parts: list[str] = []
    turn_parts: list[str] = []
    for msg in messages:
        role = str(msg.get("role", "user")).lower()
        content = str(msg.get("content", ""))
        if role == "system":
            sys_parts.append(content)
        elif role == "assistant":
            turn_parts.append(f"=== 上次回复 ===\n{content}")
        else:
            turn_parts.append(content)
    return "\n\n".join(sys_parts).strip(), "\n\n".join(turn_parts).strip()


def _extract_json_object(raw_text: str):
    text = raw_text.strip()
    if not text:
        return None
    # Strip optional markdown code fences (```json ... ```)
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S | re.I)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1], object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            return None
    return None


def _extract_gemini_usage(envelope: dict) -> dict | None:
    if not isinstance(envelope, dict):
        return None
    # 1. Antigravity CLI (agy --output-format json): usage / usage_metadata
    direct = envelope.get("usage") or envelope.get("usage_metadata")
    if isinstance(direct, dict):
        prompt_total = int(direct.get("prompt_token_count") or direct.get("prompt_tokens") or direct.get("input_tokens") or 0)
        cached_total = int(
            direct.get("cached_content_token_count")
            or direct.get("prompt_cache_hit_tokens")
            or direct.get("cache_read_tokens")
            or direct.get("cached_tokens")
            or 0
        )
        cand_total = int(direct.get("candidates_token_count") or direct.get("completion_tokens") or direct.get("output_tokens") or 0)
        thought_total = int(
            direct.get("thoughts_token_count")
            or direct.get("thinking_tokens")
            or direct.get("reasoning_tokens")
            or 0
        )
        if prompt_total or cand_total or thought_total:
            cached_total = min(max(0, cached_total), max(0, prompt_total))
            prompt_total = max(0, prompt_total)
            completion = max(max(0, cand_total), max(0, thought_total))
            return {
                "prompt_tokens": prompt_total,
                "prompt_cache_hit_tokens": cached_total,
                "prompt_cache_miss_tokens": prompt_total - cached_total,
                "completion_tokens": completion,
                "completion_tokens_details": {"reasoning_tokens": max(0, thought_total)},
            }
    # 2. Open-source Gemini CLI (gemini --output-format json): stats.models[*].tokens
    stats = envelope.get("stats")
    models = stats.get("models") if isinstance(stats, dict) else None
    if not isinstance(models, dict) or not models:
        return None
    prompt_total = 0
    cached_total = 0
    cand_total = 0
    thought_total = 0
    seen = False
    for m_info in models.values():
        if not isinstance(m_info, dict):
            continue
        toks = m_info.get("tokens")
        if not isinstance(toks, dict):
            continue
        seen = True
        prompt_total += max(0, int(toks.get("prompt") or toks.get("input") or 0))
        cached_total += max(0, int(toks.get("cached") or 0))
        cand_total += max(0, int(toks.get("candidates") or toks.get("output") or 0))
        thought_total += max(0, int(toks.get("thoughts") or 0))
    if not seen:
        return None
    cached_total = min(cached_total, prompt_total)
    completion = max(cand_total, thought_total)
    return {
        "prompt_tokens": prompt_total,
        "prompt_cache_hit_tokens": cached_total,
        "prompt_cache_miss_tokens": prompt_total - cached_total,
        "completion_tokens": completion,
        "completion_tokens_details": {"reasoning_tokens": thought_total},
    }


_LOG = logging.getLogger(__name__)


def _resolve_cli_executable(command: str) -> str | None:
    found = shutil.which(command)
    if found:
        return found
    direct = Path(command)
    if direct.exists():
        return str(direct)
    runtime_bin = CONFIG_PATH.parent / "bin" / command
    if runtime_bin.exists():
        return str(runtime_bin)
    return None


def _sanitize_cli_log(text: str, secret: str = "") -> str:
    snippet = " ".join(text.strip().split())
    if secret:
        snippet = snippet.replace(secret, "[REDACTED]")
    if len(snippet) > 300:
        snippet = snippet[:300] + "..."
    return snippet


async def _run_cli_subprocess(args: list[str], stdin_bytes: bytes, sandbox_dir: Path, env: dict, timeout: int):
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(sandbox_dir),
            env=env,
        )
    except OSError as exc:
        _LOG.warning("Failed to launch CLI %s: %s", args[0] if args else "?", type(exc).__name__)
        raise ModelError("unavailable") from None

    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(stdin_bytes),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except OSError:
            pass
        raise ModelError("timeout") from None
    except asyncio.CancelledError:
        try:
            proc.kill()
            await proc.wait()
        except OSError:
            pass
        raise
    return proc.returncode, stdout_b, stderr_b


def _build_agy_args(exe: str, cfg, prompt_arg: str, *, include_effort: bool) -> list[str]:
    args = [exe, "--output-format", "json", "--print-timeout", f"{cfg.timeout}s"]
    if cfg.model:
        args.extend(["--model", cfg.model])
    if include_effort and getattr(cfg, "reasoning_effort", None):
        args.extend(["--effort", cfg.reasoning_effort])
    args.extend(["-p", prompt_arg])
    return args


async def _choose_gemini_cli(messages, cfg, *, details=None):
    exe = _resolve_cli_executable(cfg.command)
    if not exe:
        _LOG.warning("CLI executable not found: %s (checked PATH and %s)", cfg.command, CONFIG_PATH.parent / "bin")
        raise ModelError("unavailable")
    cli_type = getattr(cfg, "cli_type", "agy")
    system_text, user_text = _split_messages_for_cli(messages)
    sandbox_dir, system_file = await asyncio.to_thread(_ensure_cli_sandbox, system_text, cli_type)

    env = os.environ.copy()
    if cfg.key:
        env["GEMINI_API_KEY"] = cfg.key
    if cfg.proxy:
        env["HTTPS_PROXY"] = cfg.proxy
        env["HTTP_PROXY"] = cfg.proxy
        env["ALL_PROXY"] = cfg.proxy
    env.setdefault("NO_COLOR", "1")

    used_effort = bool(cli_type == "agy" and getattr(cfg, "reasoning_effort", None))
    prompt_arg = ""
    if cli_type == "agy":
        # agy loads project GEMINI.md from sandbox_dir automatically; pass dynamic user payload via -p.
        prompt_arg = (
            "严格遵循当前目录 GEMINI.md 中的《War Room》系统规则，禁止调用任何工具，"
            "仅返回一个合法 JSON 对象，不要附带说明或代码块。\n\n" + user_text
        )
        args = _build_agy_args(exe, cfg, prompt_arg, include_effort=used_effort)
        stdin_bytes = b""
    else:
        # Open-source gemini CLI overrides default coding system prompt via GEMINI_SYSTEM_MD and reads stdin.
        if system_file is not None:
            env["GEMINI_SYSTEM_MD"] = str(system_file)
        args = [
            exe,
            "--output-format",
            "json",
            "--prompt",
            "严格遵循系统规则与标准输入中的战况数据，禁止调用任何工具，仅返回一个合法 JSON 对象，不要附带说明或代码块。",
        ]
        if cfg.model:
            args.extend(["--model", cfg.model])
        stdin_bytes = user_text.encode("utf-8")

    returncode, stdout_b, stderr_b = await _run_cli_subprocess(args, stdin_bytes, sandbox_dir, env, cfg.timeout)

    # Compatibility fallback: some agy models reject --effort; retry once without --effort.
    if returncode != 0 and used_effort:
        err_probe = (stderr_b + b"\n" + stdout_b).decode("utf-8", errors="replace").lower()
        if "--effort" in err_probe and ("not supported" in err_probe or "unsupported" in err_probe or "invalid model selection" in err_probe):
            _LOG.warning(
                "CLI model %s rejected --effort %s; retrying once without --effort",
                cfg.model,
                cfg.reasoning_effort,
            )
            args = _build_agy_args(exe, cfg, prompt_arg, include_effort=False)
            returncode, stdout_b, stderr_b = await _run_cli_subprocess(args, stdin_bytes, sandbox_dir, env, cfg.timeout)

    if len(stdout_b) > cfg.max_response_bytes:
        raise ModelError("invalid_reply")

    stdout_text = stdout_b.decode("utf-8", errors="replace")
    stderr_text = stderr_b.decode("utf-8", errors="replace")
    combined_err = (stderr_text + "\n" + stdout_text).lower()
    if returncode != 0:
        _LOG.warning(
            "CLI %s failed (rc=%s, model=%s): %s",
            cli_type,
            returncode,
            cfg.model,
            _sanitize_cli_log(stderr_text or stdout_text, cfg.key),
        )
        if any(tok in combined_err for tok in ("429", "resource_exhausted", "quota", "rate limit", "too many requests")):
            raise ModelError("rate_limit")
        if any(tok in combined_err for tok in ("unauthenticated", "401", "login", "api key", "invalid_grant", "auth")):
            raise ModelError("authentication")
        if any(tok in combined_err for tok in ("econnrefused", "etimedout", "enotfound", "network", "fetch failed")):
            raise ModelError("network")
        raise ModelError("provider")

    envelope = _extract_json_object(stdout_text)
    if not isinstance(envelope, dict):
        return None, None
    usage = _extract_gemini_usage(envelope)
    raw_reply = envelope.get("response")
    if not isinstance(raw_reply, str):
        return None, usage
    if details is not None:
        details["finish_reason"] = "stop"
        if cfg.log_ai_io:
            details["content"] = raw_reply
    return _extract_json_object(raw_reply), usage


async def choose(messages, cfg, *, details=None):
    provider = getattr(cfg, "provider", "deepseek")
    allowed, wait = rate_limiter(provider).reserve(
        getattr(cfg, "max_requests_per_minute", None),
        getattr(cfg, "daily_max_requests", None),
        getattr(cfg, "min_interval_seconds", 0.0),
    )
    if not allowed:
        raise ModelError("rate_limit")
    if wait > 0.0:
        await asyncio.sleep(wait)
    if provider == "gemini_cli":
        return await _choose_gemini_cli(messages, cfg, details=details)
    try:
        # Keep the socket inactivity timeout. A long, active response may include
        # heartbeat lines while DeepSeek queues or generates the completion.
        return await asyncio.to_thread(_post, messages, cfg, details)
    except asyncio.TimeoutError:
        raise ModelError("timeout") from None
