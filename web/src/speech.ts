// SPDX-License-Identifier: AGPL-3.0-only
// Briefing playback: the server's audio file when there is one, otherwise the device's own voice.

let audio: HTMLAudioElement | null = null;

export function stopSpeech(): void {
  if (audio) {
    audio.pause();
    audio = null;
  }
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
}

export function playFile(url: string, onEnd: () => void): void {
  stopSpeech();
  audio = new Audio(url);
  audio.onended = onEnd;
  audio.onerror = onEnd;
  void audio.play().catch(onEnd);
}

/** Returns false when the device has no voice for the language, so the UI can say so. */
export function speakWithDevice(text: string, bcp47: string, onEnd: () => void, onNoEngine?: () => void): boolean {
  if (!("speechSynthesis" in window)) return false;
  stopSpeech();
  const prefix = bcp47.slice(0, 2).toLowerCase();
  const voices = window.speechSynthesis.getVoices();
  const voice =
    voices.find((v) => v.lang.toLowerCase() === bcp47.toLowerCase()) ??
    voices.find((v) => v.lang.toLowerCase().startsWith(prefix));
  // Some browsers load the voice list late; with an empty list we still try with the language tag.
  if (voices.length > 0 && !voice) return false;
  // One sentence per utterance: some browsers stop a single long utterance part-way through.
  const sentences = text.match(/[^.!?。！？؟]+[.!?。！？؟]*/g)?.map((s) => s.trim()).filter(Boolean) ?? [text];
  let started = false;
  // A browser without any speech engine (common on Linux desktops) accepts the text and stays silent.
  window.setTimeout(() => {
    if (!started && window.speechSynthesis.getVoices().length === 0) {
      window.speechSynthesis.cancel();
      (onNoEngine ?? onEnd)();
    }
  }, 2500);
  sentences.forEach((sentence, index) => {
    const utterance = new SpeechSynthesisUtterance(sentence);
    utterance.lang = voice?.lang ?? bcp47;
    if (voice) utterance.voice = voice;
    utterance.onstart = () => {
      started = true;
    };
    if (index === sentences.length - 1) utterance.onend = onEnd;
    utterance.onerror = onEnd;
    window.speechSynthesis.speak(utterance);
  });
  return true;
}
