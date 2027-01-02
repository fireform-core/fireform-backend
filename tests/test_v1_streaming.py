import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
import pytest
import requests
import websockets

from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_streaming_disabled(client, monkeypatch):
    """When FIREFORM_STREAMING_ENABLED=False, gateway rejects with error."""
    monkeypatch.setattr("app.api.routes.streaming.FIREFORM_STREAMING_ENABLED", False)

    with client.websocket_connect("/api/v1/ws/transcribe") as websocket:
        data = websocket.receive_json()
        assert data["type"] == "error"
        assert data["error_code"] == "STREAMING_DISABLED"


def test_whisper_unavailable(client, monkeypatch):
    """When Whisper is not reachable, gateway rejects with error."""
    monkeypatch.setattr("app.api.routes.streaming.FIREFORM_STREAMING_ENABLED", True)
    monkeypatch.setattr("app.api.routes.streaming.WHISPER_ENABLED", True)
    monkeypatch.setattr("app.api.routes.streaming.check_whisper_available", lambda: False)

    with client.websocket_connect("/api/v1/ws/transcribe") as websocket:
        data = websocket.receive_json()
        assert data["type"] == "error"
        assert data["error_code"] == "WHISPER_UNAVAILABLE"


def test_origin_not_allowed(client, monkeypatch):
    """Disallowed origin headers get closed with 1008."""
    monkeypatch.setattr("app.api.routes.streaming.FIREFORM_STREAMING_ENABLED", True)
    monkeypatch.setattr("app.api.routes.streaming.ALLOWED_ORIGINS", ["http://allowed.local"])

    with pytest.raises(Exception):
        with client.websocket_connect(
            "/api/v1/ws/transcribe",
            headers={"origin": "http://evil.com"},
        ) as websocket:
            websocket.receive()


def test_streaming_flow_success(client, monkeypatch):
    """Simulates active streaming session with interim and final packets."""
    monkeypatch.setattr("app.api.routes.streaming.FIREFORM_STREAMING_ENABLED", True)
    monkeypatch.setattr("app.api.routes.streaming.WHISPER_ENABLED", True)
    monkeypatch.setattr("app.api.routes.streaming.check_whisper_available", lambda: True)

    # Mock upstream websocket
    mock_upstream = AsyncMock()
    # Mock iterator returning an interim text
    async def mock_aiter(self):
        yield json.dumps({"text": "Patient has severe chest pain."})

    mock_upstream.__aiter__ = mock_aiter
    mock_upstream.send = AsyncMock()
    mock_upstream.close = AsyncMock()

    with patch("websockets.connect", AsyncMock(return_value=mock_upstream)), \
         patch("app.api.routes.streaming.call_whisper_asr", return_value="Patient has severe chest pain."), \
         patch("app.api.routes.streaming._translate_text_to_english", AsyncMock(return_value="Patient has severe chest pain.")):

        with client.websocket_connect("/api/v1/ws/transcribe?translate=true") as ws:
            # Send dummy 16-bit PCM chunk
            ws.send_bytes(b"\x00\x00" * 160)

            # Receive interim update
            interim = ws.receive_json()
            assert interim["type"] == "interim"
            assert "chest pain" in interim["transcript"]

            # Stop recording
            ws.send_text(json.dumps({"action": "stop"}))

            # Drain messages until final packet
            final = None
            for _ in range(5):
                msg = ws.receive_json()
                if msg["type"] == "final":
                    final = msg
                    break

            assert final is not None
            assert final["type"] == "final"
            assert "chest pain" in final["transcript"]
            assert final["input_id"] is not None


LIVE_TEXT = "House fire on Maple Street."
FULL_TEXT = "House fire on Maple Street. Two people were injured."


@pytest.mark.parametrize("stream, whisper_fails, expected", [
    ("closed", False, FULL_TEXT),
    ("closing", False, FULL_TEXT),
    ("closed", True, LIVE_TEXT),
])
def test_speech_after_a_pause(client, monkeypatch, stream, whisper_fails, expected):
    """Whisper closes the live stream during a pause. The recording must go on, and the
    final text must cover all of it. The live text is only used if Whisper fails."""
    monkeypatch.setattr("app.api.routes.streaming.FIREFORM_STREAMING_ENABLED", True)
    monkeypatch.setattr("app.api.routes.streaming.WHISPER_ENABLED", True)
    monkeypatch.setattr("app.api.routes.streaming.check_whisper_available", lambda: True)

    async def first_sentence(self):
        yield json.dumps({"text": LIVE_TEXT})
        if stream == "closing":  # sending already fails, but reading hasn't ended yet
            await asyncio.sleep(60)

    mock_upstream = AsyncMock()
    mock_upstream.__aiter__ = first_sentence
    if stream == "closing":
        closed = websockets.ConnectionClosedOK(None, None)
        mock_upstream.send.side_effect = [None, closed, closed]

    post = MagicMock()
    post.return_value.json.return_value = {"text": FULL_TEXT}
    if whisper_fails:
        post.side_effect = requests.exceptions.ConnectionError("down")
    monkeypatch.setattr("app.services.whisper.requests.post", post)
    monkeypatch.setattr("app.services.whisper._whisper_api_mode", "v1")

    chunks = [b"\x01\x00" * 160, b"\x02\x00" * 160, b"\x03\x00" * 160]
    with patch("websockets.connect", AsyncMock(return_value=mock_upstream)):
        with client.websocket_connect("/api/v1/ws/transcribe?translate=false") as ws:
            ws.send_bytes(chunks[0])
            assert ws.receive_json()["type"] == "interim"
            ws.send_bytes(chunks[1])
            ws.send_bytes(chunks[2])
            ws.send_text(json.dumps({"action": "stop"}))
            final = ws.receive_json()

    assert final["type"] == "final"
    assert final["transcript"] == expected

    # Whisper got the whole recording, and was told to skip the silences
    sent = post.call_args.kwargs
    assert b"".join(chunks) in sent["files"]["file"][1]
    assert sent["data"]["vad_filter"] == "true"


def test_translate_text_to_english_uses_effective_registry():
    from app.api.routes.streaming import _translate_text_to_english

    fake_registry = MagicMock()
    fake_registry.generate_json.return_value = json.dumps({"english_translation": "Structure fire reported."})
    fake_session = MagicMock()
    fake_ctx = MagicMock()
    fake_ctx.__enter__.return_value = fake_session
    fake_ctx.__exit__.return_value = False

    with (
        patch("app.api.routes.streaming._get_db_session", return_value=fake_ctx),
        patch("app.api.routes.streaming.llm.effective_registry", return_value=fake_registry) as mock_eff,
        patch("app.api.routes.streaming.llm.get_registry") as mock_env_only,
    ):
        result = asyncio.run(_translate_text_to_english("Incendio estructural reportado."))

    assert result == "Structure fire reported."
    mock_eff.assert_called_once_with(fake_session)
    mock_env_only.assert_not_called()
