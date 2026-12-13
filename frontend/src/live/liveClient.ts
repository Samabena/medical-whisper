// Client live (navigateur) : ouvre le WebSocket, capture le micro (PCM 24 kHz),
// streame l'audio et expose les événements transcript / form_state / final.
import type { FieldDef } from "../api/types";

export interface FormStateMap {
  [field: string]: { valeur: unknown; confiance: string };
}

export interface CoherenceAlert {
  code: string;
  champs: string[];
  message: string;
  severite: "critique" | "attention";
  statut: "a_verifier" | "confirmee" | "corrigee";
  reference: "brouillon" | "validee";
}

export interface LiveHandlers {
  /** Texte d'un tour. `final` = false pour un partiel (agent sandwich, phrase par phrase) ; en
   *  mode VAD serveur (Omni), le texte de l'utilisateur n'arrive qu'en final, sans partiel. */
  onTranscript?: (speaker: string, text: string, final: boolean) => void;
  /** Mode d'écoute annoncé par le serveur à l'ouverture (`session_config`). */
  onSessionConfig?: (cfg: { serverVad: boolean }) => void;
  onFormState?: (state: FormStateMap) => void;
  /** Formulaire complet : l'agent récapitule et attend la validation VOCALE de l'utilisateur. */
  onAwaitingConfirmation?: (recap: string) => void;
  onFinal?: (statut: string, form: FormStateMap) => void;
  /** Alertes de cohérence (INNO-19.3) : au récap, après une correction, puis au `final` avec
   *  leur statut (confirmee / corrigee). Elles ne modifient jamais une valeur. */
  onAlerts?: (alerts: CoherenceAlert[], final: boolean) => void;
  /** Réécoute (INNO-19.1) : vailable=false si l'audio du passage n'est plus en mémoire. */
  onReplay?: (champ: string, available: boolean) => void;
  onError?: (message: string) => void;
  onClose?: () => void;
  /** La voix de l'agent démarre (true) ou s'arrête : fin de file audio ou coupure (barge-in). */
  onAgentSpeaking?: (speaking: boolean) => void;
  /** Niveau du micro, 0 à 1, environ 12 fois par seconde (animation de l'écoute). */
  onMicLevel?: (level: number) => void;
  /** Budget de latence d'un tour (LIVE-20.2), juste avant le premier son de l'agent. */
  onMetrics?: (m: TurnMetrics) => void;
  /** Mode discret (VOX-22.4) : l'agent se tait ("manuel") ou reprend la parole ("recap"). */
  onDiscreet?: (on: boolean, reason: string) => void;
  /** Source des champs qui viennent d'être remplis ou modifiés (jamais d'audio). */
  onFieldSource?: (champs: Record<string, FieldSource>) => void;
  /** Question ciblée de l'agent (champ manquant ou douteux), en attente de réponse. */
  onQuestion?: (q: { champ: string | null; kind: string; text: string }) => void;
}

/** Fil de preuve (PROD-23.2) : phrase du médecin d'où vient la valeur, et son moment. */
export interface FieldSource {
  phrase: string;
  t: number | null;
  tour: number;
}

export interface TurnMetrics {
  endpoint_to_transcript_ms: number | null;
  transcript_to_agent_text_ms: number | null;
  agent_text_to_audio_ms: number | null;
  total_ms: number | null;
}

export interface LiveOptions {
  /** false : pas de micro (démo par fichier audio rejoué avec `sendAudio`). Défaut : true. */
  microphone?: boolean;
}

export interface LiveSession {
  endTurn: () => void;
  sendText: (text: string) => void;
  /** Envoie du PCM16 mono 16 kHz, comme le micro (rejeu d'un enregistrement en démo). */
  sendAudio: (pcm: Int16Array) => void;
  /** Le serveur découpe lui-même les phrases (VAD Silero) : pas de end_turn côté client. */
  readonly serverVad: boolean;
  /** Demande l'audio du tour d'où vient la valeur du champ (réécoute du passage douteux). */
  requestReplay: (champ: string) => void;
  /** Mode discret (VOX-22.4) : l'agent se tait pendant que le médecin parle au patient. */
  setDiscreet: (on: boolean) => void;
  /** Pause du micro : du silence est envoyé à la place de la voix (le flux continue). */
  setMuted: (muted: boolean) => void;
  stop: () => void;
}

export async function startLive(
  wsUrl: string,
  token: string,
  handlers: LiveHandlers,
  options: LiveOptions = {}
): Promise<LiveSession> {
  const ws = new WebSocket(`${wsUrl}?token=${encodeURIComponent(token)}`);
  ws.binaryType = "arraybuffer";
  // Faux tant que le serveur n'a pas annoncé `session_config` (serveurs plus anciens : VAD client).
  let serverVad = false;

  // Lecture de la voix de l'agent : le serveur streame du PCM s16le mono BRUT (pas de WAV) au
  // fil de l'eau — plusieurs chunks par phrase. On convertit chaque chunk en AudioBuffer et on
  // les enchaîne sans recouvrement via un curseur de temps (lecture gapless « live »).
  const PIPER_RATE = 22050; // taux natif de la voix Piper fr_FR-siwis-medium (contrat TTS_SAMPLE_RATE)
  let playCtx: AudioContext | null = null;
  let nextPlayTime = 0;
  // Sources programmées encore en attente/lecture + compteur de génération. Un barge-in
  // (message serveur `interrupted`) doit POUVOIR VIDER cette file : sinon la voix continue
  // à débiter les phrases d'un tour précédent par-dessus le nouveau, et l'audio dérive de
  // plus en plus derrière le texte affiché (impression que « la voix ne dit pas le texte »).
  let scheduled: AudioBufferSourceNode[] = [];
  let audioGen = 0;
  let speaking = false;
  const setSpeaking = (v: boolean) => {
    if (v === speaking) return;
    speaking = v;
    handlers.onAgentSpeaking?.(v);
  };
  // VOX-22.1 — Baisse immédiate : dès qu'une trame micro est voisée pendant que l'agent parle,
  // sa voix tombe à 15 % sans attendre le serveur (~1 trame, < 100 ms). Le message `interrupted`
  // confirme et vide la file ; sans confirmation (bruit, toux), le volume revient.
  let micMuted = false; // PROD-23.3 : bouton pause de la PWA
  let playGain: GainNode | null = null;
  let duckTimer: ReturnType<typeof setTimeout> | null = null;
  const DUCK_LEVEL = 0.15;
  const DUCK_CONFIRM_MS = 700;
  const BARGE_IN_RMS = 900; // = BARGE_IN_RMS_THRESHOLD côté serveur
  const ensurePlayCtx = (): AudioContext => {
    if (!playCtx) {
      playCtx = new AudioContext();
      playGain = playCtx.createGain();
      playGain.connect(playCtx.destination);
    }
    if (playCtx.state === "suspended") void playCtx.resume();
    return playCtx;
  };
  const setVolume = (v: number, tau: number) => {
    if (playCtx && playGain) playGain.gain.setTargetAtTime(v, playCtx.currentTime, tau);
  };
  const restoreVolume = () => {
    if (duckTimer) clearTimeout(duckTimer);
    duckTimer = null;
    setVolume(1, 0.05);
  };
  const duckAgent = () => {
    if (duckTimer || !speaking) return;
    setVolume(DUCK_LEVEL, 0.01);
    duckTimer = setTimeout(restoreVolume, DUCK_CONFIRM_MS);
  };
  const flushAgentAudio = () => {
    audioGen++;
    for (const s of scheduled) {
      try {
        s.stop();
      } catch {
        /* source déjà terminée */
      }
    }
    scheduled = [];
    nextPlayTime = playCtx ? playCtx.currentTime : 0;
    setSpeaking(false);
  };
  const playAgentAudio = (data: ArrayBuffer) => {
    // Chunk PCM s16le → Float32 [-1, 1]. On tronque à un nombre pair d'octets par sûreté
    // (un échantillon = 2 octets) ; le backend garantit déjà des chunks pairs.
    const usable = data.byteLength - (data.byteLength % 2);
    if (usable <= 0) return;
    const pcm = new Int16Array(data, 0, usable / 2);
    const ctx = ensurePlayCtx();
    const gen = audioGen;
    const buf = ctx.createBuffer(1, pcm.length, PIPER_RATE);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
    if (gen !== audioGen) return; // un flush (barge-in) est survenu entre-temps
    const src = ctx.createBufferSource();
    src.buffer = buf; // AudioContext rééchantillonne 22050 → taux matériel automatiquement
    src.connect(playGain ?? ctx.destination);
    const now = ctx.currentTime;
    const start = Math.max(now, nextPlayTime);
    src.start(start);
    nextPlayTime = start + buf.duration;
    scheduled.push(src);
    setSpeaking(true);
    src.onended = () => {
      scheduled = scheduled.filter((s) => s !== src);
      if (scheduled.length === 0) setSpeaking(false);
    };
  };

  // Réécoute : PCM16 mono du micro (base64), joué tel quel. Rien n'est conservé côté client.
  const playReplay = (b64: string, rate: number) => {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length - (bin.length % 2));
    for (let i = 0; i < bytes.length; i++) bytes[i] = bin.charCodeAt(i);
    const pcm = new Int16Array(bytes.buffer);
    if (!pcm.length) return;
    if (!playCtx) playCtx = new AudioContext();
    if (playCtx.state === "suspended") void playCtx.resume();
    const buf = playCtx.createBuffer(1, pcm.length, rate);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
    const src = playCtx.createBufferSource();
    src.buffer = buf;
    src.connect(playCtx.destination);
    src.start();
  };

  ws.onmessage = (ev) => {
    if (ev.data instanceof ArrayBuffer) {
      void playAgentAudio(ev.data); // voix de l'agent (TTS)
      return;
    }
    const msg = JSON.parse(ev.data as string);
    switch (msg.type) {
      case "session_config":
        // VAD serveur (Omni / Silero) : on streame le micro en continu et on ne décide plus
        // seul de la fin de tour. Le serveur tient compte des pauses longues (épellation 1,5 s)
        // qu'un end_turn client à ~1 s couperait.
        serverVad = !!msg.server_vad;
        console.debug(`[vad] mode ${serverVad ? "serveur (streaming continu)" : "client"}`);
        handlers.onSessionConfig?.({ serverVad });
        break;
      case "transcript":
        handlers.onTranscript?.(msg.speaker, msg.text, msg.final !== false);
        break;
      case "form_state":
        handlers.onFormState?.(msg.state);
        break;
      case "awaiting_confirmation":
        handlers.onAwaitingConfirmation?.(msg.recap ?? "");
        if (msg.alerts?.length) handlers.onAlerts?.(msg.alerts, false);
        break;
      case "coherence_alerts":
        handlers.onAlerts?.(msg.alerts ?? [], false);
        break;
      case "final":
        handlers.onFinal?.(msg.statut ?? "termine", msg.form);
        handlers.onAlerts?.(msg.alerts ?? [], true);
        break;
      case "replay_audio":
        if (msg.available && msg.audio) playReplay(msg.audio, msg.sample_rate ?? 16000);
        handlers.onReplay?.(msg.champ, !!msg.available);
        break;
      case "interrupted":
        // Barge-in serveur : l'utilisateur a repris la parole. On coupe immédiatement la
        // voix de l'agent encore en file (le serveur a déjà cessé d'envoyer son audio).
        flushAgentAudio();
        restoreVolume(); // la file est vide : la réponse suivante repart à plein volume
        break;
      case "agent_question":
        handlers.onQuestion?.({ champ: msg.champ ?? null, kind: String(msg.kind ?? ""), text: String(msg.text ?? "") });
        break;
      case "field_source":
        handlers.onFieldSource?.(msg.champs ?? {});
        break;
      case "discreet":
        handlers.onDiscreet?.(!!msg.on, String(msg.reason ?? ""));
        break;
      case "metrics":
        handlers.onMetrics?.(msg as TurnMetrics);
        break;
      case "error":
        handlers.onError?.(msg.message);
        break;
    }
  };
  ws.onclose = () => handlers.onClose?.();
  ws.onerror = () => handlers.onError?.("Erreur WebSocket");

  // Capture micro → PCM16 16 kHz. getUserMedia n'existe qu'en **contexte sécurisé**
  // (HTTPS ou http://localhost) : sur une origine HTTP non-localhost (réseau privé),
  // `navigator.mediaDevices` est absent et le navigateur bloque le micro.
  let ctx: AudioContext | null = null;
  let stream: MediaStream | null = null;
  let processor: ScriptProcessorNode | null = null;
  const origine = typeof window !== "undefined" ? window.location.origin : "?";
  const microDispo =
    typeof window !== "undefined" &&
    window.isSecureContext &&
    !!navigator.mediaDevices?.getUserMedia;
  if (options.microphone === false) {
    // Démo sans micro : l'audio arrive par sendAudio (fichier rejoué).
  } else if (!microDispo) {
    handlers.onError?.(
      `Micro bloqué : origine non sécurisée (${origine}). Le navigateur n'autorise le ` +
        "micro qu'en HTTPS ou via http://localhost. Solutions : servir le site en HTTPS, " +
        "y accéder par http://localhost (tunnel), ou autoriser cette origine dans " +
        "chrome://flags/#unsafely-treat-insecure-origin-as-secure puis relancer le " +
        "navigateur. Le test continue sans audio (saisie texte possible)."
    );
  } else {
    try {
      // echoCancellation : ESSENTIEL pour le barge-in. Sans casque, le micro capte la voix
      // de l'agent dans les haut-parleurs → le VAD serveur la prendrait pour une reprise de
      // parole et couperait l'agent en boucle. L'AEC du navigateur retire ce que l'on joue.
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      // IMPORTANT : beaucoup de navigateurs IGNORENT `sampleRate` et capturent au taux
      // matériel (souvent 48 kHz). On lit donc le taux RÉEL (ctx.sampleRate) et on
      // rééchantillonne nous-mêmes vers 16 kHz (attendu par le STT) — fiable partout.
      ctx = new AudioContext();
      const inRate = ctx.sampleRate;
      const OUT_RATE = 16000;
      const step = inRate / OUT_RATE;
      const source = ctx.createMediaStreamSource(stream);
      processor = ctx.createScriptProcessor(4096, 1, 1);
      source.connect(processor);
      processor.connect(ctx.destination);
      let carry = new Float32Array(0); // échantillons restants entre deux blocs
      let readPos = 0; // position de lecture fractionnaire conservée d'un bloc à l'autre
      // --- VAD client : ne streamer que la PAROLE ----------------------------------------
      // (Mode sandwich / WhisperLive seulement. Si le serveur annonce `server_vad`, tout ce
      // bloc est court-circuité : le flux part en entier et Silero découpe côté serveur.)
      // Le micro tourne en continu ; envoyer le silence à Whisper le fait HALLUCINER du texte
      // (« Merci. », « Sous-titres… ») → l'agent répond à du vide et le formulaire se remplit
      // de valeurs inventées. On n'émet donc que si l'énergie dépasse un seuil, avec un
      // PRÉ-ROLL (contexte avant l'attaque du mot, pour ne pas couper le début) et un HANGOVER
      // (queue de mot + silence final, pour que le serveur détecte la fin de tour).
      // Seuil d'énergie (RMS échantillons 16 bits). Avec noiseSuppression, le silence tombe
      // très bas (~<50) alors que la parole est nettement au-dessus : un seuil modéré sépare
      // les deux sans couper la voix. ↑ = moins sensible (risque de couper la parole).
      const VAD_RMS = 300;
      const PREROLL_FRAMES = 4; // ~0,3 s de contexte envoyé quand la parole démarre
      const HANGOVER_FRAMES = 10; // ~0,85 s encore envoyés après la fin de parole (contexte STT)
      // Fin de tour : distincte du hangover. Le hangover ne sert qu'à envoyer un peu de silence
      // de queue au STT ; le end_turn (finalisation immédiate) ne doit partir qu'après une VRAIE
      // pause — sinon une hésitation au milieu d'une phrase coupe l'utilisateur et l'agent embraie.
      // ~1,0 s de silence CONTINU depuis la dernière parole. ↑ = tolère des pauses plus longues.
      const END_TURN_SILENCE_FRAMES = 12; // ~1,0 s (chaque frame ≈ 85 ms)
      let hangover = 0;
      let silence = 0; // frames sous le seuil consécutives depuis la dernière parole
      let endTurnSent = true; // pas de end_turn tant qu'aucune parole n'a été émise
      let preroll: ArrayBuffer[] = [];
      let vadFrames = 0; // pour throttler le log de calibration
      const rms16 = (a: Int16Array) => {
        let s = 0;
        for (let k = 0; k < a.length; k++) s += a[k] * a[k];
        return a.length ? Math.sqrt(s / a.length) : 0;
      };
      processor.onaudioprocess = (e) => {
        if (ws.readyState !== WebSocket.OPEN) return;
        const cur = e.inputBuffer.getChannelData(0);
        const data = new Float32Array(carry.length + cur.length);
        data.set(carry, 0);
        data.set(cur, carry.length);
        const out: number[] = [];
        let i = readPos;
        for (; i + 1 < data.length; i += step) {
          const i0 = i | 0;
          const f = i - i0;
          out.push(data[i0] * (1 - f) + data[i0 + 1] * f); // interpolation linéaire
        }
        // En descendant en fréquence (step > 1), i peut dépasser la fin du bloc : data.slice
        // rendrait alors un report vide et l'avance au-delà de la fin serait perdue. On garde
        // au moins le dernier échantillon et on reporte l'avance entière dans readPos.
        const keep = Math.max(0, Math.min(i | 0, data.length - 1));
        carry = data.slice(keep);
        readPos = i - keep;
        const buf = new Int16Array(out.length);
        for (let k = 0; k < out.length; k++) {
          buf[k] = Math.max(-1, Math.min(1, out[k])) * 0x7fff;
        }
        if (!buf.length) return;
        if (micMuted) buf.fill(0); // pause : silence envoyé, le VAD serveur clôt la phrase en cours
        const level = rms16(buf);
        if (handlers.onMicLevel) handlers.onMicLevel(Math.min(1, level / 4000));
        if (speaking && level >= BARGE_IN_RMS) duckAgent(); // même seuil que le serveur
        if (serverVad) {
          // Le VAD du serveur (Silero) a besoin du flux complet, silences compris : pas de
          // filtrage, pas de end_turn automatique. Le contexte glissant en attente part d'abord.
          for (const p of preroll) ws.send(p);
          preroll = [];
          ws.send(buf.buffer);
          return;
        }
        const energy = rms16(buf);
        // Log de calibration (~1,4 s) : compare l'énergie de ta voix au seuil dans la console.
        if (++vadFrames % 16 === 0) {
          console.debug(`[vad] energy≈${energy | 0} (seuil ${VAD_RMS}, ${energy >= VAD_RMS ? "PAROLE" : "silence"})`);
        }
        if (energy >= VAD_RMS) {
          if (hangover === 0) console.debug(`[vad] → parole détectée (energy=${energy | 0}), envoi au STT`);
          for (const p of preroll) ws.send(p); // contexte avant l'attaque du mot
          preroll = [];
          ws.send(buf.buffer);
          hangover = HANGOVER_FRAMES;
          silence = 0; // la parole reprend : on remet à zéro le compteur de fin de tour
          endTurnSent = false; // il y a désormais de la parole à finaliser
        } else {
          // Frame sous le seuil (silence). On streame encore un court tail (hangover) pour
          // donner au STT la queue du dernier mot, puis on ne garde qu'un contexte glissant.
          if (hangover > 0) {
            ws.send(buf.buffer);
            hangover--;
          } else {
            preroll.push(buf.buffer);
            if (preroll.length > PREROLL_FRAMES) preroll.shift();
          }
          // Fin de tour : seulement après un silence CONTINU assez long (pas la simple fin du
          // hangover). On demande alors au serveur de finaliser MAINTENANT (END_OF_AUDIO), sans
          // attendre son propre compteur de silence (qui n'irait qu'au garde-fou des 30 s).
          if (!endTurnSent) {
            silence++;
            if (silence >= END_TURN_SILENCE_FRAMES) {
              silence = 0;
              endTurnSent = true;
              if (ws.readyState === WebSocket.OPEN) {
                console.debug("[vad] → fin de tour (silence continu), end_turn");
                ws.send(JSON.stringify({ type: "end_turn" }));
              }
            }
          }
        }
      };
    } catch (err) {
      const nom = (err as { name?: string } | null)?.name;
      const detail =
        nom === "NotAllowedError" || nom === "SecurityError"
          ? "accès refusé — autorisez le micro pour ce site"
          : nom === "NotFoundError" || nom === "OverconstrainedError"
            ? "aucun micro détecté"
            : (nom ?? "erreur inconnue");
      handlers.onError?.(`Micro indisponible (${detail}). Le test continue sans audio.`);
    }
  }

  const cleanup = () => {
    if (duckTimer) clearTimeout(duckTimer);
    duckTimer = null;
    processor?.disconnect();
    stream?.getTracks().forEach((t) => t.stop());
    ctx?.close();
    playCtx?.close();
    playCtx = null;
  };

  return {
    endTurn: () => {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "end_turn" }));
    },
    sendText: (text: string) => {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "user_text", text }));
    },
    sendAudio: (pcm: Int16Array) => {
      if (ws.readyState === WebSocket.OPEN && pcm.length) ws.send(pcm.slice().buffer);
    },
    get serverVad() {
      return serverVad;
    },
    setMuted: (m: boolean) => {
      micMuted = m;
    },
    setDiscreet: (on: boolean) => {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "discreet", on }));
    },
    requestReplay: (champ: string) => {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "replay_request", champ }));
    },
    stop: () => {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "stop" }));
      cleanup();
      ws.close();
    },
  };
}

export function emptyState(fields: FieldDef[]): FormStateMap {
  const s: FormStateMap = {};
  for (const f of fields) s[f.name] = { valeur: null, confiance: "manquant" };
  return s;
}
