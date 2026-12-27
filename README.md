<h1 align="center">
  <picture>
    <source media="(max-width: 640px)" srcset="docs/assets/habiwise-wordmark-narrow.svg">
    <img src="docs/assets/habiwise-wordmark.svg" alt="habiwise." width="340">
  </picture>
</h1>

<p align="center"><strong>Your home. Your data. Your intelligence.</strong><br>
A home that thinks along, on your own computer.</p>

<p align="center">
  <picture>
    <source media="(max-width: 640px)" srcset="docs/assets/hero-narrow.svg">
    <img src="docs/assets/hero.svg" alt="Illustration of a morning with Habiwise: a screen says good morning at 07:10 and shows four things that matter today. Take an umbrella, leave by 08:25, run the dishwasher at 12:00 and put out the green bin." width="1000">
  </picture>
</p>

Do I need a coat? When should I leave? When can the dishwasher run? Which bin
goes out? Habiwise answers the small questions of a day on one calm screen, and
tells you why. It runs on your own computer, with no Habiwise account or cloud.

It is young: a working prototype, built around one home in the Netherlands.

## What it does for you

- **Dress for the day.** Rain on the way, a warmer coat, ice on the road.
- **Leave on time.** How long the drive takes now, and which route to pick.
- **Use power wisely.** When to run the dishwasher or washing machine, by sun and price.
- **Remember the bin.** A card on screen the evening before and on collection day.
- **Catch the news.** Headlines from the feeds you choose.

The [feature guide](docs/features.md) says what each one can do today and how far
it has been tested.

## Try it locally

No home data needed. The screen that shows it all, Morning Studio, plays
demonstration mornings with made-up data. Clone the repository and open
`prototypes/morning-studio/index.html` in Microsoft Edge. It speaks Dutch for now.

```sh
git clone https://github.com/GigaaG/habiwise.git
```

<p align="center">
  <img src="docs/assets/morning-studio/morning-cold.jpg" alt="Screenshot of the Morning Studio prototype in Dutch with demonstration data: a cold winter morning with a large clock, a greeting, and advice on icy roads, extra travel time and warm clothes." width="820">
  <br><sub>Screenshot of the prototype today, with demonstration data.</sub>
</p>

Ready for your own home? Follow the [getting started guide](docs/getting-started.md)
and [Morning Studio](docs/morning-studio.md). Prefer a terminal? After installing,
the [simulator](docs/integrations/simulator.md) needs no devices or accounts:

```sh
uv run --locked python -m habiwise.example integrations.example.toml
```

## Your data stays yours

Your settings and measurements are stored on your computer. A provider receives
only what a request needs, such as a location for the forecast or your own login
for your energy prices, and only when you ask.
[What goes where](docs/system-overview.md#what-the-picture-claims).

## Where it is heading

Ideas on the roadmap, none of them built yet:

- [Keeping itself up to date](https://github.com/GigaaG/habiwise/issues/99) in the background.
- [Energy goals](https://github.com/GigaaG/habiwise/issues/98), and one day an [electric car](https://github.com/GigaaG/habiwise/issues/108) that works with your home.
- [Looking after your home network](https://github.com/GigaaG/habiwise/issues/106).
- Learning from your own history, native apps, and controlling devices with your permission.

Read the [product vision](docs/vision.md).

## Join in

Habiwise gets better with homes unlike the first one.

- **Try it and say what is missing** or confusing: [open an issue](https://github.com/GigaaG/habiwise/issues/new).
- **Bring your country.** Weather, energy, traffic and waste providers each sit behind their own adapter.
- **Help Morning Studio speak English:** [tell us you want to](https://github.com/GigaaG/habiwise/issues/new).
- **Run it on a Raspberry Pi** and [report how it goes](https://github.com/GigaaG/habiwise/issues/50).

Want to write code? Open an issue first: code contributions need agreement on
contribution and licensing terms before they are accepted
([Contributing](CONTRIBUTING.md)). Habiwise is source-available under the
[PolyForm Noncommercial License](LICENSE): free for noncommercial use, and not
open source.

*Build for one, design for many. Fun is a feature.*

---

[Features](docs/features.md) · [System overview](docs/system-overview.md) ·
[Architecture](docs/architecture.md) · [Configuration](docs/configuration.md) ·
[Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) ·
[Security](SECURITY.md) · [PolyForm Noncommercial 1.0.0](LICENSE)
