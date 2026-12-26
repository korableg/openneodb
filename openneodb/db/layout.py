"""Binary layout of a Neoline DB, see README."""
import re
import struct
from datetime import datetime

from ..model import CameraRecord


class NeolineDBError(ValueError):
    pass


MAGIC = b"BRMSC\x00\x00JHKIM\x00\x00\x00\x00"
SUBHEADER = bytes.fromhex("24000200000000")
XOR_KEY = bytes.fromhex("a3aecb2c7d9980464a0013ad8a3a563c0c5a08733b6fef78")
FILENAME_OFFSET = 0x200
FILENAME = b"https://github.com/korableg/openneodb"
PAYLOAD_LENGTH_OFFSET = 0x107
METADATA_OFFSET = 0x400
DATE_OFFSET = 0x410
RECORD_COUNT_OFFSET = 0x430
HEADER_SIZE = 0x440
# Fields follow CameraRecord order.
RECORD = struct.Struct(">BIIHBBIIBBB")
RECORD_SIZE = RECORD.size
# RevM60 ignores database files larger than 3 MiB.
MAX_FILE_SIZE = 0x300000
MAX_RECORDS = (MAX_FILE_SIZE - HEADER_SIZE) // RECORD_SIZE
BUILD = bytes.fromhex("3244f839")
VERSION = bytes.fromhex("000101")


def _xor(data: bytes) -> bytes:
    return bytes(value ^ key for value, key in zip(data, XOR_KEY))


def encode_record(record: CameraRecord) -> bytes:
    return _xor(
        RECORD.pack(
            record.camera_type,
            record.latitude,
            record.longitude,
            record.direction,
            record.direction_type,
            record.speed,
            record.latitude2,
            record.longitude2,
            record.flags,
            record.tolerance,
            record.distance,
        )
    )


def decode_record(data: bytes) -> CameraRecord:
    return CameraRecord(*RECORD.unpack(_xor(data)))


def validate_date(value: str) -> str:
    if not re.fullmatch(r"\d{6}", value):
        raise NeolineDBError("date must use DDMMYY format")
    try:
        datetime.strptime(value, "%d%m%y")
    except ValueError as error:
        raise NeolineDBError(f"invalid DDMMYY date {value!r}") from error
    return value
