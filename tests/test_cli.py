import io
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr
from pathlib import Path

from openneodb.cli import main
from openneodb.db import CameraRecord, NeolineDBWriter

ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-m", "openneodb"]
SPEEDCAMONLINE_MEMBERS = {
    "igoext.txt": (
        b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\r\n"
        b"1,37.1,55.1,192,60,1,90\r\n"
    ),
    "cityguide.bkm": (
        b"2|Radars|1251\r\n"
        b"18059|RU-1|55.1|37.1|1709|60|1713|0|1705|270|1706|150|\r\n"
    ),
    "cityguide51.txt": (
        "1|> Камеры Гибдд|1251|\r\n"
        "1. ДПС|55.1|37.1\r\n"
    ).encode("cp1251"),
}


def database(date: str = "270926") -> bytes:
    return NeolineDBWriter(date=date).build(
        [
            CameraRecord(0x06, 600000, 300000, 90, 1, 60),
            CameraRecord(0x06, 557558, 376173, 90, 1, 60),
        ]
    )


def zip_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class CLITest(unittest.TestCase):
    def test_file_input_and_output(self) -> None:
        source = (
            b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\r\n"
            b"1,37.1,55.1,192,60,1,90\r\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "source.txt"
            output_path = Path(directory) / "result.db"
            input_path.write_bytes(source)

            process = subprocess.run(
                [
                    *CLI,
                    "igoext",
                    "-i",
                    str(input_path),
                    "-o",
                    str(output_path),
                    "--date",
                    "270926",
                ],
                cwd=ROOT,
                capture_output=True,
                check=False,
            )

            self.assertEqual(process.returncode, 0, process.stderr.decode())
            self.assertEqual(process.stdout, b"")
            self.assertTrue(output_path.read_bytes().startswith(b"BRMSC"))
            self.assertIn(b"1 records", process.stderr)

    def test_stdin_stdout_are_binary_clean(self) -> None:
        source = (
            "2|Radars|1251\r\n"
            "18059|RU-1|55.1|37.1|1709|60|1713|0|1705|270|1706|150|\r\n"
        ).encode("cp1251")

        process = subprocess.run(
            [*CLI, "cityguide", "--date", "270926"],
            cwd=ROOT,
            input=source,
            capture_output=True,
            check=False,
        )

        self.assertEqual(process.returncode, 0, process.stderr.decode())
        self.assertTrue(process.stdout.startswith(b"BRMSC"))
        self.assertNotIn(b"records", process.stdout)
        self.assertIn(b"1 records", process.stderr)

    def test_cityguide51_is_not_a_command(self) -> None:
        process = subprocess.run(
            [*CLI, "cityguide51", "--date", "270926"],
            cwd=ROOT,
            input=SPEEDCAMONLINE_MEMBERS["cityguide51.txt"],
            capture_output=True,
            check=False,
        )

        self.assertEqual(process.returncode, 2)
        self.assertEqual(process.stdout, b"")
        self.assertIn(b"invalid choice", process.stderr)

    def test_structural_error_does_not_touch_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "bad.txt"
            output_path = Path(directory) / "result.db"
            input_path.write_bytes(b"bad header\n")
            output_path.write_bytes(b"existing")

            process = subprocess.run(
                [
                    *CLI,
                    "igoext",
                    "-i",
                    str(input_path),
                    "-o",
                    str(output_path),
                ],
                cwd=ROOT,
                capture_output=True,
                check=False,
            )

            self.assertNotEqual(process.returncode, 0)
            self.assertEqual(process.stdout, b"")
            self.assertEqual(output_path.read_bytes(), b"existing")
            self.assertIn(b"ERROR", process.stderr)

    def test_invalid_date_fails_before_reading_input(self) -> None:
        process = subprocess.run(
            [*CLI, "igoext", "--date", "999999"],
            cwd=ROOT,
            input=b"bad header\n",
            capture_output=True,
            check=False,
        )

        self.assertEqual(process.returncode, 1)
        self.assertIn(b"DDMMYY", process.stderr)

    def test_output_replaces_file_without_leftovers(self) -> None:
        source = b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\n1,37.1,55.1,192,60,1,90\n"
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "result.db"
            output_path.write_bytes(b"existing")

            process = subprocess.run(
                [*CLI, "igoext", "-o", str(output_path), "--date", "270926"],
                cwd=ROOT,
                input=source,
                capture_output=True,
                check=False,
            )

            self.assertEqual(process.returncode, 0, process.stderr.decode())
            self.assertTrue(output_path.read_bytes().startswith(b"BRMSC"))
            self.assertEqual(list(Path(directory).iterdir()), [output_path])

    def test_speedcamonline_reads_zip_from_file_and_stdin(self) -> None:
        source = zip_bytes(SPEEDCAMONLINE_MEMBERS)
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "speedcamonline.zip"
            input_path.write_bytes(source)
            for arguments, stdin in ((["-i", str(input_path)], None), ([], source)):
                with self.subTest(arguments=arguments):
                    process = subprocess.run(
                        [*CLI, "speedcamonline", *arguments, "--date", "270926"],
                        cwd=ROOT,
                        input=stdin,
                        capture_output=True,
                        check=False,
                    )

                    self.assertEqual(process.returncode, 0, process.stderr.decode())
                    self.assertTrue(process.stdout.startswith(b"BRMSC"))
                    self.assertIn(b"1 records", process.stderr)

    def test_only_speedcamonline_accepts_zip(self) -> None:
        source = zip_bytes(SPEEDCAMONLINE_MEMBERS)
        for name in ("igo", "igoext", "cityguide", "neoline", "strelka"):
            with self.subTest(format=name):
                process = subprocess.run(
                    [*CLI, name],
                    cwd=ROOT,
                    input=source,
                    capture_output=True,
                    check=False,
                )

                self.assertEqual(process.returncode, 1)
                self.assertEqual(process.stdout, b"")
                self.assertIn(b"accepted only by speedcamonline", process.stderr)

    def test_speedcamonline_missing_member_does_not_touch_output(self) -> None:
        members = dict(SPEEDCAMONLINE_MEMBERS)
        del members["cityguide51.txt"]
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "result.db"
            output_path.write_bytes(b"existing")

            process = subprocess.run(
                [*CLI, "speedcamonline", "-o", str(output_path)],
                cwd=ROOT,
                input=zip_bytes(members),
                capture_output=True,
                check=False,
            )

            self.assertEqual(process.returncode, 1)
            self.assertEqual(output_path.read_bytes(), b"existing")
            self.assertIn(b"ERROR: ZIP lacks cityguide51", process.stderr)

    def test_strelka_reads_cp1251_export(self) -> None:
        source = (
            "IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION // OpenSpeedcam 15-12-2026 13:15\n"
            "4,60.651221,56.805247,1,80,1,24 // a1 | 500 | 25 | 0 |  | Кордон | \n"
            "5,60.6,56.8,18,20,1,24 // a2 | 100 | 15 | 0 |  |  | Каменка\n"
        ).encode("cp1251")

        process = subprocess.run(
            [*CLI, "strelka", "--date", "151226"],
            cwd=ROOT,
            input=source,
            capture_output=True,
            check=False,
        )

        self.assertEqual(process.returncode, 0, process.stderr.decode())
        self.assertTrue(process.stdout.startswith(b"BRMSC"))
        self.assertIn(b"1 records, 2 input rows, 1 skipped", process.stderr)

    def test_strelka_format_error_does_not_touch_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "result.db"
            output_path.write_bytes(b"old")

            process = subprocess.run(
                [*CLI, "strelka", "-o", str(output_path), "--date", "151226"],
                cwd=ROOT,
                input=b"X,Y,TYPE\n",
                capture_output=True,
                check=False,
            )

            self.assertEqual(process.returncode, 1)
            self.assertIn(b"invalid Strelka header", process.stderr)
            self.assertEqual(output_path.read_bytes(), b"old")

    def test_empty_result_does_not_touch_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_path = Path(directory) / "result.db"
            output_path.write_bytes(b"old")

            process = subprocess.run(
                [*CLI, "igoext", "-o", str(output_path)],
                cwd=ROOT,
                input=b"IDX,X,Y,TYPE,SPEED,DIRTYPE,DIRECTION\n",
                capture_output=True,
                check=False,
            )

            self.assertEqual(process.returncode, 1)
            self.assertIn(b"no records", process.stderr)
            self.assertEqual(output_path.read_bytes(), b"old")

    def test_help_is_written_to_stderr(self) -> None:
        process = subprocess.run(
            [*CLI, "--help"],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )

        self.assertEqual(process.returncode, 0)
        self.assertEqual(process.stdout, b"")
        self.assertIn(b"usage:", process.stderr)

    def test_version(self) -> None:
        from openneodb import __version__

        process = subprocess.run(
            [*CLI, "--version"],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )

        self.assertEqual(process.returncode, 0, process.stderr.decode())
        self.assertEqual(process.stdout.decode().strip(), f"neodb {__version__}")


class NeolineCLITest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.input = Path(directory.name) / "source.db"
        self.output = Path(directory.name) / "result.db"
        self.output.write_bytes(b"old")

    def run_command(self, data: bytes, *arguments: str) -> int:
        self.input.write_bytes(data)
        return main(
            ["neoline", "-i", str(self.input), "-o", str(self.output)]
            + list(arguments)
        )

    def test_invalid_database_does_not_touch_output(self) -> None:
        cases = {
            "not a database": b"text",
            "truncated": database()[:-1],
            "bad record": database()[:-24] + bytes(24),
        }
        for name, data in cases.items():
            with self.subTest(case=name):
                with self.assertLogs("neodb", "ERROR"):
                    self.assertEqual(self.run_command(data), 1)
                self.assertEqual(self.output.read_bytes(), b"old")

    def test_min_records(self) -> None:
        with self.assertLogs("neodb", "ERROR") as logs:
            self.assertEqual(self.run_command(database(), "--min-records", "3"), 1)
        self.assertIn("2 records, expected at least 3", logs.output[0])
        self.assertEqual(self.output.read_bytes(), b"old")

        with self.assertLogs("neodb", "INFO") as logs:
            self.assertEqual(self.run_command(database(), "--min-records", "2"), 0)
        self.assertIn("2 records", logs.output[0])
        self.assertIn("database date 270926", logs.output[1])
        self.assertEqual(self.output.read_bytes(), database())

    def test_min_records_must_be_non_negative_integer(self) -> None:
        for value in ("-1", "1.5", "many"):
            with self.subTest(value=value):
                errors = io.StringIO()
                with redirect_stderr(errors), self.assertRaises(SystemExit) as exit_:
                    self.run_command(database(), "--min-records", value)
                self.assertEqual(exit_.exception.code, 2)
                self.assertIn("non-negative integer", errors.getvalue())
                self.assertEqual(self.output.read_bytes(), b"old")

    def test_date_cannot_be_overridden(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_command(database(), "--date", "151226")
        self.assertEqual(self.output.read_bytes(), b"old")

    def test_stdin_stdout(self) -> None:
        process = subprocess.run(
            [*CLI, "neoline"],
            cwd=ROOT,
            input=database(),
            capture_output=True,
            check=False,
        )

        self.assertEqual(process.returncode, 0, process.stderr.decode())
        self.assertEqual(process.stdout, database())


if __name__ == "__main__":
    unittest.main()
