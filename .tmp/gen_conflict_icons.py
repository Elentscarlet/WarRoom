import math
import struct
import zlib
import numpy as np


def write_png(path: str, rgba: np.ndarray) -> None:
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[y].tobytes() for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def octagon_sdf(x: np.ndarray, y: np.ndarray, r: float) -> np.ndarray:
    # Regular octagon SDF centered at (0,0) with apothem r
    ax = np.abs(x)
    ay = np.abs(y)
    # Distance to axis-aligned faces and 45-deg bevel faces
    d_axis = np.maximum(ax, ay) - r
    d_diag = (ax + ay) / math.sqrt(2.0) - r * 1.08
    return np.maximum(d_axis, d_diag)


def render_conflict_icons(size: int = 256) -> None:
    coords = (np.arange(size, dtype=np.float32) + 0.5) / (size * 0.5) - 1.0
    yy, xx = np.meshgrid(coords, coords, indexing="ij")
    sdf = octagon_sdf(xx, yy, 0.88)

    # Anti-aliased alpha mask + subtle dark border
    px = 2.0 / size
    alpha = np.clip(0.5 - sdf / (px * 1.5), 0.0, 1.0)
    border_mask = np.clip(1.0 - np.abs(sdf + 0.025) / 0.035, 0.0, 1.0)

    # --- Front: glowing red-orange octagon with 12-point starburst ---
    rad = np.hypot(xx, yy)
    ang = np.arctan2(yy, xx)
    # 12 rays with slight alternating length
    ray_wave = 0.5 + 0.5 * np.cos(12.0 * ang)
    ray_alt = 0.82 + 0.18 * np.cos(6.0 * ang + 0.3)
    star_r = (0.28 + 0.58 * (ray_wave ** 2.6)) * ray_alt
    star = np.clip(1.0 - (rad / np.maximum(star_r, 1e-4)), 0.0, 1.0) ** 0.75
    core = np.clip(1.0 - rad / 0.36, 0.0, 1.0) ** 1.3
    glow = np.clip(1.0 - rad / 0.95, 0.0, 1.0) ** 1.4

    # Base deep red -> warm orange -> bright yellow-white core
    r_f = 0.68 + 0.27 * glow + 0.25 * star + 0.15 * core
    g_f = 0.14 + 0.36 * glow + 0.45 * star + 0.32 * core
    b_f = 0.10 + 0.08 * glow + 0.15 * star + 0.58 * core

    front = np.stack([r_f, g_f, b_f], axis=-1)
    front = np.clip(front, 0.0, 1.0)
    # Dark warm border
    border_col = np.array([0.22, 0.06, 0.04], dtype=np.float32)
    front = front * (1.0 - 0.55 * border_mask[..., None]) + border_col * (0.55 * border_mask[..., None])

    front_rgba = np.dstack([
        (front[..., 0] * 255).astype(np.uint8),
        (front[..., 1] * 255).astype(np.uint8),
        (front[..., 2] * 255).astype(np.uint8),
        (alpha * 255).astype(np.uint8),
    ])
    write_png(r"k:\Warroom\warroom\assets\resources\conflict_front.png", front_rgba)

    # --- Back: diagonal split red & steel-blue octagon ---
    # Stepped diagonal split matching reference
    split_val = xx + yy + 0.18 * np.tanh((xx - yy) * 4.0)
    t_split = np.clip(0.5 + split_val / 0.08, 0.0, 1.0)
    red_side = np.array([0.74, 0.22, 0.20], dtype=np.float32)
    blue_side = np.array([0.36, 0.42, 0.69], dtype=np.float32)
    back = red_side * (1.0 - t_split[..., None]) + blue_side * t_split[..., None]
    back_border = np.array([0.15, 0.14, 0.20], dtype=np.float32)
    back = back * (1.0 - 0.45 * border_mask[..., None]) + back_border * (0.45 * border_mask[..., None])

    back_rgba = np.dstack([
        (back[..., 0] * 255).astype(np.uint8),
        (back[..., 1] * 255).astype(np.uint8),
        (back[..., 2] * 255).astype(np.uint8),
        (alpha * 255).astype(np.uint8),
    ])
    write_png(r"k:\Warroom\warroom\assets\resources\conflict_back.png", back_rgba)
    print("Generated conflict_front.png and conflict_back.png")


if __name__ == "__main__":
    render_conflict_icons(256)
