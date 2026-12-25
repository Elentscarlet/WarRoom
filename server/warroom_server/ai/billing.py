"""Account balance changes per match. Money is stored in billionths of one yuan."""

from copy import copy
from datetime import datetime, timezone
from decimal import Decimal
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


def _amount(raw, scale):
    value = Decimal(raw) * scale
    if not value.is_finite() or not 0 <= value <= 10**15 or value != int(value):
        raise ValueError("Invalid amount")
    return int(value)


class Settings:
    def __init__(self, config):
        api = config["deepseek"]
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

    def for_phase(self, phase_name: str, *, battle_units: int = 0):
        key = phase_name.lower()
        if key not in self._phase_thinking:
            return self
        cloned = copy(self)
        mode = self._phase_thinking[key]
        if mode == "auto":
            if self.thinking == "enabled" and battle_units >= 8:
                cloned.thinking = "enabled"
                cloned.reasoning_effort = self._phase_effort[key] or "low"
            else:
                cloned.thinking = "disabled"
                cloned.reasoning_effort = None
        else:
            cloned.thinking = mode
            cloned.reasoning_effort = self._phase_effort[key]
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
                    unknown=sum(row["hit"] is None and row["status"] != "thinking" for row in self.rows),
                    cost_yuan=self.spent / YUAN, balance_synced=self.synced,
                    balance_yuan=self.balance / YUAN if self.balance is not None else None,
                    budget_yuan=self.limit / YUAN if self.limit is not None else None)
