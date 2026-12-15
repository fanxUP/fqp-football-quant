"""Tests for real-ticket OCR upload and confirmed ticket saves."""

from __future__ import annotations

from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from apps.backend.src.app import create_app
from apps.backend.src.routers import tickets
from scripts import ocr_ticket_parser


@pytest.fixture
def upload_client(tmp_path, monkeypatch):
    monkeypatch.setenv("FQP_AUTH_MODE", "none")
    monkeypatch.setattr(tickets, "UPLOAD_ROOT", tmp_path)
    with TestClient(create_app()) as client:
        yield client


@pytest.fixture
def png_image():
    image = BytesIO()
    Image.new("RGB", (12, 12), "white").save(image, "PNG")
    return image.getvalue()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"ticket": None, "items": []},
        {"items": [None]},
        {"items": [{"match_id": 1, "option_code": "0", "sp_value": -1}]},
    ],
)
def test_confirmed_save_rejects_invalid_input_without_creating_a_ticket(client, monkeypatch, body):
    conn = MagicMock()
    conn.__enter__.return_value = conn
    monkeypatch.setattr(tickets, "get_db", lambda: conn)
    response = client.post("/api/real-tickets", json=body)
    assert response.status_code == 422
    conn.cursor.assert_not_called()
    conn.commit.assert_not_called()


def test_confirmed_ocr_save_keeps_response_and_image_metadata(client, monkeypatch):
    conn = MagicMock()
    conn.__enter__.return_value = conn
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.side_effect = [[42], [43]]
    monkeypatch.setattr(tickets, "get_db", lambda: conn)
    response = client.post(
        "/api/real-tickets",
        json={
            "ticket": {
                "ticket_image_url": "/uploads/tickets/ticket.jpg",
                "ocr_status": "recognized",
            },
            "items": [{"match_id": 1, "option_code": "0", "sp_value": 2.5}],
        },
    )
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "ticket_id": 42, "item_count": 1}
    assert (
        cur.execute.call_args_list[0].args[1]["ticket_image_url"] == "/uploads/tickets/ticket.jpg"
    )
    assert cur.execute.call_args_list[0].args[1]["ocr_status"] == "recognized"
    conn.commit.assert_called_once()


def test_ocr_upload_persists_original_image(upload_client, png_image):
    with (
        patch("apps.backend.src.routers.tickets.process_ticket_image") as process_image,
        patch("apps.backend.src.routers.tickets.result_to_dict") as result_to_dict,
    ):
        process_image.return_value = object()
        result_to_dict.return_value = {
            "success": True,
            "ticket_no": "T001",
            "pass_type": "single",
            "multiple": 1,
            "total_amount": 2,
            "items": [],
            "raw_text": "",
            "ocr_engine": "mock",
            "confidence": 1,
            "warnings": [],
        }

        resp = upload_client.post(
            "/api/tickets/ocr",
            files={"file": ("ticket sample.png", png_image, "image/png")},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["ticket_image_url"].startswith("/uploads/tickets/")
    stored = upload_client.get(data["ticket_image_url"])
    assert stored.status_code == 200
    assert stored.content == png_image


@pytest.mark.parametrize("endpoint", ["/api/tickets/ocr", "/api/real-tickets/upload"])
def test_ocr_failure_still_returns_a_receipt_for_manual_entry(
    upload_client, png_image, monkeypatch, endpoint
):
    def unavailable(*args, **kwargs):
        raise RuntimeError("OCR engine unavailable for test")

    monkeypatch.setattr(ocr_ticket_parser, "ocr_with_pytesseract", unavailable)
    monkeypatch.setattr(ocr_ticket_parser, "ocr_with_easyocr", unavailable)
    response = upload_client.post(endpoint, files={"file": ("receipt.png", png_image, "image/png")})

    assert response.status_code == 200
    data = response.json()
    assert data["success"] is False
    assert data["items"] == []
    assert data["filename"] == "receipt.png"
    assert data["size_bytes"] == len(png_image)
    assert any("手动录入" in warning for warning in data["warnings"])
    saved = upload_client.get(data["ticket_image_url"])
    assert saved.status_code == 200
    assert saved.content == png_image


def test_auto_ocr_keeps_a_short_tesseract_result_when_easyocr_is_unavailable(monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("EasyOCR unavailable for test")

    monkeypatch.setattr(ocr_ticket_parser, "ocr_with_pytesseract", lambda *a, **k: ("金额2", 0.3))
    monkeypatch.setattr(ocr_ticket_parser, "ocr_with_easyocr", unavailable)
    result = ocr_ticket_parser.process_ticket_image("ticket.png")
    assert result.ocr_engine == "tesseract"
    assert result.total_amount == 2


@pytest.mark.parametrize("content", [b"not-an-image", b"\x89PNG\r\n\x1a\ntruncated"])
def test_ocr_upload_rejects_fake_image_content(upload_client, tmp_path, content):
    response = upload_client.post(
        "/api/tickets/ocr",
        files={"file": ("ticket.png", content, "image/png")},
    )

    assert response.status_code == 400
    assert "不是有效" in response.json()["detail"]
    assert not list(tmp_path.glob("tickets/*"))
