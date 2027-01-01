"""Local rollout switch. Existing scheduled commands keep their original path."""

import os
from contextlib import ExitStack
from pathlib import Path


def enabled():
    return os.getenv("FQP_INCREMENTAL") == "1" and os.getenv("FQP_SANDBOX") in {"dev", "test"}


def claim(name):
    """Keep handles until exit. A background probe cannot claim a scheduled job."""
    import fcntl

    with ExitStack() as stack:
        handle = stack.enter_context((Path.home() / f".{name}.lock").open("a"))
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        signal = stack.enter_context((Path.home() / ".forecast-active").open("a"))
        fcntl.flock(signal, fcntl.LOCK_SH)
        return stack.pop_all()


def foreground_busy():
    if not enabled():
        return False
    import fcntl

    with (Path.home() / ".forecast-active").open("a") as signal:
        try:
            fcntl.flock(signal, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False
