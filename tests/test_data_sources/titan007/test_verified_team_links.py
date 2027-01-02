import json

import pytest
from psycopg2.extras import Json

from scripts.league_reference_storage import _team, _verified_team_links
from scripts.titan007_import import CONFIG_PATH


def test_current_season_links_merge_with_global_team_registry():
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    links = _verified_team_links(config)

    assert links["19"]["team_code"] == "阿森纳"
    assert links["1182"]["team_code"] == "espn:315"
    assert links["1186"]["team_code"] == "espn:2594"


class Cursor:
    def __init__(self, *, existing_link=None, canonical_id=285):
        self.existing_link = existing_link
        self.canonical_id = canonical_id
        self.result = None
        self.inserted = None

    def execute(self, query, params=None):
        if query.startswith("SELECT id FROM teams WHERE team_code="):
            self.result = (self.canonical_id,) if self.canonical_id is not None else None
        elif query.startswith("SELECT team_id FROM football_team_source_links"):
            self.result = (self.existing_link,) if self.existing_link is not None else None
        elif query.startswith("INSERT INTO football_team_source_links"):
            self.inserted = params
            self.result = None
        else:
            raise AssertionError(f"unexpected query: {query}")

    def fetchone(self):
        return self.result

    def fetchall(self):
        return []


def test_york_titan_id_uses_shared_verified_canonical_team_link():
    cur = Cursor()
    team = {"source_id": 1182, "name": "约克城", "name_en": "York City"}

    team_id, reason = _team(cur, team, {"team_links": {}})

    assert (team_id, reason) == (285, None)
    assert cur.inserted[:5] == ("titan007", "league_team", "1182", 285, "manual")
    assert isinstance(cur.inserted[5], Json)
    assert cur.inserted[5].adapted["manual"]["team_code"] == "espn:315"
    assert len(cur.inserted[5].adapted["manual"]["evidence"]["sources"]) == 3


def test_conflicting_season_mapping_is_rejected():
    config = {
        "team_links": {
            "1182": {
                "team_code": "another-team",
                "evidence": {"source": "titan007", "source_team_id": "1182"},
            }
        }
    }

    with pytest.raises(ValueError, match="冲突"):
        _verified_team_links(config)


def test_existing_source_link_cannot_override_verified_global_mapping():
    cur = Cursor(existing_link=999)
    team = {"source_id": 1182, "name": "约克城", "name_en": "York City"}

    with pytest.raises(ValueError, match="既有球队来源链接与已核实映射冲突"):
        _team(cur, team, {"team_links": {}})


def test_crawley_existing_source_link_is_reused_without_duplicate_mapping():
    cur = Cursor(existing_link=121, canonical_id=121)
    team = {"source_id": 1186, "name": "克劳利", "name_en": "Crawley Town"}

    assert _team(cur, team, {"team_links": {}}) == (121, None)
    assert cur.inserted is None


def test_crawley_mapping_can_bind_a_missing_database_source_link():
    cur = Cursor(canonical_id=121)
    team = {"source_id": 1186, "name": "克劳利", "name_en": "Crawley Town"}

    assert _team(cur, team, {"team_links": {}}) == (121, None)
    assert cur.inserted[:5] == ("titan007", "league_team", "1186", 121, "manual")
    assert cur.inserted[5].adapted["manual"]["team_code"] == "espn:2594"
