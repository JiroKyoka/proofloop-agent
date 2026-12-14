"""Use fabricated credential shapes to verify safe scanner reporting."""
import gzip
import json
from pathlib import Path
import tempfile
import unittest

from src.security_scan import ROOT, scan


class SecurityScanTests(unittest.TestCase):
    def test_plain_and_compressed_matches_never_return_secret(self):
        # Fabricated shapes assembled at runtime, not actual credentials.
        fake = "sk-" + "Q" * 30
        with tempfile.TemporaryDirectory(prefix=".scan-test-", dir=ROOT) as directory:
            root = Path(directory)
            (root / "sample.txt").write_text("first line\n" + fake, encoding="utf-8")
            with gzip.open(root / "event.jsonl.gz", "wt", encoding="utf-8") as stream:
                stream.write(json.dumps({"response": fake}) + "\n")
            result = scan(root)
        self.assertEqual(result["status"], "review_required")
        self.assertEqual(result["gzip_archives"], 1)
        self.assertEqual(len(result["findings"]), 2)
        self.assertEqual({f["line"] for f in result["findings"]}, {1, 2})
        self.assertNotIn(fake, json.dumps(result))
        self.assertFalse(result["environment_values_read"])

    def test_binary_is_unreviewed_and_bytecode_is_counted(self):
        with tempfile.TemporaryDirectory(prefix=".scan-test-", dir=ROOT) as directory:
            root = Path(directory)
            (root / "asset.bin").write_bytes(bytes([255, 254]))
            (root / "cached.pyc").write_bytes(bytes([255]))
            result = scan(root)
        self.assertEqual(result["status"], "review_required")
        self.assertEqual(result["binary_files"], ["asset.bin"])
        self.assertEqual(result["excluded_python_cache_files"], 1)

    def test_symlink_is_reported_without_following_its_content(self):
        with tempfile.TemporaryDirectory(prefix=".scan-test-", dir=ROOT) as directory:
            root = Path(directory)
            (root / "ordinary.txt").write_text("no credential", encoding="utf-8")
            (root / "linked.txt").symlink_to(root / "ordinary.txt")
            result = scan(root)
        self.assertEqual(result["status"], "review_required")
        self.assertEqual(result["unreadable_files"], [
            {"path": "linked.txt", "reason": "symlink_not_followed"}])
        self.assertEqual(result["scanned_files"], 1)


if __name__ == "__main__":
    unittest.main()
