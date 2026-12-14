# Captures

Only **redacted** captures belong here (run `python scripts/redact_captures.py`).
Put raw captures in `docs/reference/captures/raw/` (git-ignored) and redact them
into this folder. CI runs `scripts/redact_captures.py --check docs/` and fails if
a secret is found.
