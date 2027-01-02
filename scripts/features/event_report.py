"""Coalesce ESPN requests by event and phase, retaining original response bytes."""

import fcntl
import json
import time

import httpx

from scripts.season_update import save


class Deferred(ValueError):
    """Another worker owns this request or the provider is cooling down."""


def checked(raw, event, pre):
    data = json.loads(raw)
    header = data["header"]
    game = header["competitions"][0]
    status = game["status"]["type"]
    if str(header["id"]) != event or str(game.get("id", event)) != event:
        raise ValueError("wrong event")
    if pre:
        if status.get("state") != "pre" or status.get("completed"):
            raise ValueError("not pre-match")
    elif not (status.get("completed") or status.get("name") == "STATUS_FULL_TIME"):
        raise ValueError("awaiting final report")
    return data


def summary(root, event, request, *, pre=False, refresh=False):
    event = str(event)
    if not event.isalnum():
        raise ValueError("invalid event")
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{'pre' if pre else 'summary'}-{event}.json"
    retry = path.with_suffix(".retry")
    with path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Deferred("busy") from exc
        now = time.time()
        ttl = (0 if refresh else 45) if pre else (7 * 86400 if refresh else float("inf"))
        if path.is_file() and 0 <= now - path.stat().st_mtime < ttl:
            try:
                return checked(path.read_bytes(), event, pre)
            except KeyError, TypeError, ValueError, IndexError:
                pass
        try:
            count, until = json.loads(retry.read_bytes())
            count, until = max(0, int(count)), float(until)
        except FileNotFoundError, ValueError, TypeError:
            count, until = 0, 0
        if now < until:
            raise Deferred("retry later")
        try:
            response = request()
            if response is None:
                return None
            response.raise_for_status()
            raw = json.dumps(response.json()).encode() if pre else response.content
            data = checked(raw, event, pre)
        except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError) as exc:
            code = getattr(getattr(exc, "response", None), "status_code", None)
            delay = 60 if pre else 900 if code == 404 or isinstance(exc, ValueError) else 120
            if code in (403, 429):
                delay = 900
            until = now + min(delay * 2 ** min(count, 6), 1800 if pre else 21600)
            save(retry, json.dumps([count + 1, until]).encode())
            raise
        save(path, raw)
        path.touch()
        retry.unlink(missing_ok=True)
        return data
