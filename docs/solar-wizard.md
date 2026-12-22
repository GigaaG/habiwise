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

The wizard asks one question per screen and follows your device's language
(Dutch or English). Drag the map to move it; pinch or scroll to zoom.

1. **Is this your home?** The aerial photo shows your cadastral parcel in yellow.
2. **Tap the roofs with panels.** Only the roof faces on your parcel are offered.
   Direction and slope come from the face you tap.
3. **How many panels** are on each roof. *Change* opens direction, slope,
   mounting, shade, panel power, total power and inverters.
4. **Power of one panel** (Wp), then **power of the inverter**. "I don't know"
   uses the total panel power and records that as an estimate.
5. **Is this right?** A cloudless-day yield for today, summer or winter, which
   exposes a wrong direction or slope. It is not a measurement. Nothing is
   written until you press *Save*.

When your roof face is missing, or without Dutch data, turn a compass arrow to the
direction of the panels and choose pitched (35°), flat-roof rack (10°), upright or
your own slope. Reopening the wizard starts at the review screen.

## What is recorded

Every geometry value keeps its source: **confirmed** (you typed or set it),
**derived** (from roof data) or **estimated** (the 35° pitched or
10° flat-rack slope; neither is measured or optimal). A flat roof face you tap
gets the 10° estimate, because it says nothing about the rack on it.
Panel power is never derived from imagery. A reported shade is written as a
comment and is not calculated.

Settings the wizard does not show (albedo, elevation, losses, temperature
coefficient, inverter efficiency) are kept; comments you added by hand are not.
The previous file is saved as `solar.previous.local.toml`. If the file changed
while the wizard was open, saving is refused. The parcel and roof outlines are not
stored.

## Data sources and privacy

For a home in the Netherlands:

- [PDOK aerial photo](https://www.pdok.nl/introductie/-/article/pdok-luchtfoto-rgb-open-)
  (Beeldmateriaal Nederland, CC BY 4.0), WMS layer `Actueel_orthoHR`, one square of
  25 to 200 m per view in Web Mercator, so north on screen is true north. Images are
  held in memory only.
- [Kadastrale Kaart](https://www.pdok.nl/introductie/-/article/kadastrale-kaart)
  (Kadaster via PDOK, CC BY 4.0): the parcel at the centre of the map, to
  recognise your home and to limit the roof faces to it. Its boundaries are
  indicative.
- [3DBAG](https://docs.3dbag.nl/en/copyright/) (CC BY 4.0, shown as
  "© 3DBAG by tudelft3d and 3DGI"), once you confirm your home: a 30 m box, at most five pages of its experimental API. Habiwise computes direction
  and slope from the roof polygons, corrects RD grid north to true north, and
  withholds a direction when `b3_azimut` or `b3_hellingshoek` disagrees. You choose the
  faces yourself, and it is never used for flat-roof racks or vertical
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

Check that: the yellow parcel is yours; the offered roof faces and their
directions match reality; the summer yield of an east roof peaks before noon;
nothing is written before *Save*; reopening shows the saved values; the printed
phone address works on your phone, including drag and pinch. Then run the
[forecast command](solar-forecast.md#quick-start) with the saved file.
