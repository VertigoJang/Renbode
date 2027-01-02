// SPDX-License-Identifier: AGPL-3.0-only
// Spoken alerts. Once switched on, new breaking reports are read aloud as soon as they arrive —
// nothing to tap. An announcement is a sound file the server made, when there is one, and
// otherwise the device's own voice. Browsers allow sound only after the page has been touched
// once, so after a reload the first tap anywhere re-arms it.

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
/** What an announcement did: the server's file was played, the device's voice read it, the
 *  file could not be played and nothing else could speak, or there was nothing to speak with. */
export type Outcome = "file" | "device" | "failed" | "silent";
interface Item {
  lines: Line[];
  audio?: string; // address of a sound file that says the same as the lines
  done?: (outcome: Outcome) => void;
}

/** One attempt to make a sound, kept so that "I heard nothing" can be looked up: when, what for,
 *  which file (or "device"), and how it went. */
export interface SoundEvent {
  at: number;
  kind: string;
  file: string;
  result: string;
}
const events: SoundEvent[] = [];
const logListeners = new Set<() => void>();
function record(kind: string, file: string, result: string): SoundEvent {
  const event = { at: Date.now(), kind, file, result };
  events.push(event);
  if (events.length > 8) events.shift();
  logListeners.forEach((fn) => fn());
  return event;
}
function settle(event: SoundEvent, result: string): void {
  event.result = result;
  logListeners.forEach((fn) => fn());
}
export function soundLog(): SoundEvent[] {
  return events.map((event) => ({ ...event }));
}
export function onSoundLog(fn: () => void): () => void {
  logListeners.add(fn);
  return () => logListeners.delete(fn);
}
/** "audio/test/0123abcd.f1.ko.mp3" -> "test f1.ko.mp3" */
function shortName(url: string): string {
  const parts = url.split("/");
  const name = parts[parts.length - 1] ?? url;
  return `${parts[parts.length - 2] ?? ""} ${name.split(".").slice(1).join(".") || name}`.trim();
}
let queue: Item[] = [];
let stopPlaying: (() => void) | null = null;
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
  // A point between two digits (18.0 percent) is part of a number, not the end of a sentence.
  return text.match(/(?:[^.!?。！？؟]|\.(?=\d))+[.!?。！？؟]*/g)?.map((s) => s.trim()).filter(Boolean) ?? [text];
}

function speakLine(line: Line): Promise<"done" | "blocked" | "no-voice" | "unheard"> {
  return new Promise((resolve) => {
    const voice = pickVoice(line.bcp47);
    if (voice === null) return resolve("no-voice");
    const parts = sentences(line.text);
    let settled = false;
    let started = false;
    const finish = (result: "done" | "blocked" | "no-voice" | "unheard") => {
      if (settled) return;
      settled = true;
      window.clearTimeout(guard);
      window.clearTimeout(probe);
      resolve(result);
    };
    // A browser that silently refuses to speak never fires an event; do not wait forever.
    const guard = window.setTimeout(() => finish(started ? "done" : "unheard"), 4000 + line.text.length * 140);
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

/** Plays a sound file the server made. "failed" lets the caller fall back to the device voice. */
function playFile(url: string, kind = "alert"): Promise<"done" | "blocked" | "failed"> {
  return new Promise((resolve) => {
    let settled = false;
    const event = record(kind, shortName(url), "…");
    const began = Date.now();
    const finish = (result: "done" | "blocked" | "failed", how: string) => {
      if (settled) return;
      settled = true;
      window.clearTimeout(guard);
      if (stopPlaying === stop) stopPlaying = null;
      settle(event, how);
      resolve(result);
    };
    // Never wait on one file for long: 20 s to start, then its own length and a little more.
    let guard = window.setTimeout(() => finish("failed", "✗ no start in 20 s"), 20000);
    let sound: HTMLAudioElement | null = null;
    const stop = () => {
      sound?.pause();
      finish("done", "■ stopped");
    };
    try {
      sound = new Audio(url);
      const player = sound;
      stopPlaying = stop;
      player.onloadedmetadata = () => {
        if (settled || !Number.isFinite(player.duration)) return;
        window.clearTimeout(guard);
        guard = window.setTimeout(() => {
          player.pause();
          finish("failed", `✗ no end after ${Math.round(player.duration + 8)} s`);
        }, (player.duration + 8) * 1000);
      };
      player.onended = () => finish("done", `✓ ${((Date.now() - began) / 1000).toFixed(1)} s`);
      player.onerror = () => finish("failed", `✗ MediaError ${player.error?.code ?? "?"}`);
      player.play().then(
        () => {
          armed = true;
          if (!settled) settle(event, "▶");
        },
        (err: unknown) => {
          const name = err instanceof DOMException ? err.name : "Error";
          finish(name === "NotAllowedError" ? "blocked" : "failed", `✗ ${name}`);
        },
      );
    } catch (err) {
      finish("failed", `✗ ${err instanceof Error ? err.name : "Error"}`);
    }
  });
}

let reading: { stop: () => void } | null = null;

/** Stops the briefing or report that is being read, if any. */
export function stopListening(): void {
  reading?.stop();
}

/** Plays a reading the listener asked for by a press (the briefing, a report). One at a time;
 *  an alert or a test stops it, because breaking news comes first. */
export function listenTo(url: string, kind: string, done: (result: "ended" | "stopped" | "failed") => void): void {
  stopListening();
  const event = record(kind, shortName(url), "…");
  const began = Date.now();
  let settled = false;
  const audio = new Audio(url);
  const finish = (result: "ended" | "stopped" | "failed", how: string) => {
    if (settled) return;
    settled = true;
    if (reading === mine) reading = null;
    settle(event, how);
    done(result);
  };
  const mine = {
    stop: () => {
      audio.pause();
      finish("stopped", "■ stopped");
    },
  };
  reading = mine;
  audio.onended = () => finish("ended", `✓ ${((Date.now() - began) / 1000).toFixed(1)} s`);
  audio.onerror = () => finish("failed", `✗ MediaError ${audio.error?.code ?? "?"}`);
  audio.play().then(
    () => {
      armed = true;
      if (!settled) settle(event, "▶");
    },
    (err: unknown) => finish("failed", `✗ ${err instanceof DOMException ? err.name : "Error"}`),
  );
}

async function pump(): Promise<void> {
  if (speaking || !enabled) return;
  speaking = true;
  try {
    while (enabled && queue.length > 0) {
      const item = queue[0];
      stopListening();
      if (armed) await chime();
      if (queue[0] !== item) continue; // a test took over meanwhile
      let blocked = false;
      let spoken = false;
      if (item.audio) {
        const result = await playFile(item.audio);
        if (result === "blocked") blocked = true;
        else if (result === "done") {
          spoken = true;
          setState("ready");
        }
      }
      let outcome: Outcome = spoken ? "file" : item.audio ? "failed" : "silent";
      if (!blocked && !spoken) {
        if (!supported) setState("no-voice");
        for (const line of supported ? item.lines : []) {
          if (queue[0] !== item) break;
          const result = await speakLine(line);
          if (result === "blocked") {
            blocked = true;
            break;
          }
          if (result === "no-voice" || result === "unheard") setState("no-voice");
          else {
            setState("ready");
            outcome = "device";
          }
        }
        if (!blocked && item.lines.length > 0) record("alert", "device", outcome === "device" ? "✓ device voice" : "✗ no device voice");
      }
      if (queue[0] !== item) continue;
      if (blocked) {
        armed = false;
        setState("needs-tap");
        return; // the item stays queued; the next tap on the page starts it again
      }
      queue.shift();
      item.done?.(outcome);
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

/** Queue one announcement: the server's sound file when given, else the lines in the device's
 *  voice, in order, each in its own language. */
export function announce(lines: Line[], audio?: string, done?: (outcome: Outcome) => void): void {
  if (!enabled) return;
  queue.push({ lines: lines.filter((l) => l.text.trim()), audio, done });
  if (queue.length > 6) queue = queue.slice(-6); // after a long absence only the latest matter
  void pump();
}

/** A test, started by a press: it plays at once and by itself, whatever was waiting or playing
 *  before, and works whether spoken alerts are switched on or not. */
export function playNow(lines: Line[], audio: string | undefined, done: (outcome: Outcome) => void): void {
  queue = [];
  stopPlaying?.();
  stopListening();
  if (supported) window.speechSynthesis.cancel();
  armed = true;
  if (enabled && state === "needs-tap") setState("ready");
  void (async () => {
    if (audio && (await playFile(audio, "test")) === "done") return done("file"); // play() runs inside the press itself
    let spoke = false;
    for (const line of supported ? lines.filter((l) => l.text.trim()) : []) {
      if ((await speakLine(line)) === "done") spoke = true;
    }
    record("test", "device", spoke ? "✓ device voice" : "✗ no device voice");
    done(spoke ? "device" : audio ? "failed" : "silent");
  })();
}

/** Switch spoken alerts on or off. Call `enable(true, …)` from a click so the browser allows speech. */
export function setVoice(on: boolean, fromClick: boolean): void {
  enabled = on;
  if (!on) {
    stopVoice();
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
  stopPlaying?.();
}

if (supported) {
  // Some browsers fill the voice list late; asking once makes them start.
  window.speechSynthesis.getVoices();
}
