# TP-Link Powerline (unofficial) for Home Assistant

[Français](README.fr.md)

Control TP-Link powerline Wi-Fi extenders (TL-WPA range) from Home Assistant:
turn each Wi-Fi band on or off, reboot the device, and follow the powerline
network. It also aims at other TP-Link extenders and powerline devices that use the
same web interface (`tplinkplc.net`).

> [!IMPORTANT]
> This is an **unofficial** project. It is **not affiliated with, endorsed by or
> supported by TP-Link**. "TP-Link" and model names are trademarks of their owners
> and are only used to say which devices this integration talks to.
> It uses the device's local web interface, which is undocumented and may change
> with a firmware update. Use it at your own risk.

## Supported devices

Support is described by **model profiles** (`custom_components/tplink_plc/profiles/`).
Each feature in a profile has a status:

| Status | Meaning | Entity created |
|---|---|---|
| `verified` | tested on a real device | yes |
| `captured` | seen in captures of the web interface, not yet tested | yes |
| `unconfirmed` | a guess, **to be confirmed** | only with the *Experimental features* option |

### TL-WPA7617

| Feature | Status | Notes |
|---|---|---|
| Wi-Fi 5 GHz switch | captured | block `33\|2,1,0`, field `bEnable` |
| Wi-Fi 2.4 GHz switch | captured | block `33\|1,1,0`, field `bEnable` |
| LED switch | verified | block `112\|1,0,0`, field `enable`; switched on and off from Home Assistant |
| Connected devices | captured | block `13\|1,0,0`; counts Wi-Fi clients online, as the web interface does (the wired entry, the router, is not counted) |
| Model detection, firmware, hardware version, serial number | captured | block `0\|1,0,0` (`modelName`, `softVer`, `hardVer`, `deviceId`) |
| Pause / resume polling buttons | — | pause: nothing is sent to the device for 30 min, so the web interface can be used; resume: polls at once |
| Reboot button | **to be confirmed** | code 6, as the web interface sends it; not tested |
| Powerline neighbours, rates, network status | **to be confirmed** | the web interface shows none of them: source unknown, not created |

Locations were read on a TL-WPA7617 (hardware 1.0, firmware 1.0.10 Build 220701).
Switching from Home Assistant is not tested yet on hardware.

Other models: none yet. [Add yours](CONTRIBUTING.md#add-a-model): no code needed.

## Installation

Requires Home Assistant **2026.3** or newer.

### With the Marketplace (HACS)

Home Assistant 2026.11 and newer: **Settings → Marketplace**, open the menu and add
`https://github.com/marcbnf/ha-tplink-wpa` as a custom repository (category
*Integration*), then install **TP-Link Powerline (unofficial)** and restart.
Older versions with HACS: same steps in HACS.

### Manually

Copy `custom_components/tplink_plc/` from this repository (or extract `tplink_plc.zip`
from a release) into `config/custom_components/tplink_plc/` and restart Home Assistant.

## Configuration

**Settings → Devices & services → Add integration → TP-Link Powerline (unofficial)**:

1. Enter the address of the device (e.g. `192.168.0.100`) and the password of its web interface.
2. The integration logs in to test them. If the model is not detected, choose its profile.

Options (**Configure** on the integration):

- **Poll interval**: 60 s by default, 60 to 3600 s. These devices are slow: don't go lower.
  Each poll takes the device's single session: a longer interval makes the web interface
  get logged out less often.
- **Experimental features**: also create entities for features marked *to be confirmed*.
  Please report whether they work.

**Reconfigure** changes the address; a rejected password opens a **re-authentication**
dialog.

## How it works, and what it will never do

- One persistent TCP connection per device: the device binds its session to the
  connection that logged in. Requests are sent one at a time. On a dropped connection
  or an expired session, the integration reconnects once and retries.
- A switch reads the block, changes **only the target field** (and companion fields the
  profile names, such as `bSecCheck` for Wi-Fi), and writes the block back, as the web
  interface does. The Wi-Fi key is part of that block: it is sent back unchanged and
  only kept in memory during the request. It is **never stored**, logged or shown in
  entities or diagnostics.
- The integration **never** sends a factory reset (code 5) or a shell command (code 0),
  whatever a profile says, and only reads with code 2 (block read).
- The device locks logins for 2 hours after 10 failed attempts. The integration reads the
  attempt counter first and never sends a password when only one attempt is left.
- Passwords, session tokens, Wi-Fi keys and WPS PINs are never logged.

## Known limitations

- Turning off the Wi-Fi band Home Assistant uses to reach the device cuts it off.
  Reach the device by Ethernet or powerline.
- The device accepts **a single session**: logging in to its web interface ends
  the session of Home Assistant, and the other way round. When the integration sees
  that its session was taken, it steps aside for 10 minutes: entities are unavailable
  and nothing is polled, so you are not logged out of the web interface. Turning a
  switch on or off from Home Assistant takes the session back at once. Log out of the
  web interface (or close it) when you are done, and the integration resumes at the
  end of the 10 minutes.
- On this device the web interface and Home Assistant compute the same session id: the
  next poll may take the session back without the integration noticing, which logs out
  the web interface. Before opening the web interface, press the **Pause polling for
  30 min** button: entities become unavailable and nothing is sent to the device for
  30 minutes. **Resume polling** (or turning a switch on or off) takes the session back
  at once.
- A refused login right after such a conflict is retried once at the next update
  before Home Assistant asks for the password again.

## Troubleshooting

Enable debug logs (secrets are masked):

```yaml
logger:
  logs:
    custom_components.tplink_plc: debug
```

Download the diagnostics from the device page (identifiers and SSIDs are redacted)
and attach them to an [issue](https://github.com/marcbnf/ha-tplink-wpa/issues).

## Development

```sh
python3.14 -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest            # client tests use a fake TDDP device on 127.0.0.1
docker compose up -d        # Home Assistant on http://localhost:8123, integration mounted read-only
```

The client (`custom_components/tplink_plc/tddp/`) does not depend on Home Assistant.
To explore a device without writing anything:

```sh
cd custom_components/tplink_plc
TPLINK_PASSWORD=... python -m tddp --host 192.168.0.100 read "33|2,1,0"
```

## License

[MIT](LICENSE).
