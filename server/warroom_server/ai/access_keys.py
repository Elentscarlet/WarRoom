"""Server-managed AI access keys (hashed at rest) for gating DeepSeek AI mode."""

import argparse
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import secrets
from tempfile import NamedTemporaryFile
import threading

from . import llm_client


_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_LOCK = threading.Lock()


def keys_path() -> Path:
    return llm_client.CONFIG_PATH.with_name("ai_keys.json")


def _normalize(raw_key: str) -> str:
    return raw_key.strip().upper()


def _hash_key(normalized: str) -> str:
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _new_plaintext_key() -> str:
    parts = ["".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(3)]
    return "WR-" + "-".join(parts)


def _read_store(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "keys": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise ValueError("Invalid ai_keys.json format")
    return data


def _write_store(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(text.encode("utf-8"))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def has_configured_keys(path: Path | None = None) -> bool:
    return (path or keys_path()).exists()


def generate_keys(
    count: int = 5,
    *,
    max_uses: int = 0,
    note: str = "",
    path: Path | None = None,
) -> list[str]:
    if type(count) is not int or not 1 <= count <= 500:
        raise ValueError("count must be an integer between 1 and 500")
    if type(max_uses) is not int or max_uses < 0:
        raise ValueError("max_uses must be a non-negative integer")
    target = path or keys_path()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    created: list[str] = []
    with _LOCK:
        store = _read_store(target)
        existing_hashes = {item.get("hash") for item in store["keys"] if isinstance(item, dict)}
        while len(created) < count:
            plain = _new_plaintext_key()
            digest = _hash_key(plain)
            if digest in existing_hashes:
                continue
            existing_hashes.add(digest)
            store["keys"].append({
                "id": plain[:7],
                "hash": digest,
                "max_uses": max_uses,
                "used": 0,
                "revoked": False,
                "note": note.strip(),
                "created_at": now,
            })
            created.append(plain)
        _write_store(target, store)
    return created


def verify_key(
    raw_key: object,
    *,
    consume: bool = False,
    path: Path | None = None,
) -> tuple[bool, str]:
    target = path or keys_path()
    if not isinstance(raw_key, str) or not raw_key.strip():
        return False, "请输入 AI 密钥。"
    normalized = _normalize(raw_key)
    digest = _hash_key(normalized)
    with _LOCK:
        try:
            store = _read_store(target)
        except (OSError, ValueError):
            return False, "服务端 AI 密钥配置无效。"
        matched = None
        for entry in store["keys"]:
            stored_hash = entry.get("hash") if isinstance(entry, dict) else None
            if isinstance(stored_hash, str) and hmac.compare_digest(stored_hash, digest):
                matched = entry
                break
        if matched is None:
            return False, "AI 密钥无效。"
        if matched.get("revoked"):
            return False, "该 AI 密钥已停用。"
        max_uses = int(matched.get("max_uses", 0))
        used = int(matched.get("used", 0))
        if max_uses > 0 and used >= max_uses:
            return False, "该 AI 密钥的使用次数已用尽。"
        if consume:
            matched["used"] = used + 1
            _write_store(target, store)
        return True, str(matched.get("id", ""))


def revoke_key(identifier: str, *, path: Path | None = None) -> int:
    target = path or keys_path()
    normalized = _normalize(identifier)
    digest = _hash_key(normalized)
    revoked = 0
    with _LOCK:
        store = _read_store(target)
        for entry in store["keys"]:
            if not isinstance(entry, dict) or entry.get("revoked"):
                continue
            stored_hash = entry.get("hash", "")
            if (isinstance(stored_hash, str) and hmac.compare_digest(stored_hash, digest)) or (
                str(entry.get("id", "")).upper() == normalized
            ):
                entry["revoked"] = True
                revoked += 1
        if revoked:
            _write_store(target, store)
    return revoked


def list_keys(path: Path | None = None) -> list[dict]:
    target = path or keys_path()
    with _LOCK:
        store = _read_store(target)
        return [
            {k: entry.get(k) for k in ("id", "used", "max_uses", "revoked", "note", "created_at")}
            for entry in store["keys"]
            if isinstance(entry, dict)
        ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="管理 WarRoom 服务端 AI 访问密钥")
    sub = parser.add_subparsers(dest="cmd", required=True)

    gen = sub.add_parser("generate", help="生成一批新的 AI 访问密钥")
    gen.add_argument("-n", "--count", type=int, default=5, help="生成数量（默认 5）")
    gen.add_argument("--max-uses", type=int, default=0, help="每个密钥最多开局次数，0 表示不限")
    gen.add_argument("--note", default="", help="批次备注")

    sub.add_parser("list", help="列出已有密钥摘要（不显示明文）")

    rev = sub.add_parser("revoke", help="停用指定密钥（支持完整密钥或前缀 ID）")
    rev.add_argument("key", help="完整密钥（WR-XXXX-XXXX-XXXX）或前缀 ID（WR-XXXX）")

    args = parser.parse_args(argv)
    if args.cmd == "generate":
        keys = generate_keys(args.count, max_uses=args.max_uses, note=args.note)
        print(f"已生成 {len(keys)} 个 AI 密钥（已哈希保存至 {keys_path()}，明文仅显示本次）：")
        for item in keys:
            print(item)
        return 0
    if args.cmd == "list":
        rows = list_keys()
        if not rows:
            print("尚未生成任何 AI 密钥。")
            return 0
        for row in rows:
            limit = "不限" if not row["max_uses"] else str(row["max_uses"])
            state = "已停用" if row["revoked"] else "有效"
            note = f"  备注: {row['note']}" if row["note"] else ""
            print(f"{row['id']}  [{state}]  已用 {row['used']}/{limit}  创建 {row['created_at']}{note}")
        return 0
    if args.cmd == "revoke":
        count = revoke_key(args.key)
        print(f"已停用 {count} 个密钥。" if count else "未找到匹配的未停用密钥。")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
