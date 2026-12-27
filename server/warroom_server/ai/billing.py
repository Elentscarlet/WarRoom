"""Account balance changes per match. Money is stored in billionths of one yuan."""

from collections import deque
from copy import copy
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import threading
from time import monotonic
from urllib.parse import urlsplit


YUAN = 10**9


class DailyBudget:
    """Process-wide daily spend tracker across all matches on a shared server."""

    def __init__(self):
        self._lock = threading.Lock()
        self._day = ""
        self._spent = 0

    def _today(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _rollover(self) -> None:
        today = self._today()
        if self._day != today:
            self._day = today
            self._spent = 0

    def within(self, limit: int | None) -> bool:
        if limit is None:
            return True
        with self._lock:
            self._rollover()
            return self._spent < limit

    def record(self, delta: int) -> None:
        if delta <= 0:
            return
        with self._lock:
            self._rollover()
            self._spent += delta

    def reset(self) -> None:
        with self._lock:
            self._day = ""
            self._spent = 0


DAILY_BUDGET = DailyBudget()


class RateLimiter:
    """Process-wide sliding-window RPM + UTC daily RPD + min-interval pacer."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._day = ""
        self._daily_count = 0
        self._recent: deque[float] = deque()
        self._last_ts = 0.0

    def _today(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _rollover(self) -> None:
        today = self._today()
        if self._day != today:
            self._day = today
            self._daily_count = 0

    def within_daily(self, limit: int | None) -> bool:
        if limit is None:
            return True
        with self._lock:
            self._rollover()
            return self._daily_count < limit

    def reserve(
        self,
        rpm_limit: int | None,
        daily_limit: int | None,
        min_interval: float = 0.0,
    ) -> tuple[bool, float]:
        with self._lock:
            self._rollover()
            if daily_limit is not None and self._daily_count >= daily_limit:
                return False, 0.0
            now = monotonic()
            cutoff = now - 60.0
            while self._recent and self._recent[0] <= cutoff:
                self._recent.popleft()
            if rpm_limit is not None and len(self._recent) >= rpm_limit:
                return False, 0.0
            wait = 0.0
            if min_interval > 0.0 and self._last_ts > 0.0:
                wait = max(0.0, (self._last_ts + min_interval) - now)
                if wait > 15.0:
                    return False, 0.0
            scheduled = now + wait
            self._last_ts = scheduled
            self._recent.append(scheduled)
            self._daily_count += 1
            return True, wait

    def reset(self) -> None:
        with self._lock:
            self._day = ""
            self._daily_count = 0
            self._recent.clear()
            self._last_ts = 0.0


RATE_LIMITERS: dict[str, RateLimiter] = {
    "deepseek": RateLimiter(),
    "gemini_cli": RateLimiter(),
}


def rate_limiter(provider: str) -> RateLimiter:
    limiter = RATE_LIMITERS.get(provider)
    if limiter is None:
        limiter = RateLimiter()
        RATE_LIMITERS[provider] = limiter
    return limiter


def _opt_pos_int(section, key: str, default: int | None = None) -> int | None:
    raw = (section.get(key) or "").strip()
    if not raw:
        return default
    val = int(raw)
    if val <= 0:
        raise ValueError(f"Invalid positive integer for {key}")
    return val


def _amount(raw, scale):
    value = Decimal(raw) * scale
    if not value.is_finite() or not 0 <= value <= 10**15 or value != int(value):
        raise ValueError("Invalid amount")
    return int(value)


class Settings:
    def __init__(self, config):
        api = config["deepseek"]
        self.provider = "deepseek"
        self.log_ai_io = api.getboolean("log_ai_io", fallback=True)
        self.auto_experience_summary = api.getboolean("auto_experience_summary", fallback=True)
        self.key = api["api_key"].strip()
        if not self.key.isascii() or not self.key.isprintable() or " " in self.key:
            raise ValueError("Invalid key")
        endpoint = urlsplit(api["endpoint"])
        if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
                or endpoint.query or endpoint.fragment or not endpoint.path):
            raise ValueError("Expected HTTPS endpoint")
        self.host = endpoint.netloc
        self.path = endpoint.path
        self.model = api["model"]
        self.thinking = api["thinking"]
        self.reasoning_effort = api.get("reasoning_effort") or None
        self.max_response_bytes = api.getint("max_response_bytes", fallback=32 * 1024 * 1024)
        if self.reasoning_effort not in (None, "low", "high", "max") or self.max_response_bytes <= 0:
            raise ValueError("Invalid response settings")
        self.timeout = int(api["timeout_seconds"])
        self.output_limit = int(api["max_tokens"]) if api.get("max_tokens") else None
        self.budget = _amount(api["budget_yuan"], YUAN)
        raw_daily = (api.get("daily_budget_yuan") or "").strip()
        self.daily_budget = _amount(raw_daily, YUAN) if raw_daily else None
        self.max_concurrent_ai = api.getint("max_concurrent_ai", fallback=4)
        self.max_requests_per_minute = _opt_pos_int(api, "max_requests_per_minute", default=None)
        self.daily_max_requests = _opt_pos_int(api, "daily_max_requests", default=None)
        self.max_requests_per_match = _opt_pos_int(api, "max_requests_per_match", default=None)
        raw_interval = (api.get("min_interval_seconds") or "").strip()
        self.min_interval_seconds = float(raw_interval) if raw_interval else 0.0
        if self.min_interval_seconds < 0:
            raise ValueError("Invalid min_interval_seconds")
        if (self.thinking not in ("enabled", "disabled") or self.timeout <= 0
                or not 1 <= self.max_concurrent_ai <= 32
                or (self.output_limit is not None and self.output_limit <= 0)):
            raise ValueError("Invalid model parameters")
        self.balance_path = api["balance_path"]
        if not self.balance_path.startswith("/") or self.balance_path.startswith("//"):
            raise ValueError("Invalid balance path")
        self.invalid_reply_retries = api.getint("invalid_reply_retries", fallback=1)
        if not 0 <= self.invalid_reply_retries <= 3:
            raise ValueError("Invalid retry count")
        self._phase_thinking = {}
        self._phase_effort = {}
        for phase in ("planning", "combat", "production", "review"):
            raw_t = (api.get(f"{phase}_thinking") or "").strip()
            if phase == "combat":
                t_val = raw_t if raw_t else "auto"
                if t_val not in ("enabled", "disabled", "auto"):
                    raise ValueError("Invalid phase thinking mode")
            else:
                t_val = raw_t if raw_t else ("disabled" if phase == "review" else self.thinking)
                if t_val not in ("enabled", "disabled"):
                    raise ValueError("Invalid phase thinking mode")
            raw_e = (api.get(f"{phase}_reasoning_effort") or "").strip()
            if t_val == "disabled":
                e_val = raw_e if raw_e else None
            elif t_val == "auto":
                e_val = raw_e if raw_e else (self.reasoning_effort or "low")
            else:
                e_val = raw_e if raw_e else self.reasoning_effort
            if e_val not in (None, "low", "high", "max"):
                raise ValueError("Invalid phase reasoning effort")
            self._phase_thinking[phase] = t_val
            self._phase_effort[phase] = None if t_val == "disabled" else e_val

    def for_phase(self, phase_name: str, *, battle_units: int = 0, my_units: int | None = None):
        key = phase_name.lower()
        if key not in self._phase_thinking:
            return self
        cloned = copy(self)
        mode = self._phase_thinking[key]
        if mode == "auto":
            if self.thinking == "enabled" and battle_units >= 8 and (my_units is None or my_units >= 4):
                cloned.thinking = "enabled"
                cloned.reasoning_effort = self._phase_effort[key] or "low"
            else:
                cloned.thinking = "disabled"
                cloned.reasoning_effort = None
        else:
            cloned.thinking = mode
            cloned.reasoning_effort = self._phase_effort[key]
        return cloned


class GeminiCliSettings:
    """Configuration for headless Antigravity CLI (agy) / Gemini CLI subprocess provider."""

    def __init__(self, config):
        sec = config["gemini_cli"]
        self.provider = "gemini_cli"
        self.enabled = sec.getboolean("enabled", fallback=False)
        self.command = (sec.get("command") or "agy").strip()
        if not self.command:
            raise ValueError("Invalid gemini command")
        raw_flavor = (sec.get("cli_type") or "").strip().lower()
        if raw_flavor in ("agy", "gemini"):
            self.cli_type = raw_flavor
        else:
            base = Path(self.command).stem.lower()
            self.cli_type = "gemini" if base == "gemini" else "agy"
        self.model = (sec.get("model") or "gemini-4-neon").strip()
        self.light_model = (sec.get("light_model") or "gemini-helium").strip()
        self.reasoning_effort = self._parse_effort(sec.get("reasoning_effort"), "reasoning_effort")
        self.light_reasoning_effort = self._parse_effort(sec.get("light_reasoning_effort"), "light_reasoning_effort")
        self.combat_large_units = sec.getint("combat_large_units", fallback=8)
        self.key = (sec.get("api_key") or "").strip()
        if self.key and (not self.key.isascii() or not self.key.isprintable() or " " in self.key):
            raise ValueError("Invalid gemini api_key")
        self.proxy = (sec.get("proxy") or "").strip()
        self.timeout = int((sec.get("timeout_seconds") or "180").strip())
        self.max_concurrent_ai = sec.getint("max_concurrent_ai", fallback=2)
        self.max_requests_per_minute = _opt_pos_int(sec, "max_requests_per_minute", default=10)
        self.daily_max_requests = _opt_pos_int(sec, "daily_max_requests", default=300)
        self.max_requests_per_match = _opt_pos_int(sec, "max_requests_per_match", default=40)
        raw_interval = (sec.get("min_interval_seconds") or "2.0").strip()
        self.min_interval_seconds = float(raw_interval) if raw_interval else 0.0
        self.invalid_reply_retries = sec.getint("invalid_reply_retries", fallback=1)
        self.max_response_bytes = sec.getint("max_response_bytes", fallback=32 * 1024 * 1024)
        self.log_ai_io = sec.getboolean("log_ai_io", fallback=True)
        self.auto_experience_summary = sec.getboolean("auto_experience_summary", fallback=True)
        if (self.timeout <= 0 or not 1 <= self.max_concurrent_ai <= 16
                or not 0 <= self.invalid_reply_retries <= 3
                or self.min_interval_seconds < 0 or self.max_response_bytes <= 0
                or self.combat_large_units < 0):
            raise ValueError("Invalid gemini_cli parameters")
        self.thinking = "enabled"
        self.output_limit = None
        self.budget = 10**15
        self.daily_budget = None
        self._phase_models = {}
        self._phase_efforts = {}
        for phase in ("planning", "combat", "combat_large", "production", "review"):
            pm = (sec.get(f"{phase}_model") or "").strip()
            if pm:
                self._phase_models[phase] = pm
            raw_pe = (sec.get(f"{phase}_reasoning_effort") or "").strip()
            if raw_pe:
                self._phase_efforts[phase] = self._parse_effort(raw_pe, f"{phase}_reasoning_effort")

    @staticmethod
    def _parse_effort(raw: str | None, field_name: str) -> str | None:
        val = (raw or "").strip().lower()
        if val in ("", "none", "off", "disabled", "default"):
            return None
        if val in ("low", "medium", "high", "xhigh", "extra", "max"):
            return val
        raise ValueError(f"Invalid {field_name}")

    def for_phase(self, phase_name: str, *, battle_units: int = 0, my_units: int | None = None):
        key = phase_name.lower()
        cloned = copy(self)
        if key == "planning":
            cloned.model = self._phase_models.get("planning", self.model)
            cloned.reasoning_effort = self._phase_efforts["planning"] if "planning" in self._phase_efforts else self.reasoning_effort
        elif key == "combat":
            if battle_units >= self.combat_large_units and (my_units is None or my_units >= 4):
                cloned.model = self._phase_models.get("combat_large", self.model)
                cloned.reasoning_effort = self._phase_efforts["combat_large"] if "combat_large" in self._phase_efforts else self.reasoning_effort
            else:
                cloned.model = self._phase_models.get("combat", self.light_model)
                cloned.reasoning_effort = self._phase_efforts["combat"] if "combat" in self._phase_efforts else self.light_reasoning_effort
        elif key in ("production", "review"):
            cloned.model = self._phase_models.get(key, self.light_model)
            cloned.reasoning_effort = self._phase_efforts[key] if key in self._phase_efforts else self.light_reasoning_effort
        return cloned


def tokens(usage):
    if not isinstance(usage, dict):
        return None
    hit = usage.get("prompt_cache_hit_tokens")
    miss = usage.get("prompt_cache_miss_tokens")
    output = usage.get("completion_tokens")
    details = usage.get("completion_tokens_details") or {}
    reasoning = details.get("reasoning_tokens", 0) if isinstance(details, dict) else 0
    if any(type(n) is not int or n < 0 for n in (hit, miss, output, reasoning)):
        return None
    if usage.get("prompt_tokens", hit + miss) != hit + miss or reasoning > output:
        return None
    return hit, miss, output, reasoning


class Meter:
    """Keep absolute account balances in memory only. Persist the match delta."""

    def __init__(self, history=None):
        self.rows = []
        self.pending = None
        self.limit = None
        self.max_requests = None
        self.blocked = []
        self.balance = None
        self.synced = False
        self.spent = 0
        if history:
            for event in history["blocked"]:
                self.blocked.append({key: event[key] for key in ("round", "country", "phase", "status")})
            for entry in history["requests"]:
                row = {k: entry[k] for k in ("round", "country", "phase", "model", "status",
                                             "ms", "hit", "miss", "output", "reasoning")}
                for k in ("round", "ms", "hit", "miss", "output", "reasoning"):
                    if row[k] is None and k not in ("round", "ms"):
                        continue
                    if type(row[k]) is not int or not 0 <= row[k] <= 10**15:
                        raise ValueError("Invalid usage history")
                if row["status"] == "thinking":
                    row["status"] = "restored"
                self.rows.append(row)
            # Carry forward the last saved estimate for pre-balance saves.
            self.spent = history.get("spent")
            if self.spent is None:
                self.spent = sum(r.get("cost") or 0 for r in history["requests"])
            if type(self.spent) is not int or not 0 <= self.spent <= 10**15:
                raise ValueError("Invalid saved amount")

    def update_balance(self, amount):
        if self.balance is not None:
            # A top-up must not refund this match's prior spending.
            delta = max(0, self.balance - amount)
            self.spent += delta
            DAILY_BUDGET.record(delta)
        self.balance = amount
        self.synced = True

    def within_budget(self, cfg, state, cid):
        provider = getattr(cfg, "provider", "deepseek")
        self.max_requests = getattr(cfg, "max_requests_per_match", None)
        if self.max_requests is not None and len(self.rows) >= self.max_requests:
            self.blocked.append(dict(round=state.round_state.round_number, country=cid,
                                     phase=state.round_state.phase.name, status="budget"))
            return False
        if not rate_limiter(provider).within_daily(getattr(cfg, "daily_max_requests", None)):
            self.blocked.append(dict(round=state.round_state.round_number, country=cid,
                                     phase=state.round_state.phase.name, status="rate_limit"))
            return False
        if provider == "gemini_cli":
            self.limit = None
            return True
        self.limit = cfg.budget
        if self.spent < self.limit and DAILY_BUDGET.within(cfg.daily_budget):
            return True
        self.blocked.append(dict(round=state.round_state.round_number, country=cid,
                                 phase=state.round_state.phase.name, status="budget"))
        return False

    def begin(self, cfg, state, cid):
        self.started = monotonic()
        self.synced = False
        self.pending = dict(round=state.round_state.round_number, country=cid,
                            phase=state.round_state.phase.name, model=cfg.model,
                            status="thinking", ms=0, hit=None, miss=None, output=None, reasoning=None)
        self.rows.append(self.pending)

    def finish(self, status, usage=None):
        row = self.pending
        if row is None:
            return
        self.pending = None
        row.update(status=status, ms=round((monotonic() - self.started) * 1000))
        counts = tokens(usage)
        if counts is not None:
            row["hit"], row["miss"], row["output"], row["reasoning"] = counts

    def export(self):
        return {"requests": [dict(row) for row in self.rows], "blocked": [dict(row) for row in self.blocked],
                "spent": self.spent}

    def summary(self):
        sums = {k: sum(row[k] or 0 for row in self.rows)
                for k in ("hit", "miss", "output", "reasoning", "ms")}
        return dict(sums, requests=len(self.rows), blocked=len(self.blocked),
                    max_requests=self.max_requests,
                    unknown=sum(row["hit"] is None and row["status"] != "thinking" for row in self.rows),
                    cost_yuan=self.spent / YUAN, balance_synced=self.synced,
                    balance_yuan=self.balance / YUAN if self.balance is not None else None,
                    budget_yuan=self.limit / YUAN if self.limit is not None else None)
