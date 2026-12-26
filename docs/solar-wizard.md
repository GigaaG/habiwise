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

Three steps, in your device's language (Dutch or English). Drag the map to move
it; pinch or scroll to zoom. The map flies to your house and roofs; with reduced motion
it moves there directly.

1. **Your home.** The building at your address is lit on the aerial photo, with
   your cadastral parcel in yellow. Without roof data the parcel is lit instead;
   a plot larger than 100 m (a street or estate) is not shown.
2. **Your roofs.** Each roof you can choose carries a small plus. Tap a roof and
   give the number of panels on it; tapping it again removes it, and once more
   brings it back with what you typed.
   Direction and slope come from the face you tap. The panels drawn on it show
   *which* roof you chose; their exact place is an illustration. There are as
   many as you entered, drawn smaller when the face seems too small for them.
   Roofs you add by hand are not on the photo.
   The aerial photo is not a true orthophoto: tall roofs lean a little (about 2 m
   on the public building checked), while the outlines sit at ground position. A
   tap within 2.5 m beside a roof therefore still selects it.
3. **Your solar day.** The yield of a cloudless day today, in summer or in
   winter, the roofs with their panels, and the details below. Nothing is written
   until you press *Save*.

When your roof is missing, or without Dutch data, turn a compass arrow and pick
how the panels are mounted. Under *Details* you can change the panel power,
inverters, and per roof the direction, slope, mounting, shade and name. Reopening
the wizard starts at the solar day with what was saved. Roofs chosen on the map
are found again, flat ones too, so tapping one does not count it twice. Roofs
added by hand stay in the list but are not drawn on the photo, like roofs far
from your address. If the building data has changed meanwhile, the wizard says
which saved roof it can no longer place.

## When something goes wrong

Waiting and failing are named on screen with a way on: the wizard not reachable,
the aerial photo or the roof data unavailable (retry, or add the roof by hand),
the yield not calculated (saving still works) and a failed save. Without the
aerial photo, the first step asks you to confirm your address instead. What you entered
stays. If the solar file changed while the wizard was open, you are told, and
saving a second time replaces it; the previous version is kept.

A reload of the tab restores what you entered. For this the browser keeps the
entries and the map position in `sessionStorage` until you save or close the tab.
The browser's back button, and the swipe on iOS, go one step back.

## Access and screens

The wizard follows the system light or dark appearance and uses the same controls as
the appliance wizard ([Wizard controls](wizard-controls.md)). The roofs are also buttons for
VoiceOver and the keyboard; arrows and `+`/`-` move and zoom the map; focus
moves to each new question. Text follows the text size set on iPhone and iPad,
reduced motion is respected, and a phone on its side shows the map beside the
questions. Checked in Chromium only: not with VoiceOver or on an iPhone.

## What is recorded

Every value keeps its source: **confirmed** (you gave it), **derived** (from roof
data) or **estimated**, which the wizard marks as *schatting*:

| Value | Estimate when you give nothing |
| --- | --- |
| Power per panel | 400 Wp. Capacity counts as confirmed only when you set both the number and the power |
| Inverter | Shown as unknown; recorded as the total panel power, so in practice nothing is clipped |
| Slope | Flat face or flat-roof rack 10°; added by hand: shallow 20°, pitched 35°, steep 50° |

The number of panels is always yours to give.

These are round working assumptions, not measurements and not claimed optimal.
Panel power is never derived from imagery. A reported shade is saved as `shade`
and is not yet counted in the calculation.

Settings the wizard does not show (albedo, elevation, losses, temperature
coefficient, inverter efficiency) are kept; comments you added by hand are not.
The previous file is saved as `solar.previous.local.toml`. If the file changed
while the wizard was open, the first save is refused. The parcel and roof outlines are not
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
  "© 3DBAG by tudelft3d and 3DGI"), as soon as the map shows your home: a 30 m box, at most five pages of its experimental API. Habiwise computes direction
  and slope from the roof polygons, corrects RD grid north to true north, and
  withholds a direction when `b3_azimut` or `b3_hellingshoek` disagrees. You choose the
  faces yourself, and it is never used for flat-roof racks or vertical
  panels. Checked against live responses for public locations on 2026-12-22 (old
  release, 18 faces, within 0.1°) and 2026-12-23 (v20261215, 31 faces, within
  0.6°), so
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
