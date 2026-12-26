# Ziggo SmartWifi modem (read-only discovery)

Status: **not confirmed live.** A discovery command exists and is tested against imitated
answers only. There is no adapter and no connection to the home service yet; that waits
for the output of a real run (#106).

## Which modem

The household has a new black Ziggo Wi-Fi 6 modem. By description this is the *SmartWifi
modem (zwart)*, a Sagemcom F3896LG, which is **likely, not established**: the type on its
sticker decides. Ziggo's own pages could not be read from the development environment, so
the facts below come from search results and a community project, not from Ziggo.

## Source of the interface

The modem has a local admin REST API at `https://<modem>/rest/v1`. It is not officially
documented. The paths, login flow and field names in `liberty_gateway.py` and
`gateway_discovery.py` follow the community client
[liberty-global-gateway](https://github.com/abovecolin/liberty-global-gateway) (MIT licence;
the same author's [Home Assistant integration](https://github.com/iliaschat/HA-Liberty-Global-Gateway)
states it was verified only on a Sagemcom F3896LG with Ziggo firmware `LG-RDK_12.13.16`). Only
facts about the interface were taken; no code was copied. Other models (F3994LG and others)
are not covered by any source we found.

## Run it (Windows, PowerShell, on the home network)

Step 1 needs no password. It asks which model it is, whether logins are locked, and which
readings the modem hands out without a password:

```powershell
uv run --locked python -m habiwise.gateway_discovery
```

The default address is `192.168.178.1` (the address Ziggo documents for logging in). If there
is no answer, try `--host 192.168.100.1`. Only private IP addresses are accepted.

Step 2 logs in. Put the Wi-Fi password from the modem's sticker in `.local.env` as
`HABIWISE_MODEM_PASSWORD=...` (the file is private and ignored by git), then:

```powershell
uv run --locked python -m habiwise.gateway_discovery --login
```

It warns first and asks you to type `ja`. **The modem allows only one logged-in session**, so
this can sign you out of the modem's admin page or the app for a moment. It tries the login
exactly once, stops at the first refusal (the modem locks logins for some minutes after a few
wrong passwords) and always logs out again. Do not run it while you are using the admin page.
`--output result.json` also writes the result to a file.

## What it can do

- Sends only: `GET` of 13 fixed status pages (`READ_PATHS`), the public login status, the one
  login `POST`, and the `DELETE` that ends its own session. There is no other way to send a
  request: restart, UPnP, LED and every other change cannot be expressed, even by mistake.
- Does not read: the household's LAN or public address, Wi-Fi settings, telephone lines.
- Output holds only allowlisted numbers, counts and model/firmware labels, plus the *structure*
  (key names and types) of each answer so the real shapes can be compared with the assumed
  ones. Field names not on a fixed list are shown as `<verborgen veld N>` with their type, because
  some answers are objects keyed by a MAC address, IP address, Wi-Fi name or device name. It holds no addresses, serial numbers, Wi-Fi names, device names or passwords, and
  can be shared. Every run says `"liveConfirmed": false`.
- The modem's certificate is self-signed and is not verified; that is why only private
  addresses are allowed.

## Unverified

Everything about the interface, including: that this model answers on `/rest/v1`, the field
names, the lockout rule, whether `192.168.178.1` serves it, and what an answer without a
password contains. After a real run, compare the output's `shape` entries with the assumptions
in `summarise()` and fix the differences before building an adapter.
