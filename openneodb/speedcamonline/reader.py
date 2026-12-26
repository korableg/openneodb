import io
import zipfile
import zlib
from collections import defaultdict, deque
from collections.abc import Callable, Hashable, Iterable
from dataclasses import replace
from pathlib import PurePosixPath
from typing import BinaryIO, TypeVar

from ..cityguide import CityGuideReader
from ..cityguide51 import CityGuide51Reader
from ..igo import IGoExtReader
from ..model import (
    COORDINATE_SCALE,
    CameraRecord,
    ReaderStats,
    ReadResult,
    SourceFormatError,
)

Cell = tuple[int, int]
Key = TypeVar("Key", bound=Hashable)
Value = TypeVar("Value")


class SpeedCamOnlineFormatError(SourceFormatError):
    pass


class SpeedCamOnlineReader:
    """Joins three speedcamonline.ru exports of one map packed into a ZIP.

    iGoExt gives the cameras with speed and direction, CityGuide 5.1 gives the
    object type of each camera, CityGuide BKM gives alert distances.
    """

    CITYGUIDE = "cityguide"
    CITYGUIDE51 = "cityguide51"
    IGOEXT = "igoext"
    MEMBERS = (CITYGUIDE, CITYGUIDE51, IGOEXT)

    def read(self, source: BinaryIO) -> ReadResult:
        members = self._members(source.read())
        names = {member: name for member, (name, _) in members.items()}
        stats = ReaderStats()
        igoext = self._read(members[self.IGOEXT], IGoExtReader().read, stats)
        cityguide = self._read(members[self.CITYGUIDE], CityGuideReader().read, stats)
        cityguide51 = self._read(
            members[self.CITYGUIDE51], CityGuide51Reader().read, stats
        )
        # Only CityGuide 5.1 types reach the output as they are.
        stats.fallback += cityguide51.stats.fallback
        types: dict[Cell, deque[CameraRecord]] = defaultdict(deque)
        for record in cityguide51.records:
            types[(record.latitude, record.longitude)].append(record)
        cameras, extra = self._add_distances(
            igoext.records, cityguide.records, names, stats
        )
        records = [
            self._classify(camera, types, names[self.IGOEXT], names, stats)
            for camera in cameras
        ]
        for camera in extra:
            place = self._place(camera)
            if not types.get((camera.latitude, camera.longitude)):
                stats.skipped += 1
                stats.warning_messages.append(
                    f"camera {place} found only in {names[self.CITYGUIDE]}, skipped"
                )
                continue
            stats.warning_messages.append(
                f"camera {place} not found in {names[self.IGOEXT]}, "
                f"using speed and direction from {names[self.CITYGUIDE]}"
            )
            records.append(
                self._classify(camera, types, names[self.CITYGUIDE], names, stats)
            )
        for record in (record for queue in types.values() for record in queue):
            stats.skipped += 1
            stats.warning_messages.append(
                f"camera {self._place(record)} found only in "
                f"{names[self.CITYGUIDE51]}, skipped"
            )
        return ReadResult(tuple(records), stats)

    def _add_distances(
        self,
        cameras: Iterable[CameraRecord],
        cityguide: Iterable[CameraRecord],
        names: dict[str, str],
        stats: ReaderStats,
    ) -> tuple[list[CameraRecord], list[CameraRecord]]:
        """Returns the cameras with distances and unmatched CityGuide records."""
        index: dict[tuple[int, int, int], deque[CameraRecord]] = defaultdict(deque)
        for record in cityguide:
            index[(record.latitude, record.longitude, record.direction)].append(
                record
            )
        result = []
        missing = 0
        for camera in cameras:
            match = self._pop(
                index, (camera.latitude, camera.longitude, camera.direction)
            )
            if match is None:
                missing += 1
            else:
                camera = replace(camera, distance=match.distance)
            result.append(camera)
        if missing:
            stats.warning_messages.append(
                f"{missing} cameras of {names[self.IGOEXT]} not found in "
                f"{names[self.CITYGUIDE]}, using the firmware default alert distance"
            )
        return result, [record for queue in index.values() for record in queue]

    def _classify(
        self,
        camera: CameraRecord,
        types: dict[Cell, deque[CameraRecord]],
        source_name: str,
        names: dict[str, str],
        stats: ReaderStats,
    ) -> CameraRecord:
        typed = self._pop(types, (camera.latitude, camera.longitude))
        if typed is not None:
            return replace(camera, camera_type=typed.camera_type, flags=typed.flags)
        stats.fallback += 1
        stats.warning_messages.append(
            f"camera {self._place(camera)} not found in {names[self.CITYGUIDE51]}, "
            f"using type 0x{camera.camera_type:02X} from {source_name}"
        )
        return camera

    def _members(self, data: bytes) -> dict[str, tuple[str, bytes]]:
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as error:
            raise SpeedCamOnlineFormatError("input is not a ZIP archive") from error
        members: dict[str, tuple[str, bytes]] = {}
        with archive:
            for info in archive.infolist():
                member = PurePosixPath(info.filename).stem.lower()
                if info.is_dir() or member not in self.MEMBERS:
                    continue
                if member in members:
                    raise SpeedCamOnlineFormatError(
                        f"ZIP has several {member} files: "
                        f"{members[member][0]}, {info.filename}"
                    )
                try:
                    members[member] = (info.filename, archive.read(info))
                except (
                    zipfile.BadZipFile,
                    zlib.error,
                    EOFError,
                    NotImplementedError,
                    RuntimeError,
                ) as error:
                    raise SpeedCamOnlineFormatError(
                        f"{info.filename}: {error}"
                    ) from error
        missing = [member for member in self.MEMBERS if member not in members]
        if missing:
            expected = ", ".join(f"{member}.*" for member in self.MEMBERS)
            raise SpeedCamOnlineFormatError(
                f"ZIP lacks {', '.join(missing)}; expected files {expected}"
            )
        return members

    @staticmethod
    def _read(
        member: tuple[str, bytes],
        read: Callable[[BinaryIO], ReadResult],
        stats: ReaderStats,
    ) -> ReadResult:
        name, data = member
        try:
            result = read(io.BytesIO(data))
        except SourceFormatError as error:
            raise SpeedCamOnlineFormatError(f"{name}: {error}") from error
        stats.read += result.stats.read
        stats.skipped += result.stats.skipped
        stats.warning_messages.extend(
            f"{name}: {message}" for message in result.stats.warning_messages
        )
        return result

    @staticmethod
    def _pop(index: dict[Key, deque[Value]], key: Key) -> Value | None:
        # Equal keys keep file order, so same-cell cameras pair up in sequence.
        queue = index.get(key)
        return queue.popleft() if queue else None

    @staticmethod
    def _place(record: CameraRecord) -> str:
        latitude = record.latitude / COORDINATE_SCALE
        longitude = record.longitude / COORDINATE_SCALE
        return f"{latitude:.4f}/{longitude:.4f}"
