"""LIVE-20.3 — le serveur WebSocket ne coupe pas une session quand le client lit lentement.

L'implémentation par défaut d'uvicorn (`websockets.legacy`) lève une AssertionError si un pong et
de l'audio attendent en même temps que le tampon d'envoi se vide : session coupée en plein récap.
"""

from __future__ import annotations

import asyncio
import re
import socket
from pathlib import Path

import pytest
import uvicorn
import websockets

WS_IMPL = "websockets-sansio"
NB_TRAMES = 150


async def _app(scope, receive, send):
    """Envoie beaucoup d'audio tout en lisant le micro, comme une session live."""
    await receive()
    await send({"type": "websocket.accept"})

    async def lire():
        while (await receive())["type"] != "websocket.disconnect":
            pass

    lecture = asyncio.create_task(lire())
    for _ in range(NB_TRAMES):
        await send({"type": "websocket.send", "bytes": bytes(64_000)})
    await send({"type": "websocket.send", "text": "fin"})
    await lecture


async def test_client_lent_avec_ping_recoit_tout_l_audio():
    prise = socket.socket()
    prise.bind(("127.0.0.1", 0))
    serveur = uvicorn.Server(
        uvicorn.Config(_app, ws=WS_IMPL, lifespan="off", log_level="critical")
    )
    tache = asyncio.create_task(serveur.serve([prise]))
    while not serveur.started:
        await asyncio.sleep(0.01)
    recus = 0
    try:
        async with websockets.connect(
            f"ws://127.0.0.1:{prise.getsockname()[1]}",
            ping_interval=None, max_queue=2, max_size=None, compression=None,
        ) as ws:

            async def pings():
                while True:
                    await ws.ping()
                    await asyncio.sleep(0.002)

            t = asyncio.create_task(pings())
            try:
                while await asyncio.wait_for(ws.recv(), 10) != "fin":
                    recus += 1
                    await asyncio.sleep(0.004)  # client plus lent que le serveur
            finally:
                t.cancel()
                await asyncio.gather(t, return_exceptions=True)
    finally:
        serveur.should_exit = True
        await asyncio.wait_for(tache, 10)
    assert recus == NB_TRAMES


@pytest.mark.parametrize("fichier", ["backend/Dockerfile", "docker-compose.yml"])
def test_la_prod_lance_la_bonne_implementation(fichier):
    chemin = Path(__file__).resolve().parents[2] / fichier
    if not chemin.exists():
        pytest.skip("fichier absent (tests lancés hors du dépôt)")
    commandes = [
        ligne for ligne in chemin.read_text(encoding="utf-8").splitlines()
        if "app.interface.main:app" in ligne
    ]
    assert commandes
    for ligne in commandes:
        assert re.search(rf'--ws"?,?\s+"?{WS_IMPL}', ligne), ligne
