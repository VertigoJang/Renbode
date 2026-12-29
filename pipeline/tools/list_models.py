# SPDX-License-Identifier: AGPL-3.0-only
"""Print the model IDs the configured key can use, to check the names in the settings.

Reads RENBODE_LLM_BASE_URL and RENBODE_LLM_API_KEY. Prints IDs only, never the key.
"""
import json
import os
import sys
import urllib.error
import urllib.request

base = os.environ.get("RENBODE_LLM_BASE_URL", "").rstrip("/")
key = os.environ.get("RENBODE_LLM_API_KEY", "")
if not base or not key:
    print("no AI settings: skipped")
    sys.exit(0)
request = urllib.request.Request(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
try:
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.load(response)
except (urllib.error.URLError, ValueError, TimeoutError) as exc:
    print("could not list models:", type(exc).__name__, getattr(exc, "code", ""))
    sys.exit(0)
ids = sorted(str(m.get("id", "")).removeprefix("models/") for m in payload.get("data", []))
print(f"{len(ids)} models")
for name in ids:
    print(" ", name)
for label in ("CLASSIFY", "BRIEFING", "TRANSLATE"):
    wanted = os.environ.get(f"RENBODE_LLM_MODEL_{label}", "")
    if wanted:
        print(f"{label}: {wanted} -> {'listed' if wanted in ids else 'NOT LISTED'}")
