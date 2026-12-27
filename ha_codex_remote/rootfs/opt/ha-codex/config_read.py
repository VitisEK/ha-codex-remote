"""Publish a startup snapshot of explicitly selected HA files for Codex."""
import os
import shutil
import stat
import tempfile
from pathlib import Path

PRIVATE = Path("/run/ha-config-private")
ALLOWED = frozenset({
    "configuration.yaml", "automations.yaml", "scripts.yaml",
    "scenes.yaml", "groups.yaml", "customize.yaml",
})
LIMIT = 2 * 1024 * 1024


def file_state(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def read_selected(directory, name):
    if not isinstance(name, str) or name not in ALLOWED:
        raise ValueError("Invalid config_read_files entry")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT:
            raise ValueError("Unsafe HA configuration file")
        data = source.read(LIMIT + 1)
        if len(data) != info.st_size or file_state(os.fstat(fd)) != file_state(info):
            raise ValueError("HA configuration file changed")
        return data


def publish(runtime, enabled, names):
    destination = runtime / "config-read"
    try:
        shutil.rmtree(destination)
    except FileNotFoundError:
        pass
    if type(enabled) is not bool or not isinstance(names, list) or not all(
        isinstance(name, str) and name in ALLOWED for name in names
    ) or len(names) != len(set(names)):
        raise ValueError("Invalid HA configuration selection")
    # The entire mount must stay private even with the export disabled.
    parent = PRIVATE.lstat()
    if parent.st_uid != 0 or parent.st_mode != stat.S_IFDIR | 0o700:
        raise RuntimeError("Unsafe private HA mount directory")

    directory = os.open(PRIVATE / "source", os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not os.fstatvfs(directory).f_flag & os.ST_RDONLY:
            raise RuntimeError("Writable HA configuration mount")
        if not enabled or not names:
            return
        stage = Path(tempfile.mkdtemp(dir=runtime))
        try:
            for name in names:
                data = read_selected(directory, name)
                with (stage / name).open("xb") as target:
                    target.write(data)
                    os.fchown(target.fileno(), 0, 10000)
                    os.fchmod(target.fileno(), 0o440)
            os.chown(stage, 0, 10000)
            # Only the path removed at startup may become group-readable.
            stage = stage.rename(destination)
            stage.chmod(0o750)
        except Exception:
            shutil.rmtree(stage)
            raise
    finally:
        os.close(directory)
