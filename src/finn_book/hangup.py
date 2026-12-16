"""Read from the parent make what it does not pass on to the app: a hangup, or being told to ignore hangups.

A closed terminal signals only its session leader. When that is make, it puts SIGHUP back to the default action and
waits for its child without telling it. That change is visible from the child, and it is exact: a make told to
ignore hangups (nohup, trap) keeps ignoring them, and one that was never hung up keeps its handler. The terminal
itself cannot tell those apart, so it is not looked at.

make 3.81 (the one on macOS) also resets an ignored SIGHUP in its children, so the app has to copy it back.
"""

import ctypes
import os
import signal
import struct
import sys
from pathlib import Path
from typing import NamedTuple

_MAKE = ("make", "gmake", "gnumake")
_HUP = 1 << (signal.SIGHUP - 1)
# macOS: sysctl kern.proc.pid returns a kinfo_proc, the same layout on arm64 and x86_64.
_KERN_PROC_PID = (1, 14, 1)
_KINFO_SIZE = 648
_IGNORED_AND_CAUGHT = 232
_NAME = slice(243, 260)


class Process(NamedTuple):
    name: str
    ignores_hangup: bool
    catches_hangup: bool


def from_proc_status(text: str) -> Process | None:
    fields = dict(line.split(":", 1) for line in text.splitlines() if ":" in line)
    try:
        ignored, caught = int(fields["SigIgn"], 16), int(fields["SigCgt"], 16)
        return Process(fields["Name"].strip(), bool(ignored & _HUP), bool(caught & _HUP))
    except (KeyError, ValueError):
        return None


def _from_sysctl(pid: int) -> Process | None:
    query = (ctypes.c_int * 4)(*_KERN_PROC_PID, pid)
    found = ctypes.create_string_buffer(_KINFO_SIZE)
    size = ctypes.c_size_t(_KINFO_SIZE)
    if ctypes.CDLL(None).sysctl(query, 4, found, ctypes.byref(size), None, 0) != 0 or size.value != _KINFO_SIZE:
        return None
    ignored, caught = struct.unpack_from("=II", found.raw, _IGNORED_AND_CAUGHT)
    name = found.raw[_NAME].split(b"\0")[0].decode(errors="replace")
    return Process(name, bool(ignored & _HUP), bool(caught & _HUP))


def look(pid: int) -> Process | None:
    """None when it cannot be known, which must never be taken for a hangup."""
    if sys.platform == "darwin":
        return _from_sysctl(pid)
    try:
        return from_proc_status(Path(f"/proc/{pid}/status").read_text(errors="replace"))
    except OSError:
        return None


def _parent_make() -> Process | None:
    parent = look(os.getppid())
    return parent if parent and parent.name in _MAKE else None


def make_ignores_hangup() -> bool:
    make = _parent_make()
    return bool(make and make.ignores_hangup)


def make_was_hung_up() -> bool:
    make = _parent_make()
    return bool(make and not make.ignores_hangup and not make.catches_hangup)
