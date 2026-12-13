// UI-20.5 — Démo sans micro : un enregistrement (WAV, MP3…) est décodé, ramené en PCM16 mono
// 16 kHz puis envoyé en temps réel dans la session, exactement comme le ferait le micro.
import type { LiveSession } from "../live/liveClient";

const RATE = 16000;
const CHUNK = RATE / 10; // 100 ms par envoi

export async function decodeTo16k(file: File): Promise<Int16Array> {
  const data = await file.arrayBuffer();
  const ctx = new AudioContext();
  try {
    const decoded = await ctx.decodeAudioData(data);
    const offline = new OfflineAudioContext(1, Math.ceil(decoded.duration * RATE), RATE);
    const src = offline.createBufferSource();
    src.buffer = decoded;
    src.connect(offline.destination);
    src.start();
    const rendered = await offline.startRendering();
    const f32 = rendered.getChannelData(0);
    const pcm = new Int16Array(f32.length);
    for (let i = 0; i < f32.length; i++) pcm[i] = Math.max(-1, Math.min(1, f32[i])) * 0x7fff;
    return pcm;
  } finally {
    void ctx.close();
  }
}

/** Envoie l'audio au rythme réel, puis un silence de fin (VAD serveur) ou un end_turn.
 *  Résout à la fin ; `isCancelled` permet d'arrêter en route. */
export async function streamPcm(
  pcm: Int16Array,
  session: LiveSession,
  onProgress: (fraction: number) => void,
  isCancelled: () => boolean
): Promise<void> {
  const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
  for (let i = 0; i < pcm.length; i += CHUNK) {
    if (isCancelled()) return;
    session.sendAudio(pcm.subarray(i, i + CHUNK));
    onProgress(Math.min(1, (i + CHUNK) / pcm.length));
    await wait(100);
  }
  if (session.serverVad) {
    // Silero ferme la phrase sur un silence : on lui en donne 2 s.
    const silence = new Int16Array(CHUNK);
    for (let k = 0; k < 20 && !isCancelled(); k++) {
      session.sendAudio(silence);
      await wait(100);
    }
  } else {
    session.endTurn();
  }
}
