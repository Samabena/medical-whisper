// Helper navigateur pour le dialogue vocal temps réel (INT-5.3).
//
// ⚠️ Implémentation de RÉFÉRENCE alignée sur le protocole de messages prévu à l'EPIC 7
// (relais WebSocket full-duplex). À finaliser/valider quand l'endpoint /v1/live sera livré.

export interface FormState {
  [field: string]: { valeur: unknown; confiance: "confiant" | "incertain" | "manquant" };
}

export interface LiveSession {
  onFormState(cb: (state: FormState) => void): void;
  onAgentAudio(cb: (chunk: ArrayBuffer) => void): void;
  onFinal(cb: (form: Record<string, unknown>) => void): void;
  /** Réécoute (INNO-19.1) : PCM16 mono du passage d'où vient la valeur, ou null s'il n'est plus en mémoire. */
  onReplay(cb: (champ: string, pcm: Int16Array | null, sampleRate: number) => void): void;
  /** Demande la réécoute du passage d'où vient la valeur de champ. */
  requestReplay(champ: string): void;
  stop(): void;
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

/** Ouvre la session live : capture le micro, streame l'audio, reçoit form_state + voix. */
export async function startLiveSession(wsUrl: string, token: string): Promise<LiveSession> {
  const ws = new WebSocket(`${wsUrl}?token=${encodeURIComponent(token)}`);
  ws.binaryType = "arraybuffer";

  const formStateCbs: Array<(s: FormState) => void> = [];
  const audioCbs: Array<(c: ArrayBuffer) => void> = [];
  const finalCbs: Array<(f: Record<string, unknown>) => void> = [];
  const replayCbs: Array<(champ: string, pcm: Int16Array | null, rate: number) => void> = [];

  ws.onmessage = (ev) => {
    if (ev.data instanceof ArrayBuffer) {
      audioCbs.forEach((cb) => cb(ev.data));
      return;
    }
    const msg = JSON.parse(ev.data);
    if (msg.type === "form_state") formStateCbs.forEach((cb) => cb(msg.state));
    else if (msg.type === "final") finalCbs.forEach((cb) => cb(msg.form));
    else if (msg.type === "replay_audio") {
      let pcm: Int16Array | null = null;
      if (msg.available && msg.audio) {
        const bin = atob(msg.audio);
        const bytes = new Uint8Array(bin.length - (bin.length % 2));
        for (let i = 0; i < bytes.length; i++) bytes[i] = bin.charCodeAt(i);
        pcm = new Int16Array(bytes.buffer);
      }
      replayCbs.forEach((cb) => cb(msg.champ, pcm, msg.sample_rate ?? 16000));
    }
  };

  // Capture micro → trames PCM16 mono 16 kHz vers le serveur (taux attendu par le STT).
  // Beaucoup de navigateurs ignorent `sampleRate` et capturent au taux matériel (souvent
  // 48 kHz) : on lit le taux réel (ctx.sampleRate) et on rééchantillonne nous-mêmes,
  // comme la console (frontend/src/live/liveClient.ts).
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

  return {
    onFormState: (cb) => formStateCbs.push(cb),
    onAgentAudio: (cb) => audioCbs.push(cb),
    onFinal: (cb) => finalCbs.push(cb),
    onReplay: (cb) => replayCbs.push(cb),
    requestReplay: (champ) => {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "replay_request", champ }));
    },
    stop: () => {
      processor.disconnect();
      source.disconnect();
      stream.getTracks().forEach((t) => t.stop());
      ctx.close();
      ws.close();
    },
  };
}
