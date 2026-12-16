"""Rejeu des scénarios live de bout en bout (LIVE-14.7).

Joue des phrases enregistrées (WAV) contre un VRAI backend, par le même chemin qu'une
intégration : `POST /v1/integration/sessions` puis le WebSocket `ws_url`. Le micro est simulé
comme la console en mode VAD serveur : un flux continu de trames de 20 ms, silences compris,
sans `end_turn`. C'est le serveur (Silero) qui découpe les phrases.

Usage (depuis backend/, backend lancé avec SPEECH_AGENT=omni) :

    $env:VTF_API_KEY = "<clé du compte de test>"
    python -m bench.scenarios --api http://localhost:8000 --form consultation `
        --scenarios bench/data/scenarios/scenarios.json --report bench/out/scenarios.json

Format des scénarios : voir `bench/scenarios.example.json`. Étapes possibles :

    {"say": "f.wav"}                         phrase dite (temps réel), puis silence
    {"pause_ms": 1500}                       silence prolongé
    {"wait": "awaiting_confirmation"}        attend un message (type JSON, transcript_user,
                                             transcript_agent, agent_audio, agent_quiet)
    {"barge_in": "f.wav", "after_ms": 600}   parle par-dessus l'agent dès qu'il parle
    {"operator": "Coupez llama-server"}      action manuelle, attend Entrée
    {"close": true}                          coupure brutale de la connexion

Un scénario `"manuel": true` (ex. panne du GPU) n'est joué que s'il est nommé par `--only`.

Attentes (`expect`) : `statut` (null = aucun résultat enregistré), `champs` (valeurs attendues du formulaire final), `present`
et `absent` (événements), `max_user_transcripts`.

Le rapport mesure aussi le délai entre la fin de chaque phrase et le premier son de l'agent.
Ce délai inclut le silence de fin de phrase du VAD (VAD_SILENCE_MS, 900 ms par défaut).

L'écho (haut-parleurs → micro) ne se simule pas ici : il dépend de l'annulation d'écho du
navigateur. Il se teste sur les vrais postes (docs/live/LIVE-14.7.md).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from bench.dataset import read_pcm16_mono_16k
from bench.metrics import field_matches

RATE = 16_000
FRAME_MS = 20
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2
SILENCE = bytes(FRAME_BYTES)
AGENT_QUIET_MS = 1200  # « l'agent a fini de parler » : plus d'audio depuis ce délai


class WsLike(Protocol):
    async def send(self, data: bytes | str) -> None: ...
    async def recv(self) -> bytes | str: ...
    async def close(self) -> None: ...


@dataclass
class Event:
    t: float
    kind: str
    data: dict = field(default_factory=dict)


class Journal:
    """Événements reçus du serveur, horodatés, avec attente par type."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.events: list[Event] = []
        self._cond = asyncio.Condition()

    async def add(self, kind: str, data: dict | None = None) -> None:
        async with self._cond:
            self.events.append(Event(self.clock(), kind, data or {}))
            self._cond.notify_all()

    async def wait(self, kind: str, after: int, timeout: float) -> int:
        """Index du premier événement `kind` à partir de `after` (TimeoutError sinon)."""

        def trouve() -> int | None:
            for i in range(after, len(self.events)):
                if self.events[i].kind == kind:
                    return i
            return None

        async def attendre() -> int:
            async with self._cond:
                while (i := trouve()) is None:
                    await self._cond.wait()
                return i

        return await asyncio.wait_for(attendre(), timeout)

    async def wait_agent_quiet(self, after: int, timeout: float, quiet_ms: int) -> int:
        """Attend que l'agent ait parlé (après `after`) puis se taise `quiet_ms`."""
        await self.wait("agent_audio", after, timeout)
        fin = self.clock() + timeout
        while self.clock() < fin:
            dernier = max(j for j, e in enumerate(self.events) if e.kind == "agent_audio")
            reste = quiet_ms / 1000 - (self.clock() - self.events[dernier].t)
            if reste <= 0:
                return dernier + 1
            await asyncio.sleep(min(reste, 0.1))
        raise asyncio.TimeoutError

    def kinds(self) -> list[str]:
        return [e.kind for e in self.events]


class MicStreamer:
    """Micro simulé : une trame toutes les 20 ms, la phrase en cours ou du silence."""

    def __init__(
        self,
        send: Callable[[bytes], Awaitable[None]],
        clock: Callable[[], float],
        realtime: bool = True,
    ) -> None:
        self._send = send
        self._clock = clock
        self._realtime = realtime
        self._buf = bytearray()
        self._done: asyncio.Event | None = None
        self.stopped = False

    async def run(self) -> None:
        prochain = self._clock()
        while not self.stopped:
            if self._buf:
                trame = bytes(self._buf[:FRAME_BYTES]).ljust(FRAME_BYTES, b"\x00")
                del self._buf[:FRAME_BYTES]
            else:
                trame = SILENCE
            try:
                await self._send(trame)
            except Exception:  # noqa: BLE001 — connexion fermée : le micro s'arrête
                self.stopped = True
            if not self._buf and self._done is not None:
                self._done.set()
                self._done = None
            if self._realtime:
                prochain += FRAME_MS / 1000
                await asyncio.sleep(max(0.0, prochain - self._clock()))
            else:
                await asyncio.sleep(0)
        if self._done is not None:
            self._done.set()

    async def say(self, pcm: bytes) -> float:
        """Joue la phrase ; rend l'heure de sa dernière trame."""
        self._done = asyncio.Event()
        self._buf.extend(pcm)
        await self._done.wait()
        return self._clock()


@dataclass
class ScenarioResult:
    id: str
    ok: bool
    failures: list[str]
    server_vad: bool | None
    statut: str | None
    latencies_ms: list[int]
    user_transcripts: list[str]
    agent_transcripts: list[str]
    kinds: dict[str, int]
    duration_s: float
    # Budgets de latence publiés par le serveur (message `metrics`, LIVE-20.2), un par réponse.
    server_metrics: list[dict] = field(default_factory=list)


def percentiles(values: list[int | None]) -> dict[str, int | None]:
    """p50 et p95 (rang le plus proche) d'une série ; les valeurs absentes sont ignorées."""
    xs = sorted(v for v in values if v is not None)
    if not xs:
        return {"p50": None, "p95": None, "n": 0}

    def rang(q: float) -> int:
        return xs[min(len(xs) - 1, max(0, math.ceil(q * len(xs)) - 1))]

    return {"p50": rang(0.50), "p95": rang(0.95), "n": len(xs)}


METRIC_STEPS = ("endpoint_to_transcript_ms", "transcript_to_agent_text_ms", "agent_text_to_audio_ms", "total_ms")


def latency_budget(metrics: list[dict]) -> dict[str, dict[str, int | None]]:
    """Budget de latence agrégé : p50/p95 de chaque étape sur tous les tours."""
    return {k: percentiles([m.get(k) for m in metrics]) for k in METRIC_STEPS}


def flatten_form(form: dict | None) -> dict[str, Any]:
    """`{champ: {valeur, confiance}}` → `{champ: valeur}`."""
    out: dict[str, Any] = {}
    for nom, v in (form or {}).items():
        out[nom] = v.get("valeur") if isinstance(v, dict) else v
    return out


def latencies(events: list[Event], says: list[tuple[float, float]]) -> list[int]:
    """Délai (ms) entre la fin de chaque phrase et le premier son de l'agent qui suit,
    avant le début de la phrase suivante. Une phrase sans réponse n'est pas comptée."""
    res: list[int] = []
    for k, (_, fin) in enumerate(says):
        borne = says[k + 1][0] if k + 1 < len(says) else float("inf")
        for e in events:
            if e.kind == "agent_audio" and fin <= e.t < borne:
                res.append(round((e.t - fin) * 1000))
                break
    return res


def check(expect: dict, journal: Journal, final: dict | None, result: dict | None) -> list[str]:
    """Écarts entre les attentes du scénario et ce qui s'est passé."""
    failures: list[str] = []
    kinds = journal.kinds()
    statut = (final or {}).get("statut") or (result or {}).get("statut")
    if "statut" in expect and statut != expect["statut"]:
        failures.append(f"statut {statut!r}, attendu {expect['statut']!r}")
    if expect.get("champs"):
        form = (final or {}).get("form") or (result or {}).get("formulaire")
        obtenu = flatten_form(form)
        justes, total = field_matches(expect["champs"], obtenu)
        if justes < total:
            faux = {k: obtenu.get(k) for k, v in expect["champs"].items()
                    if field_matches({k: v}, obtenu)[0] == 0}
            failures.append(f"champs {justes}/{total} justes, écarts : {faux}")
    for k in expect.get("present", []):
        if k not in kinds:
            failures.append(f"événement absent : {k}")
    for k in expect.get("absent", []):
        if k in kinds:
            failures.append(f"événement inattendu : {k} (×{kinds.count(k)})")
    if "max_user_transcripts" in expect:
        n = kinds.count("transcript_user")
        if n > expect["max_user_transcripts"]:
            failures.append(f"{n} transcripts utilisateur, au plus {expect['max_user_transcripts']}")
    return failures


async def run_scenario(
    ws: WsLike,
    scenario: dict,
    audio_dir: Path,
    *,
    realtime: bool = True,
    expect_server_vad: bool = True,
    fetch_result: Callable[[], Awaitable[dict | None]] | None = None,
    operator: Callable[[str], Any] = input,
    default_timeout: float = 30.0,
) -> ScenarioResult:
    clock = time.monotonic
    debut = clock()
    journal = Journal(clock)
    failures: list[str] = []
    final: dict | None = None
    server_vad: bool | None = None

    async def recevoir() -> None:
        nonlocal final, server_vad
        try:
            while True:
                m = await ws.recv()
                if isinstance(m, (bytes, bytearray)):
                    await journal.add("agent_audio")
                    continue
                msg = json.loads(m)
                kind = msg.get("type", "?")
                if kind == "transcript":
                    kind = f"transcript_{msg.get('speaker', '?')}"
                elif kind == "session_config":
                    server_vad = bool(msg.get("server_vad"))
                elif kind == "final":
                    final = msg
                await journal.add(kind, msg)
        except Exception:  # noqa: BLE001 — fermeture côté serveur ou client
            await journal.add("closed")

    async def envoyer(trame: bytes) -> None:
        await ws.send(trame)

    mic = MicStreamer(envoyer, clock, realtime=realtime)
    t_recv = asyncio.create_task(recevoir())
    t_mic = asyncio.create_task(mic.run())
    says: list[tuple[float, float]] = []
    curseur = 0
    ferme = False

    async def dire(fichier: str) -> None:
        pcm = read_pcm16_mono_16k(audio_dir / fichier)
        t0 = clock()
        says.append((t0, await mic.say(pcm)))

    try:
        await journal.wait("session_config", 0, 10)
        if expect_server_vad and server_vad is not True:
            failures.append("le serveur n'annonce pas server_vad : SPEECH_AGENT=omni ?")
        for n, step in enumerate(scenario.get("steps", []), 1):
            timeout = float(step.get("timeout", default_timeout))
            try:
                if "say" in step:
                    await dire(step["say"])
                elif "pause_ms" in step:
                    await asyncio.sleep(step["pause_ms"] / 1000)
                elif "wait" in step:
                    if step["wait"] == "agent_quiet":
                        curseur = await journal.wait_agent_quiet(
                            curseur, timeout, int(step.get("quiet_ms", AGENT_QUIET_MS))
                        )
                    else:
                        curseur = await journal.wait(step["wait"], curseur, timeout) + 1
                elif "barge_in" in step:
                    # La réponse à la dernière phrase, pas l'accueil : sinon on parle avant l'agent.
                    if says:
                        curseur = max(curseur, sum(e.t < says[-1][1] for e in journal.events))
                    curseur = await journal.wait("agent_audio", curseur, timeout) + 1
                    await asyncio.sleep(int(step.get("after_ms", 600)) / 1000)
                    await dire(step["barge_in"])
                    # La coupure doit venir de cette phrase (`interrupted` ailleurs ne compte pas).
                    await journal.wait("interrupted", curseur, 2)
                elif "operator" in step:
                    await asyncio.to_thread(operator, f"  ▶ {step['operator']} (Entrée) ")
                elif step.get("close"):
                    mic.stopped = True
                    await ws.close()
                    ferme = True
                    break
                else:
                    failures.append(f"étape {n} inconnue : {step}")
            except asyncio.TimeoutError:
                failures.append(f"étape {n} {step} : rien après {timeout:.0f} s")
                break
        if not ferme and final is None and "statut" in scenario.get("expect", {}):
            try:
                await journal.wait("final", curseur, float(scenario.get("final_timeout", 20)))
            except asyncio.TimeoutError:
                pass
    finally:
        mic.stopped = True
        if not ferme:
            try:
                await ws.send(json.dumps({"type": "stop"}))
            except Exception:  # noqa: BLE001
                pass
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
        await asyncio.gather(t_mic, return_exceptions=True)
        try:
            await asyncio.wait_for(t_recv, 5)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            t_recv.cancel()

    result = None
    if final is None and fetch_result is not None:
        await asyncio.sleep(1)  # le serveur finalise après la déconnexion
        result = await fetch_result()
    failures += check(scenario.get("expect", {}), journal, final, result)
    kinds = journal.kinds()
    return ScenarioResult(
        id=scenario.get("id", "?"),
        ok=not failures,
        failures=failures,
        server_vad=server_vad,
        statut=(final or {}).get("statut") or (result or {}).get("statut"),
        latencies_ms=latencies(journal.events, says),
        user_transcripts=[e.data.get("text", "") for e in journal.events if e.kind == "transcript_user"],
        agent_transcripts=[e.data.get("text", "") for e in journal.events if e.kind == "transcript_agent"],
        kinds={k: kinds.count(k) for k in sorted(set(kinds))},
        duration_s=round(clock() - debut, 1),
        server_metrics=[
            {k: v for k, v in e.data.items() if k != "type"} for e in journal.events if e.kind == "metrics"
        ],
    )


# --- CLI -------------------------------------------------------------------------------
async def _main(args: argparse.Namespace) -> int:
    import httpx
    import websockets

    api_key = args.api_key or os.environ.get("VTF_API_KEY", "")
    if not api_key:
        print("Clé API manquante : --api-key ou $env:VTF_API_KEY.", file=sys.stderr)
        return 2
    spec_path = Path(args.scenarios)
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    audio_dir = Path(args.audio_dir) if args.audio_dir else spec_path.parent
    # Un scénario `manuel` (action humaine, ex. couper le GPU) ne tourne que nommé par --only.
    if args.only:
        scenarios = [s for s in spec["scenarios"] if s["id"] in args.only]
    else:
        scenarios = [s for s in spec["scenarios"] if not s.get("manuel")]
    headers = {"X-API-Key": api_key}
    resultats: list[ScenarioResult] = []

    async with httpx.AsyncClient(base_url=args.api, headers=headers, timeout=15) as http:
        for passe in range(1, args.passes + 1):
            for sc in scenarios:
                r = await http.post("/v1/integration/sessions", json={"form_id": args.form})
                r.raise_for_status()
                s = r.json()

                async def resultat(sid: str = s["session_id"]) -> dict | None:
                    rr = await http.get(f"/v1/integration/sessions/{sid}/result")
                    return rr.json() if rr.status_code == 200 else None

                print(f"[passe {passe}] {sc['id']} …", flush=True)
                async with websockets.connect(
                    f"{s['ws_url']}?token={s['token']}", origin=args.origin, max_size=None
                ) as ws:
                    res = await run_scenario(
                        ws, sc, audio_dir, expect_server_vad=not args.allow_client_vad,
                        fetch_result=resultat,
                    )
                resultats.append(res)
                etat = "OK " if res.ok else "ÉCHEC"
                lat = f", 1er son médian {statistics.median(res.latencies_ms)} ms" if res.latencies_ms else ""
                print(f"  {etat} statut={res.statut}{lat} ({res.duration_s} s)")
                for f in res.failures:
                    print(f"    - {f}")

    toutes = [x for r in resultats for x in r.latencies_ms]
    resume = {
        "scenarios": len(resultats),
        "reussis": sum(r.ok for r in resultats),
        "premier_son_median_ms": statistics.median(toutes) if toutes else None,
        "note": "délai mesuré depuis la fin de la phrase, silence de fin du VAD compris",
        # Côté serveur, depuis la fin de parole détectée (cible LIVE-20.2 : total p50 < 700 ms).
        "budget_serveur": latency_budget([m for r in resultats for m in r.server_metrics]),
    }
    print(json.dumps(resume, ensure_ascii=False, indent=2))
    if args.report:
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps({"resume": resume, "resultats": [asdict(r) for r in resultats]},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return 0 if resume["reussis"] == resume["scenarios"] else 1


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--api", default="http://localhost:8000")
    p.add_argument("--api-key", default="")
    p.add_argument("--form", default="consultation")
    p.add_argument("--scenarios", required=True)
    p.add_argument("--audio-dir", default="", help="dossier des WAV (défaut : celui du JSON)")
    p.add_argument("--only", nargs="*", default=[])
    p.add_argument("--passes", type=int, default=1)
    p.add_argument("--origin", default="http://localhost:5173", help="doit figurer dans CORS_ORIGINS")
    p.add_argument("--allow-client-vad", action="store_true", help="accepte un serveur sans server_vad")
    p.add_argument("--report", default="")
    sys.exit(asyncio.run(_main(p.parse_args())))


if __name__ == "__main__":
    main()
