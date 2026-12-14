"""Filesystem helpers for deleting project resources."""

from __future__ import annotations

import os
import stat
from typing import Callable


def remove_readonly(function: Callable[[str], object], path: str, exc_info: tuple) -> None:
    """Retry a failed removal after restoring owner write permission."""
    error = exc_info[1]
    if not isinstance(error, PermissionError):
        raise error

    current_mode = os.stat(path).st_mode
    updated_mode = current_mode | stat.S_IWUSR
    if stat.S_ISDIR(current_mode):
        updated_mode |= stat.S_IXUSR
    os.chmod(path, updated_mode)
    function(path)
