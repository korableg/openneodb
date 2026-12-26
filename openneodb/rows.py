from collections.abc import Callable, Iterable, Mapping
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from typing import BinaryIO, TypeVar

from .model import (
    COORDINATE_SCALE,
    FALLBACK_CAMERA_TYPE,
    MAX_ALERT_DISTANCE,
    MAX_DIRECTION,
    MIN_ALERT_DISTANCE,
    CameraFlags,
    CameraRecord,
    ReaderStats,
    SourceFormatError,
)

SourceType = TypeVar("SourceType")


class RowError(ValueError):
    """Invalid source row; readers skip the row with a warning."""


def decode_text(
    source: BinaryIO,
    encoding: str,
    error_type: type[SourceFormatError],
    message: str,
) -> str:
    try:
        return source.read().decode(encoding)
    except UnicodeDecodeError as error:
        raise error_type(message) from error


def read_lines(
    source: BinaryIO, format_name: str, error_type: type[SourceFormatError]
) -> list[str]:
    """Lines of a non-empty CP1251 file, the header first."""
    lines = decode_text(
        source, "cp1251", error_type, f"{format_name} input must use CP1251"
    ).splitlines()
    if not lines:
        raise error_type(f"empty {format_name} input")
    return lines


def convert_rows(
    lines: list[str],
    stats: ReaderStats,
    convert: Callable[[str, int], Iterable[CameraRecord]],
) -> tuple[CameraRecord, ...]:
    """Converts the non-blank lines after the header; bad rows are skipped."""
    records: list[CameraRecord] = []
    for line_number, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        stats.read += 1
        try:
            records.extend(convert(line, line_number))
        except RowError as error:
            stats.skip(line_number, str(error))
    return tuple(records)


def parse_integer(value: str, name: str) -> int:
    try:
        return int(value)
    except ValueError as error:
        raise RowError(f"invalid {name} value {value!r}") from error


def optional_integer(
    value: str, name: str, default: int, line_number: int, stats: ReaderStats
) -> int:
    if not value:
        stats.warn(line_number, f"missing {name}, using {default}")
        return default
    return parse_integer(value, name)


def parse_coordinate(value: str, name: str, maximum: int) -> int:
    """Degrees to Neoline units, rounded down; northern/eastern only."""
    if not value:
        raise RowError(f"blank {name}")
    try:
        coordinate = Decimal(value)
    except InvalidOperation as error:
        raise RowError(f"invalid {name} {value!r}") from error
    if not coordinate.is_finite():
        raise RowError(f"invalid {name} {value!r}")
    if not 0 <= coordinate <= maximum:
        raise RowError(f"{name}={value} is outside 0..{maximum} (N/E only)")
    return int(
        (coordinate * COORDINATE_SCALE).to_integral_value(rounding=ROUND_FLOOR)
    )


def check_range(value: int, name: str, minimum: int, maximum: int) -> None:
    if not minimum <= value <= maximum:
        raise RowError(f"{name}={value} is outside {minimum}..{maximum}")


def traffic_heading(camera_heading: int) -> int:
    """Neoline stores the heading of the traffic, opposite to the camera's."""
    full_circle = MAX_DIRECTION + 1
    return (camera_heading + full_circle // 2) % full_circle


def radarless_flags(
    source_type: SourceType, radarless_types: frozenset[SourceType]
) -> CameraFlags:
    if source_type in radarless_types:
        return CameraFlags.RADARLESS
    return CameraFlags(0)


def map_camera_type(
    mapping: Mapping[SourceType, int],
    source_type: SourceType,
    name: str,
    line_number: int,
    stats: ReaderStats,
) -> int:
    camera_type = mapping.get(source_type)
    if camera_type is None:
        stats.fallback += 1
        stats.warn(
            line_number,
            f"unknown {name} {source_type!r}, using 0x{FALLBACK_CAMERA_TYPE:02X}",
        )
        return FALLBACK_CAMERA_TYPE
    return camera_type


def check_unknown_types(
    stats: ReaderStats,
    record_count: int,
    format_name: str,
    likely_format: str,
    error_type: type[SourceFormatError],
) -> None:
    """Mostly unknown TYPE values mean the file belongs to another format."""
    if stats.fallback * 2 > record_count:
        raise error_type(
            f"{stats.fallback} of {record_count} TYPE values are unknown "
            f"for {format_name}; the file is likely in {likely_format}"
        )


def alert_distance(
    metres: int, name: str, line_number: int, stats: ReaderStats
) -> int:
    """Metres to the decametre alert distance byte within firmware limits."""
    distance = metres // 10
    if metres and distance == 0:
        # 0 means the 500 m default, not "closer than 10 m".
        stats.warn(
            line_number,
            f"{name}={metres} raised to {MIN_ALERT_DISTANCE * 10} metres",
        )
        return MIN_ALERT_DISTANCE
    if distance > MAX_ALERT_DISTANCE:
        stats.warn(
            line_number,
            f"{name}={metres} clamped to {MAX_ALERT_DISTANCE * 10} metres",
        )
        return MAX_ALERT_DISTANCE
    return distance
