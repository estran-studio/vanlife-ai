"""
Sentinel-2 NDVI provider via Copernicus Data Space Sentinel Hub Process API.

NDVI = (B08 NIR - B04 Red) / (B08 + B04)
  > 0.6  dense forest / shrub
  0.2–0.6 sparse vegetation, crops, tundra shrubs
  0.0–0.2 bare soil, gravel, old clear-cuts   ← TARGET
  < 0     water, cloud shadow

Advantage over ESRI RGB: tundra (NDVI ~0.35) vs gravel clearing (NDVI ~0.05)
are indistinguishable in RGB but trivially separated by NDVI.

Requires env vars: CDSE_CLIENT_ID, CDSE_CLIENT_SECRET
Free tier: 1000 processing units/month (≈ 1000 tiles at 256px).
"""

import hashlib
import math
import os
import time
from io import BytesIO
from pathlib import Path

import numpy as np
import requests
from PIL import Image

from .base import SatelliteProvider

_TOKEN_URL   = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
_PROCESS_URL = "https://sh.dataspace.copernicus.eu/api/v1/process"

# Tiles saved as false-color PNG so the review UI can display them
_TILE_STATIC_DIR = Path("apps/web/static/data/s2_tiles")

# NDVI encoded as uint8: pixel = round((ndvi + 1) / 2 * 255)
# pixel 0   = NDVI -1.0 (deep water)
# pixel 128 = NDVI  0.0 (bare soil / boundary)  ← also used as cloud mask
# pixel 255 = NDVI +1.0 (dense forest)
_EVALSCRIPT = """
//VERSION=3
function setup() {
  return {
    input: [{ bands: ["B04", "B08", "SCL"] }],
    output: { bands: 1, sampleType: "UINT8" }
  };
}
function evaluatePixel(s) {
  // Mark clouds / snow / shadow as neutral 128
  if ([3, 8, 9, 10, 11].includes(s.SCL)) return [128];
  var ndvi = (s.B08 - s.B04) / (s.B08 + s.B04 + 1e-6);
  return [Math.round(Math.min(Math.max((ndvi + 1.0) / 2.0 * 255, 0), 255))];
}
"""


def _tile_bbox(x: int, y: int, z: int) -> tuple[float, float, float, float]:
    n = 2 ** z
    lon_min = x / n * 360.0 - 180.0
    lon_max = (x + 1) / n * 360.0 - 180.0

    def _lat(yi: float) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yi / n))))

    return lon_min, _lat(y + 1), lon_max, _lat(y)


def _colorize_ndvi(ndvi_img: Image.Image) -> Image.Image:
    """
    False-color visualization of NDVI for the review UI:
      water  (NDVI < 0)        → blue
      bare   (NDVI 0 – 0.2)   → yellow / tan
      sparse (NDVI 0.2 – 0.5) → light green
      dense  (NDVI > 0.5)     → dark green
      cloud  (pixel == 128)   → gray
    """
    arr = np.array(ndvi_img, dtype=np.float32)
    ndvi = arr / 127.5 - 1.0
    cloud = (arr == 128)

    rgb = np.zeros((*arr.shape, 3), dtype=np.uint8)

    water  = (ndvi < 0)  & ~cloud
    bare   = (ndvi >= 0) & (ndvi < 0.2)  & ~cloud
    sparse = (ndvi >= 0.2) & (ndvi < 0.5) & ~cloud
    dense  = (ndvi >= 0.5) & ~cloud

    rgb[water]  = [50,  100, 200]   # blue
    rgb[bare]   = [210, 180, 110]   # tan/sandy
    rgb[sparse] = [160, 210, 100]   # light green
    rgb[dense]  = [40,  120,  40]   # dark green
    rgb[cloud]  = [160, 160, 160]   # gray

    return Image.fromarray(rgb, "RGB")


class SentinelHubProvider(SatelliteProvider):
    """
    Cost:     free tier, 1000 processing units/month (CDSE account)
    Auth:     CDSE_CLIENT_ID + CDSE_CLIENT_SECRET env vars
    Bands:    B04 Red + B08 NIR → NDVI
    Max zoom: 15  (Sentinel-2 ~10m/px; zoom-15 tiles ~1.2 km wide)

    get_tile() returns a grayscale PIL Image with NDVI encoded as uint8.
    score()    overrides the RGB heuristic with direct NDVI thresholds.
    tile_url() returns the path to the cached false-color PNG served by Vite.
    """

    def __init__(self):
        self._client_id     = os.environ["CDSE_CLIENT_ID"]
        self._client_secret = os.environ["CDSE_CLIENT_SECRET"]
        self._token: str | None = None
        self._token_expiry: float = 0.0
        _TILE_STATIC_DIR.mkdir(parents=True, exist_ok=True)

    # ── OAuth ─────────────────────────────────────────────────────────────────

    def _get_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        resp = requests.post(_TOKEN_URL, data={
            "grant_type":    "client_credentials",
            "client_id":     self._client_id,
            "client_secret": self._client_secret,
        }, timeout=15)
        resp.raise_for_status()
        d = resp.json()
        self._token        = d["access_token"]
        self._token_expiry = time.time() + d["expires_in"]
        return self._token

    # ── SatelliteProvider interface ───────────────────────────────────────────

    @property
    def name(self) -> str:
        return "Sentinel-2 NDVI (CDSE)"

    @property
    def description(self) -> str:
        return "Sentinel-2 L2A NDVI via Copernicus Data Space, free tier, max zoom 15"

    @property
    def attribution(self) -> str:
        return "Contains modified Copernicus Sentinel data, ESA"

    @property
    def max_zoom(self) -> int:
        return 15

    def tile_url(self, x: int, y: int, z: int) -> str:
        filename = self._tile_filename(x, y, z)
        return f"/data/s2_tiles/{filename}"

    def get_tile(self, x: int, y: int, z: int) -> Image.Image:
        if z > self.max_zoom:
            raise ValueError(f"Sentinel-2 max zoom is {self.max_zoom}, got {z}")

        lon_min, lat_min, lon_max, lat_max = _tile_bbox(x, y, z)

        payload = {
            "input": {
                "bounds": {
                    "bbox": [lon_min, lat_min, lon_max, lat_max],
                    "properties": {"crs": "http://www.opengis.net/def/crs/OGC/1.3/CRS84"},
                },
                "data": [{
                    "type": "sentinel-2-l2a",
                    "dataFilter": {
                        "mosaickingOrder": "leastCC",
                        "maxCloudCoverage": 40,
                    },
                }],
            },
            "output": {
                "width": 256,
                "height": 256,
                "responses": [{"identifier": "default", "format": {"type": "image/png"}}],
            },
            "evalscript": _EVALSCRIPT,
        }

        resp = requests.post(
            _PROCESS_URL,
            json=payload,
            headers={
                "Authorization": f"Bearer {self._get_token()}",
                "Content-Type":  "application/json",
            },
            timeout=30,
        )
        resp.raise_for_status()

        ndvi_img = Image.open(BytesIO(resp.content)).convert("L")

        # Save false-color visualization for the review UI
        color_img = _colorize_ndvi(ndvi_img)
        color_img.save(_TILE_STATIC_DIR / self._tile_filename(x, y, z))

        return ndvi_img  # raw NDVI for scoring

    def score(self, img: Image.Image) -> float:
        """
        NDVI-based scoring — replaces the RGB heuristic entirely.

        Pixel value → NDVI:  ndvi = pixel / 127.5 - 1.0
        Target zone: NDVI 0.00 – 0.25  (bare soil, gravel, cleared track)
        """
        arr = np.array(img, dtype=np.float32)
        ndvi = arr / 127.5 - 1.0

        cloud_mask = (arr == 128)
        valid = ~cloud_mask
        if valid.sum() < 500:
            return 0.0  # tile is mostly cloudy

        ndvi_v = ndvi[valid]
        water_frac = float((ndvi_v < 0).mean())
        if water_frac > 0.5:
            return 0.0

        ndvi_mean = float(ndvi_v.mean())

        # Score curve:
        #  NDVI 0.00 → score 1.0  (pure bare/gravel — best)
        #  NDVI 0.15 → score 0.85
        #  NDVI 0.25 → score 0.65
        #  NDVI 0.40 → score 0.30  (sparse veg / sparse tundra)
        #  NDVI 0.55 → score 0.00  (dense forest / shrub tundra)
        if ndvi_mean < 0:
            raw = 0.0
        elif ndvi_mean < 0.25:
            raw = 1.0 - (ndvi_mean / 0.25) * 0.35     # 1.00 → 0.65
        elif ndvi_mean < 0.55:
            raw = 0.65 * (1.0 - (ndvi_mean - 0.25) / 0.30)  # 0.65 → 0
        else:
            raw = 0.0

        raw -= water_frac * 0.4
        return float(np.clip(raw, 0.0, 1.0))

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _tile_filename(self, x: int, y: int, z: int) -> str:
        key = f"s2_{z}_{x}_{y}"
        h = hashlib.md5(key.encode()).hexdigest()
        return f"{h}.png"
