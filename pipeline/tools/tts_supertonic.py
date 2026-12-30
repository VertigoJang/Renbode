#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Speech engine for Renbode: Supertonic 3, an open-weight model that runs on the processor.

Reads one JSON document from standard input:
    {"jobs": [{"lang": "ko", "text": "...", "out": "/path/file.wav"}, ...]}
loads the model once and writes one WAV file per job. A job that fails is skipped; the caller
looks at which files exist. Prints one line per job on standard error (language, seconds of
audio, seconds of work).

Needs the `supertonic` package (code: MIT) and its model (weights: BigScience OpenRAIL-M, which
among other things requires saying that the speech is machine-made). The model has no Chinese.

Settings from the environment:
    RENBODE_TTS_VOICE   one of M1..M5, F1..F5 (default F1)
"""
from __future__ import annotations

import inspect
import json
import os
import sys
import time

LANGUAGES = {"en", "ko", "ja", "ar", "bg", "cs", "da", "de", "el", "es", "et", "fi", "fr", "hi", "hr", "hu", "id", "it",
             "lt", "lv", "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv", "tr", "uk", "vi"}


def main() -> int:
    jobs = [job for job in json.load(sys.stdin).get("jobs", []) if job.get("lang") in LANGUAGES and str(job.get("text", "")).strip()]
    if not jobs:
        return 0
    from supertonic import TTS  # imported late: loading it is the slow part

    started = time.monotonic()
    tts = TTS(auto_download=True)
    style = tts.get_voice_style(voice_name=os.environ.get("RENBODE_TTS_VOICE", "F1"))
    accepted = set(inspect.signature(tts.synthesize).parameters)
    print(f"model ready in {time.monotonic() - started:.1f}s", file=sys.stderr)
    failed = 0
    for job in jobs:
        began = time.monotonic()
        try:
            options = {"voice_style": style, "lang": job["lang"]}
            if "verbose" in accepted:
                options["verbose"] = False
            wav, duration = tts.synthesize(job["text"], **options)
            tts.save_audio(wav, job["out"])
            length = float(duration[0] if hasattr(duration, "__len__") else duration)
            print(f"{job['lang']} {length:.1f}s of speech in {time.monotonic() - began:.1f}s", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 (one bad sentence must not stop the others)
            failed += 1
            print(f"{job['lang']} failed: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    return 1 if failed == len(jobs) else 0


if __name__ == "__main__":
    sys.exit(main())
