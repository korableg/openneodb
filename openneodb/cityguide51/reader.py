import re
from typing import BinaryIO

from ..db import (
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
    map_camera_type,
    parse_coordinate,
)


class CityGuide51FormatError(ValueError):
    pass


class CityGuide51Reader:
    """CityGuide 5.1 and older: `NAME|LAT|LON`, NAME begins with the object kind."""

    # "4. МЛЖ" has an object number; "ВБ 77-СТ" has none and carries a comment.
    NAME = re.compile(r"(?:\d+\.)?\s*(\S*)")
    TYPE_MAPPING = {
        "ММ": CameraType.STATIONARY_RADAR,  # маломощный радар
        "СТЦ": CameraType.STATIONARY_RADAR,
        "ПТК": CameraType.STATIONARY_RADAR,  # «Поток»
        "ДПСкам": CameraType.STATIONARY_RADAR,
        "ТРНГ": CameraType.STATIONARY_RADAR,  # тренога
        "МЗ": CameraType.STATIONARY_RADAR,  # мобильная засада
        "МЛЖ": CameraType.DUMMY_CAMERA,
        "СТР": CameraType.STRELKA,
        "ВБ": CameraType.STRELKA_NO_RADAR,  # видеоблок
        "СВТФ": CameraType.STRELKA,  # контроль светофоров
        "ЖД": CameraType.STRELKA,
        "ДПС": CameraType.POLICE_POST,
        "ДПСмоб": CameraType.POLICE_POST,
        "СР.НАЧ": CameraType.AVERAGE_SPEED,
        "СР.КОН": CameraType.AVERAGE_SPEED,
    }
    # Kinds of radarless complexes, marked with CameraFlags.RADARLESS.
    RADARLESS_KINDS = frozenset({"СВТФ", "ЖД"})

    def read(self, source: BinaryIO) -> ReadResult:
        try:
            text = source.read().decode("cp1251")
        except UnicodeDecodeError as error:
            raise CityGuide51FormatError(
                "CityGuide 5.1 input must use CP1251"
            ) from error
        lines = text.splitlines()
        if not lines:
            raise CityGuide51FormatError("empty CityGuide 5.1 input")
        header = lines[0].split("|")
        if len(header) < 3 or header[0] != "1" or header[2] != "1251":
            raise CityGuide51FormatError(
                f"invalid CityGuide 5.1 header {lines[0]!r}, expected '1|NAME|1251|...'"
            )
        records = []
        stats = ReaderStats()
        for line_number, line in enumerate(lines[1:], start=2):
            if not line.strip():
                continue
            stats.read += 1
            try:
                records.append(self._record(line, line_number, stats))
            except RowError as error:
                stats.skip(line_number, str(error))
        return ReadResult(tuple(records), stats)

    def _record(self, line: str, line_number: int, stats: ReaderStats) -> CameraRecord:
        parts = line.split("|")
        if len(parts) != 3:
            raise RowError("malformed CityGuide 5.1 row")
        name = self.NAME.match(parts[0].strip())
        kind = name.group(1) if name else ""
        if not kind:
            raise RowError("blank object kind")
        latitude = parse_coordinate(parts[1].strip(), "latitude", MAX_LATITUDE)
        longitude = parse_coordinate(parts[2].strip(), "longitude", MAX_LONGITUDE)
        return CameraRecord(
            camera_type=map_camera_type(
                self.TYPE_MAPPING, kind, "object kind", line_number, stats
            ),
            latitude=latitude,
            longitude=longitude,
            # The list has neither headings nor speed limits.
            direction=0,
            direction_type=DirectionType.ALL,
            speed=0,
            flags=(
                CameraFlags.RADARLESS
                if kind in self.RADARLESS_KINDS
                else CameraFlags(0)
            ),
        )
