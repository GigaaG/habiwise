# Run Habiwise at home

## Quick route on Windows, with an existing checkout

Untested on Windows so far (written from the commands, not run there). In PowerShell,
inside the checkout you already use (your `*.local.*` files are ignored by git, so
switching branches leaves them alone):

```powershell
git fetch origin
git checkout claude/project-thread-gvmsz0
git pull
uv sync --locked --extra radar
uv run --locked python -m habiwise.serve --import-from .
uv run --locked python -m habiwise.serve
```

- `--import-from .` copies the settings files of this folder (household, solar,
  planning, commute, routines, news, radar, `runtime`, the cached address and
  `.local.env`) into the household folder `%USERPROFILE%\.habiwise`. It lists file
  names only, never a value, and overwrites nothing. Your `.local.env` may already be
  in `%USERPROFILE%\.habiwise`: then it is simply kept.
- The Zonneplan login is not copied: two copies of one login would drift apart when
  either refreshes it. Sign in once more (step 5 below); the old checkout keeps its own.
- Then continue with steps 2 to 6 below (the firewall question, pairing, and starting
  by itself). Already-known settings appear on the phone; the address shows as
  "Ingesteld" until you look it up once on the phone.

## Checking the Ziggo modem (optional, read-only)

Not part of the service yet; run it by hand once on the home network. In PowerShell, in the
Habiwise folder:

```powershell
uv run --locked python -m habiwise.gateway_discovery            # step 1, no password
uv run --locked python -m habiwise.gateway_discovery --login    # step 2, one login
```

Step 2 needs `HABIWISE_MODEM_PASSWORD` (the Wi-Fi password on the modem's sticker) in
`.local.env`, and can sign you out of the modem's admin page for a moment. Details and
safety rules: [Ziggo modem](integrations/ziggo-modem.md).

## Quick route on Windows, clean install

In PowerShell:

1. **Fetch.** Install the tools once, then get this branch:
   ```powershell
   winget install Python.Python.3.12 astral-sh.uv Git.Git
   git clone https://github.com/gigaag/habiwise.git
   cd habiwise
   git checkout claude/project-thread-gvmsz0
   uv sync --locked --extra radar
   ```
2. **Start.** `uv run --locked python -m habiwise.serve`. Windows asks whether
   `python.exe` may accept connections: allow **Private networks only** and clear the
   Public box. (Missed the question? Run once as administrator:
   `netsh advfirewall firewall add rule name="Habiwise" dir=in action=allow protocol=TCP localport=8780 profile=private`.)
3. **Pair the iPhone.** On this PC open `http://127.0.0.1:8780/pair`. A large screen
   shows a code and a QR code. Scan the QR code with the iPhone (on the same wifi),
   type the code, and the settings page opens.
4. **Set the address.** On the iPhone: Mijn huis, Thuisadres, enter postcode and house
   number, check the address it finds, save. Weather, news and the waste calendar then
   start by themselves; work, routines and news feeds are on the same page.
5. **Keys.** Put them on the PC, never on the phone, in
   `%USERPROFILE%\.habiwise\.local.env` (one `NAME=value` per line, for example
   `HABIWISE_GROWATT_TOKEN=...`). The phone names the source that still needs one.
   Zonneplan (run it inside the household folder, so its login file lands where the
   service looks):
   ```powershell
   cd $env:USERPROFILE\.habiwise
   uv run --project C:\path\to\habiwise python -m habiwise.zonneplan login --installation-name "Habiwise thuis"
   ```
6. **Start by itself.** Stop step 2 with Ctrl+C, then
   `uv run --locked python scripts/install_service.py` (the task starts at sign-in
   and restarts after a crash; `--uninstall` removes it). Keep the PC awake on power.
   Open Morning Studio full screen on the PC (F11) at `http://127.0.0.1:8780/`.

**The iPhone cannot open the page?** Check in this order: (1) iPhone and PC are on the
same wifi, not a guest network and not with "client isolation"; (2) the PC's network is
set to **Private** (Settings, Network and internet, your wifi, Properties); (3) the
firewall rule above exists; (4) type the IP address shown on the pairing screen
instead of a name such as `habiwise.local`; (5) switch off a VPN on either device;
(6) `--local-only` is not set. No code on screen? `python -m habiwise.serve --pair`
prints one in the terminal.

The rest of this page is the full reference.

`python -m habiwise.serve` is one long-running process. It keeps the sources you set
up fresh, serves Morning Studio on your home network and lets you pair a phone with a
code. It adds no dependency, framework, database or scheduler: it calls the commands
that already exist, in the same process, and they keep their own cooldowns and
rate-limit pauses (also across restarts).

Status: tested offline and in a cloud container (x86, no systemd). Not yet run on a
Raspberry Pi, under a real systemd or Windows task, or at home against live providers;
the sections below say what was and was not verified.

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
| Waste calendar | a Dutch address in `household.local.toml` | every 12 hours (the command allows one request set per 12 hours); on by default, the maintainer allowed the automatic lookup; switch it off on the phone or below |
| Network | the switch *Netwerk* on the phone, or `network = true` below | every 6 hours; **off by default**; measures to the two hosts listed on the phone's Netwerk page, optionally changed in `network.local.toml` (see `docs/integrations/network-health.md`) |
| Studio snapshot | always | every 5 minutes, offline |

`planning.local.toml`, `solar.local.toml`, `routines.local.toml` and `radar.local.toml`
are passed on to the studio when they exist. To switch a source off, or commute on,
add to `runtime.local.toml`:

```toml
[sources]
weather = true
commute = true   # off by default: every refresh makes paid HERE requests
waste = false    # on by default; HVC calendar of the household's address
network = true   # off by default; internet health checks every 6 hours
```

A source that fails never stops another. It is retried with a growing pause up to one
hour; a configuration problem (exit status 2) waits an hour. The studio then shows the
honest "no current data" state, never made-up values. `GET /api/settings` (paired
devices and the host) lists each source's state and a kind of failure (rate limited,
key rejected, unreachable) without any key, token or provider message.

## Install once

Prerequisite: Python 3.12 and [uv](https://docs.astral.sh/uv/) on the computer that
stays on (Raspberry Pi 4 or newer with a 64-bit OS, or an old laptop). Then:

```sh
git clone https://github.com/gigaag/habiwise.git && cd habiwise
uv sync --locked --extra radar     # drop --extra radar if you do not use the rain radar
python scripts/install_service.py --print   # shows exactly what will be installed
python scripts/install_service.py
```

- **Linux / Raspberry Pi:** writes `/etc/systemd/system/habiwise.service` (asks for
  `sudo` once), runs as your own user, starts at boot after the network and the clock
  are up, and restarts 10 seconds after a crash. Check with
  `systemctl status habiwise`; stop and remove with
  `python scripts/install_service.py --uninstall` (your private files stay).
  Give the Pi the host name `habiwise` (`sudo hostnamectl set-hostname habiwise`) so
  the phone can use `habiwise.local`.
- **Windows:** creates a scheduled task that starts when you sign in, restarts every
  minute if it stops, and keeps running on battery. Run once as administrator the
  `netsh advfirewall ...` line the script prints, so phones on the private network can
  connect. Remove with `--uninstall`. A laptop that sleeps does not refresh; set it to
  stay awake on power.
- Without installing, run it by hand: `uv run --locked python -m habiwise.serve`.

The host's own screen opens `http://127.0.0.1:8780/` (Morning Studio, full screen with
F11 or a kiosk browser). Use `--port` to change the port and `--local-only` to refuse
every other device. Stop with Ctrl+C or SIGTERM; a stop finishes within a few seconds.

Then follow "Pair a phone" and fill in your home address on the phone. Keys go into
`.local.env` in the household folder on the computer (the phone tells you which
source needs one).

### What was verified

- The generated unit passes `systemd-analyze verify`; the Windows task XML parses and
  survives spaces and `&` in paths (tests).
- A killed process (`kill -9`) comes back with its paired phones intact; SIGTERM stops
  it in about 0.6 s; no code or key reaches its output.
- **Not verified:** `systemctl enable` and a reboot (the cloud container has no
  systemd), the Windows task and firewall rule, a Raspberry Pi, `.local` name
  resolution, and an iPhone camera scan of the QR code.
- `python scripts/measure_service.py` measures memory, idle CPU and answer time on the
  device itself. On the x86 cloud container (no sources, no network): about 40 MB
  resident, 0.03 % of one core idle, 2 ms for a page. A Pi will be slower; the refresh
  jobs add work only while they run (every 5 to 30 minutes).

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

`/` on a paired phone is the settings page, laid out like iOS Settings:

- **Mijn huis:** home address (looked up at PDOK, shown for confirmation before it is
  saved), work address with work days, the commute window and days off, news feeds
  (NOS, NH Nieuws) and the solar and appliance wizards, opened under `/setup/...`
  without a terminal. Everything goes into the existing `*.local.toml` files; a line
  or setting the page does not know stays as it was, and invalid input is refused.
  Without a home address the service still starts and the page leads to that step.
- **Gegevens:** one row per source with a short state ("Bijgewerkt 20:45", "Sleutel
  nodig", "Lukt nu niet", "Uit") and a detail page with the switch, an explanation and
  what to do on the computer. "Bijgewerkt" means the stored snapshot holds real data,
  not merely that the command exited cleanly. Only a failing source gets a marker.
- **Gekoppelde apparaten:** who is paired, with removal behind a confirmation.

Zonneplan sign-in is deliberately not on the phone (the connection is not encrypted):
its detail page explains the two steps on the computer.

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
