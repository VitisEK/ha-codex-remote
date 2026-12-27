import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config_read


class Snapshot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runtime = Path(temp.name)
        private = self.runtime / "private"
        private.mkdir(mode=0o700)
        self.source = private / "source"
        self.source.mkdir()
        self.enterContext(patch.object(config_read, "PRIVATE", private))
        self.output = self.runtime / "config-read"
        self.name = "scripts.yaml"
        self.path = self.source / self.name
        self.path.write_bytes(b"!include other.yaml\n")
        self.directory = os.open(self.source, os.O_DIRECTORY)
        self.addCleanup(os.close, self.directory)

    def test_literal(self):
        self.assertEqual(config_read.read_selected(self.directory, self.name), self.path.read_bytes())

    def test_invalid_names(self):
        for name in ("secrets.yaml", "./scripts.yaml", "../scripts.yaml", "*.yaml", "/scripts.yaml", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                config_read.read_selected(self.directory, name)

    def test_hard_link(self):
        os.link(self.path, self.source / "alias")
        with self.assertRaises(ValueError):
            config_read.read_selected(self.directory, self.name)

    def test_changed_during_copy(self):
        fstat = os.fstat
        before = self.path.stat()

        def rewrite_after_stat(fd):
            info = fstat(fd)
            if info.st_mtime_ns == before.st_mtime_ns:
                self.path.write_bytes(b"x" * info.st_size)
                os.utime(self.path, ns=(info.st_atime_ns, info.st_mtime_ns - 2_000_000_000))
            return info

        with patch.object(os, "fstat", rewrite_after_stat), self.assertRaises(ValueError):
            config_read.read_selected(self.directory, self.name)

    def test_writable_mount(self):
        with patch.object(Path, "lstat") as parent:
            parent.return_value.st_uid = 0
            parent.return_value.st_mode = 0o40700
            for enabled in (False, True):
                with self.assertRaisesRegex(RuntimeError, "Writable"):
                    config_read.publish(self.runtime, enabled, [self.name])

    @patch.object(os, "fstatvfs")
    @patch.object(Path, "lstat")
    def test_rejected_selection_removes_snapshot(self, parent, mount):
        parent.return_value.st_uid = 0
        parent.return_value.st_mode = 0o40700
        mount.return_value.f_flag = os.ST_RDONLY
        self.output.mkdir()
        (self.output / self.name).touch()
        os.link(self.path, self.source / "alias")
        with self.assertRaisesRegex(ValueError, "Unsafe HA configuration file"):
            config_read.publish(self.runtime, True, [self.name])
        self.assertEqual(list(self.runtime.iterdir()), [self.source.parent])

    def test_unsafe_sources(self):
        self.path.unlink()
        self.path.symlink_to("other.yaml")
        (self.source / "other.yaml").touch()
        with self.assertRaises(OSError):
            config_read.read_selected(self.directory, self.name)
        self.path.unlink()
        os.mkfifo(self.path)
        with self.assertRaises(ValueError):
            config_read.read_selected(self.directory, self.name)
        self.path.unlink()
        self.path.write_bytes(b"x" * (config_read.LIMIT + 1))
        with self.assertRaises(ValueError):
            config_read.read_selected(self.directory, self.name)

    def test_disabled_removes_old_snapshot_even_if_parent_unsafe(self):
        self.output.mkdir()
        (self.output / self.name).touch()
        self.source.parent.chmod(0o755)
        with self.assertRaises(RuntimeError):
            config_read.publish(self.runtime, False, [self.name])
        self.assertFalse(self.output.exists())

    def test_private_parent(self):
        self.source.parent.chmod(0o755)
        with self.assertRaises(RuntimeError):
            config_read.publish(self.runtime, True, [self.name])

    @patch.object(os, "fstatvfs")
    @patch.object(Path, "lstat")
    def test_private_until_rename_and_cleanup_on_chmod_failure(self, parent, mount):
        parent.return_value.st_uid = 0
        parent.return_value.st_mode = 0o40700
        mount.return_value.f_flag = os.ST_RDONLY

        def fail_chmod(path, mode):
            self.assertEqual(path, self.output)
            self.assertEqual(path.stat().st_mode & 0o7777, 0o700)
            self.assertEqual(mode, 0o750)
            raise PermissionError("publish failed")

        with patch.object(os, "fchown"), patch.object(os, "chown"), patch.object(Path, "chmod", fail_chmod):
            with self.assertRaisesRegex(PermissionError, "publish failed"):
                config_read.publish(self.runtime, True, [self.name])
        self.assertEqual(list(self.runtime.iterdir()), [self.source.parent])

    @unittest.skipUnless(os.getuid() == 0, "requires root for actual export ownership")
    @patch.object(os, "fstatvfs")
    def test_lifecycle(self, mount):
        mount.return_value.f_flag = os.ST_RDONLY
        for enabled, names in ((False, [self.name]), (True, [])):
            config_read.publish(self.runtime, True, [self.name])
            for path, mode in ((self.output, 0o750), (self.output / self.name, 0o440)):
                info = path.stat()
                self.assertEqual((info.st_uid, info.st_gid, info.st_mode & 0o7777), (0, 10000, mode))
            config_read.publish(self.runtime, enabled, names)
            self.assertFalse(self.output.exists())
        config_read.publish(self.runtime, True, [self.name])
        os.link(self.path, self.source / "alias")
        with self.assertRaises(ValueError):
            config_read.publish(self.runtime, True, [self.name])
        self.assertEqual(list(self.runtime.iterdir()), [self.source.parent])
        (self.source / "alias").unlink()
        with self.assertRaises(FileNotFoundError):
            config_read.publish(self.runtime, True, [self.name, "groups.yaml"])
        self.assertEqual(list(self.runtime.iterdir()), [self.source.parent])
