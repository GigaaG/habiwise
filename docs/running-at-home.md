# Run Habiwise at home

`python -m habiwise.serve` is one long-running process. It keeps the sources you set
up fresh, serves Morning Studio on your home network and lets you pair a phone with a
code. It adds no dependency, framework, database or scheduler: it calls the commands
that already exist, in the same process, and they keep their own cooldowns and
rate-limit pauses (also across restarts).

Status: first increment. Tested offline and in a cloud container (x86). Not yet run on
a Raspberry Pi or at home against live providers.

## The household folder

Everything private lives in one folder, `~/.habiwise` by default (`--home DIR` or
`HABIWISE_HOME` to change it). The service works from that folder, so the relative
defaults of the other commands (`.local.env`, `zonneplan.local.json`,
`growatt.local.sqlite`) resolve there too. A source runs only when its file or key
exists:

| Source | Needs in the folder | Rhythm |
| --- | --- | --- |
| Weather | `household.local.toml` with `[home]` | every 15 minutes |
| News | `news.local.toml` | every 30 minutes (per feed) |
| Radar | `HABIWISE_KNMI_OPEN_DATA_API_KEY` in `.local.env`, `h5py` installed | every 5 minutes |
| Zonneplan | a finished `zonneplan login` | every 5 minutes, the command decides what is due |
| Growatt | `HABIWISE_GROWATT_TOKEN` in `.local.env` | every 15 minutes; the command keeps its own gaps and one hour pause after a refusal |
| Commute | `commute.local.toml`, `HABIWISE_HERE_API_KEY`, and `commute = true` below | every 10 minutes, only inside the commute window of `routines.local.toml` |
| Waste calendar | a Dutch address in `household.local.toml`, and `waste = true` below | every 12 hours (the command allows one request set per 12 hours); off by default until HVC's terms for automatic lookups are confirmed |
| Studio snapshot | always | every 5 minutes, offline |

`planning.local.toml`, `solar.local.toml`, `routines.local.toml` and `radar.local.toml`
are passed on to the studio when they exist. To switch a source off, or commute on,
add to `runtime.local.toml`:

```toml
[sources]
weather = true
commute = true   # off by default: every refresh makes paid HERE requests
waste = true     # off by default: HVC's terms for automatic lookups are not confirmed
```

A source that fails never stops another. It is retried with a growing pause up to one
hour; a configuration problem (exit status 2) waits an hour. The studio then shows the
honest "no current data" state, never made-up values. `GET /api/status` (paired devices
and the host) lists each source's last result without any key or token.

## Start it

```sh
uv run --locked python -m habiwise.serve
```

The host's own screen opens `http://127.0.0.1:8780/`. Use `--port` to change the port
and `--local-only` to refuse every other device. Stop with Ctrl+C or SIGTERM.

## Pair a phone

1. On the screen in the house open Morning Studio, choose the settings icon and then
   "Telefoon koppelen" (or open `/pair` on the host's own screen). A dark, large screen
   shows a six-digit code, a QR code and the address to open.
2. Scan the QR code with the iPhone camera, or open the address. Type the code; it
   continues by itself after the sixth digit. The phone lands on the settings page with
   "Je iPhone is gekoppeld".

The QR code holds only the address, never the code, so nothing secret stays in the
phone's history. A fixed name such as `habiwise.local` works when the computer's host
name is `habiwise` and it announces itself (a Raspberry Pi with Avahi does; Windows
needs Bonjour); the IP address is always shown as the fallback. On a computer without a
screen, run `python -m habiwise.serve --pair`: the code and address are printed in
that terminal and never logged.

The code lives five minutes and works once. Five wrong guesses discard it and lock
pairing for ten minutes. The phone keeps a random device token in an HttpOnly,
SameSite=Strict cookie; only its hash is stored in `devices.local.json`. A device that
is already paired can also show a code for the next one. Paired devices are listed on
the settings page and each can be removed there.

## Settings on the phone

`/` on a paired phone is the settings page:

- **Instellen:** the solar wizard and the appliance wizard, opened under
  `/setup/solar/` and `/setup/appliances/` without a terminal or token, and a link to
  Studio. Back leaves the wizard for the settings page.
- **Bronnen:** each source with a plain-language state. "Werkt" means the stored
  snapshot holds real data, not merely that the command exited cleanly. A missing
  file, key, package or login names exactly what is missing and where it goes on the
  computer; the value is never shown or accepted. Sources that can run have a switch.
- **Gekoppelde apparaten:** who is paired, and removal.

Not yet on the phone: the home address itself, news feeds, routines and commute
settings. Those still use files (see the table above).

## What it protects, and what it does not

- Requests from outside private address ranges (home LAN, link-local, loopback) are
  refused, and so are unexpected host names (DNS rebinding). Do not forward the port.
- Nothing from outside the host's screen or a paired phone is served, including the
  files that are meant to stay on the host (`.local.env`, caches, the paired-device
  list).
- A page on another website cannot change a setting, whether it runs in a paired
  phone's browser or on the host: the cookie is SameSite=Strict, a request with a
  foreign `Origin` or `Host` is refused, and every change must be JSON, which a plain
  form post cannot send. These checks are tested.
- The connection is plain HTTP. On a network you trust that is acceptable for the
  studio's data, but a key typed on a phone would cross the wifi readable. The service
  therefore has no place to enter a key from a phone: keys go into `.local.env` on the
  host. HTTPS would need a certificate the iPhone trusts, which cannot be arranged
  without a warning or a setup step on every phone.
- A guest who is already on your wifi cannot see anything until a code from the screen
  in the house is entered, but a guest who watches that screen can. Pair when you are
  alone at the screen.
- Whoever can open pages on the host's own computer counts as the screen.

## Known limits

- A studio that was opened before the first snapshot existed keeps its demo data until
  it is reloaded once.
- Only one service may run per household folder; that is not enforced beyond the port.
