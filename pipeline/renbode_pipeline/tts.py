# SPDX-License-Identifier: AGPL-3.0-only
"""Turn briefing text into audio files with whatever local speech engine is configured.

data/tts.json maps a language code to a command. The text is sent on standard input and the
command must write a WAV file to {out}. Languages without a command get no file, and the app
falls back to the voice built into the listener's device.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


def load_engines(path: Path) -> dict[str, list[str]]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {code: cmd for code, cmd in data.get("engines", {}).items() if isinstance(cmd, list) and cmd}


def synthesize(engines: dict[str, list[str]], lang: str, text: str, out_dir: Path, stem: str) -> str | None:
    """Returns the file name written under out_dir, or None when this language has no engine."""
    command = engines.get(lang)
    if not command or shutil.which(command[0]) is None:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    wav = out_dir / f"{stem}.{lang}.wav"
    try:
        subprocess.run(
            [part.replace("{out}", str(wav)) for part in command],
            input=text.encode("utf-8"),
            check=True,
            timeout=600,
            capture_output=True,
        )
    except (subprocess.SubprocessError, OSError):
        wav.unlink(missing_ok=True)
        return None
    if not wav.exists() or wav.stat().st_size < 1000:
        wav.unlink(missing_ok=True)
        return None
    if shutil.which("ffmpeg"):
        mp3 = wav.with_suffix(".mp3")
        done = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-ac", "1", "-b:a", "48k", str(mp3)],
            capture_output=True, check=False, timeout=300,
        )
        if done.returncode == 0 and mp3.exists():
            wav.unlink(missing_ok=True)
            return mp3.name
    return wav.name


def prune(out_dir: Path, keep_stem: str) -> None:
    """Old briefings' audio is deleted so the disk does not fill up."""
    if not out_dir.exists():
        return
    for file in out_dir.iterdir():
        if file.is_file() and not file.name.startswith(keep_stem + "."):
            file.unlink()
