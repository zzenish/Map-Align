"""Image-only evidence along an existing road corridor. No reference geometry is accepted.
SPDX-License-Identifier: GPL-3.0-or-later
"""

from dataclasses import dataclass, replace
from pathlib import Path
import math
import numpy as np
from osgeo import gdal
from qgis.core import QgsRectangle
from . import engine as en, profiles


class Scene:
    """Bounded windows of locally reprojected 8-bit RGB. Never download tiles or write the source."""

    def __init__(self, path, crs):
        self.path = Path(path)
        if self.path.suffix.lower() not in (".tif", ".tiff") or not self.path.is_file():
            raise ValueError(
                "Select a local georeferenced RGB GeoTIFF. Web tiles are unsupported."
            )
        src = self.src = gdal.Open(str(self.path), gdal.GA_ReadOnly)
        if (
            src is None
            or src.GetDriver().ShortName != "GTiff"
            or not src.GetProjection()
            or not src.GetGeoTransform(can_return_null=True)
        ):
            raise ValueError("GeoTIFF needs a CRS and an affine geotransform.")
        if src.RasterCount not in (3, 4) or (
            src.RasterCount == 4
            and src.GetRasterBand(4).GetColorInterpretation() != gdal.GCI_AlphaBand
        ):
            raise ValueError(
                "Use three RGB bands, optionally with an alpha mask. Export RGB first."
            )
        for n, color in enumerate(
            (gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand), 1
        ):
            b = src.GetRasterBand(n)
            if b.DataType != gdal.GDT_Byte or b.GetColorInterpretation() not in (
                gdal.GCI_Undefined,
                color,
            ):
                raise ValueError(
                    "Export an 8-bit RGB GeoTIFF first, with bands red, green and blue in order."
                )
        crswkt = crs.toWkt()
        probe = gdal.AutoCreateWarpedVRT(src, None, crswkt)
        if not probe:
            raise ValueError("Cannot transform the image into the road CRS.")
        resolution = abs(probe.GetGeoTransform()[1])
        if not 0.01 <= resolution <= 1.01:
            raise ValueError(
                f"Estimated pixel size {resolution:.2f} m. Use imagery between 0.01 and 1.0 m/pixel."
            )
        self.res = max(0.4, resolution)
        self.vrt = gdal.Warp(
            "",
            src,
            format="VRT",
            dstSRS=crswkt,
            xRes=self.res,
            yRes=self.res,
            resampleAlg="average" if resolution < 0.3 else "bilinear",
            dstAlpha=True,
            warpOptions=["UNIFIED_SRC_NODATA=YES"],
            errorThreshold=0.0,
        )
        if not self.vrt or self.vrt.RasterCount != 4:
            raise ValueError("RGB warp failed. Check the CRS and masks.")
        self.x, _, _, self.y, _, _ = self.vrt.GetGeoTransform()
        self.w = self.vrt.RasterXSize
        self.h = self.vrt.RasterYSize
        self.extent = QgsRectangle(
            self.x, self.y - self.h * self.res, self.x + self.w * self.res, self.y
        )

    def score(self, pos, tangent, shifts, paired=False):
        r = self.res
        pixel = (pos - [self.x, self.y]) / [r, -r] - 0.5
        margin = int(np.ceil((max(shifts) + 12) / r))
        a, b = np.maximum(np.floor(pixel.min(axis=0)).astype(np.int64) - margin, 0)
        c, d = np.minimum(
            np.ceil(pixel.max(axis=0)).astype(np.int64) + margin, [self.w, self.h]
        )
        if c - a < 3 or d - b < 3:
            empty = np.zeros((len(pos), len(shifts)), np.float32)
            val = np.zeros(len(pos), bool)
            return (empty, val, empty, empty) if paired else (empty, val)
        buf = self.vrt.ReadAsArray(int(a), int(b), int(c - a), int(d - b))
        if buf is None:
            raise ValueError("Cannot read raster window.")
        image = buf.transpose(1, 2, 0).copy()
        image[image[:, :, :3].max(axis=2) < 3, 3] = 0
        # Positive shifts point right of travel in XY.
        rgb, valid = profiles.sample(
            image, pixel - [a, b], tangent * [1, -1], r, shifts
        )
        strips = rgb.reshape(-1, 15, 5, 3)
        p = (
            (profiles.predict(strips) + profiles.predict(strips[:, ::-1])) * 0.5
        ).reshape(valid.shape)
        # Reject insufficient cover, extreme shadow, featureless bright fields and saturation.
        mid = rgb[:, :, 6:9].mean(axis=(2, 3, 4))
        bg = rgb[:, :, [0, 1, 2, -3, -2, -1]].mean(axis=(2, 3, 4))
        clipped = (rgb[:, :, 6:9].min(axis=-1) > 0.985).mean(axis=(2, 3))
        ok = valid.all(axis=1)
        p[
            (mid < 0.135)
            | (mid > 0.975)
            | (clipped > 0.65)
            | (np.abs(mid - bg) < 0.043)
        ] = 0
        p[~ok] = 0
        if paired:
            from .centre import banks

            quality, width, contrast = banks(rgb, p)
            return quality, ok, width, contrast
        return p, ok


def interpolate(arc, xy, s):
    return np.column_stack([np.interp(s, arc, v) for v in xy.T])


def smooth(v, r):
    kernel = np.arange(1, r + 2, dtype=float)
    kernel = np.r_[kernel, kernel[-2::-1]]
    return np.convolve(
        np.pad(v, (r, r), mode="edge"), kernel / kernel.sum(), mode="valid"
    )


def path_fit(p, shifts, step, unsafe):
    """Penalised Viterbi fit. Zero is always a valid state, including over holes in coverage."""
    n, m = p.shape
    centre = m // 2
    cost = (shifts[:, None] - shifts[None, :]) ** 2
    cost = 0.30 * cost / max(1, step)
    cost[np.abs(shifts[:, None] - shifts[None, :]) > step * 0.61] = 1e5
    gain = p - 0.009 * np.abs(shifts)
    gain[:, centre] += 0.025
    gain[unsafe, :] = -1e4
    gain[:, centre] = p[:, centre] + 0.025
    trace = np.zeros((n, m), np.int16)
    v = np.full(m, -1e5)
    v[centre] = 0
    ar = np.arange(m)
    for i in range(1, n):
        scores = v[:, None] - cost
        trace[i] = np.argmax(scores, axis=0)
        v = scores[trace[i], ar] + gain[i]
    j = np.full(n, centre, dtype=np.int16)
    for i in range(n - 1, 0, -1):
        j[i - 1] = trace[i, j[i]]
    return j


@dataclass
class Finding:
    key: str
    status: str
    why: str
    geom: object = None
    observed: list = None
    moved: float = 0.0
    before: float = 0.0
    after: float = 0.0
    supported: float = 0.0
    peak: float = 0.0
    focus: object = None
    checks: object = None


def analyse(e, scene, net, limit, threshold, tick=None):
    from .centre import find

    return find(e, scene, net, limit, threshold, tick)


def detect(ds, raster, limit=6.0, threshold=0.60, progress=None):
    if not (2 <= limit <= 10 and 0.45 <= threshold <= 0.95):
        raise ValueError("Invalid AI parameters.")
    if len(ds.edges) > 20000 or sum(e.g.length() for e in ds.edges.values()) > 500000:
        raise ValueError(
            "Work in local batches up to 20,000 edges and 500 km of roads."
        )
    scene = Scene(raster, ds.crs)
    net = en.Network(ds.edges)
    if not any(scene.extent.intersects(e.g.boundingBox()) for e in ds.edges.values()):
        raise ValueError(
            "Roads and imagery do not overlap. Check the CRS and footprint."
        )
    findings = {}
    for i, e in enumerate(ds.edges.values()):

        def tick():
            if progress:
                progress(i, len(ds.edges))

        tick()
        findings[e.key] = analyse(e, scene, net, limit, threshold, tick)
    # A pair can collide even when each candidate was safe against the original.
    changed = {
        k: replace(ds.edges[k], g=f.geom)
        for k, f in findings.items()
        if f.status == "ADJUST"
    }
    updated = en.Network({**ds.edges, **changed})
    for k, e in changed.items():
        if en.changes_crossings(updated, ds.edges[k], e.g):
            findings[k].status = "REVIEW"
            findings[k].geom = None
            findings[k].why = "Candidate pair conflict"
    return findings


def heatmap(source, dest, progress=None):
    """Independent eight-direction scan on a 2 m output grid. No road vector input."""
    from osgeo import osr
    from qgis.core import QgsCoordinateReferenceSystem
    from uuid import uuid4

    dest = Path(dest)
    if (
        dest.suffix.lower() not in (".tif", ".tiff")
        or dest.exists()
        or not dest.parent.is_dir()
    ):
        raise ValueError("Choose a new .tif file in an existing folder.")
    if not Path(source).is_file() or Path(source).suffix.lower() not in (
        ".tif",
        ".tiff",
    ):
        raise ValueError("Select a local georeferenced RGB GeoTIFF.")
    src = gdal.Open(str(source))
    if not src or not src.GetSpatialRef():
        raise ValueError("GeoTIFF needs a CRS.")
    ref = src.GetSpatialRef().Clone()
    ref.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    wgs = osr.SpatialReference()
    wgs.ImportFromEPSG(4326)
    wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    pt = gdal.ApplyGeoTransform(
        src.GetGeoTransform(), src.RasterXSize * 0.5, src.RasterYSize * 0.5
    )
    lon, lat, _ = osr.CoordinateTransformation(ref, wgs).TransformPoint(*pt)
    if not (-80 <= lat <= 84 and -180 <= lon <= 180):
        raise ValueError("Cannot determine a local UTM grid.")
    zone = min(60, int((lon + 180) // 6) + 1)
    crs = QgsCoordinateReferenceSystem(
        "EPSG:" + str((32600 if lat >= 0 else 32700) + zone)
    )
    sc = Scene(source, crs)
    res = 2.0
    w, h = math.ceil(sc.extent.width() / res), math.ceil(sc.extent.height() / res)
    if w * h > 1250000:
        raise ValueError(
            "Crop the image to 5 km² or less for the independent scan. The road alignment tool reads larger images in windows."
        )
    if min(w, h) < 10:
        raise ValueError("Use a larger image with room for road shoulders.")
    mask = np.full((h, w), 255, "uint8")
    angles = np.arange(8) * np.pi / 8
    for row in range(0, h, 32):
        for col in range(0, w, 64):
            if progress:
                progress(row * w + col, h * w)
            yy, xx = np.mgrid[row : min(h, row + 32), col : min(w, col + 64)]
            pos = np.c_[
                sc.x + (xx.ravel() + 0.5) * res, sc.y - (yy.ravel() + 0.5) * res
            ]
            scores = np.zeros(len(pos))
            coverage = np.zeros(len(pos), int)
            for a in angles:
                u = np.array([np.cos(a), np.sin(a)])
                t = np.broadcast_to(u, pos.shape)
                pred, ok = sc.score(pos, t, np.array([0.0]))
                coverage += ok
                scores = np.maximum(scores, pred[:, 0])
            mask[yy, xx] = (
                np.where(coverage >= 4, np.rint(scores * 100), 255)
                .astype("uint8")
                .reshape(xx.shape)
            )
    if not (mask < 255).any():
        raise ValueError("No valid RGB coverage for the image scan.")
    tmp = dest.with_name("nrr-" + uuid4().hex + ".tif")
    ds = None
    try:
        ds = gdal.GetDriverByName("GTiff").Create(
            str(tmp), w, h, 1, gdal.GDT_Byte, options=["COMPRESS=DEFLATE"]
        )
        if not ds:
            raise ValueError("Cannot create score GeoTIFF.")
        ds.SetGeoTransform([sc.x, res, 0, sc.y, 0, -res])
        ds.SetProjection(crs.toWkt())
        ds.SetMetadata(
            {
                "SCORE": "0-100 maximum of 8 directions. Uncalibrated centre evidence.",
                "SOURCE": Path(source).name,
                "MODEL": "Nepal Road Repair 4.1",
            }
        )
        ds.GetRasterBand(1).SetNoDataValue(255)
        ds.GetRasterBand(1).WriteArray(mask)
        ds.FlushCache()
        ds = None
        check = gdal.Open(str(tmp))
        if not check or not np.array_equal(check.ReadAsArray(), mask):
            raise ValueError("Score write failed.")
        check = None
        if dest.exists():
            raise ValueError("Output exists.")
        tmp.rename(dest)
    finally:
        ds = None
        if tmp.exists():
            tmp.unlink()
    return str(dest)
