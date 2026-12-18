"""Garde-fous du flux audio du WebSocket live (audit du 2026-12-18)."""

from __future__ import annotations

from app.application.live.connection import AudioFrame, Closed
from app.interface.ws.live import WS_POLICY, WS_TOO_BIG, AudioLimits, StarletteClientConnection


class FakeWs:
    def __init__(self, trames: list[bytes]) -> None:
        self._trames = list(trames)
        self.ferme: int | None = None

    async def receive(self) -> dict:
        return {"type": "websocket.receive", "bytes": self._trames.pop(0)}

    async def close(self, code: int = 1000) -> None:
        self.ferme = code


class Horloge:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


LIM = AudioLimits(bytes_per_s=32_000, max_frame_bytes=64_000, rate_factor=2.0, burst_s=1.0,
                  max_session_s=60)
SECONDE = b"\0" * 32_000


async def test_flux_temps_reel_accepte():
    h = Horloge()
    ws = FakeWs([SECONDE] * 30)
    conn = StarletteClientConnection(ws, LIM, clock=h)
    for _ in range(30):
        h.t += 1.0
        assert isinstance(await conn.receive(), AudioFrame)
    assert ws.ferme is None


async def test_audio_plus_rapide_que_le_temps_reel_ferme_la_session():
    h = Horloge()
    ws = FakeWs([SECONDE] * 10)
    conn = StarletteClientConnection(ws, LIM, clock=h)
    recus = [await conn.receive() for _ in range(4)]  # 4 s d'audio en 0 s
    assert isinstance(recus[-1], Closed) and ws.ferme == WS_POLICY


async def test_trame_trop_grosse_refusee():
    ws = FakeWs([b"\0" * 70_000])
    conn = StarletteClientConnection(ws, LIM, clock=Horloge())
    assert isinstance(await conn.receive(), Closed) and ws.ferme == WS_TOO_BIG


async def test_duree_maximale_de_session():
    h = Horloge()
    ws = FakeWs([b"\0" * 320] * 2)
    conn = StarletteClientConnection(ws, LIM, clock=h)
    assert isinstance(await conn.receive(), AudioFrame)
    h.t = 61.0
    assert isinstance(await conn.receive(), Closed) and ws.ferme == WS_POLICY


async def test_garde_fous_desactivables():
    ws = FakeWs([b"\0" * 500_000] * 3)
    conn = StarletteClientConnection(
        ws, AudioLimits(max_frame_bytes=0, rate_factor=0, max_session_s=0), clock=Horloge()
    )
    for _ in range(3):
        assert isinstance(await conn.receive(), AudioFrame)
