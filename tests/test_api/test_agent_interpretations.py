"""Retired manual interpretation endpoints must stay unavailable."""


def test_interpretation_routes_are_not_exposed(client) -> None:
    paths = {route.path for route in client.app.routes if hasattr(route, "path")}
    assert not any(path.startswith("/api/agent-interpretations/") for path in paths)
    assert client.post("/api/agent-interpretations/pre-match/42", json={}).status_code == 404
