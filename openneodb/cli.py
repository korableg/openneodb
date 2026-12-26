import argparse
import io
import logging
import os
import sys
import tempfile
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from . import __version__
from .cityguide import CityGuideReader
from .db import NeolineDBError, NeolineDBReader, NeolineDBWriter
from .igo import IGoExtReader, IGoReader
from .model import Reader, ReadResult, SourceFormatError
from .speedcamonline import SpeedCamOnlineReader
from .strelka import StrelkaReader


class InputFormatError(SourceFormatError):
    pass


READERS: dict[str, tuple[Callable[[], Reader], str]] = {
    "igo": (IGoReader, "read an iGo speed-camera CSV"),
    "igoext": (IGoExtReader, "read an iGoExt speed-camera CSV"),
    "neoline": (NeolineDBReader, "read a ready Neoline DB, keeping its date"),
    "cityguide": (CityGuideReader, "read a CityGuide Speedcam v2 BKM export"),
    "speedcamonline": (
        SpeedCamOnlineReader,
        "read a ZIP of speedcamonline.ru cityguide, cityguide51 and igoext exports",
    ),
    "strelka": (StrelkaReader, "read an OpenSpeedcam export in Strelka format"),
}
ZIP_FORMATS = frozenset({"speedcamonline"})
# Their database date comes from the input, so there is no --date.
SOURCE_DATE_FORMATS = frozenset({"neoline"})
# Local file header and the end record of an empty archive.
ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06")


class StderrArgumentParser(argparse.ArgumentParser):
    def print_help(self, file=None) -> None:
        super().print_help(file or sys.stderr)


def non_negative_integer(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = -1
    if number < 0:
        raise argparse.ArgumentTypeError(
            f"expected a non-negative integer, got {value!r}"
        )
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = StderrArgumentParser(
        prog="neodb",
        description=(
            "Convert CityGuide, iGo, iGoExt, speedcamonline.ru, OpenSpeedcam "
            "Strelka or Neoline DB speed-camera data to Neoline DB"
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    subparsers = parser.add_subparsers(dest="format", required=True)
    for name, (_, help_text) in READERS.items():
        command = subparsers.add_parser(name, help=help_text)
        command.add_argument(
            "-i", "--input", metavar="PATH", help="input file; default: stdin"
        )
        command.add_argument(
            "-o", "--output", metavar="PATH", help="output DB; default: stdout"
        )
        if name in SOURCE_DATE_FORMATS:
            command.add_argument(
                "--min-records",
                type=non_negative_integer,
                default=0,
                metavar="N",
                help="fail if the database has fewer records",
            )
            command.set_defaults(date=None)
        else:
            command.add_argument(
                "--date",
                metavar="DDMMYY",
                help="database date; default: local date",
            )
            command.set_defaults(min_records=0)
    return parser


def read_source(path: str | None, reader: Reader, accepts_zip: bool) -> ReadResult:
    data = sys.stdin.buffer.read() if path is None else Path(path).read_bytes()
    if not accepts_zip and data.startswith(ZIP_SIGNATURES):
        raise InputFormatError("ZIP input is accepted only by speedcamonline")
    return reader.read(io.BytesIO(data))


def write_database(path: str | None, data: bytes) -> None:
    if path is None:
        output: BinaryIO = sys.stdout.buffer
        output.write(data)
        output.flush()
        return
    target = Path(path)
    if target.exists() and not target.is_file():
        # Devices and pipes such as /dev/null cannot be replaced atomically.
        target.write_bytes(data)
        return
    descriptor, temporary = tempfile.mkstemp(
        dir=target.parent, prefix=f".{target.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, _new_file_mode())
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _new_file_mode() -> int:
    # mkstemp creates 0600; match what open() would have produced.
    umask = os.umask(0)
    os.umask(umask)
    return 0o666 & ~umask


def run(args: argparse.Namespace, logger: logging.Logger) -> None:
    # An invalid --date fails before the input is read.
    writer = NeolineDBWriter(date=args.date) if args.date else None
    reader_factory, _ = READERS[args.format]
    result = read_source(args.input, reader_factory(), args.format in ZIP_FORMATS)
    if len(result.records) < args.min_records:
        raise InputFormatError(
            f"database has {len(result.records)} records, "
            f"expected at least {args.min_records}"
        )
    if writer is None:
        date = result.date or datetime.now().strftime("%d%m%y")
        writer = NeolineDBWriter(date=date)
    for message in result.stats.warning_messages:
        logger.warning(message)
    data = writer.build(result.records)
    write_database(args.output, data)
    destination = args.output or "stdout"
    logger.info(
        "%s: %d records, %d input rows, %d skipped, %d fallback, "
        "%d warnings, %d bytes",
        destination,
        len(result.records),
        result.stats.read,
        result.stats.skipped,
        result.stats.fallback,
        result.stats.warnings,
        len(data),
    )
    if result.date is not None:
        logger.info("%s: database date %s", destination, result.date)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    logger = logging.getLogger("neodb")
    args = build_parser().parse_args(argv)
    try:
        run(args, logger)
    except BrokenPipeError:
        # Keep the interpreter from failing again while flushing stdout at exit.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        logger.error("output pipe closed")
        return 1
    except (NeolineDBError, OSError, SourceFormatError) as error:
        logger.error("%s", error)
        return 1
    return 0
