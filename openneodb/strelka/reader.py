from collections import Counter
from dataclasses import dataclass, field
from typing import BinaryIO

from ..db import (
    MAX_DIRECTION_TYPE,
    MIN_DIRECTION_TYPE,
    CameraFlags,
    CameraRecord,
    CameraType,
    DirectionType,
    ReaderStats,
    ReadResult,
)
from ..rows import (
    MAX_LATITUDE,
    MAX_LONGITUDE,
    RowError,
    alert_distance,
    check_range,
    map_camera_type,
    parse_coordinate,
    parse_integer,
)


class StrelkaFormatError(ValueError):
    pass


@dataclass
class _Totals:
    """Frequent conditions reported once per file instead of per row."""

    hazards: Counter[int] = field(default_factory=Counter)
    clamped_angles: int = 0


class StrelkaReader:
    """OpenSpeedcam export for Strelka, plain or extended.

    The extended export appends ``// ID | DISTANCE | ANGLE | ...`` to rows.
    """

    COLUMNS = ("IDX", "X", "Y", "TYPE", "SPEED", "DIRTYPE", "DIRECTION")
    TYPE_MAPPING = {
        1: CameraType.STATIONARY_RADAR,  # static camera
        3: CameraType.STRELKA,  # red light control
        10: CameraType.DUMMY_CAMERA,
        11: CameraType.STATIONARY_RADAR,  # lane control
        12: CameraType.STATIONARY_RADAR,  # video control
        23: CameraType.POLICE_POST,
    }
    # Source types of radarless complexes, marked with CameraFlags.RADARLESS.
    RADARLESS_TYPES = frozenset({3})
    # Road hazards without cameras: railway crossing, dangerous intersection,
    # speed bump, pedestrian crossing, dangerous turn, other hazards,
    # settlement entry, speed limit sign.
    HAZARD_TYPES = frozenset({6, 16, 18, 19, 20, 31, 100, 101})
    # Tolerances above this make RevM60 fall back to 20 degrees.
    MAX_TOLERANCE = 45

    def read(self, source: BinaryIO) -> ReadResult:
        text = self._decode(source.read())
        lines = text.splitlines()
        if not lines:
            raise StrelkaFormatError("empty Strelka input")
        self._validate_header(lines[0])
        records = []
        stats = ReaderStats()
        totals = _Totals()
        for line_number, line in enumerate(lines[1:], start=2):
            if not line.strip():
                continue
            stats.read += 1
            try:
                record = self._record(line, line_number, stats, totals)
            except RowError as error:
                stats.skip(line_number, str(error))
                continue
            if record is not None:
                records.append(record)
        for source_type, count in sorted(totals.hazards.items()):
            stats.skipped += count
            stats.warning_messages.append(
                f"{count} road hazards of TYPE {source_type} skipped"
            )
        if totals.clamped_angles:
            stats.warning_messages.append(
                f"{totals.clamped_angles} ANGLE values above "
                f"{self.MAX_TOLERANCE} clamped to {self.MAX_TOLERANCE} degrees"
            )
        if stats.fallback * 2 > len(records):
            raise StrelkaFormatError(
                f"{stats.fallback} of {len(records)} TYPE values are unknown "
                "for Strelka; the file is likely in another format"
            )
        return ReadResult(tuple(records), stats)

    @staticmethod
    def _decode(data: bytes) -> str:
        # Browser downloads come in CP1251, API responses in UTF-8. CP1251
        # Cyrillic is practically never valid UTF-8, so try UTF-8 first.
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
        try:
            return data.decode("cp1251")
        except UnicodeDecodeError as error:
            raise StrelkaFormatError(
                "Strelka input must use UTF-8 or CP1251"
            ) from error

    def _validate_header(self, line: str) -> None:
        columns = tuple(
            column.strip() for column in line.partition("//")[0].split(",")
        )
        if columns != self.COLUMNS:
            raise StrelkaFormatError(
                f"invalid Strelka header {line!r}, "
                f"expected {','.join(self.COLUMNS)}"
            )

    def _record(
        self,
        line: str,
        line_number: int,
        stats: ReaderStats,
        totals: _Totals,
    ) -> CameraRecord | None:
        data, _, comment = line.partition("//")
        values = [value.strip() for value in data.split(",")]
        if len(values) != len(self.COLUMNS):
            raise RowError(
                f"expected {len(self.COLUMNS)} CSV columns, got {len(values)}"
            )
        row = dict(zip(self.COLUMNS, values))
        if not row["TYPE"]:
            raise RowError("blank TYPE")
        source_type = parse_integer(row["TYPE"], "TYPE")
        if source_type in self.HAZARD_TYPES:
            totals.hazards[source_type] += 1
            return None
        longitude = parse_coordinate(row["X"], "X", MAX_LONGITUDE)
        latitude = parse_coordinate(row["Y"], "Y", MAX_LATITUDE)
        speed = self._integer(row, "SPEED", 0, 255)
        direction_type = self._integer(
            row, "DIRTYPE", MIN_DIRECTION_TYPE, MAX_DIRECTION_TYPE
        )
        # 360 is a valid north heading in OpenSpeedcam exports.
        source_direction = self._integer(row, "DIRECTION", 0, 360)
        distance, tolerance = self._extension(comment, line_number, stats, totals)
        return CameraRecord(
            camera_type=map_camera_type(
                self.TYPE_MAPPING, source_type, "TYPE", line_number, stats
            ),
            latitude=latitude,
            longitude=longitude,
            # Strelka stores camera headings; Neoline stores traffic headings.
            direction=(source_direction + 180) % 360,
            direction_type=DirectionType(direction_type),
            speed=speed,
            flags=(
                CameraFlags.RADARLESS
                if source_type in self.RADARLESS_TYPES
                else CameraFlags(0)
            ),
            tolerance=tolerance,
            distance=distance,
        )

    def _extension(
        self, comment: str, line_number: int, stats: ReaderStats, totals: _Totals
    ) -> tuple[int, int]:
        """Distance and tolerance of the extended export; 0 means firmware default."""
        fields = [field.strip() for field in comment.split("|")]
        metres = self._optional_extension(fields, 1, "DISTANCE")
        distance = alert_distance(metres, "DISTANCE", line_number, stats)
        angle = self._optional_extension(fields, 2, "ANGLE")
        if angle > self.MAX_TOLERANCE:
            totals.clamped_angles += 1
            angle = self.MAX_TOLERANCE
        return distance, angle

    @staticmethod
    def _optional_extension(fields: list[str], index: int, name: str) -> int:
        if index >= len(fields) or not fields[index]:
            return 0
        value = parse_integer(fields[index], name)
        if value < 0:
            raise RowError(f"{name}={value} must not be negative")
        return value

    @staticmethod
    def _integer(row: dict[str, str], name: str, minimum: int, maximum: int) -> int:
        if not row[name]:
            raise RowError(f"blank {name}")
        value = parse_integer(row[name], name)
        check_range(value, name, minimum, maximum)
        return value
