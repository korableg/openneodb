"""Domain of the converter; adapters depend on it, never the other way round."""
from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from typing import BinaryIO, Protocol


class SourceFormatError(ValueError):
    """The whole input of a reader is invalid."""


class CameraType(IntEnum):
    """Object types recognised by RevM60; see db/README for the full table."""

    STRELKA = 0x01
    AVERAGE_SPEED_SECTION = 0x04
    STATIONARY_RADAR = 0x06
    POLICE_POST = 0x07
    DUMMY_CAMERA = 0x0B
    STRELKA_NO_RADAR = 0x0C
    MOBILE_CAMERA = 0x4A
    # Alias kept for compatibility: the old name was wrong, 0x4A is not an
    # average speed camera. See db/README.
    AVERAGE_SPEED = 0x4A


class DirectionType(IntEnum):
    """Which traffic directions the camera controls."""

    ALL = 0  # any heading, e.g. circular cameras
    SINGLE = 1  # the heading in CameraRecord.direction
    BOTH = 2  # that heading and the opposite one


class CameraFlags(IntFlag):
    """Known bits of the record flags byte; other bits are kept as is."""

    RADARLESS = 0x02  # correlates with radarless complexes
    # Vendor marks circular cameras with it; RevM60 passes only flags & 0x1F on.
    CIRCULAR = 0x20


# Coordinates are stored as floor(degrees * COORDINATE_SCALE).
COORDINATE_SCALE = 10_000
# Degrees; databases cover the northern and eastern hemispheres only.
MAX_LATITUDE = 90
MAX_LONGITUDE = 180
MAX_DIRECTION = 359
MIN_DIRECTION_TYPE = int(min(DirectionType))
MAX_DIRECTION_TYPE = int(max(DirectionType))
# Tolerances above this make RevM60 fall back to 20 degrees.
MAX_TOLERANCE = 45

FALLBACK_CAMERA_TYPE = CameraType.STATIONARY_RADAR
# Alert distance byte is in decametres. RevM60 reads 0 or >200 as 500 m and
# <10 as 100 m, so representable distances are 100..2000 m.
MIN_ALERT_DISTANCE = 10
MAX_ALERT_DISTANCE = 200


@dataclass(frozen=True)
class CameraRecord:
    camera_type: int
    latitude: int
    longitude: int
    direction: int
    direction_type: int
    speed: int
    latitude2: int = 0
    longitude2: int = 0
    flags: int = 0
    tolerance: int = 0
    distance: int = 0


def record_error(record: CameraRecord) -> str | None:
    """Why the record cannot be stored in a database, None if it can."""
    latitude = MAX_LATITUDE * COORDINATE_SCALE
    longitude = MAX_LONGITUDE * COORDINATE_SCALE
    fields = (
        ("camera_type", record.camera_type, 0, 0xFF),
        ("latitude", record.latitude, 0, latitude),
        ("longitude", record.longitude, 0, longitude),
        ("direction", record.direction, 0, MAX_DIRECTION),
        (
            "direction_type",
            record.direction_type,
            MIN_DIRECTION_TYPE,
            MAX_DIRECTION_TYPE,
        ),
        ("speed", record.speed, 0, 0xFF),
        ("latitude2", record.latitude2, 0, latitude),
        ("longitude2", record.longitude2, 0, longitude),
        ("flags", record.flags, 0, 0xFF),
        ("tolerance", record.tolerance, 0, 0xFF),
        ("distance", record.distance, 0, 0xFF),
    )
    for name, value, minimum, maximum in fields:
        if isinstance(value, bool) or not isinstance(value, int):
            return f"{name} must be an integer"
        if not minimum <= value <= maximum:
            return f"{name}={value} is outside {minimum}..{maximum}"
    return None


@dataclass
class ReaderStats:
    read: int = 0
    skipped: int = 0
    fallback: int = 0
    warning_messages: list[str] = field(default_factory=list)

    @property
    def warnings(self) -> int:
        return len(self.warning_messages)

    def warn(self, line_number: int, message: str) -> None:
        self.warning_messages.append(f"line {line_number}: {message}")

    def skip(self, line_number: int, reason: str) -> None:
        self.skipped += 1
        self.warn(line_number, f"{reason}, row skipped")


@dataclass(frozen=True)
class ReadResult:
    records: tuple[CameraRecord, ...]
    stats: ReaderStats
    # DDMMYY of the source database, if the format carries one.
    date: str | None = None


class Reader(Protocol):
    def read(self, source: BinaryIO) -> ReadResult: ...
