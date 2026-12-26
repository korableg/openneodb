import struct
from collections.abc import Iterable

from ..model import CameraRecord, record_error
from . import layout
from .layout import NeolineDBError


class NeolineDBWriter:
    MAGIC = layout.MAGIC
    SUBHEADER = layout.SUBHEADER
    XOR_KEY = layout.XOR_KEY
    FILENAME_OFFSET = layout.FILENAME_OFFSET
    FILENAME = layout.FILENAME
    METADATA_OFFSET = layout.METADATA_OFFSET
    HEADER_SIZE = layout.HEADER_SIZE
    RECORD_SIZE = layout.RECORD_SIZE
    MAX_FILE_SIZE = layout.MAX_FILE_SIZE
    MAX_RECORDS = layout.MAX_RECORDS
    BUILD = layout.BUILD
    VERSION = layout.VERSION

    def __init__(self, date: str) -> None:
        self.date = layout.validate_date(date)

    def build(self, records: Iterable[CameraRecord]) -> bytes:
        source_records = list(records)
        if not source_records:
            raise NeolineDBError("no records to write")
        if len(source_records) > self.MAX_RECORDS:
            raise NeolineDBError(
                f"record count {len(source_records)} exceeds {self.MAX_RECORDS}"
            )
        for index, record in enumerate(source_records):
            self._validate_record(record, index)
        ordered_records = sorted(source_records, key=lambda record: -record.latitude)
        record_blob = b"".join(map(layout.encode_record, ordered_records))
        metadata = self._build_metadata(len(ordered_records))
        header = bytearray(self.METADATA_OFFSET)
        header[:16] = self.MAGIC
        header[0x100:0x107] = self.SUBHEADER
        struct.pack_into(
            "<I",
            header,
            layout.PAYLOAD_LENGTH_OFFSET,
            len(metadata) + len(record_blob),
        )
        header[self.FILENAME_OFFSET:self.FILENAME_OFFSET + len(self.FILENAME)] = (
            self.FILENAME
        )
        return bytes(header) + metadata + record_blob

    def _build_metadata(self, record_count: int) -> bytes:
        return (
            b"\xff" * 16
            + self.date.encode("ascii")
            + b"\x00\x00"
            + b"\xff" * 8
            + self.BUILD
            + self.VERSION
            + b"\xff" * 9
            + struct.pack("<I", record_count)
            + b"\xff" * 12
        )

    @staticmethod
    def _validate_record(record: CameraRecord, index: int) -> None:
        if not isinstance(record, CameraRecord):
            raise NeolineDBError(f"record {index} is not a CameraRecord")
        error = record_error(record)
        if error:
            raise NeolineDBError(f"record {index} {error}")
