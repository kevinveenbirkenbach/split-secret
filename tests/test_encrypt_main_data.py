import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from itertools import combinations
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
PASSWORD = "correct horse battery staple"


class EncryptMainData(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sisec-")
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.tool = root / "tool"
        shutil.copytree(
            REPOSITORY / "scripts",
            self.tool / "scripts",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        for state in ("decrypted", "encrypted"):
            for files in ("group_files", "user_files"):
                (self.tool / "data" / state / files).mkdir(parents=True)
        self.keys = root / "gnupg"
        self.keys.mkdir(mode=0o700)
        self.addCleanup(self.run_gpg_tool, "gpgconf", "--kill", "all")
        self.source = root / "secrets"
        self.source.mkdir()
        (self.source / "note.txt").write_text("the treasure is buried here\n")
        self.archive = self.tool / "data/encrypted/main_data.tar.gz.gpg"
        self.programs = root / "programs"
        self.programs.mkdir()
        self.fails_at = ""
        self.other_programs = os.environ["PATH"]
        self.started = root / "started"
        self.started.mkdir()

    def replace_program(self, program, fixture):
        replaced = self.programs / program
        shutil.copyfile(Path(__file__).parent / "fixtures" / fixture, replaced)
        replaced.chmod(0o700)

    def fail_when_called_with(self, program, word):
        self.replace_program(program, "failing-program.sh")
        self.fails_at = word

    def encrypted_files(self):
        folder = self.archive.parent
        return {
            path.relative_to(folder): path.read_bytes()
            for path in folder.rglob("*")
            if path.is_file()
        }

    def environment(self):
        return {
            **os.environ,
            "FAILS_AT": self.fails_at,
            "GNUPGHOME": str(self.keys),
            "PATH": f"{self.programs}:{self.other_programs}",
            "STARTED": str(self.started),
        }

    def run_gpg_tool(self, *command, **options):
        return subprocess.run(
            command,
            env=self.environment(),
            check=False,
            capture_output=True,
            **options,
        )

    def sisec_command(self, *arguments):
        return [
            sys.executable,
            str(self.tool / "scripts/main.py"),
            "--mode",
            "encrypt",
            "--master-password",
            PASSWORD,
            *arguments,
        ]

    def sisec(self, *arguments, **options):
        return self.run_gpg_tool(
            *self.sisec_command(*arguments),
            text=True,
            stdin=subprocess.DEVNULL,
            **options,
        )

    def decrypted_note(self):
        plain = self.tool / "main_data.tar.gz"
        result = self.run_gpg_tool(
            "gpg",
            "--batch",
            "--pinentry-mode",
            "loopback",
            "--passphrase",
            PASSWORD,
            "--output",
            str(plain),
            "--decrypt",
            str(self.archive),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with tarfile.open(plain) as archive:
            return archive.extractfile("./note.txt").read().decode()

    def encrypted_for(self, folder):
        files = (self.archive.parent / folder).glob("*.gpg")
        return {path.name.split(".")[0] for path in files}

    def test_main_data_needs_neither_amount_nor_quota(self):
        result = self.sisec("--input-directory", str(self.source))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.decrypted_note(), "the treasure is buried here\n")

    def test_a_folder_name_with_signs_of_the_shell_is_taken_as_it_stands(self):
        source = self.source.rename(self.source.with_name('for $5 "each"'))
        result = self.sisec("--input-directory", str(source))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.decrypted_note(), "the treasure is buried here\n")

    def test_a_call_that_names_nothing_to_encrypt_is_refused(self):
        result = self.sisec()

        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("needs --input-directory or --meta-data", result.stderr)

    def test_an_input_that_is_no_directory_keeps_the_archive_of_before(self):
        self.archive.write_bytes(b"the archive of before")
        for wrong in (self.source / "missing", self.source / "note.txt"):
            with self.subTest(wrong=wrong.name):
                result = self.sisec("--input-directory", str(wrong))

                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn(
                    f"--input-directory is no directory: {wrong}", result.stderr
                )
                self.assertEqual(self.archive.read_bytes(), b"the archive of before")

    def test_a_failure_while_packing_or_encrypting_keeps_the_archive_of_before(self):
        for program, word in (("tar", "-czf"), ("gpg", "-c")):
            with self.subTest(program=program):
                self.archive.write_bytes(b"the archive of before")
                before = self.encrypted_files()
                self.fail_when_called_with(program, word)
                result = self.sisec("--input-directory", str(self.source))
                (self.programs / program).unlink()

                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.encrypted_files(), before)

    def test_a_gpg_that_cannot_start_leaves_neither_an_unfinished_archive_nor_tar(self):
        self.archive.write_bytes(b"the archive of before")
        before = self.encrypted_files()
        self.replace_program("tar", "hanging-program.sh")
        for program in ("touch", "sleep"):
            (self.programs / program).symlink_to(shutil.which(program))
        self.other_programs = str(self.programs)
        try:
            result = self.sisec("--input-directory", str(self.source), timeout=10)
        finally:
            self.other_programs = os.environ["PATH"]

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("No such file or directory: 'gpg'", result.stderr)
        self.assertEqual(self.encrypted_files(), before)

    def test_a_gpg_that_fails_ends_a_tar_that_still_runs(self):
        self.archive.write_bytes(b"the archive of before")
        before = self.encrypted_files()
        self.replace_program("tar", "hanging-program.sh")
        self.fail_when_called_with("gpg", "-c")
        result = self.sisec("--input-directory", str(self.source), timeout=10)

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("an archive of before is unchanged", result.stderr)
        self.assertEqual(self.encrypted_files(), before)

    def test_an_interruption_leaves_neither_an_unfinished_archive_nor_tar(self):
        self.archive.write_bytes(b"the archive of before")
        before = self.encrypted_files()
        for program in ("tar", "gpg"):
            self.replace_program(program, "hanging-program.sh")
        with subprocess.Popen(
            self.sisec_command("--input-directory", str(self.source)),
            env=self.environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as sisec:
            deadline = time.monotonic() + 10
            while len(list(self.started.iterdir())) < 2:
                self.assertLess(time.monotonic(), deadline, "tar and gpg did not start")
                time.sleep(0.05)
            sisec.send_signal(signal.SIGINT)
            output, _ = sisec.communicate(timeout=10)

        self.assertIn("Program interrupted by user.", output)
        self.assertEqual(self.encrypted_files(), before)

    def test_a_program_of_a_killed_run_cannot_write_into_the_next_archive(self):
        with self.archive.with_name(f"{self.archive.name}.unfinished").open("wb") as output_of_the_killed_run:
            result = self.sisec("--input-directory", str(self.source))
            self.assertEqual(result.returncode, 0, result.stderr)
            archive = self.archive.read_bytes()
            output_of_the_killed_run.write(b"written late")
            output_of_the_killed_run.flush()
            self.assertEqual(self.archive.read_bytes(), archive)

    def test_the_folder_every_call_empties_is_no_input(self):
        folder = self.tool / "data/decrypted/main_data"
        folder.mkdir()
        note = folder / "note.txt"
        note.write_text("still here\n")
        result = self.sisec("--input-directory", str(folder))

        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(note.read_text(), "still here\n")
        self.assertFalse(self.archive.exists())

    def test_a_failure_in_new_meta_data_keeps_the_meta_data_of_before(self):
        shares = ("--meta-data", "--quota", "50", "--secret-holders-amount")
        first = self.sisec(*shares, "4")
        self.assertEqual(first.returncode, 0, first.stderr)
        before = self.encrypted_files()
        self.fail_when_called_with("gpg", "accumulated")
        result = self.sisec(*shares, "3")

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.encrypted_files(), before)

    def test_new_meta_data_leaves_no_file_of_a_former_holder(self):
        shares = ("--meta-data", "--quota", "50", "--secret-holders-amount")
        self.sisec(*shares, "4")
        self.assertEqual(self.encrypted_for("user_files"), set("1234"))
        result = self.sisec(*shares, "2")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.encrypted_for("user_files"), set("12"))
        self.assertEqual(list(self.archive.parent.glob("previous-*")), [])

    def test_what_an_interrupted_run_left_is_named_and_kept(self):
        left = self.archive.parent / "previous-run"
        left.mkdir()
        (left / "accumulated.json.gpg").write_bytes(b"the meta data of before")
        before = self.encrypted_files()
        result = self.sisec(
            "--meta-data", "--secret-holders-amount", "3", "--quota", "50"
        )

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(str(left), result.stderr)
        self.assertEqual(self.encrypted_files(), before)

    def test_half_a_copy_of_an_interrupted_run_is_thrown_away(self):
        half = self.archive.parent / "copying-run/user_files"
        half.mkdir(parents=True)
        (half / "1.json.gpg").write_bytes(b"half of the meta data of before")
        result = self.sisec(
            "--meta-data", "--secret-holders-amount", "3", "--quota", "50"
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.encrypted_for("user_files"), set("123"))
        self.assertFalse(half.parent.exists())

    def test_meta_data_names_a_missing_amount_or_quota(self):
        for given in ([], ["--quota", "50"], ["--secret-holders-amount", "3"]):
            with self.subTest(given=given):
                result = self.sisec(
                    "--meta-data", "--input-directory", str(self.source), *given
                )

                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn(
                    "--meta-data needs --secret-holders-amount and --quota",
                    result.stderr,
                )
                self.assertFalse(self.archive.exists())

    def test_meta_data_is_still_written_for_every_secret_holder(self):
        holders = "123"
        needed = 2
        quota = 100 * needed // len(holders)
        result = self.sisec(
            "--meta-data",
            "--secret-holders-amount",
            str(len(holders)),
            "--quota",
            str(quota),
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.encrypted_for("user_files"), set(holders))
        self.assertEqual(
            self.encrypted_for("group_files"),
            {"".join(group) for group in combinations(holders, needed)},
        )
        self.assertTrue((self.archive.parent / "accumulated.json.gpg").exists())


if __name__ == "__main__":
    unittest.main()
