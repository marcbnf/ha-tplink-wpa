# Contributing

Thanks for helping! The most useful contribution is **support for a new model**, or
**confirming** a feature marked *to be confirmed*. Neither needs Python.

## Never share secrets

Captures of the web interface contain your **password** (scrambled, but recoverable from
the login exchange), **session tokens**, your **Wi-Fi key** (`cPskSecret`), the **WPS PIN**
(`cUsrPIN`) and MAC addresses. Always run them through `scripts/redact_captures.py` and
**re-read the result** before posting it anywhere.

## Add a model

### 1. Capture what the web interface does

1. Open the device's web interface in a desktop browser, open the developer tools
   (**Network** tab) and tick **Preserve log**.
2. Log in, then do **one thing at a time**: open the status page, turn the 2.4 GHz Wi-Fi off
   and on, toggle the LEDs, open the powerline page, the client list...
   Note the time of each action.
3. Export the requests: **Export HAR** (or *Save all as HAR*). Save the file in
   `docs/reference/captures/raw/` (ignored by git) or anywhere private.

What to look for, in `POST /?code=...` requests:

| Request | Meaning |
|---|---|
| `code=7` | login: **never share it** (the redaction script empties it) |
| `code=2`, body `33\|2,1,0#...` | read of blocks; the answer lists `id <block>` then `<field> <value>` lines |
| `code=1`, body `id <block>` + fields | write: compare with the previous read to see which fields changed |
| `code=13`, `code=121`... | other reads (connected devices, powerline information) |

### 2. Redact

```sh
python scripts/redact_captures.py docs/reference/captures/raw/my-capture.har -o docs/reference/captures/
python scripts/redact_captures.py --check docs/reference/captures/
```

Then open the redacted file and search for your Wi-Fi key, your password and your
SSID: no tool catches everything.

You can also explore the device from the command line. It only reads, and its
output is already masked:

```sh
cd custom_components/tplink_plc
TPLINK_PASSWORD=... python -m tddp --host 192.168.0.100 read "32|2,0,0" "33|2,1,0"
TPLINK_PASSWORD=... python -m tddp --host 192.168.0.100 code 13
```

### 3. Write the profile

Copy `custom_components/tplink_plc/profiles/_template.json` to `<model>.json`
(lowercase, e.g. `tl-wpa8631.json`) and fill in what you found:

- `status`: `captured` for what you saw in a capture, `verified` once tested with the
  integration, `unconfirmed` for a guess;
- `null` for what you don't know: the feature is simply not created;
- `set_if_present`: other fields the web interface changes at the same time (for
  example `bSecCheck` when turning Wi-Fi off and on);
- `comment`: free text, say where the information comes from.

Profiles cannot name secret fields, nor use codes other than the read-only codes 2, 13
and 121. A new read-only code needs a code review: open an issue.

Check it:

```sh
cd custom_components/tplink_plc && python -m tddp profiles
```

### 4. Share it

Open a pull request with the profile (and the redacted capture if you like), or open an
**Add my model** issue and paste the redacted information.

## Development

```sh
python3.14 -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
.venv/bin/ruff check custom_components scripts tests && .venv/bin/ruff format custom_components scripts tests
.venv/bin/mypy
```

- The client in `custom_components/tplink_plc/tddp/` must not import Home Assistant (a
  test checks it). Test it against the fake device in `tests/client/fake_device.py`.
- Never log a password, token, Wi-Fi key or PIN. Never add code 0 (shell) or 5 (factory
  reset), and never write a field the user did not ask to change.
- Small commits with clear messages; one topic per pull request.

## Releasing (maintainers)

1. Set `version` in `custom_components/tplink_plc/manifest.json` (e.g. `0.2.0`) and commit.
2. Tag that commit with the same version, without `v`, and push the tag:
   ```sh
   git tag 0.2.0 && git push origin main 0.2.0
   ```
3. The *Release* workflow checks that tag and manifest match, then creates the GitHub
   release with generated notes and `tplink_plc.zip` attached. The Marketplace then shows
   `0.2.0` instead of a commit hash.
