from scripts.upset.review_storage import _PREDICTION_ROWS_SQL


def test_upset_prediction_evidence_scopes_canonical_read_to_selected_matches() -> None:
    query = _PREDICTION_ROWS_SQL

    assert "model_prediction_latest_rows" not in query
    assert "upset_match_scope AS MATERIALIZED (SELECT DISTINCT match_id FROM event_scope)" in query
    assert (
        "JOIN (SELECT DISTINCT match_id FROM upset_match_scope) group_scope "
        "ON group_scope.match_id = g.match_id"
    ) in query
    assert "p.match_id = scoped.match_id" in query
    assert "prediction.play_type = event.play_type" in query
    assert "prediction.predict_time < event.kickoff_time" in query
    assert "validation_status = 'valid'" in query
    assert "model_independent" in query
