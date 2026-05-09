"""
Abstract base class for satellite imagery providers.

To add a new provider:
  1. Subclass SatelliteProvider
  2. Implement name, description, max_zoom, attribution, get_tile()
  3. Register it in providers/__init__.py PROVIDERS dict
"""

from abc import ABC, abstractmethod

from PIL import Image


class SatelliteProvider(ABC):
    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def description(self) -> str: ...

    @property
    @abstractmethod
    def attribution(self) -> str: ...

    @property
    @abstractmethod
    def max_zoom(self) -> int: ...

    @abstractmethod
    def get_tile(self, x: int, y: int, z: int) -> Image.Image:
        """Fetch tile (x, y) at zoom z. Returns RGB PIL Image."""
        ...
