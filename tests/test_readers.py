import io
import unittest
import zipfile

from openneodb.cityguide import CityGuideFormatError, CityGuideReader
from openneodb.cityguide51 import CityGuide51FormatError, CityGuide51Reader
from openneodb.db import (
    CameraRecord,
    CameraType,
    NeolineDBError,
    NeolineDBReader,
    NeolineDBWriter,
)
from openneodb.igo import IGoExtReader, IGoFormatError, IGoReader
from openneodb.speedcamonline import SpeedCamOnlineFormatError, SpeedCamOnlineReader
from openneodb.strelka import StrelkaFormatError, StrelkaReader

IGOEXT_HEADER = "IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\r\n"
CITYGUIDE_HEADER = "2|Radars|1251\r\n"
CITYGUIDE51_HEADER = "1|> Камеры Гибдд|1251|CityPlan01:24|65|1001\r\n"
STRELKA_HEADER = "IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION // OpenSpeedcam 15-12-2026 13:15\n"
STRELKA_MASK = "0" * 52
HEADER_SIZE = NeolineDBWriter.HEADER_SIZE
NORTH = CameraRecord(0x04, 900000, 1800000, 359, 2, 90, 599000, 299000, 0x22, 5, 50)
SOUTH = CameraRecord(0x06, 557558, 376173, 90, 1, 60)


def database(records=(NORTH, SOUTH), date: str = "270926") -> bytes:
    return NeolineDBWriter(date=date).build(records)


def patched(offset: int, value: bytes) -> bytes:
    data = bytearray(database())
    data[offset : offset + len(value)] = value
    return bytes(data)


def patched_record(index: int, offset: int, value: bytes, data: bytes) -> bytes:
    result = bytearray(data)
    for position, byte in enumerate(value, start=offset):
        address = HEADER_SIZE + index * NeolineDBWriter.RECORD_SIZE + position
        result[address] = byte ^ NeolineDBWriter.XOR_KEY[position]
    return bytes(result)


def invalid_databases() -> dict[str, tuple[bytes, str]]:
    too_many = NeolineDBWriter.MAX_RECORDS + 1
    return {
        "bad magic": (patched(0, b"X"), "magic"),
        "short header": (database()[: HEADER_SIZE - 1], "truncated"),
        "no records": (
            patched(0x430, bytes(4))[:HEADER_SIZE],
            "no records",
        ),
        "over 3 MiB": (patched(0x430, too_many.to_bytes(4, "little")), "exceeds"),
        "truncated record": (database()[:-1], "file size"),
        "trailing byte": (database() + b"\x00", "file size"),
        "wrong count": (patched(0x430, (3).to_bytes(4, "little")), "file size"),
        "wrong length": (patched(0x107, bytes(4)), "payload length"),
        "impossible date": (patched(0x410, b"320126"), "date"),
        "non-digit date": (patched(0x410, b"\xff" * 6), "date"),
        **{
            name: (
                patched_record(1, offset, value, database()),
                f"1 of 2 records.*record 2: {name}=",
            )
            for name, offset, value in (
                ("latitude", 1, (900001).to_bytes(4, "big")),
                ("longitude", 5, (1800001).to_bytes(4, "big")),
                ("direction", 9, (360).to_bytes(2, "big")),
                ("direction_type", 11, b"\x03"),
                ("latitude2", 13, (900001).to_bytes(4, "big")),
                ("longitude2", 17, (1800001).to_bytes(4, "big")),
            )
        },
    }


def speedcamonline_zip(
    igoext: str = "",
    cityguide: str = "",
    cityguide51: str = "",
    **extra: bytes,
) -> io.BytesIO:
    members = {
        "igoext.txt": (IGOEXT_HEADER + igoext).encode("utf-8-sig"),
        "cityguide.bkm": (CITYGUIDE_HEADER + cityguide).encode("cp1251"),
        "cityguide51.txt": (CITYGUIDE51_HEADER + cityguide51).encode("cp1251"),
    }
    return zip_of({**members, **extra})


def zip_of(members: dict[str, bytes]) -> io.BytesIO:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    buffer.seek(0)
    return buffer


class IGoReaderTest(unittest.TestCase):
    def test_reads_generic_types(self) -> None:
        source = (
            "IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\r\n"
            "1,37.1,55.1,1,60,1,90\r\n"
            "2,37.2,55.2,3,60,1,90\r\n"
            "3,37.3,55.3,4,60,1,90\r\n"
            "4,37.4,55.4,5,60,1,90\r\n"
            "5,37.5,55.5,2,60,1,90\r\n"
        ).encode("utf-8-sig")

        result = IGoReader().read(io.BytesIO(source))

        self.assertEqual(
            [record.camera_type for record in result.records],
            [0x06, 0x01, 0x06, 0x4A, 0x06],
        )
        self.assertEqual([record.flags for record in result.records], [0, 0x02, 0, 0, 0])
        self.assertEqual(result.stats.fallback, 1)

    def test_rejects_igoext_file(self) -> None:
        source = (
            b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\n"
            b"1,37.1,55.1,192,60,1,90\n"
            b"2,37.2,55.2,68,60,1,90\n"
        )

        with self.assertRaisesRegex(IGoFormatError, "2 of 2 TYPE values"):
            IGoReader().read(io.BytesIO(source))


class CrossFormatTypeTest(unittest.TestCase):
    def test_mobile_and_average_speed_types_agree(self) -> None:
        cases = (
            (CameraType.MOBILE_CAMERA, (199, 193), ("18950", "18958"),
             ("МЗ", "ТРНГ", "ДПСмоб")),
            (CameraType.STATIONARY_RADAR, (227,), ("18059",),
             ("СР.НАЧ", "СР.КОН")),
        )
        for expected, igoext_types, cityguide_types, kinds in cases:
            igoext = IGOEXT_HEADER + "".join(
                f"1,37.1,55.1,{source_type},60,1,90\r\n"
                for source_type in igoext_types
            )
            cityguide = CITYGUIDE_HEADER + "".join(
                f"{source_type}|RU-1|55.1|37.1|1709|60|1713|0|1705|270|1706|150|\r\n"
                for source_type in cityguide_types
            )
            cityguide51 = CITYGUIDE51_HEADER + "".join(
                f"1. {kind}|55.1|37.1\r\n" for kind in kinds
            )
            for reader, data in (
                (IGoExtReader(), igoext.encode("utf-8-sig")),
                (CityGuideReader(), cityguide.encode("cp1251")),
                (CityGuide51Reader(), cityguide51.encode("cp1251")),
            ):
                with self.subTest(type=expected.name, reader=type(reader).__name__):
                    result = reader.read(io.BytesIO(data))

                    self.assertEqual(
                        {record.camera_type for record in result.records},
                        {expected},
                    )
                    self.assertEqual(result.stats.warnings, 0)

    def test_average_speed_name_is_an_alias(self) -> None:
        self.assertIs(CameraType.AVERAGE_SPEED, CameraType.MOBILE_CAMERA)


class IGoExtReaderTest(unittest.TestCase):
    def test_reads_mappings_directions_and_fallbacks(self) -> None:
        source = (
            "IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\r\n"
            "1,37.12349,55.98769,68,60,2,359\r\n"
            "2,37.00009,55.00009,194,40,0,10\r\n"
            "3,37,55,,60,1,20\r\n"
        ).encode("utf-8-sig")

        result = IGoExtReader().read(io.BytesIO(source))

        self.assertEqual(len(result.records), 2)
        first, second = result.records
        self.assertEqual(first.camera_type, 0x01)
        self.assertEqual(first.flags, 0x02)
        self.assertEqual(first.direction_type, 2)
        self.assertEqual(first.direction, 359)
        self.assertEqual(first.latitude, 559876)
        self.assertEqual(first.longitude, 371234)
        self.assertEqual(second.camera_type, 0x06)
        self.assertEqual(second.direction_type, 0)
        self.assertEqual(result.stats.read, 3)
        self.assertEqual(result.stats.skipped, 1)
        self.assertEqual(result.stats.fallback, 0)
        self.assertEqual(result.stats.warnings, 1)

    def test_maps_secondary_types(self) -> None:
        source = (
            b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\n"
            b"1,37.1,55.1,193,60,1,90\n"
            b"2,37.2,55.2,197,60,1,90\n"
        )

        result = IGoExtReader().read(io.BytesIO(source))

        self.assertEqual(
            [(record.camera_type, record.flags) for record in result.records],
            [(0x4A, 0), (0x01, 0x02)],
        )
        self.assertEqual(result.stats.fallback, 0)

    def test_missing_optional_values_use_safe_defaults(self) -> None:
        source = (
            b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\n"
            b"1,37.1,55.1,192,,,\n"
        )

        result = IGoExtReader().read(io.BytesIO(source))

        record = result.records[0]
        self.assertEqual(record.speed, 0)
        self.assertEqual(record.direction_type, 1)
        self.assertEqual(record.direction, 0)
        self.assertEqual(result.stats.warnings, 3)

    def test_rejects_igo_file(self) -> None:
        source = (
            b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\n"
            b"1,37.1,55.1,1,60,1,90\n"
            b"2,37.2,55.2,3,60,1,90\n"
        )

        with self.assertRaisesRegex(IGoFormatError, "unknown for iGoExt"):
            IGoExtReader().read(io.BytesIO(source))

    def test_rejects_missing_columns(self) -> None:
        with self.assertRaises(IGoFormatError):
            IGoExtReader().read(io.BytesIO(b"X,Y,TYPE\n37,55,192\n"))

    def test_rejects_invalid_csv_header(self) -> None:
        source = b'"' + b"a" * 200000 + b'"\n'
        with self.assertRaises(IGoFormatError):
            IGoExtReader().read(io.BytesIO(source))

    def test_skips_invalid_rows_with_warnings(self) -> None:
        source = (
            b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\n"
            b"1,37.1,55.1,192,300,1,90\n"
            b"2,-37.1,55.1,192,60,1,90\n"
            b"3,555.1,95.1,192,60,1,90\n"
            b"4,37.1,55.1,192,60,1,90,extra\n"
            b"5,37.1,55.1,abc,60,1,90\n"
            b"6,37.1,55.1,192,60,1,90\n"
        )

        result = IGoExtReader().read(io.BytesIO(source))

        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.stats.read, 6)
        self.assertEqual(result.stats.skipped, 5)
        self.assertEqual(result.stats.warnings, 5)
        self.assertTrue(
            all("row skipped" in message for message in result.stats.warning_messages)
        )
        self.assertIn("line 2: SPEED=300", result.stats.warning_messages[0])


class CityGuideReaderTest(unittest.TestCase):
    def test_reads_tags_and_single_direction_for_all_beam_types(self) -> None:
        source = (
            "2|Radars|1251\r\n"
            "18952|RU-1|55.98769|37.12349|1709|60|1713|0|1705|277|1706|150|\r\n"
            "18958|RU-2|55.00009|37.00009|1709|80|1713|1|1705|10|1706|200|\r\n"
            "18925|RU-3|54.1|36.1|1709|0|1713|2|1705|180|1706|50|\r\n"
        ).encode("cp1251")

        result = CityGuideReader().read(io.BytesIO(source))

        first, second, third = result.records
        self.assertEqual(first.camera_type, 0x01)
        self.assertEqual(first.flags, 0x02)
        self.assertEqual(first.direction, 97)
        self.assertEqual(first.direction_type, 1)
        self.assertEqual(first.distance, 15)
        self.assertEqual(first.latitude, 559876)
        self.assertEqual(first.longitude, 371234)
        self.assertEqual(second.camera_type, 0x4A)
        self.assertEqual(second.direction_type, 1)
        self.assertEqual(third.camera_type, 0x06)
        self.assertEqual(third.direction_type, 1)
        self.assertEqual(third.flags, 0)
        self.assertEqual(third.tolerance, 0)

    def test_intersection_cameras_match_igoext_traffic_directions(self) -> None:
        cityguide_source = (
            "2|Radars|1251\r\n"
            "18952|RU-59973|55.0815145|82.8970894|1709|60|1713|2|1705|316|1706|200|\r\n"
            "18952|RU-59974|55.0811575|82.8979155|1709|60|1713|2|1705|136|1706|200|\r\n"
            "18952|RU-59975|55.0808929|82.8971323|1709|60|1713|2|1705|188|1706|200|\r\n"
        ).encode("cp1251")
        igoext_source = (
            "IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\r\n"
            "69973,82.8970894,55.0815145,68,60,1,136\r\n"
            "69974,82.8979155,55.0811575,68,60,1,316\r\n"
            "69975,82.8971323,55.0808929,68,60,1,8\r\n"
        ).encode("utf-8-sig")

        cityguide = CityGuideReader().read(io.BytesIO(cityguide_source))
        igoext = IGoExtReader().read(io.BytesIO(igoext_source))

        self.assertEqual(len(cityguide.records), 3)
        self.assertEqual(len(igoext.records), 3)
        self.assertEqual(cityguide.stats.warnings, 0)
        self.assertEqual(igoext.stats.warnings, 0)
        self.assertEqual(
            [record.direction for record in cityguide.records], [136, 316, 8]
        )
        for actual, expected in zip(cityguide.records, igoext.records):
            with self.subTest(latitude=actual.latitude, longitude=actual.longitude):
                self.assertEqual(actual.latitude, expected.latitude)
                self.assertEqual(actual.longitude, expected.longitude)
                self.assertEqual(actual.speed, expected.speed)
                self.assertEqual(actual.direction, expected.direction)
                self.assertEqual(actual.direction_type, expected.direction_type)
                self.assertEqual(actual.direction_type, 1)

    def test_skips_blank_type_and_defaults_missing_tags(self) -> None:
        source = (
            "2|Radars|1251\r\n"
            "|RU-1|55.1|37.1|1709|60|\r\n"
            "99999|RU-2|55.2|37.2|\r\n"
        ).encode("cp1251")

        result = CityGuideReader().read(io.BytesIO(source))

        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.records[0].camera_type, 0x06)
        self.assertEqual(result.records[0].direction_type, 0)
        self.assertEqual(result.stats.skipped, 1)
        self.assertEqual(result.stats.fallback, 1)
        self.assertEqual(result.stats.warnings, 6)

    def test_cameras_without_azimuths_match_igoext_all_directions(self) -> None:
        cityguide_source = (
            "2|Radars|1251\r\n"
            "18950|RU-30030|60.1448699|64.7317165|1709|60|1713|0|\r\n"
            "18950|RU-30068|60.8953664|71.7732188|1709|90|1713|0|\r\n"
            "18950|RU-30084|60.7609516|72.8298068|1709|90|1713|0|\r\n"
        ).encode("cp1251")
        igoext_source = (
            "IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\r\n"
            "30030,64.7317165,60.1448699,199,60,0,0\r\n"
            "30068,71.7732188,60.8953664,199,90,0,0\r\n"
            "30084,72.8298068,60.7609516,199,90,0,0\r\n"
        ).encode("utf-8-sig")

        cityguide = CityGuideReader().read(io.BytesIO(cityguide_source))
        igoext = IGoExtReader().read(io.BytesIO(igoext_source))

        self.assertEqual(len(cityguide.records), 3)
        self.assertEqual(len(igoext.records), 3)
        self.assertEqual(cityguide.stats.skipped, 0)
        for actual, expected in zip(cityguide.records, igoext.records):
            with self.subTest(latitude=actual.latitude, longitude=actual.longitude):
                self.assertEqual(actual.latitude, expected.latitude)
                self.assertEqual(actual.longitude, expected.longitude)
                self.assertEqual(actual.camera_type, expected.camera_type)
                self.assertEqual(actual.speed, expected.speed)
                self.assertEqual(actual.direction, expected.direction)
                self.assertEqual(actual.direction_type, expected.direction_type)
                self.assertEqual(actual.direction_type, 0)

    def test_missing_empty_and_blank_azimuths_use_all_directions(self) -> None:
        for beam_type in (0, 1, 2):
            for azimuth_tags in ("", "1705||1707||", "1705|  |1707|  |"):
                with self.subTest(beam_type=beam_type, azimuth_tags=azimuth_tags):
                    source = (
                        "2|Radars|1251\r\n"
                        f"18059|RU-1|55.1|37.1|1709|60|1713|{beam_type}|"
                        f"1706|200|{azimuth_tags}\r\n"
                    ).encode("cp1251")

                    result = CityGuideReader().read(io.BytesIO(source))

                    self.assertEqual(len(result.records), 1)
                    record = result.records[0]
                    self.assertEqual(record.direction_type, 0)
                    self.assertEqual(record.direction, 0)
                    self.assertEqual(record.distance, 20)
                    self.assertEqual(result.stats.warnings, 1)
                    self.assertIn(
                        "using all directions", result.stats.warning_messages[0]
                    )

    def test_zero_azimuth_is_a_single_north_facing_direction(self) -> None:
        for direction_tag, distance_tag in (("1705", "1706"), ("1707", "1708")):
            with self.subTest(direction_tag=direction_tag):
                source = (
                    "2|Radars|1251\r\n"
                    "18059|RU-1|55.1|37.1|1709|60|1713|0|"
                    f"{direction_tag}|0|{distance_tag}|200|\r\n"
                ).encode("cp1251")

                result = CityGuideReader().read(io.BytesIO(source))

                self.assertEqual(len(result.records), 1)
                record = result.records[0]
                self.assertEqual(record.direction_type, 1)
                self.assertEqual(record.direction, 180)
                self.assertEqual(record.distance, 20)
                self.assertEqual(result.stats.warnings, 0)

    def test_two_azimuths_preserve_independent_directions_and_distances(self) -> None:
        source = (
            "2|Radars|1251\r\n"
            "18952|RU-1|55.1|37.1|1709|60|1713|2|"
            "1705|10|1706|200|1707|75|1708|400|\r\n"
        ).encode("cp1251")

        result = CityGuideReader().read(io.BytesIO(source))

        self.assertEqual(len(result.records), 2)
        first, second = result.records
        self.assertEqual(
            (first.direction, first.direction_type, first.distance), (190, 1, 20)
        )
        self.assertEqual(
            (second.direction, second.direction_type, second.distance), (255, 1, 40)
        )
        self.assertEqual(first.latitude, second.latitude)
        self.assertEqual(first.longitude, second.longitude)
        self.assertEqual(
            (first.camera_type, first.flags, first.speed), (0x01, 0x02, 60)
        )
        self.assertEqual(
            (second.camera_type, second.flags, second.speed), (0x01, 0x02, 60)
        )
        self.assertEqual(result.stats.read, 1)
        self.assertEqual(result.stats.skipped, 0)
        self.assertEqual(result.stats.warnings, 0)

    def test_second_azimuth_without_first_uses_its_distance(self) -> None:
        source = (
            "2|Radars|1251\r\n"
            "18059|RU-1|55.1|37.1|1709|60|1713|1|"
            "1705| |1706|100|1707|359|1708|400|\r\n"
        ).encode("cp1251")

        result = CityGuideReader().read(io.BytesIO(source))

        self.assertEqual(len(result.records), 1)
        record = result.records[0]
        self.assertEqual(
            (record.direction, record.direction_type, record.distance), (179, 1, 40)
        )
        self.assertEqual(result.stats.warnings, 0)

    def test_missing_second_distance_defaults_to_zero_with_warning(self) -> None:
        source = (
            "2|Radars|1251\r\n"
            "18059|RU-1|55.1|37.1|1709|60|1713|0|1707|20|\r\n"
        ).encode("cp1251")

        result = CityGuideReader().read(io.BytesIO(source))

        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.records[0].direction, 200)
        self.assertEqual(result.records[0].direction_type, 1)
        self.assertEqual(result.records[0].distance, 0)
        self.assertEqual(result.stats.warnings, 1)
        self.assertIn("tag 1708", result.stats.warning_messages[0])

    def test_second_distance_follows_firmware_limits(self) -> None:
        for metres, expected in ((5, 10), (2500, 200)):
            with self.subTest(metres=metres):
                source = (
                    "2|Radars|1251\r\n"
                    "18059|RU-1|55.1|37.1|1709|60|1713|0|"
                    f"1707|180|1708|{metres}|\r\n"
                ).encode("cp1251")

                result = CityGuideReader().read(io.BytesIO(source))

                self.assertEqual(result.records[0].distance, expected)
                self.assertEqual(result.stats.warnings, 1)
                self.assertIn("tag 1708", result.stats.warning_messages[0])

    def test_invalid_second_fields_skip_the_entire_row(self) -> None:
        for second_tags in (
            "1707|-1|1708|400|",
            "1707|360|1708|400|",
            "1707|bad|1708|400|",
            "1707|75|1708|-1|",
            "1707|75|1708|bad|",
        ):
            with self.subTest(second_tags=second_tags):
                source = (
                    "2|Radars|1251\r\n"
                    "18059|RU-1|55.1|37.1|1709|60|1713|0|"
                    f"1705|10|1706|200|{second_tags}\r\n"
                ).encode("cp1251")

                result = CityGuideReader().read(io.BytesIO(source))

                self.assertEqual(result.records, ())
                self.assertEqual(result.stats.read, 1)
                self.assertEqual(result.stats.skipped, 1)
                self.assertIn("row skipped", result.stats.warning_messages[-1])

    def test_skips_malformed_and_invalid_rows(self) -> None:
        source = (
            b"2|Radars|1251\r\n"
            b"18059|RU-1|55.1|37.1\r\n"
            b"18059|RU-2|55.1|37.1|1713|5|\r\n"
            b"\r\n"
            b"18059|RU-3|55.1|37.1|1709|60|\r\n"
            b"\r\n"
        )

        result = CityGuideReader().read(io.BytesIO(source))

        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.stats.read, 3)
        self.assertEqual(result.stats.skipped, 2)

    def test_rejects_invalid_header(self) -> None:
        with self.assertRaises(CityGuideFormatError):
            CityGuideReader().read(io.BytesIO(b"1|Radars|1251\r\n"))

    def test_direction_wraps_and_distance_follows_firmware_limits(self) -> None:
        source = (
            "2|Radars|1251\r\n"
            "18059|RU-1|55.1|37.1|1709|60|1713|0|1705|0|1706|5|\r\n"
            "18059|RU-2|55.1|37.1|1709|60|1713|0|1705|180|1706|2500|\r\n"
            "18059|RU-3|55.1|37.1|1709|60|1713|0|1706|50|\r\n"
        ).encode("cp1251")

        first, second, third = CityGuideReader().read(io.BytesIO(source)).records

        self.assertEqual(first.direction, 180)
        self.assertEqual(first.distance, 10)
        self.assertEqual(second.direction, 0)
        self.assertEqual(second.distance, 200)
        self.assertEqual(third.direction, 0)
        self.assertEqual(first.direction_type, 1)
        self.assertEqual(second.direction_type, 1)
        self.assertEqual(third.direction_type, 0)
        self.assertEqual(third.distance, 5)


class CityGuide51ReaderTest(unittest.TestCase):
    def test_maps_every_object_kind_to_all_direction_records(self) -> None:
        expected = {
            "ММ": (0x06, 0),
            "СТЦ": (0x06, 0),
            "ПТК": (0x06, 0),
            "ДПСкам": (0x06, 0),
            "ТРНГ": (0x4A, 0),
            "МЗ": (0x4A, 0),
            "МЛЖ": (0x0B, 0),
            "СТР": (0x01, 0),
            "ВБ": (0x0C, 0),
            "СВТФ": (0x01, 0x02),
            "ЖД": (0x01, 0x02),
            "ДПС": (0x07, 0),
            "ДПСмоб": (0x4A, 0),
            "СР.НАЧ": (0x06, 0),
            "СР.КОН": (0x06, 0),
        }
        source = (
            CITYGUIDE51_HEADER
            + "".join(
                f"{index}. {kind}|55.{index:02d}|37.{index:02d}\r\n"
                for index, kind in enumerate(expected)
            )
        ).encode("cp1251")

        result = CityGuide51Reader().read(io.BytesIO(source))

        self.assertEqual(len(result.records), len(expected))
        self.assertEqual(result.stats.warnings, 0)
        for kind, record in zip(expected, result.records):
            with self.subTest(kind=kind):
                self.assertEqual((record.camera_type, record.flags), expected[kind])
                self.assertEqual(
                    (record.direction, record.direction_type, record.speed),
                    (0, 0, 0),
                )
                self.assertEqual(record.distance, 0)

    def test_reads_names_with_and_without_object_numbers(self) -> None:
        source = (
            CITYGUIDE51_HEADER
            + "4. МЛЖ|51.6482993|39.0990694\r\n"
            + "ВБ 77-СТ|55.8143768|37.3903770\r\n"
            + "СР.НАЧ BY-05|53.6359530|27.4665096\r\n"
        ).encode("cp1251")

        result = CityGuide51Reader().read(io.BytesIO(source))

        self.assertEqual(
            [
                (record.camera_type, record.latitude, record.longitude)
                for record in result.records
            ],
            [(0x0B, 516482, 390990), (0x0C, 558143, 373903), (0x06, 536359, 274665)],
        )

    def test_skips_blank_kind_and_falls_back_on_unknown_kind(self) -> None:
        source = (
            CITYGUIDE51_HEADER + "1. НОВЫЙ|55.1|37.1\r\n2.|55.2|37.2\r\n"
        ).encode("cp1251")

        result = CityGuide51Reader().read(io.BytesIO(source))

        self.assertEqual([record.camera_type for record in result.records], [0x06])
        self.assertEqual(result.stats.fallback, 1)
        self.assertEqual(result.stats.skipped, 1)
        self.assertEqual(
            result.stats.warning_messages,
            [
                "line 2: unknown object kind 'НОВЫЙ', using 0x06",
                "line 3: blank object kind, row skipped",
            ],
        )

    def test_skips_malformed_rows_with_warnings(self) -> None:
        source = (
            CITYGUIDE51_HEADER
            + "1. ММ|55.1\r\n"
            + "2. ММ|95.1|37.1\r\n"
            + "\r\n"
            + "3. ММ|55.1|37.1\r\n"
        ).encode("cp1251")

        result = CityGuide51Reader().read(io.BytesIO(source))

        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.stats.read, 3)
        self.assertEqual(result.stats.skipped, 2)
        self.assertEqual(
            result.stats.warning_messages,
            [
                "line 2: malformed CityGuide 5.1 row, row skipped",
                "line 3: latitude=95.1 is outside 0..90 (N/E only), row skipped",
            ],
        )

    def test_rejects_invalid_input(self) -> None:
        for source in (b"", b"2|Radars|1251\r\n", b"1|Radars|65001\r\n", b"\x98"):
            with self.subTest(source=source), self.assertRaises(CityGuide51FormatError):
                CityGuide51Reader().read(io.BytesIO(source))


class SpeedCamOnlineReaderTest(unittest.TestCase):
    def test_joins_type_speed_direction_and_distance(self) -> None:
        source = speedcamonline_zip(
            igoext=(
                "1,37.1,55.1,192,60,1,90\r\n"
                "2,37.2,55.2,206,40,1,211\r\n"
                "3,37.3,55.3,68,60,1,10\r\n"
            ),
            cityguide=(
                "18059|RU-1|55.1|37.1|1709|60|1713|0|1705|270|1706|300|\r\n"
                "18952|RU-3|55.3|37.3|1709|60|1713|0|1705|190|1706|150|\r\n"
            ),
            cityguide51=(
                "1. МЛЖ|55.1|37.1\r\n"
                "2. ДПС|55.2|37.2\r\n"
                "ВБ 77-СТ|55.3|37.3\r\n"
            ),
        )

        result = SpeedCamOnlineReader().read(source)

        dummy, post, video_block = result.records
        self.assertEqual(
            (dummy.camera_type, dummy.flags, dummy.speed, dummy.direction),
            (0x0B, 0, 60, 90),
        )
        self.assertEqual((dummy.latitude, dummy.longitude), (551000, 371000))
        self.assertEqual((dummy.direction_type, dummy.distance), (1, 30))
        self.assertEqual(
            (post.camera_type, post.speed, post.direction, post.distance),
            (0x07, 40, 211, 0),
        )
        self.assertEqual((video_block.camera_type, video_block.flags), (0x0C, 0))
        self.assertEqual(video_block.distance, 15)
        self.assertEqual(result.stats.read, 8)
        self.assertEqual(result.stats.skipped, 0)
        self.assertEqual(result.stats.fallback, 0)
        self.assertEqual(
            result.stats.warning_messages,
            [
                (
                    "1 cameras of igoext.txt not found in cityguide.bkm, "
                    "using the firmware default alert distance"
                )
            ],
        )

    def test_camera_missing_in_cityguide51_keeps_igoext_type(self) -> None:
        source = speedcamonline_zip(
            igoext="1,37.1,55.1,206,40,1,90\r\n2,37.2,55.2,68,60,1,90\r\n",
            cityguide51="1.|55.1|37.1\r\n2. СТР|55.2|37.2\r\n",
        )

        result = SpeedCamOnlineReader().read(source)

        post, strelka = result.records
        self.assertEqual((post.camera_type, post.flags), (0x07, 0))
        self.assertEqual((strelka.camera_type, strelka.flags), (0x01, 0))
        self.assertEqual(result.stats.fallback, 1)
        self.assertEqual(result.stats.skipped, 1)
        self.assertIn(
            "cityguide51.txt: line 2: blank object kind, row skipped",
            result.stats.warning_messages,
        )
        self.assertIn(
            "camera 55.1000/37.1000 not found in cityguide51.txt, "
            "using type 0x07 from igoext.txt",
            result.stats.warning_messages,
        )

    def test_unknown_cityguide51_kind_counts_as_fallback(self) -> None:
        source = speedcamonline_zip(
            igoext="1,37.1,55.1,206,40,1,90\r\n",
            cityguide51="1. НОВЫЙ|55.1|37.1\r\n",
        )

        result = SpeedCamOnlineReader().read(source)

        self.assertEqual([record.camera_type for record in result.records], [0x06])
        self.assertEqual(result.stats.fallback, 1)
        self.assertIn(
            "cityguide51.txt: line 2: unknown object kind 'НОВЫЙ', using 0x06",
            result.stats.warning_messages,
        )

    def test_cityguide_only_camera_needs_a_cityguide51_type(self) -> None:
        source = speedcamonline_zip(
            cityguide=(
                "18059|RU-1|55.1|37.1|1709|60|1713|0|1705|270|1706|300|\r\n"
                "18925|RU-2|55.2|37.2|1709|0|1713|0|1705|300|1706|65|\r\n"
            ),
            cityguide51="1. ДПС|55.1|37.1\r\n",
        )

        result = SpeedCamOnlineReader().read(source)

        self.assertEqual(len(result.records), 1)
        record = result.records[0]
        self.assertEqual(
            (record.camera_type, record.speed, record.direction, record.distance),
            (0x07, 60, 90, 30),
        )
        self.assertEqual(result.stats.skipped, 1)
        self.assertEqual(result.stats.fallback, 0)
        self.assertIn(
            "camera 55.1000/37.1000 not found in igoext.txt, "
            "using speed and direction from cityguide.bkm",
            result.stats.warning_messages,
        )
        self.assertIn(
            "camera 55.2000/37.2000 found only in cityguide.bkm, skipped",
            result.stats.warning_messages,
        )

    def test_cityguide51_only_camera_is_skipped(self) -> None:
        source = speedcamonline_zip(cityguide51="1. ДПС|55.1|37.1\r\n")

        result = SpeedCamOnlineReader().read(source)

        self.assertEqual(result.records, ())
        self.assertEqual(result.stats.skipped, 1)
        self.assertEqual(
            result.stats.warning_messages,
            ["camera 55.1000/37.1000 found only in cityguide51.txt, skipped"],
        )

    def test_same_cell_cameras_pair_with_types_in_file_order(self) -> None:
        source = speedcamonline_zip(
            igoext=(
                "1,37.10001,55.10001,192,60,1,90\r\n"
                "2,37.10002,55.10002,68,60,1,270\r\n"
            ),
            cityguide51=(
                "1. ММ|55.10001|37.10001\r\n"
                "2. СВТФ|55.10002|37.10002\r\n"
            ),
        )

        result = SpeedCamOnlineReader().read(source)

        self.assertEqual(
            [(record.camera_type, record.flags) for record in result.records],
            [(0x06, 0), (0x01, 0x02)],
        )

    def test_distance_matches_the_same_direction(self) -> None:
        source = speedcamonline_zip(
            igoext="1,37.1,55.1,192,60,1,270\r\n2,37.1,55.1,192,60,1,90\r\n",
            cityguide=(
                "18059|RU-2|55.1|37.1|1709|60|1713|0|1705|270|1706|500|\r\n"
                "18059|RU-1|55.1|37.1|1709|60|1713|0|1705|90|1706|200|\r\n"
            ),
            cityguide51="1. ММ|55.1|37.1\r\n2. ММ|55.1|37.1\r\n",
        )

        result = SpeedCamOnlineReader().read(source)

        self.assertEqual(
            [(record.direction, record.distance) for record in result.records],
            [(270, 20), (90, 50)],
        )

    def test_member_names_ignore_case_directories_and_extra_files(self) -> None:
        source = zip_of(
            {
                "export/IGoExt.TXT": (
                    IGOEXT_HEADER + "1,37.1,55.1,192,60,1,90\r\n"
                ).encode(),
                "export/CityGuide.bkm": CITYGUIDE_HEADER.encode(),
                "export/cityguide51": (
                    CITYGUIDE51_HEADER + "1. ДПС|55.1|37.1\r\n"
                ).encode("cp1251"),
                "export/igo.txt": b"not used",
                "__MACOSX/export/._igoext.TXT": b"resource fork",
            }
        )

        result = SpeedCamOnlineReader().read(source)

        self.assertEqual([record.camera_type for record in result.records], [0x07])

    def test_rejects_missing_member(self) -> None:
        members = {
            "igoext.txt": IGOEXT_HEADER.encode(),
            "cityguide.bkm": CITYGUIDE_HEADER.encode(),
            "cityguide51.txt": CITYGUIDE51_HEADER.encode("cp1251"),
        }
        for missing in members:
            with self.subTest(missing=missing):
                source = zip_of(
                    {name: data for name, data in members.items() if name != missing}
                )

                with self.assertRaisesRegex(
                    SpeedCamOnlineFormatError, f"ZIP lacks {missing.split('.')[0]};"
                ):
                    SpeedCamOnlineReader().read(source)

    def test_rejects_duplicate_member(self) -> None:
        source = speedcamonline_zip(**{"backup/igoext.csv": IGOEXT_HEADER.encode()})

        with self.assertRaisesRegex(SpeedCamOnlineFormatError, "several igoext files"):
            SpeedCamOnlineReader().read(source)

    def test_rejects_non_zip_input(self) -> None:
        with self.assertRaisesRegex(SpeedCamOnlineFormatError, "not a ZIP"):
            SpeedCamOnlineReader().read(io.BytesIO(CITYGUIDE_HEADER.encode()))

    def test_member_format_errors_name_the_file(self) -> None:
        for name, data in (
            ("cityguide.bkm", b"1|Radars|1251\r\n"),
            ("igoext.txt", b"X,Y\r\n"),
            ("cityguide51.txt", b"2|Radars|1251\r\n"),
        ):
            with self.subTest(name=name):
                source = speedcamonline_zip(**{name: data})

                with self.assertRaisesRegex(SpeedCamOnlineFormatError, f"^{name}: "):
                    SpeedCamOnlineReader().read(source)


def strelka(rows: str) -> io.BytesIO:
    return io.BytesIO((STRELKA_HEADER + rows).encode("cp1251"))


class StrelkaReaderTest(unittest.TestCase):
    def test_maps_camera_types(self) -> None:
        source = strelka(
            f"1,37.1,55.1,1,60,1,24 // a1 | 500 | 25 | {STRELKA_MASK} |  | Кордон | \n"
            f"2,37.2,55.2,3,60,1,24 // a2 | 500 | 15 | {STRELKA_MASK} |  | Автоураган | \n"
            f"3,37.3,55.3,10,60,1,24 // a3 | 500 | 15 | {STRELKA_MASK} |  |  | \n"
            f"4,37.4,55.4,11,60,1,24 // a4 | 500 | 15 | {STRELKA_MASK} |  |  | \n"
            f"5,37.5,55.5,12,60,1,24 // a5 | 500 | 15 | {STRELKA_MASK} |  |  | \n"
            f"6,37.6,55.6,23,60,1,24 // a6 | 500 | 15 | {STRELKA_MASK} |  | - | \n"
            f"7,37.7,55.7,5,90,1,24 // a7 | 600 | 20 | {STRELKA_MASK} | 13-10-2026 |  | \n"
        )

        result = StrelkaReader().read(source)

        self.assertEqual(
            [record.camera_type for record in result.records],
            [0x06, 0x01, 0x0B, 0x06, 0x06, 0x07, 0x4A],
        )
        self.assertEqual(
            [record.flags for record in result.records], [0, 0x02, 0, 0, 0, 0, 0]
        )
        self.assertEqual(result.stats.fallback, 0)
        self.assertEqual(result.stats.warning_messages, [])

    def test_reads_fields_and_turns_camera_heading_to_traffic_heading(self) -> None:
        source = strelka(
            f"4,60.651221,56.805247,1,80,2,24 // a1 | 350 | 25 | {STRELKA_MASK} |  | Кордон | Екатеринбург\n"
            f"5,60.651473,56.805182,1,40,0,221 // a2 | 150 | 15 | {STRELKA_MASK} |  |  | \n"
            f"6,60.6,56.8,1,60,1,360 // a3 | 500 | 15 | {STRELKA_MASK} |  |  | \n"
            f"7,60.6,56.8,1,60,1,180 // a4 | 500 | 15 | {STRELKA_MASK} |  |  | \n"
        )

        first, second, third, fourth = StrelkaReader().read(source).records

        self.assertEqual(first.latitude, 568052)
        self.assertEqual(first.longitude, 606512)
        self.assertEqual(first.speed, 80)
        self.assertEqual(first.direction_type, 2)
        self.assertEqual(first.direction, 204)
        self.assertEqual(first.distance, 35)
        self.assertEqual(first.tolerance, 25)
        self.assertEqual(second.direction_type, 0)
        self.assertEqual(second.direction, 41)
        self.assertEqual(second.distance, 15)
        self.assertEqual(third.direction, 180)
        self.assertEqual(fourth.direction, 0)

    def test_plain_export_uses_firmware_distance_and_tolerance(self) -> None:
        source = strelka("1,37.1,55.1,1,60,1,90\n2,37.2,55.2,1,60,1,90 // a2\n")

        result = StrelkaReader().read(source)

        self.assertEqual([record.distance for record in result.records], [0, 0])
        self.assertEqual([record.tolerance for record in result.records], [0, 0])
        self.assertEqual(result.stats.warning_messages, [])

    def test_distance_and_tolerance_follow_firmware_limits(self) -> None:
        source = strelka(
            f"1,37.1,55.1,1,60,1,90 // a1 | 1 | 55 | {STRELKA_MASK} |  |  | \n"
            f"2,37.2,55.2,1,60,1,90 // a2 | 2500 | 45 | {STRELKA_MASK} |  |  | \n"
            f"3,37.3,55.3,1,60,1,90 // a3 | 0 | 0 | {STRELKA_MASK} |  |  | \n"
        )

        result = StrelkaReader().read(source)

        first, second, third = result.records
        self.assertEqual((first.distance, first.tolerance), (10, 45))
        self.assertEqual((second.distance, second.tolerance), (200, 45))
        self.assertEqual((third.distance, third.tolerance), (0, 0))
        self.assertEqual(
            result.stats.warning_messages,
            [
                "line 2: DISTANCE=1 raised to 100 metres",
                "line 3: DISTANCE=2500 clamped to 2000 metres",
                "1 ANGLE values above 45 clamped to 45 degrees",
            ],
        )

    def test_skips_road_hazards_with_one_warning_per_type(self) -> None:
        source = strelka(
            "1,37.1,55.1,18,20,1,90 // a1 | 100 | 15 | | | | \n"
            "2,37.2,55.2,18,20,1,90 // a2 | 100 | 15 | | | | \n"
            "3,37.3,55.3,100,60,1,90 // a3 | 500 | 15 | | | | Каменка\n"
            "4,37.4,55.4,1,60,1,90\n"
        )

        result = StrelkaReader().read(source)

        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.stats.read, 4)
        self.assertEqual(result.stats.skipped, 3)
        self.assertEqual(
            result.stats.warning_messages,
            [
                "2 road hazards of TYPE 18 skipped",
                "1 road hazards of TYPE 100 skipped",
            ],
        )

    def test_unknown_type_falls_back_to_stationary_radar(self) -> None:
        source = strelka("1,37.1,55.1,99,60,1,90\n2,37.2,55.2,1,60,1,90\n")

        result = StrelkaReader().read(source)

        self.assertEqual(result.records[0].camera_type, 0x06)
        self.assertEqual(result.stats.fallback, 1)
        self.assertEqual(
            result.stats.warning_messages, ["line 2: unknown TYPE 99, using 0x06"]
        )

    def test_rejects_file_with_mostly_unknown_types(self) -> None:
        source = strelka("1,37.1,55.1,99,60,1,90\n2,37.2,55.2,98,60,1,90\n")

        with self.assertRaisesRegex(StrelkaFormatError, "2 of 2 TYPE values"):
            StrelkaReader().read(source)

    def test_skips_invalid_rows_with_warnings(self) -> None:
        source = strelka(
            "1,37.1,55.1,,60,1,90\n"
            "2,37.2,55.2,1,60,1\n"
            "3,-37.3,55.3,1,60,1,90\n"
            "4,37.4,55.4,1,60,3,90\n"
            "5,37.5,55.5,1,60,1,361\n"
            "6,37.6,55.6,1,,1,90\n"
            "7,37.7,55.7,1,60,1,90 // a7 | far | 15\n"
            "8,37.8,55.8,1,60,1,90 // a8 | -5 | 15\n"
            "\n"
            "9,37.9,55.9,1,60,1,90\n"
        )

        result = StrelkaReader().read(source)

        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.stats.read, 9)
        self.assertEqual(result.stats.skipped, 8)
        self.assertEqual(
            result.stats.warning_messages,
            [
                "line 2: blank TYPE, row skipped",
                "line 3: expected 7 CSV columns, got 6, row skipped",
                "line 4: X=-37.3 is outside 0..180 (N/E only), row skipped",
                "line 5: DIRTYPE=3 is outside 0..2, row skipped",
                "line 6: DIRECTION=361 is outside 0..360, row skipped",
                "line 7: blank SPEED, row skipped",
                "line 8: invalid DISTANCE value 'far', row skipped",
                "line 9: DISTANCE=-5 must not be negative, row skipped",
            ],
        )

    def test_rejects_invalid_input(self) -> None:
        for name, data in (
            ("empty", b""),
            ("header", b"X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\n"),
            ("igo", b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION,DISTANCE,ANGLE\n"),
            ("encoding", STRELKA_HEADER.encode() + b"1,37.1,55.1,1,60,1,90 // \x98\n"),
        ):
            with self.subTest(name=name), self.assertRaises(StrelkaFormatError):
                StrelkaReader().read(io.BytesIO(data))


class NeolineDBReaderTest(unittest.TestCase):
    def test_round_trip_keeps_duplicates(self) -> None:
        records = (NORTH, NORTH, SOUTH, SOUTH, SOUTH)
        source = database(records)

        result = NeolineDBReader().read(io.BytesIO(source))

        self.assertEqual(result.records, records)
        self.assertEqual(result.date, "270926")
        self.assertEqual((result.stats.read, result.stats.skipped), (5, 0))
        self.assertEqual(database(result.records, result.date), source)

    def test_keeps_source_order(self) -> None:
        records = database((SOUTH,))[HEADER_SIZE:] + database((NORTH,))[HEADER_SIZE:]
        source = database((SOUTH,) * 2)[:HEADER_SIZE] + records

        result = NeolineDBReader().read(io.BytesIO(source))

        self.assertEqual(result.records, (SOUTH, NORTH))

    def test_ignores_build_version_and_name(self) -> None:
        source = bytearray(database(date="010226"))
        source[0x200:0x400] = bytes(0x200)
        source[0x420:0x427] = bytes(range(7))

        result = NeolineDBReader().read(io.BytesIO(source))

        self.assertEqual(
            database(result.records, result.date), database(date="010226")
        )

    def test_rejects_invalid_databases(self) -> None:
        for name, (data, message) in invalid_databases().items():
            with self.subTest(case=name), self.assertRaisesRegex(NeolineDBError, message):
                NeolineDBReader().read(io.BytesIO(data))

    def test_counts_all_invalid_records(self) -> None:
        data = patched_record(0, 11, b"\x03", database())
        data = patched_record(1, 11, b"\x03", data)

        with self.assertRaisesRegex(NeolineDBError, "2 of 2.*record 1:"):
            NeolineDBReader().read(io.BytesIO(data))


if __name__ == "__main__":
    unittest.main()
