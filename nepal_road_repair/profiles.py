"""Oriented RGB profiles and the tiny CPU classifier. Pure NumPy, no ML runtime."""

from pathlib import Path
from functools import lru_cache
import json
import numpy as np

STRIP = np.arange(-7, 7.01, 1.0, dtype=np.float32)
ALONG = np.arange(-3, 3.01, 1.5, dtype=np.float32)


def sample(image, pixel, tangent, metres, shifts):
    """Bilinear RGB samples at a strip of candidates. Pixel coordinates are centre-based, y down.
    Tangent is expressed in raster x,y. Return N x offsets x 15 x 5 x 3 and a validity mask."""
    lateral = STRIP[None, :] + np.asarray(shifts, dtype=np.float32)[:, None]
    p = np.asarray(pixel, dtype=np.float32)
    t = np.asarray(tangent, dtype=np.float32) / metres
    x = (
        p[:, 0, None, None, None]
        + t[:, 0, None, None, None] * ALONG
        - t[:, 1, None, None, None] * lateral[None, :, :, None]
    )
    y = (
        p[:, 1, None, None, None]
        + t[:, 1, None, None, None] * ALONG
        + t[:, 0, None, None, None] * lateral[None, :, :, None]
    )
    h, w = image.shape[:2]
    valid = (x >= 0) & (x < w - 1) & (y >= 0) & (y < h - 1)
    u = np.clip(x.astype(np.int32), 0, w - 2)
    v = np.clip(y.astype(np.int32), 0, h - 2)
    a = (x - u.astype("f"))[..., None]
    b = (y - v.astype("f"))[..., None]
    c00 = image[v, u]
    c10 = image[v, u + 1]
    c01 = image[v + 1, u]
    c11 = image[v + 1, u + 1]
    if image.shape[-1] == 4:
        for cell in (c00, c10, c01, c11):
            valid &= cell[..., 3] > 0
    z = (c00[..., :3] * (1 - a) + c10[..., :3] * a) * (1 - b) + (
        c01[..., :3] * (1 - a) + c11[..., :3] * a
    ) * b
    return z / 255.0, valid.all(axis=(-1, -2))


def inputs(rgb):
    """N x 15 across x 5 along x 3 bands, intensities scaled to 0..1."""
    y = rgb.mean(axis=-1)
    grey = y.mean(axis=-1)
    rough = y.std(axis=-1)
    centre = grey[:, 6:9].mean(axis=1, keepdims=True)
    col = rgb.mean(axis=2)
    green = col[:, :, 1] - (col[:, :, 0] + col[:, :, 2]) / 2
    return np.concatenate(
        [grey - centre, centre, rough, green[:, ::2], np.abs(grey[:, :7] - grey[:, 14:7:-1])],
        axis=1,
    )


@lru_cache(maxsize=1)
def model():
    params = json.loads(Path(__file__).with_name("hillnet.json").read_text(encoding="utf-8"))
    return [(np.asarray(w, dtype="f"), np.asarray(b, dtype="f")) for w, b in params["layers"]]


def predict(rgb):
    x = inputs(rgb)
    layers = model()
    for j, (w, b) in enumerate(layers):
        x = np.einsum("ij,jk->ik", x, w, optimize=False) + b
        if j < len(layers) - 1:
            x = np.maximum(0, x)
    return 1 / (1 + np.exp(-np.clip(x[:, 0], -30, 30)))
