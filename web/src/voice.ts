// SPDX-License-Identifier: AGPL-3.0-only
// Spoken alerts. Once switched on, new breaking reports are read aloud with the device's own
// voice as soon as they arrive — nothing to tap. Browsers allow speech only after the page has
// been touched once, so after a reload the first tap anywhere re-arms it.

export interface Line {
  text: string;
  bcp47: string;
}
export type VoiceState = "off" | "ready" | "needs-tap" | "no-voice";

type Listener = (state: VoiceState) => void;

const supported = typeof window !== "undefined" && "speechSynthesis" in window;
let enabled = false;
let armed = false; // true once the browser has let us speak in this page
let state: VoiceState = "off";
let queue: Line[][] = [];
let speaking = false;
const listeners = new Set<Listener>();
let audioCtx: AudioContext | null = null;
let mute = false; // true when this browser turned out to have nothing that can speak

/** True once speech was tried and the browser has no speech engine at all (common on Linux desktops). */
export function engineMissing(): boolean {
  return !supported || mute;
}

function setState(next: VoiceState): void {
  if (next === state) return;
  state = next;
  listeners.forEach((fn) => fn(state));
}

export function voiceState(): VoiceState {
  return state;
}
export function onVoiceState(fn: Listener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
export function voiceSupported(): boolean {
  return supported;
}

function pickVoice(bcp47: string): SpeechSynthesisVoice | null | undefined {
  const voices = window.speechSynthesis.getVoices();
  if (voices.length === 0) return undefined; // list not loaded yet: let the browser choose by language
  const want = bcp47.toLowerCase();
  const prefix = want.slice(0, 2);
  return (
    voices.find((v) => v.lang.replace("_", "-").toLowerCase() === want) ??
    voices.find((v) => v.lang.toLowerCase().startsWith(prefix)) ??
    null
  );
}

/** False when the device certainly has no voice for the language. */
export function hasVoice(bcp47: string): boolean {
  return supported && pickVoice(bcp47) !== null;
}

/** Two soft tones before an announcement, so the ear is ready for it. */
function chime(): Promise<void> {
  return new Promise((resolve) => {
    try {
      const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!Ctx) return resolve();
      audioCtx ??= new Ctx();
      const ctx = audioCtx;
      if (ctx.state === "suspended") void ctx.resume();
      const start = ctx.currentTime + 0.02;
      [660, 880].forEach((freq, i) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.value = freq;
        const at = start + i * 0.16;
        gain.gain.setValueAtTime(0, at);
        gain.gain.linearRampToValueAtTime(0.16, at + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.001, at + 0.3);
        osc.connect(gain).connect(ctx.destination);
        osc.start(at);
        osc.stop(at + 0.32);
      });
      window.setTimeout(resolve, 480);
    } catch {
      resolve();
    }
  });
}

function sentences(text: string): string[] {
  // One sentence per utterance: some browsers cut a single long utterance short.
  return text.match(/[^.!?。！？؟]+[.!?。！？؟]*/g)?.map((s) => s.trim()).filter(Boolean) ?? [text];
}

function speakLine(line: Line): Promise<"done" | "blocked" | "no-voice"> {
  return new Promise((resolve) => {
    const voice = pickVoice(line.bcp47);
    if (voice === null) return resolve("no-voice");
    const parts = sentences(line.text);
    let settled = false;
    let started = false;
    const finish = (result: "done" | "blocked" | "no-voice") => {
      if (settled) return;
      settled = true;
      window.clearTimeout(guard);
      window.clearTimeout(probe);
      resolve(result);
    };
    // A browser that silently refuses to speak never fires an event; do not wait forever.
    const guard = window.setTimeout(() => finish("done"), 4000 + line.text.length * 140);
    // Nothing started and the browser lists no voice at all: it has no speech engine.
    const probe = window.setTimeout(() => {
      if (!started && window.speechSynthesis.getVoices().length === 0) {
        mute = true;
        window.speechSynthesis.cancel();
        finish("no-voice");
      }
    }, 2500);
    parts.forEach((part, index) => {
      const utterance = new SpeechSynthesisUtterance(part);
      utterance.lang = voice?.lang ?? line.bcp47;
      if (voice) utterance.voice = voice;
      utterance.onstart = () => {
        armed = true;
        started = true;
        mute = false;
      };
      utterance.onerror = (event) => {
        if (event.error === "not-allowed") return finish("blocked");
        if (event.error === "synthesis-unavailable" || event.error === "voice-unavailable" || event.error === "language-unavailable") {
          if (window.speechSynthesis.getVoices().length === 0) mute = true;
          return finish("no-voice");
        }
        finish("done");
      };
      if (index === parts.length - 1) utterance.onend = () => finish("done");
      window.speechSynthesis.speak(utterance);
    });
  });
}

async function pump(): Promise<void> {
  if (speaking || !enabled) return;
  speaking = true;
  try {
    while (enabled && queue.length > 0) {
      const item = queue[0];
      if (armed) await chime();
      let blocked = false;
      for (const line of item) {
        const result = await speakLine(line);
        if (result === "blocked") {
          blocked = true;
          break;
        }
        if (result === "no-voice") setState("no-voice");
        else setState("ready");
      }
      if (blocked) {
        armed = false;
        setState("needs-tap");
        return; // the item stays queued; the next tap on the page starts it again
      }
      queue.shift();
    }
  } finally {
    speaking = false;
  }
}

function onFirstTouch(): void {
  if (!enabled || armed) return;
  armed = true;
  if (state === "needs-tap") setState("ready");
  void pump();
}

/** Queue one announcement; the lines are spoken in order, each in its own language. */
export function announce(lines: Line[]): void {
  if (!enabled || !supported) return;
  queue.push(lines.filter((l) => l.text.trim()));
  if (queue.length > 6) queue = queue.slice(-6); // after a long absence only the latest matter
  void pump();
}

/** Switch spoken alerts on or off. Call `enable(true, …)` from a click so the browser allows speech. */
export function setVoice(on: boolean, fromClick: boolean): void {
  if (!supported) {
    setState("off");
    return;
  }
  enabled = on;
  if (!on) {
    queue = [];
    window.speechSynthesis.cancel();
    setState("off");
    return;
  }
  if (fromClick) armed = true;
  setState(armed ? "ready" : "needs-tap");
  window.addEventListener("pointerdown", onFirstTouch, { passive: true });
  window.addEventListener("keydown", onFirstTouch);
}

export function stopVoice(): void {
  queue = [];
  if (supported) window.speechSynthesis.cancel();
}

if (supported) {
  // Some browsers fill the voice list late; asking once makes them start.
  window.speechSynthesis.getVoices();
}
