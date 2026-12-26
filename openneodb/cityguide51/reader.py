import re
from collections.abc import Mapping
from typing import BinaryIO, ClassVar

from ..model import (
    MAX_LATITUDE,
    MAX_LONGITUDE,
    CameraRecord,
    CameraType,
    DirectionType,
    ReaderStats,
    ReadResult,
    SourceFormatError,
)
from ..rows import (
    RowError,
    convert_rows,
    map_camera_type,
    parse_coordinate,
    radarless_flags,
    read_lines,
)


class CityGuide51FormatError(SourceFormatError):
    pass


class CityGuide51Reader:
    """CityGuide 5.1 and older: `NAME|LAT|LON`, NAME begins with the object kind."""

    # "4. МЛЖ" has an object number; "ВБ 77-СТ" has none and carries a comment.
    NAME = re.compile(r"(?:\d+\.)?\s*(\S*)")
    TYPE_MAPPING: ClassVar[Mapping[str, CameraType]] = {
        "ММ": CameraType.STATIONARY_RADAR,  # маломощный радар
        "СТЦ": CameraType.STATIONARY_RADAR,
        "ПТК": CameraType.STATIONARY_RADAR,  # «Поток»
        "ДПСкам": CameraType.STATIONARY_RADAR,
        "ТРНГ": CameraType.MOBILE_CAMERA,  # тренога
        "МЗ": CameraType.MOBILE_CAMERA,  # мобильная засада
        "МЛЖ": CameraType.DUMMY_CAMERA,
        "СТР": CameraType.STRELKA,
        "ВБ": CameraType.STRELKA_NO_RADAR,  # видеоблок
        "СВТФ": CameraType.STRELKA,  # контроль светофоров
        "ЖД": CameraType.STRELKA,
        "ДПС": CameraType.POLICE_POST,
        "ДПСмоб": CameraType.MOBILE_CAMERA,
        "СР.НАЧ": CameraType.STATIONARY_RADAR,
        "СР.КОН": CameraType.STATIONARY_RADAR,
    }
    # Kinds of radarless complexes, marked with CameraFlags.RADARLESS.
    RADARLESS_KINDS = frozenset({"СВТФ", "ЖД"})

    def read(self, source: BinaryIO) -> ReadResult:
        lines = read_lines(source, "CityGuide 5.1", CityGuide51FormatError)
        header = lines[0].split("|")
        if len(header) < 3 or header[0] != "1" or header[2] != "1251":
            raise CityGuide51FormatError(
                f"invalid CityGuide 5.1 header {lines[0]!r}, expected '1|NAME|1251|...'"
            )
        stats = ReaderStats()
        records = convert_rows(
            lines,
            stats,
            lambda line, line_number: (self._record(line, line_number, stats),),
        )
        return ReadResult(records, stats)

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
            flags=radarless_flags(kind, self.RADARLESS_KINDS),
        )
