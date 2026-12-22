"""Account balance changes per match. Money is stored in billionths of one yuan."""

from decimal import Decimal
from time import monotonic
from urllib.parse import urlsplit


YUAN = 10**9


def _amount(raw, scale):
    value = Decimal(raw) * scale
    if not value.is_finite() or not 0 <= value <= 10**15 or value != int(value):
        raise ValueError("Invalid amount")
    return int(value)


class Settings:
    def __init__(self, config):
        api = config["deepseek"]
        self.log_ai_io = api.getboolean("log_ai_io", fallback=True)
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
        if (self.thinking not in ("enabled", "disabled") or self.timeout <= 0
                or (self.output_limit is not None and self.output_limit <= 0)):
            raise ValueError("Invalid model parameters")
        self.balance_path = api["balance_path"]
        if not self.balance_path.startswith("/") or self.balance_path.startswith("//"):
            raise ValueError("Invalid balance path")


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
            self.spent += max(0, self.balance - amount)
        self.balance = amount
        self.synced = True

    def within_budget(self, cfg, state, cid):
        self.limit = cfg.budget
        if self.spent < self.limit:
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
