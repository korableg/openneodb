import struct
from typing import BinaryIO

from ..model import CameraRecord, ReaderStats, ReadResult, record_error
from . import layout
from .layout import NeolineDBError


class NeolineDBReader:
    """Ready Neoline DB; records keep their values, order and duplicates."""

    def read(self, source: BinaryIO) -> ReadResult:
        data = source.read()
        count = self._record_count(data)
        date = self._date(data)
        size = layout.RECORD_SIZE
        records = tuple(
            layout.decode_record(data[start : start + size])
            for start in range(layout.HEADER_SIZE, len(data), size)
        )
        self._validate_records(records)
        return ReadResult(records, ReaderStats(read=count), date)

    @staticmethod
    def _record_count(data: bytes) -> int:
        if not data.startswith(layout.MAGIC):
            raise NeolineDBError("not a Neoline DB: invalid magic")
        if len(data) < layout.HEADER_SIZE:
            raise NeolineDBError(
                f"truncated Neoline DB: {len(data)} bytes, "
                f"header alone takes {layout.HEADER_SIZE}"
            )
        (count,) = struct.unpack_from("<I", data, layout.RECORD_COUNT_OFFSET)
        if not count:
            raise NeolineDBError("Neoline DB has no records")
        if count > layout.MAX_RECORDS:
            raise NeolineDBError(
                f"record count {count} exceeds {layout.MAX_RECORDS}"
            )
        size = layout.HEADER_SIZE + count * layout.RECORD_SIZE
        if len(data) != size:
            raise NeolineDBError(
                f"file size is {len(data)} bytes, {count} records require {size}"
            )
        (length,) = struct.unpack_from("<I", data, layout.PAYLOAD_LENGTH_OFFSET)
        expected = size - layout.METADATA_OFFSET
        if length != expected:
            raise NeolineDBError(
                f"payload length is {length}, {count} records require {expected}"
            )
        return count

    @staticmethod
    def _date(data: bytes) -> str:
        offset = layout.DATE_OFFSET
        value = data[offset : offset + 6].decode("latin-1")
        try:
            return layout.validate_date(value)
        except NeolineDBError as error:
            raise NeolineDBError(f"invalid database date: {error}") from error

    @staticmethod
    def _validate_records(records: tuple[CameraRecord, ...]) -> None:
        invalid = 0
        first = ""
        for number, record in enumerate(records, start=1):
            reason = record_error(record)
            if reason:
                invalid += 1
                first = first or f"record {number}: {reason}"
        if invalid:
            raise NeolineDBError(
                f"{invalid} of {len(records)} records are out of range, "
                f"first is {first}"
            )
