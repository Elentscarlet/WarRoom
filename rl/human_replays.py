"""Inspect local human victories or stream pre-action training examples into JSONL."""

import argparse
import json
from pathlib import Path

from server.warroom_server.human_replay import transitions
from server.warroom_server.match_history import history_path


def examples(record):
    """Keep terminal and future information out of policy inputs."""
    human = record["human_country"]
    if (human, record["winner"]) not in {("GER", "axis"), ("SOV", "allies")}:
        raise ValueError("Expected an Eastern Front human victory")
    for step, (before, choice, _) in enumerate(transitions(record), 1):
        yield {
            "match_id": record["match_id"], "step": step,
            "human_country": human, "ai_mode": record["ai_mode"],
            "resumed": record["resumed"], "observation": before, "action": choice,
        }


def main():
    parser = argparse.ArgumentParser(description="回看东线真人胜局，导出行为克隆样本")
    parser.add_argument("source", nargs="?", type=Path, default=history_path().parent / "human_wins",
                        help="胜局文件或目录，默认不递归读取续局")
    parser.add_argument("--action", help="只选择某类操作，如 submit_planning")
    parser.add_argument("--output", type=Path, help="写入新的 JSONL 文件，省略时显示时间线")
    args = parser.parse_args()
    paths = sorted(args.source.glob("*.json")) if args.source.is_dir() else [args.source]
    if not paths or not args.source.exists():
        parser.error("未找到胜局回放")
    count = 0
    output = args.output.open("x", encoding="utf-8") if args.output else None
    try:
        for path in paths:
            record = json.loads(path.read_text(encoding="utf-8"))
            if not output:
                print(f"{record['match_id']}  {record['human_country']} vs {record['ai_mode']}  "
                      f"{record['rounds']} 轮  {record['reason']}")
            for row in examples(record):
                view, action = row["observation"], row["action"]
                if args.action and action["type"] != args.action:
                    continue
                count += 1
                if output:
                    output.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                else:
                    print(f"  {row['step']:4d}  R{view['round_number']}  {view['phase']}  "
                          f"{json.dumps(action, ensure_ascii=False)}")
    finally:
        if output:
            output.close()
    print(f"共 {len(paths)} 局，{count} 条操作")


if __name__ == "__main__":
    main()
