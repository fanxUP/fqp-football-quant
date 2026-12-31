"""Serial public season downloads. No calls to the per-match worker's host."""

import argparse
import csv
import os
from tempfile import NamedTemporaryFile

import httpx

from scripts.english_other_competitions import DIR


def sources():
    for year in ("2425", "2526", "2627"):
        for div in ("E0", "E1", "E2"):
            yield (
                year + div,
                f"https://www.football-data.co.uk/mmz4281/{year}/{div}.csv",
                {"Div", "Date", "HS", "AS", "HomeTeam", "AwayTeam"},
            )
    for year in ("2024-25", "2025-26", "2026-27"):
        yield (
            year,
            f"https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data/{year}/gws/merged_gw.csv",
            {"team", "fixture", "minutes", "starts", "kickoff_time"},
        )


def fetch():
    root = DIR / "bulk"
    root.mkdir(exist_ok=True, parents=True)
    with httpx.Client(timeout=30) as client:
        for name, url, fields in sources():
            path = root / name
            if path.exists():
                continue
            try:
                content = client.get(url).raise_for_status().content
                header, *rows = content.decode("utf-8-sig").splitlines()
                if not rows or not fields.issubset(next(csv.reader([header]))):
                    raise ValueError("invalid season")
                with NamedTemporaryFile(dir=root, delete=False) as tmp:
                    tmp.write(content)
                os.replace(tmp.name, path)
                print(name, len(rows))
            except (httpx.HTTPError, ValueError) as exc:
                print(name, type(exc).__name__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    if parser.parse_args().fetch:
        fetch()
    else:
        print([name for name, _, _ in sources()])
