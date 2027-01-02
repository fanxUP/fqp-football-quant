import sqlite3

from apps.backend.src.services.war_room_assets import player_asset_path, player_asset_paths


def asset_db(root):
    database = root / "assets.sqlite"
    with sqlite3.connect(database) as conn:
        conn.execute(
            """create table assets(
                asset_type text, entity_id integer, path text, bytes integer, status text
            )"""
        )
    return database


def test_only_verified_local_player_photos_are_reused(tmp_path):
    image = tmp_path / "data/images/players/24.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"x" * 100)
    database = asset_db(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executemany(
            "insert into assets values('player_photo',?,?,?,'ok')",
            [(24, str(image.relative_to(tmp_path)), 100), (25, str(image), 101)],
        )

    assert player_asset_paths({24, 25, 26}, db_path=database, project_root=tmp_path) == {24: image}
    assert player_asset_path(24, db_path=database, project_root=tmp_path) == image


def test_rejects_outside_paths_and_missing_asset_database(tmp_path):
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"x" * 100)
    database = asset_db(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "insert into assets values('player_photo',24,?,100,'ok')",
            (str(outside),),
        )

    assert player_asset_path(24, db_path=database, project_root=tmp_path) is None
    assert player_asset_path(24, db_path=tmp_path / "absent.sqlite", project_root=tmp_path) is None
