"""
ESRI World Imagery provider.
Public XYZ tile service — no API key required.
RGB only (no NIR), max zoom 17 (~1.2m/px at equator).
"""

import time
from io import BytesIO

import requests
from PIL import Image

from .base import SatelliteProvider

_TILE_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services"
    "/World_Imagery/MapServer/tile/{z}/{y}/{x}"
)
_HEADERS = {"User-Agent": "VanLifeAI/1.0 (educational use)"}
_REQUEST_INTERVAL = 0.08  # seconds between requests (≈12 req/s)


class ESRIWorldImagery(SatelliteProvider):
    """
    Cost:     free
    Auth:     none
    Bands:    RGB
    Max zoom: 17
    Notes:    Good 50cm resolution over Quebec.
              Tiles are 256×256 JPEG.
    """

    def __init__(self):
        self._last_request = 0.0

    @property
    def name(self) -> str:
        return "ESRI World Imagery"

    @property
    def description(self) -> str:
        return "Free RGB satellite tiles, no auth required, max zoom 17"

    @property
    def attribution(self) -> str:
        return "Esri, Maxar, Earthstar Geographics"

    @property
    def max_zoom(self) -> int:
        return 17

    def get_tile(self, x: int, y: int, z: int) -> Image.Image:
        if z > self.max_zoom:
            raise ValueError(f"ESRI max zoom is {self.max_zoom}, got {z}")

        elapsed = time.time() - self._last_request
        if elapsed < _REQUEST_INTERVAL:
            time.sleep(_REQUEST_INTERVAL - elapsed)

        url = _TILE_URL.format(z=z, y=y, x=x)
        resp = requests.get(url, headers=_HEADERS, timeout=15)
        resp.raise_for_status()
        self._last_request = time.time()

        return Image.open(BytesIO(resp.content)).convert("RGB")
