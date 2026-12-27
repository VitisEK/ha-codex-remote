"""Apply a syscall deny list before starting the add-on or a service."""
import ctypes
import errno
import os
import sys

ALLOW = 0x7FFF0000
DENY = 0x00050000 | errno.EPERM
BLOCKED = (
    "add_key", "bpf", "delete_module", "finit_module", "init_module",
    "kexec_file_load", "kexec_load", "keyctl", "open_by_handle_at",
    "perf_event_open", "request_key", "userfaultfd",
)


def load_policy():
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(ALLOW)
    if not ctx:
        raise RuntimeError("Could not create seccomp filter")
    try:
        for name in BLOCKED:
            number = lib.seccomp_syscall_resolve_name(name.encode())
            if number >= 0 and lib.seccomp_rule_add(ctx, DENY, number, 0) != 0:
                raise RuntimeError(f"Could not filter {name}")
        if lib.seccomp_load(ctx) != 0:
            raise RuntimeError("Could not load seccomp filter")
    finally:
        lib.seccomp_release(ctx)


def container_init():
    # This is the image entrypoint, never a generic root command wrapper.
    if os.getpid() != 1 or os.getuid() != 0 or os.geteuid() != 0:
        raise SystemExit("Invalid container init invocation")
    load_policy()
    with open("/proc/self/status", encoding="ascii") as status:
        flags = dict(line.rstrip().split(":\t", 1) for line in status
                     if line.startswith(("NoNewPrivs:\t", "Seccomp:\t")))
    if flags.get("NoNewPrivs") != "1" or flags.get("Seccomp") != "2":
        raise SystemExit("Container process protection could not be verified")
    os.execv("/usr/bin/tini", ["/usr/bin/tini", "--", "/opt/ha-codex/start.py"])


def main():
    if sys.argv[1:] == ["--container-init"]:
        return container_init()
    if (os.getuid() == 0 or os.geteuid() == 0 or len(sys.argv) < 4
            or sys.argv[1] != "--cwd" or not os.path.isabs(sys.argv[2])):
        raise SystemExit("Invalid unprivileged service invocation")
    cwd, args = sys.argv[2], sys.argv[3:]
    load_policy()
    try:
        os.chdir(cwd)
    except OSError:
        raise SystemExit("Cannot enter service working directory") from None
    os.execvp(args[0], args)

if __name__ == "__main__":
    main()
