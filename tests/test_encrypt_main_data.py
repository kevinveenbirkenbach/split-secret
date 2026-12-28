import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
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

    def run_gpg_tool(self, *command, **options):
        return subprocess.run(
            command,
            env={**os.environ, "GNUPGHOME": str(self.keys)},
            check=False,
            capture_output=True,
            **options,
        )

    def sisec(self, *arguments):
        return self.run_gpg_tool(
            sys.executable,
            str(self.tool / "scripts/main.py"),
            "--mode",
            "encrypt",
            "--master-password",
            PASSWORD,
            *arguments,
            text=True,
            stdin=subprocess.DEVNULL,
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
