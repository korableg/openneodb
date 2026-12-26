from .cityguide import CityGuideFormatError, CityGuideReader
from .cityguide51 import CityGuide51FormatError, CityGuide51Reader
from .db import (
    FALLBACK_CAMERA_TYPE,
    MAX_ALERT_DISTANCE,
    MIN_ALERT_DISTANCE,
    CameraFlags,
    CameraRecord,
    CameraType,
    DirectionType,
    NeolineDBError,
    NeolineDBReader,
    NeolineDBWriter,
    ReaderStats,
    ReadResult,
)
from .igo import IGoExtReader, IGoFormatError, IGoReader
from .model import Reader, SourceFormatError
from .speedcamonline import SpeedCamOnlineFormatError, SpeedCamOnlineReader
from .strelka import StrelkaFormatError, StrelkaReader

try:
    from ._version import __version__
except ImportError:
    # Running from a source checkout without installation.
    __version__ = "0.0.0+unknown"

__all__ = (
    "FALLBACK_CAMERA_TYPE",
    "MAX_ALERT_DISTANCE",
    "MIN_ALERT_DISTANCE",
    "CameraFlags",
    "CameraRecord",
    "CameraType",
    "CityGuide51FormatError",
    "CityGuide51Reader",
    "CityGuideFormatError",
    "CityGuideReader",
    "DirectionType",
    "IGoExtReader",
    "IGoFormatError",
    "IGoReader",
    "NeolineDBError",
    "NeolineDBReader",
    "NeolineDBWriter",
    "ReadResult",
    "Reader",
    "ReaderStats",
    "SourceFormatError",
    "SpeedCamOnlineFormatError",
    "SpeedCamOnlineReader",
    "StrelkaFormatError",
    "StrelkaReader",
    "__version__",
)
