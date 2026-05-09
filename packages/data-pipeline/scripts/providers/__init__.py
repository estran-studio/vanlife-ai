from .base import SatelliteProvider
from .esri import ESRIWorldImagery

PROVIDERS: dict[str, type[SatelliteProvider]] = {
    "esri": ESRIWorldImagery,
}
