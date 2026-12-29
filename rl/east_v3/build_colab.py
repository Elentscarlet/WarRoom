"""Build self-contained Colab V3 bundle (`Warroom-East-v3.2.zip` + `Warroom-East-v3.2.ipynb`)."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import zipfile


REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "dist" / "colab_east_v32"


def _add_tree(z: zipfile.ZipFile, src_dir: Path, arc_prefix: str, suffixes: tuple[str, ...]) -> int:
    count = 0
    for p in sorted(src_dir.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        if p.suffix.lower() not in suffixes:
            continue
        rel = p.relative_to(src_dir).as_posix()
        z.write(p, f"{arc_prefix}/{rel}")
        count += 1
    return count


def build_opening_bundle(weights_path: Path | None = None) -> tuple[Path, Path, str]:
    """Initialize all six policies and critics without touching existing checkpoints."""
    import numpy as np
    import torch
    from .league import LeagueV3

    with TemporaryDirectory() as tmp:
        league = LeagueV3(tmp)
        source = weights_path or Path(__file__).with_name("v32_best.npz")
        with np.load(source, allow_pickle=False) as data:
            for key, net in league.models.items():
                prefix = "_".join(key) + "/"
                weights = {k: torch.from_numpy(data[prefix + k]) for k in net.state_dict()}
                if not torch.equal(weights["adj"], net.adj.cpu()) or not all(torch.isfinite(t).all() for t in weights.values()):
                    raise ValueError(f"Incompatible weights for {key}")
                net.load_state_dict(weights)
                league.save(key)
        digest = hashlib.sha256(source.read_bytes()).hexdigest() if weights_path else None
        return build_colab_v3(Path(tmp), opening_training=not weights_path, oil_start=digest)


def build_colab_v3(starter_dir: Path | None = None, *, opening_training=False, oil_start=None) -> tuple[Path, Path, str]:
    output = OUT_DIR.with_name("colab_east_v32_openings") if opening_training else OUT_DIR
    if oil_start:
        output = OUT_DIR.with_name(f"colab_east_v32_oil_{oil_start[:8]}")
    output.mkdir(parents=True, exist_ok=True)
    zip_path = output / "Warroom-East-v3.2.zip"
    nb_path = output / "Warroom-East-v3.2.ipynb"
    save_name = "east108_v32_openings" if opening_training else "east106_v32"
    description = ("从当前 V3.2 权重开始，优化器和步数从零初始化，默认只训练德国。"
                   if opening_training else "德苏交替训练。")
    if oil_start:
        save_name = f"east_v32_oil_{oil_start[:8]}"
        description = (f"从指定权重（SHA-256 `{oil_start}`）初始化德苏双方。"
                       "首次训练的优化器和步数从零开始，此后恢复独立目录中的检查点。")
    local_save = save_name if oil_start else ("east108_v32_openings" if opening_training else "warroom_v32_save")

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        # Ensure `server` is a regular package inside Colab working directory.
        z.writestr("server/__init__.py", "")
        z.writestr("rl/__init__.py", "")
        _add_tree(z, REPO_ROOT / "server" / "warroom_server", "server/warroom_server", (".py", ".md"))
        _add_tree(z, REPO_ROOT / "warroom" / "data", "warroom/data", (".json",))
        _add_tree(z, REPO_ROOT / "rl" / "east_v3", "rl/east_v3", (".py",))
        z.write(REPO_ROOT / "rl/east_v3/v31_best.npz", "rl/east_v3/v31_best.npz")
        z.write(REPO_ROOT / "rl/east_v3/v32_pilot.npz", "rl/east_v3/v32_pilot.npz")
        z.write(REPO_ROOT / "rl/east_v3/v32_best.npz", "rl/east_v3/v32_best.npz")
        if starter_dir and starter_dir.is_dir():
            for pt in sorted(starter_dir.glob("east_v32_*.pt")):
                z.write(pt, f"rl/east_v3/starters/{pt.name}")

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()

    cells = [
        (
            "markdown",
            "# Warroom 东线 V3.2 · 德苏对练\n\n"
            f"上传配套的 Warroom-East-v3.2.zip。建议新建 GPU 运行时。默认保存到独立的 {save_name} 目录。\n\n"
            f"{description}每次更新战略、生产、战斗模型。每 8 次更新依次对阵当前模型、冻结 V3.1、历史、当前、最佳、历史、当前、最佳。历史或最佳尚未生成时用 V3.1。决策树不参与默认对练，仍用于基准评估和提供候选方案。\n\n"
            "每 32 局混合训练含 4 局高油（3 或 4 油）、4 局低油（0 或 1 油）。只指定对手首轮竞价，调兵仍由对手决定。德国另外面对两套苏联 3 油开局各 4 局，其余局自由规划。\n\n"
            "每 4 次更新分别对阵固定 V3.1，每国 32 局，胜计 1 分、平计半分。best 目录保留得分最高的各国检查点。正式验收请换全新种子并扩大样本。导出的权重包内含各国最佳模型组成的 v32_best.npz 和续训文件。\n",
        ),
        (
            "code",
            "import hashlib, io, os, pathlib, sys, zipfile\n"
            "from google.colab import files\n\n"
            "os.environ['OPENBLAS_NUM_THREADS'] = '1'\n"
            "os.environ['OMP_NUM_THREADS'] = '1'\n\n"
            "uploaded = files.upload()\n"
            "zip_name = next(k for k in uploaded if k.endswith('.zip'))\n"
            "got_sha = hashlib.sha256(uploaded[zip_name]).hexdigest()\n"
            f"print('Uploaded:', zip_name, 'SHA256:', got_sha)\n"
            f"assert got_sha == '{sha}', 'ZIP SHA-256 mismatch!'\n"
            "WORK = pathlib.Path('/content/warroom_v32')\n"
            "WORK.mkdir(parents=True, exist_ok=True)\n"
            "with zipfile.ZipFile(io.BytesIO(uploaded[zip_name])) as z:\n"
            "    z.extractall(WORK)\n"
            "os.chdir(WORK)\n"
            "sys.path.insert(0, str(WORK))\nos.environ['WARROOM_DATA_DIR'] = str(WORK / 'warroom/data')\n"
            "print('Extracted to', WORK)\n",
        ),
        (
            "code",
            "USE_DRIVE = True\n"
            "if USE_DRIVE:\n"
            "    from google.colab import drive\n"
            "    drive.mount('/content/drive')\n"
            f"    SAVE = '/content/drive/MyDrive/WarroomRL/{save_name}'\n"
            "else:\n"
            f"    SAVE = '/content/{local_save}'\n\n"
            "import torch\n"
            "print('CUDA:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')\n\n"
            "from rl.east_v3 import workflow\n"
            "league = workflow.resume(SAVE)\n",
        ),
        (
            "code",
            "# TARGET 是每个模型的累计更新次数。可先用 GAMES=8 验证流程。\n"
            "TARGET = 24\n"
            "GAMES = 32\n"
            "WARMUP_GAMES = 32\n"
            f"ADAPT_SOVIET = {not opening_training}\n\n"
            "workflow.train_to(league, target=TARGET, games=GAMES, warmup_games=WARMUP_GAMES, adapt_soviet=ADAPT_SOVIET)\n",
        ),
        (
            "code",
            "# 单列高油、低油等对手，德国另测两套苏联 3 油开局\n"
            "workflow.benchmark(league, cid='GER', n=32, seed=94000000)\n"
            "workflow.benchmark(league, cid='SOV', n=32, seed=94000000)\n",
        ),
        (
            "code",
            "# 用游戏的 CPU 推理对比试训模型。每个种子交换德苏，先跑 8 对，验收建议 100 对以上。\n"
            "from rl.east_v3.evaluate import compare\n"
            "best = league.export_npz(WORK / 'v32_best.npz', best=True)\n"
            "results = compare(best, baseline='pilot', pairs=8, seed=97000000)\n",
        ),
        (
            "code",
            "from google.colab import files\n"
            "out_zip = workflow.export(league, '/content/Warroom-East-v3.2-weights.zip')\n"
            "print('Exported:', out_zip)\n"
            "files.download(out_zip)\n",
        ),
    ]

    nb = {
        "nbformat": 4,
        "nbformat_minor": 4,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "accelerator": "GPU",
        },
        "cells": [
            {
                "cell_type": kind,
                "metadata": {},
                "source": [line + "\n" for line in src.splitlines()],
                **({"execution_count": None, "outputs": []} if kind == "code" else {}),
            }
            for kind, src in cells
        ],
    }
    nb_path.write_text(json.dumps(nb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return zip_path, nb_path, sha


def find_starter_dir() -> Path | None:
    dist = REPO_ROOT / "dist"
    for folder in (dist / "archive" / "training" / "v32_pilot", dist / "v32_pilot"):
        if any(folder.glob("east_v32_*.pt")):
            return folder
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    start = parser.add_mutually_exclusive_group()
    start.add_argument("--from-live", action="store_true", help="Build German training kit from v32_best.npz")
    start.add_argument("--from-weights", type=Path, help="Build an isolated mixed-bid training kit from a full NPZ")
    args = parser.parse_args()
    if args.from_live or args.from_weights:
        zp, np_, digest = build_opening_bundle(args.from_weights)
    else:
        zp, np_, digest = build_colab_v3(find_starter_dir())
    print(f"Built {zp} ({zp.stat().st_size/1024:.1f} KB) SHA-256={digest}")
    print(f"Built {np_}")
