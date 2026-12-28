"""Bundle the V3.3 experiment, immutable opponent weights and a matching Colab notebook."""

import hashlib
import json
import zipfile
from pathlib import Path

from rl.east_v3.build_colab import _add_tree

from .train import BASE, BASE_HASH

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "dist/v33_anchored"
OUT = ROOT / "dist/colab_east_v33"


def notebook(digest):
    cells = [
        (
            "markdown",
            "# Warroom 东线 V3.3 续训\n\n上传配套 ZIP。从第 12 步继续训练到第 24 步。德国训练对手中一半为 V3.2，另一半为 3、4、5 油突袭 G9 后由冻结 V3.3 接管的苏联。对局模拟使用 CPU，网络更新自动使用可用的 GPU。结果暂存在运行时中，请在断开前下载。",
        ),
        (
            "code",
            f"""import hashlib, io, pathlib, sys, tempfile, zipfile, subprocess, shutil
from google.colab import files

uploaded = files.upload()
data = next(v for k, v in uploaded.items() if k.endswith('.zip'))
assert hashlib.sha256(data).hexdigest() == '{digest}', '请上传与笔记本配套的 ZIP'
work = pathlib.Path(tempfile.mkdtemp(prefix='east_v33_'))
with zipfile.ZipFile(io.BytesIO(data)) as archive:
    archive.extractall(work)
run = work / 'dist/v33_continued'
shutil.copytree(work / 'dist/v33_anchored', run)
print(work)""",
        ),
        (
            "code",
            """steps, workers, holdout = 24, 2, 139000000
subprocess.run([sys.executable, '-u', '-m', 'rl.east_v33.train',
                '--out', str(run), '--steps', str(steps), '--workers', str(workers),
                '--holdout-seed', str(holdout), '--opponent-pool', 'g9', '--control'], cwd=work, check=True)""",
        ),
        (
            "code",
            """result = shutil.make_archive(str(work / 'Warroom-East-v3.3-continued'), 'zip', run)
files.download(result)""",
        ),
    ]
    return {
        "nbformat": 4,
        "nbformat_minor": 4,
        "metadata": {"kernelspec": {"display_name": "Python 3", "name": "python3"}},
        "cells": [
            dict(
                cell_type=kind,
                metadata={},
                source=src.splitlines(True),
                **({"outputs": [], "execution_count": None} if kind == "code" else {}),
            )
            for kind, src in cells
        ],
    }


def build():
    if hashlib.sha256(BASE.read_bytes()).hexdigest() != BASE_HASH:
        raise ValueError("Restore frozen V3.2 weights before packaging")
    OUT.mkdir(exist_ok=True, parents=True)
    package = OUT / "Warroom-East-v3.3.zip"
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for folder in ("rl", "server"):
            z.writestr(folder + "/__init__.py", "")
        for folder in ("rl/east_v3", "rl/east_v33", "server/warroom_server"):
            _add_tree(z, ROOT / folder, folder, (".py", ".md"))
        _add_tree(z, ROOT / "warroom/data", "warroom/data", (".json",))
        for p in (
            BASE,
            ROOT / "server/tests/test_east_v33.py",
            RUN / "resume.pt",
            RUN / "v33_best.npz",
            RUN / "holdout.json",
            RUN / "search_only.json",
            *sorted(RUN.glob("step*.npz")),
            *sorted(RUN.glob("validate*.json")),
        ):
            z.write(p, p.relative_to(ROOT).as_posix())
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    package.with_suffix(".ipynb").write_text(
        json.dumps(notebook(digest), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(package, digest)


if __name__ == "__main__":
    build()
