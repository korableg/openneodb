import unittest

import openneodb
import openneodb.db

ROOT_NAMES = (
    "FALLBACK_CAMERA_TYPE",
    "MAX_ALERT_DISTANCE",
    "MIN_ALERT_DISTANCE",
    "CameraFlags",
    "CameraRecord",
    "CameraType",
    "DirectionType",
    "CityGuide51FormatError",
    "CityGuide51Reader",
    "CityGuideFormatError",
    "CityGuideReader",
    "IGoExtReader",
    "IGoFormatError",
    "IGoReader",
    "NeolineDBError",
    "NeolineDBReader",
    "NeolineDBWriter",
    "Reader",
    "ReaderStats",
    "ReadResult",
    "SourceFormatError",
    "SpeedCamOnlineFormatError",
    "SpeedCamOnlineReader",
    "StrelkaFormatError",
    "StrelkaReader",
    "__version__",
)
DB_NAMES = (
    "FALLBACK_CAMERA_TYPE",
    "MAX_ALERT_DISTANCE",
    "MAX_DIRECTION",
    "MAX_DIRECTION_TYPE",
    "MAX_LATITUDE",
    "MAX_LONGITUDE",
    "MIN_ALERT_DISTANCE",
    "MIN_DIRECTION_TYPE",
    "CameraFlags",
    "CameraRecord",
    "CameraType",
    "DirectionType",
    "NeolineDBError",
    "NeolineDBReader",
    "NeolineDBWriter",
    "ReaderStats",
    "ReadResult",
)
WRITER_ATTRIBUTES = (
    "MAGIC",
    "SUBHEADER",
    "XOR_KEY",
    "FILENAME_OFFSET",
    "FILENAME",
    "METADATA_OFFSET",
    "HEADER_SIZE",
    "RECORD_SIZE",
    "MAX_FILE_SIZE",
    "MAX_RECORDS",
    "BUILD",
    "VERSION",
)


class PublicAPITest(unittest.TestCase):
    def test_names_are_importable(self) -> None:
        for module, names in ((openneodb, ROOT_NAMES), (openneodb.db, DB_NAMES)):
            for name in names:
                with self.subTest(module=module.__name__, name=name):
                    self.assertTrue(hasattr(module, name))
                    self.assertIn(name, {*module.__all__, "__version__"})

    def test_writer_keeps_layout_attributes(self) -> None:
        for name in WRITER_ATTRIBUTES:
            with self.subTest(name=name):
                self.assertTrue(hasattr(openneodb.NeolineDBWriter, name))

    def test_format_errors_share_a_base(self) -> None:
        for name in ROOT_NAMES:
            if name.endswith("FormatError"):
                with self.subTest(name=name):
                    error = getattr(openneodb, name)
                    self.assertTrue(issubclass(error, openneodb.SourceFormatError))
        self.assertTrue(issubclass(openneodb.SourceFormatError, ValueError))
        self.assertTrue(issubclass(openneodb.NeolineDBError, ValueError))


if __name__ == "__main__":
    unittest.main()
