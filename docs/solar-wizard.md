# Solar setup wizard

The wizard creates or updates `solar.local.toml`, the installation file of the
[solar production forecast](solar-forecast.md), without typing angles or TOML.
It is a first version (Task 031D).

```sh
uv run --locked python -m habiwise.solar_wizard household.local.toml
```

Your browser opens a local page. Stop the wizard with Ctrl+C. It needs a
`[home]` profile; with coordinates (manual, or from
[address resolution](integrations/pdok.md)) it can show your roof and a
production profile.

| Option | Effect |
| --- | --- |
| `--solar PATH` | File to create or update (default `solar.local.toml`; must end in `.local.toml`) |
| `--lan` | Also serve a phone or tablet on your network; the command prints the address |
| `--port N` | Default 8765 |
| `--no-browser` | Only print the address |

## Steps

1. **Home.** Drag the aerial photo until your home is in the middle.
2. **Panels.** For each array: tap the corners, then draw the direction arrow
   from the top of the array to the side the panels face. Without a photo, use
   the compass. Choose the mounting and slope, and enter the number of panels and
   their Wp, or the total. The photo may be older than your panels.
3. **Inverter.** Enter its maximum AC power. "I don't know" uses the total panel
   power and records that as an estimate.
4. **Review.** A cloudless-day profile per array for today, 21 March, 21 June or
   21 December. It exposes a wrong direction or slope; it is not a measurement.
   Saving needs an explicit confirmation.

## What is recorded

Every geometry value keeps its source: **confirmed** (you typed or set it),
**derived** (from your arrow or roof data) or **estimated** (the 35° pitched or
10° flat-rack slope, only when you choose it; neither is measured or optimal).
Panel power is never derived from imagery. A reported shade is written as a
comment and is not calculated.

Settings the wizard does not show (albedo, elevation, losses, temperature
coefficient, inverter efficiency) are kept; comments you added by hand are not.
The previous file is saved as `solar.previous.local.toml`. If the file changed
while the wizard was open, saving is refused. Drawn outlines and arrows are not
stored.

## Data sources and privacy

For a home in the Netherlands:

- [PDOK aerial photo](https://www.pdok.nl/introductie/-/article/pdok-luchtfoto-rgb-open-)
  (Beeldmateriaal Nederland, CC BY 4.0), WMS layer `Actueel_orthoHR`, one square of
  25 to 200 m per view in Web Mercator, so north on screen is true north. Images are
  held in memory only.
- [3DBAG](https://docs.3dbag.nl/en/copyright/) (CC BY 4.0, shown as
  "© 3DBAG by tudelft3d and 3DGI"), only when you press *Find roof surfaces*: a
  30 m box, at most five pages of its experimental API. Habiwise computes direction
  and slope from the roof polygons, corrects RD grid north to true north, and
  withholds a direction when `b3_azimut` or `b3_hellingshoek` disagrees. You confirm
  a match before it is used, and it is never used for flat-roof racks or vertical
  panels. Checked on 2026-12-22 against one live response for a public location:
  computed and published angles agreed within 0.1° on 18 roof faces, so
  `b3_azimut` is clockwise from RD grid north. The data is modelled from airborne
  height measurements and can be older than your roof.

PDOK and 3DBAG learn which area you look at, so roughly where you live. Outside
the Netherlands neither is contacted.

The wizard listens on this computer only, unless you pass `--lan`. Its data
requires the random key in the printed address and it keeps no request log.
With `--lan` the connection is plain HTTP: use it only on a network you trust.
Windows may ask to allow Python through the firewall.

## Windows smoke test

In PowerShell, from the repository root:

```powershell
uv run --locked python -m habiwise.resolve_home household.local.toml
uv run --locked python -m habiwise.solar_wizard household.local.toml --lan
```

Check that: the photo shows your home; north is up; an arrow you draw reads the
direction you expect; *Find roof surfaces* either proposes a roof that matches
reality or says it is unavailable; the June profile of an east roof peaks before
noon; nothing is written before you confirm; reopening shows the saved values;
the printed phone address works on your phone. Then run the
[forecast command](solar-forecast.md#quick-start) with the saved file.
