# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
DATA_DIR = ROOT / "warroom" / "data"

datas = [
    (str(p), "warroom/data")
    for p in sorted(DATA_DIR.glob("*.json"))
]
datas += [
    (str(p), "server/warroom_server/ai/rules")
    for p in sorted((ROOT / "server/warroom_server/ai/rules").glob("*.md"))
]
for weights in ("v31_best.npz", "v32_best.npz"):
    datas.append((str(ROOT / "rl/east_v3" / weights), "rl/east_v3"))
datas.append((str(ROOT / "rl/east_v33/v33_best.npz"), "rl/east_v33"))

a = Analysis(
    [str(ROOT / "packaging" / "server_entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "server.warroom_server.transport",
        "server.warroom_server.scenarios",
        "server.warroom_server.ai.access_keys",
        "server.warroom_server.ai.billing",
        "server.warroom_server.ai.context",
        "server.warroom_server.ai.decision",
        "server.warroom_server.ai.experience",
        "server.warroom_server.ai.io_log",
        "server.warroom_server.ai.llm_client",
        "server.warroom_server.ai.manager",
        "server.warroom_server.ai.report",
        "server.warroom_server.game.engine",
        "server.warroom_server.game.models",
        "server.warroom_server.game.phases",
        "server.warroom_server.game.state",
        "server.warroom_server.game.economy",
        "server.warroom_server.game.movement",
        "server.warroom_server.game.combat_session",
        "server.warroom_server.game.refit",
        "server.warroom_server.game.morale",
        "server.warroom_server.game.production",
        "server.warroom_server.game.replay",
        "rl.east_v3.combat_solver",
        "rl.east_v3.env",
        "rl.east_v3.front",
        "rl.east_v3.inference",
        "rl.east_v3.movement_search",
        "rl.east_v3.search",
        "rl.east_v33.runtime",
        "rl.east_v33.player",
        "rl.east_v33.micro",
        "rl.east_v33.search",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["torch", "PIL", "shapely", "tkinter", "unittest", "pydoc", "test"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="warroom-server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="warroom-server",
)
