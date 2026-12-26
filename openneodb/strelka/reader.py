from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import BinaryIO, ClassVar

from ..model import (
    MAX_DIRECTION,
    MAX_DIRECTION_TYPE,
    MAX_LATITUDE,
    MAX_LONGITUDE,
    MAX_TOLERANCE,
    MIN_DIRECTION_TYPE,
    CameraRecord,
    CameraType,
    DirectionType,
    ReaderStats,
    ReadResult,
    SourceFormatError,
)
from ..rows import (
    RowError,
    alert_distance,
    check_range,
    check_unknown_types,
    convert_rows,
    map_camera_type,
    parse_coordinate,
    parse_integer,
    radarless_flags,
    read_lines,
    traffic_heading,
)


class StrelkaFormatError(SourceFormatError):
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
    TYPE_MAPPING: ClassVar[Mapping[int, CameraType]] = {
        1: CameraType.STATIONARY_RADAR,  # static camera
        3: CameraType.STRELKA,  # red light control
        5: CameraType.STATIONARY_RADAR,  # mobile ambush, as in CityGuide 5.1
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

    def read(self, source: BinaryIO) -> ReadResult:
        lines = read_lines(source, "Strelka", StrelkaFormatError)
        self._validate_header(lines[0])
        stats = ReaderStats()
        totals = _Totals()
        records = convert_rows(
            lines,
            stats,
            lambda line, line_number: self._records(line, line_number, stats, totals),
        )
        for source_type, count in sorted(totals.hazards.items()):
            stats.skipped += count
            stats.warning_messages.append(
                f"{count} road hazards of TYPE {source_type} skipped"
            )
        if totals.clamped_angles:
            stats.warning_messages.append(
                f"{totals.clamped_angles} ANGLE values above "
                f"{MAX_TOLERANCE} clamped to {MAX_TOLERANCE} degrees"
            )
        check_unknown_types(
            stats, len(records), "Strelka", "another format", StrelkaFormatError
        )
        return ReadResult(records, stats)

    def _validate_header(self, line: str) -> None:
        columns = tuple(
            column.strip() for column in line.partition("//")[0].split(",")
        )
        if columns != self.COLUMNS:
            raise StrelkaFormatError(
                f"invalid Strelka header {line!r}, "
                f"expected {','.join(self.COLUMNS)}"
            )

    def _records(
        self,
        line: str,
        line_number: int,
        stats: ReaderStats,
        totals: _Totals,
    ) -> tuple[CameraRecord, ...]:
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
            return ()
        longitude = parse_coordinate(row["X"], "X", MAX_LONGITUDE)
        latitude = parse_coordinate(row["Y"], "Y", MAX_LATITUDE)
        speed = self._integer(row, "SPEED", 0, 255)
        direction_type = self._integer(
            row, "DIRTYPE", MIN_DIRECTION_TYPE, MAX_DIRECTION_TYPE
        )
        # 360 is a valid north heading in OpenSpeedcam exports.
        source_direction = self._integer(row, "DIRECTION", 0, MAX_DIRECTION + 1)
        distance, tolerance = self._extension(comment, line_number, stats, totals)
        record = CameraRecord(
            camera_type=map_camera_type(
                self.TYPE_MAPPING, source_type, "TYPE", line_number, stats
            ),
            latitude=latitude,
            longitude=longitude,
            # Strelka stores camera headings.
            direction=traffic_heading(source_direction),
            direction_type=DirectionType(direction_type),
            speed=speed,
            flags=radarless_flags(source_type, self.RADARLESS_TYPES),
            tolerance=tolerance,
            distance=distance,
        )
        return (record,)

    def _extension(
        self, comment: str, line_number: int, stats: ReaderStats, totals: _Totals
    ) -> tuple[int, int]:
        """Distance and tolerance of the extended export; 0 means firmware default."""
        fields = [field.strip() for field in comment.split("|")]
        metres = self._optional_extension(fields, 1, "DISTANCE")
        distance = alert_distance(metres, "DISTANCE", line_number, stats)
        angle = self._optional_extension(fields, 2, "ANGLE")
        if angle > MAX_TOLERANCE:
            totals.clamped_angles += 1
            angle = MAX_TOLERANCE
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
