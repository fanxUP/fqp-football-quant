"""Local rollout switch. Existing scheduled commands keep their original path."""

import os
from contextlib import ExitStack, contextmanager
from pathlib import Path


def enabled():
    if os.getenv("FQP_INCREMENTAL") != "1":
        return False
    if "FQP_SANDBOX" in os.environ:
        return os.environ["FQP_SANDBOX"] in {"dev", "test"}
    root = Path(__file__).resolve().parents[1]
    return (
        os.getenv("FQP_PINNED_HOST") == "1"
        and os.getenv("FQP_RELEASE_ID") == root.name
        and (root / "manifest.json").is_file()
    )


def state_dir():
    if os.getenv("FQP_SANDBOX"):
        return Path.home()
    return Path(__file__).resolve().parents[1] / ".runtime"


def claim(name):
    """Keep handles until exit. A background probe cannot claim a scheduled job."""
    import fcntl

    with ExitStack() as stack:
        handle = stack.enter_context((state_dir() / f".{name}.lock").open("a"))
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        signal = stack.enter_context((state_dir() / ".forecast-active").open("a"))
        fcntl.flock(signal, fcntl.LOCK_SH)
        return stack.pop_all()


def foreground_busy():
    return enabled() and _forecast_active(state_dir())


def _forecast_active(root):
    import fcntl

    with (root / ".forecast-active").open("a") as signal:
        try:
            fcntl.flock(signal, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


@contextmanager
def maintenance_slot():
    """Yield to active forecasts. Never hold a lock needed by a forecast."""
    import fcntl

    root = Path(__file__).resolve().parents[1] / ".runtime"
    if os.getenv("FQP_SANDBOX") in {"dev", "test"}:
        root = root / "sandbox" / os.environ["FQP_SANDBOX"]
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".maintenance.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield not _forecast_active(root)
