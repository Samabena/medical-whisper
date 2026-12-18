// SDK navigateur : dialogue vocal temps réel avec Djeli.
//
// Micro, messages du serveur et lecture de la voix. Guide complet : page /docs de votre instance.

export interface FormState {
  [field: string]: { valeur: unknown; confiance: "confiant" | "incertain" | "manquant" };
}

export interface Correction {
  champ: string;
  ancienne: unknown;
  nouvelle: unknown;
  type: string;
  raison: string;
}

/** Incohérence possible : à montrer au médecin, ne modifie jamais une valeur. */
export interface CoherenceAlert {
  code: string;
  champs: string[];
  message: string;
  severite: "critique" | "attention";
  statut: "a_verifier" | "confirmee" | "corrigee";
  reference: "brouillon" | "validee";
}

/** `termine` : validé à la voix. `non_valide` : complet mais jamais validé, à faire relire. */
export type FinalStatus = "termine" | "non_valide" | "incomplet";

/** Messages JSON du serveur, par `type`. */
export interface ServerMessages {
  session_config: { server_vad: boolean };
  transcript: { speaker: string; text: string; final: boolean };
  form_state: { state: FormState };
  field_source: { champs: Record<string, { phrase: string; t: number | null; tour: number }> };
  agent_question: { champ: string | null; kind: string; text: string };
  spelling: { champ: string; etat: "debut" | "relecture" | "confirme" | "abandon"; mot?: string };
  interrupted: object;
  discreet: { on: boolean; reason: string };
  coherence_alerts: { alerts: CoherenceAlert[] };
  awaiting_confirmation: { recap: string; corrections: Correction[]; alerts: CoherenceAlert[] };
  replay_audio: { champ: string; available: boolean; sample_rate: number; audio: string | null };
  metrics: Record<string, number | null>;
  backchannel: { text: string };
  error: { message: string; code?: string };
  final: { statut: FinalStatus; form: FormState; corrections: Correction[]; alerts: CoherenceAlert[] };
}

export interface LiveSession {
  /** S'abonne à un message du serveur par son `type`. Les méthodes `onXxx` sont des raccourcis. */
  on<K extends keyof ServerMessages>(type: K, cb: (msg: ServerMessages[K]) => void): void;
  onFormState(cb: (state: FormState) => void): void;
  /** Voix de l'agent : PCM16 mono 22 050 Hz, à donner à `createAgentPlayer().play`. */
  onAgentAudio(cb: (chunk: ArrayBuffer) => void): void;
  /** Le médecin a repris la parole : videz tout de suite la file de lecture (`player.flush()`). */
  onInterrupted(cb: () => void): void;
  /** Formulaire complet : l'agent lit le récapitulatif et attend la validation à la voix. */
  onAwaitingConfirmation(cb: (recap: string, alerts: CoherenceAlert[], corrections: Correction[]) => void): void;
  /** Erreur du serveur. `code` vaut `llm_unavailable` si le modèle ne répond plus. */
  onError(cb: (message: string, code?: string) => void): void;
  /** Fin de session. Vérifiez `result.statut` : seul `termine` indique une validation à la voix. */
  onFinal(cb: (form: FormState, result: ServerMessages["final"]) => void): void;
  /** Connexion fermée, par vous, le serveur ou le réseau. Sans `onFinal` avant, aucun `final` n'est arrivé. */
  onClose(cb: (info: { code: number; reason: string }) => void): void;
  /** Réécoute (INNO-19.1) : PCM16 mono du passage d'où vient la valeur, ou null s'il n'est plus en mémoire. */
  onReplay(cb: (champ: string, pcm: Int16Array | null, sampleRate: number) => void): void;
  /** Texte d'un tour. `final` = false pour un partiel ; en mode VAD serveur (Omni), le texte
   *  de l'utilisateur arrive seulement en final, phrase par phrase : ne comptez pas sur les partiels. */
  onTranscript(cb: (speaker: string, text: string, final: boolean) => void): void;
  /** Mode d'écoute annoncé à l'ouverture (`session_config`). Avec `serverVad`, ne filtrez pas
   *  le silence et n'envoyez pas `endTurn()` sur un minuteur : le serveur détecte les pauses. */
  onSessionConfig(cb: (cfg: { serverVad: boolean }) => void): void;
  /** Fin de tour manuelle (bouton « j'ai fini »). Inutile en mode VAD serveur. */
  endTurn(): void;
  /** Phrase tapée au lieu d'être dite. */
  sendText(text: string): void;
  /** Mode discret : l'agent se tait pendant que le médecin parle au patient. */
  setDiscreet(on: boolean): void;
  /** Demande la réécoute du passage d'où vient la valeur de champ. */
  requestReplay(champ: string): void;
  /** Termine la session et libère le micro. Un éventuel `onFinal` arrive encore avant `onClose`. */
  stop(): void;
}

export interface LiveOptions {
  /** false : session sans micro (phrases tapées avec `sendText`). Défaut : true. */
  microphone?: boolean;
}

/** Taux de la voix de l'agent : PCM16 mono 22 050 Hz. */
export const AGENT_SAMPLE_RATE = 22_050;

export interface AgentPlayer {
  /** Met un morceau de voix à la suite des précédents. */
  play(chunk: ArrayBuffer): void;
  /** Coupe la voix et vide la file : à appeler sur `onInterrupted`. */
  flush(): void;
  close(): void;
}

/** Lecteur de la voix de l'agent. À créer depuis un clic, sinon le navigateur bloque le son. */
export function createAgentPlayer(sampleRate = AGENT_SAMPLE_RATE): AgentPlayer {
  const ctx = new AudioContext();
  let queue: AudioBufferSourceNode[] = [];
  let next = 0;
  return {
    play(chunk) {
      const pcm = new Int16Array(chunk, 0, chunk.byteLength >> 1);
      if (!pcm.length || ctx.state === "closed") return;
      if (ctx.state === "suspended") void ctx.resume();
      const buf = ctx.createBuffer(1, pcm.length, sampleRate);
      const ch = buf.getChannelData(0);
      for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(ctx.destination);
      next = Math.max(ctx.currentTime, next);
      src.start(next);
      next += buf.duration;
      queue.push(src);
      src.onended = () => {
        queue = queue.filter((s) => s !== src);
      };
    },
    flush() {
      queue.forEach((s) => s.stop());
      queue = [];
      next = 0;
    },
    close() {
      if (ctx.state !== "closed") void ctx.close();
    },
  };
}

/** Taux de l'audio envoyé au serveur : PCM16 mono 16 kHz (AUDIO_INPUT_RATE côté serveur). */
export const SERVER_SAMPLE_RATE = 16_000;

/**
 * Rééchantillonneur en flux (interpolation linéaire) : Float32 au taux `inRate` → PCM16 à
 * `outRate`. Garde la queue du bloc et la position fractionnaire d'un appel à l'autre, pour
 * que les blocs successifs se raccordent sans trou ni clic.
 */
export function createResampler(inRate: number, outRate: number): (block: Float32Array) => Int16Array {
  const step = inRate / outRate;
  let carry = new Float32Array(0);
  let readPos = 0;
  return (block) => {
    const data = new Float32Array(carry.length + block.length);
    data.set(carry, 0);
    data.set(block, carry.length);
    const out: number[] = [];
    let i = readPos;
    for (; i + 1 < data.length; i += step) {
      const i0 = i | 0;
      const f = i - i0;
      out.push(data[i0] * (1 - f) + data[i0 + 1] * f);
    }
    // Quand on descend en fréquence (step > 1), i peut dépasser la fin du bloc : on garde au
    // moins le dernier échantillon et on reporte l'avance dans readPos, sans perdre d'échantillon.
    const keep = Math.max(0, Math.min(i | 0, data.length - 1));
    carry = data.slice(keep);
    readPos = i - keep;
    const buf = new Int16Array(out.length);
    for (let k = 0; k < out.length; k++) buf[k] = Math.max(-1, Math.min(1, out[k])) * 0x7fff;
    return buf;
  };
}

/** Délai laissé au serveur pour envoyer `final` après `stop()`. */
const STOP_TIMEOUT_MS = 3_000;

/**
 * Ouvre la session live : capture le micro, envoie le son, reçoit les messages et la voix.
 *
 * Abonnez-vous juste après le `await`, sans autre `await` entre les deux : ce qui est arrivé
 * pendant la demande de micro vous est alors remis dans l'ordre.
 *
 * Rejette si la connexion est refusée (jeton expiré ou déjà utilisé, origine non autorisée) ou
 * si le micro est refusé ; dans ce cas, rien ne reste ouvert. Le jeton ne sert qu'une fois :
 * pour réessayer, créez une nouvelle session.
 */
export async function startLiveSession(
  wsUrl: string,
  token: string,
  options: LiveOptions = {},
): Promise<LiveSession> {
  const ws = new WebSocket(`${wsUrl}?token=${encodeURIComponent(token)}`);
  ws.binaryType = "arraybuffer";

  const subs: { [type: string]: Array<(msg: any) => void> | undefined } = {};
  const audioCbs: Array<(c: ArrayBuffer) => void> = [];
  const closeCbs: Array<(info: { code: number; reason: string }) => void> = [];
  let config: ServerMessages["session_config"] | null = null;

  // Reçu avant que l'appelant ait pu s'abonner : gardé, puis remis dans l'ordre.
  let pending: Array<() => void> | null = [];
  const deliver = (fn: () => void) => {
    if (pending) pending.push(fn);
    else fn();
  };

  let releaseMic = () => {};
  let stopTimer: ReturnType<typeof setTimeout> | undefined;

  ws.onmessage = (ev) => {
    if (ev.data instanceof ArrayBuffer) {
      deliver(() => audioCbs.forEach((cb) => cb(ev.data)));
      return;
    }
    const msg = JSON.parse(ev.data);
    deliver(() => {
      if (msg.type === "session_config") config = msg;
      subs[msg.type]?.forEach((cb) => cb(msg));
    });
  };

  const opened = new Promise<void>((resolve, reject) => {
    ws.onopen = () => resolve();
    ws.onclose = (ev) => {
      clearTimeout(stopTimer);
      releaseMic();
      // Sans effet si la connexion s'était ouverte.
      reject(new Error("Connexion Djeli refusée : jeton expiré ou déjà utilisé, origine non autorisée, ou serveur injoignable."));
      deliver(() => closeCbs.forEach((cb) => cb({ code: ev.code, reason: ev.reason })));
    };
  });

  try {
    // Promise.all : un refus de connexion rejette tout de suite, sans attendre la réponse au micro.
    const mic = options.microphone === false ? null : openMicrophone(ws);
    void mic?.then((release) => {
      // Micro accordé après la fermeture : on ne le laisse pas allumé.
      if (ws.readyState >= WebSocket.CLOSING) release();
      else releaseMic = release;
    }, () => {});
    await Promise.all([opened, mic]);
  } catch (err) {
    releaseMic();
    ws.close();
    throw err;
  }

  // Après la reprise de l'appelant, donc après ses abonnements.
  setTimeout(() => {
    const queue = pending ?? [];
    pending = null;
    queue.forEach((fn) => fn());
  }, 0);

  const send = (msg: object) => {
    if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
  };
  const on: LiveSession["on"] = (type, cb) => {
    (subs[type] ??= []).push(cb);
  };

  return {
    on,
    onFormState: (cb) => on("form_state", (m) => cb(m.state)),
    onAgentAudio: (cb) => void audioCbs.push(cb),
    onInterrupted: (cb) => on("interrupted", () => cb()),
    onAwaitingConfirmation: (cb) =>
      on("awaiting_confirmation", (m) => cb(m.recap, m.alerts ?? [], m.corrections ?? [])),
    onError: (cb) => on("error", (m) => cb(m.message, m.code)),
    onFinal: (cb) => on("final", (m) => cb(m.form, m)),
    onClose: (cb) => void closeCbs.push(cb),
    onReplay: (cb) =>
      on("replay_audio", (m) => {
        let pcm: Int16Array | null = null;
        if (m.available && m.audio) {
          const bin = atob(m.audio);
          const bytes = new Uint8Array(bin.length - (bin.length % 2));
          for (let i = 0; i < bytes.length; i++) bytes[i] = bin.charCodeAt(i);
          pcm = new Int16Array(bytes.buffer);
        }
        cb(m.champ, pcm, m.sample_rate ?? SERVER_SAMPLE_RATE);
      }),
    onTranscript: (cb) => on("transcript", (m) => cb(m.speaker, m.text, m.final !== false)),
    onSessionConfig: (cb) => {
      on("session_config", (m) => cb({ serverVad: !!m.server_vad }));
      if (config) cb({ serverVad: !!config.server_vad }); // abonnement tardif
    },
    endTurn: () => send({ type: "end_turn" }),
    sendText: (text) => send({ type: "user_text", text }),
    setDiscreet: (discreet) => send({ type: "discreet", on: discreet }),
    requestReplay: (champ) => send({ type: "replay_request", champ }),
    stop: () => {
      releaseMic();
      send({ type: "stop" });
      // Le serveur envoie `final` s'il y a lieu, puis ferme ; sinon on ferme nous-mêmes.
      stopTimer ??= setTimeout(() => ws.close(), STOP_TIMEOUT_MS);
    },
  };
}

/** Micro → trames PCM16 mono 16 kHz vers le serveur. Rend la fonction qui libère le micro. */
async function openMicrophone(ws: WebSocket): Promise<() => void> {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("Micro indisponible : la page doit être servie en HTTPS (ou sur localhost).");
  }
  // Beaucoup de navigateurs ignorent `sampleRate` et capturent au taux matériel (souvent
  // 48 kHz) : on lit le taux réel (ctx.sampleRate) et on rééchantillonne nous-mêmes.
  // Le flux part EN CONTINU, silences compris : c'est ce qu'attend le VAD serveur (Omni).
  // echoCancellation est indispensable : sans casque, la voix de l'agent captée par le micro
  // serait prise pour une reprise de parole et couperait l'agent (barge-in).
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const ctx = new AudioContext();
  const source = ctx.createMediaStreamSource(stream);
  const processor = ctx.createScriptProcessor(4096, 1, 1);
  source.connect(processor);
  processor.connect(ctx.destination);
  const resample = createResampler(ctx.sampleRate, SERVER_SAMPLE_RATE);
  processor.onaudioprocess = (e) => {
    if (ws.readyState !== WebSocket.OPEN) return;
    const buf = resample(e.inputBuffer.getChannelData(0));
    if (buf.length) ws.send(buf.buffer);
  };
  return () => {
    processor.disconnect();
    source.disconnect();
    stream.getTracks().forEach((t) => t.stop());
    if (ctx.state !== "closed") void ctx.close();
  };
}
