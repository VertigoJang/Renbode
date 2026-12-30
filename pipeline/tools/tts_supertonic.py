#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Speech engine for Renbode: Supertonic 3, an open-weight model that runs on the processor.

Reads one JSON document from standard input,
    {"jobs": [{"lang": "ko", "text": "...", "out": "/path/file.mp3", "voice": "F1"}, ...]}
loads the model once and writes one sound file per job (MP3 or WAV, by the file name's ending).
Each file is written beside its place and then renamed, so a file that exists is whole.
A job that fails is skipped; the caller looks at which files exist. One line per job goes to
standard error (language, seconds of speech, seconds of work).

Run it with the Python that has the `supertonic` package (code: MIT). The model's weights are
under the BigScience OpenRAIL-M licence, which among other things requires saying that the
speech is machine-made. The model has no Chinese.

From the environment:
    SUPERTONIC_CACHE_DIR         where the model is kept (the package's own setting)
    RENBODE_TTS_VOICE            voice of a job that names none: M1..M5, F1..F5 (default F1)
    RENBODE_TTS_DOWNLOAD=1       fetch the model when it is not there (an installer sets this;
                                 the running service never downloads)
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

LANGUAGES = {"en", "ko", "ja", "ar", "bg", "cs", "da", "de", "el", "es", "et", "fi", "fr", "hi", "hr", "hu", "id", "it",
             "lt", "lv", "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv", "tr", "uk", "vi"}
VOICES = {f"{kind}{n}" for kind in "MF" for n in range(1, 6)}


def main() -> int:
    jobs = [job for job in json.load(sys.stdin).get("jobs", []) if job.get("lang") in LANGUAGES and str(job.get("text", "")).strip()]
    if not jobs:
        return 0
    os.environ.setdefault("SUPERTONIC_INTRA_OP_THREADS", "1")  # a small server: one core, no fan noise
    os.environ.setdefault("SUPERTONIC_INTER_OP_THREADS", "1")
    os.environ.setdefault("SUPERTONIC_LOG_LEVEL", "WARNING")
    import soundfile  # imported late: loading these is the slow part
    from supertonic import TTS

    started = time.monotonic()
    tts = TTS(auto_download=os.environ.get("RENBODE_TTS_DOWNLOAD") == "1")
    print(f"model ready in {time.monotonic() - started:.1f}s", file=sys.stderr)
    styles: dict[str, object] = {}
    failed = 0
    for job in jobs:
        began = time.monotonic()
        name = job.get("voice") or os.environ.get("RENBODE_TTS_VOICE", "F1")
        out = Path(job["out"])
        part = out.with_name(f"{out.stem}.part{out.suffix}")
        try:
            if name not in VOICES:
                raise ValueError(f"unknown voice {name!r}")
            if name not in styles:
                styles[name] = tts.get_voice_style(voice_name=name)
            wav, duration = tts.synthesize(job["text"], voice_style=styles[name], lang=job["lang"])
            out.parent.mkdir(parents=True, exist_ok=True)
            soundfile.write(str(part), wav.squeeze(), tts.sample_rate)
            os.chmod(part, 0o644)
            os.replace(part, out)
            length = float(duration.sum() if hasattr(duration, "sum") else duration)
            print(f"{name} {job['lang']} {length:.1f}s of speech in {time.monotonic() - began:.1f}s", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 (one bad sentence must not stop the others)
            failed += 1
            part.unlink(missing_ok=True)
            print(f"{name} {job['lang']} failed: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    return 1 if failed == len(jobs) else 0


if __name__ == "__main__":
    sys.exit(main())
