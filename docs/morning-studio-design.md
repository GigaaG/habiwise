# Morning Studio design specification

A small, reusable design language for Habiwise on the TV, derived from Apple's
[Human Interface Guidelines](https://developer.apple.com/design/human-interface-guidelines/)
for tvOS. The browser prototype implements it in
[`styles/tokens.css`](../prototypes/morning-studio/styles/tokens.css). See the
[Morning Studio guide](morning-studio.md) for usage and the SwiftUI mapping.

## Principles

- **A broadcast, not a dashboard.** One idea per scene, large type, generous
  space and a cinematic background that reflects the weather.
- **Advice before data.** Each scene leads with what to do. Numbers support the
  advice and the reasoning is one click away.
- **Honest data.** Every block shows its provenance. Uncertainty is said in
  words (*verwacht*, *mogelijk*), not repeated as a badge on every card; the
  explanation sheet names the certainty.
- **One rotation rule.** Urgent advice stays visible. Other relevant advice and
  the news lead rotate slowly, one item at a time, and wait while the viewer
  looks around.
- **Calm by default.** Subtle motion, no flashing, no countdown pressure.
  Irrelevant information disappears instead of leaving empty cards.

## Canvas and layout

| Token | Value | Source |
| --- | --- | --- |
| Canvas | 1920 × 1080 pt, scaled uniformly to the window | tvOS @1x screen size |
| Safe area | 80 pt left and right, 60 pt top and bottom | HIG Layout, tvOS safe zone |
| Grid gutter | 40 pt | HIG tvOS grids (40 pt horizontal spacing) |
| Two columns | 860 pt each | HIG tvOS two-column grid |
| Three columns | 560 pt each | HIG tvOS three-column grid |
| Spacing scale | 8, 16, 24, 32, 40, 56, 80 pt | 8 pt base |
| Card radius | 36 pt; controls fully rounded | — |

Fixed regions inside the safe area: the tab bar and controls at the top (88 pt
high), scene content from y = 196 to y = 956, and a 44 pt footer for the
scenario label, rotation state and key hints. Leave room around focusable items,
because focus enlarges them.

## Typography

Text sizes follow the tvOS text styles: body text is 29 pt and nothing is
smaller than 23 pt. The tvOS default weight is Medium; avoid Light, Thin and
Ultralight on a TV.

| Token | Size / leading | Weight | Use |
| --- | --- | --- | --- |
| `display-clock` | 216 / 216 | Semibold | Clock on the morning scene |
| `display-value` | 152 / 152 | Semibold | One hero value per scene (temperature, journey minutes) |
| `title-1` | 76 / 96 | Medium | Greeting |
| `title-2` | 57 / 66 | Medium | Condition, sheet titles |
| `title-3` | 48 / 56 | Medium | Scene summary, primary advice |
| `headline` | 38 / 46 | Semibold | Advice titles, column titles |
| `subtitle` | 38 / 46 | Regular | Date, sheet lead |
| `callout` | 31 / 38 | Medium | Tabs, secondary titles, story titles |
| `body` | 29 / 36 | Medium | Advice detail, explanations |
| `caption-1` | 25 / 32 | Medium | Labels, metadata |
| `caption-2` | 23 / 30 | Medium | Chips, footnotes, axis labels |

The display sizes are custom; the other sizes come from the tvOS text style
table. Only the 29 pt default and 23 pt minimum were checked directly on the
HIG page; check the rest against the current HIG before native use. A native
client should use `Font.TextStyle` instead of fixed sizes so Dynamic Type
applies. Use tabular figures for times and values.

Fonts: SF Pro where the system provides it, otherwise Segoe UI Variable on
Windows. The prototype bundles no fonts and never redistributes Apple fonts.

## Color

Dark appearance only: the studio is a living-room screen in the morning.

| Role | Value |
| --- | --- |
| Primary label | `#FFFFFF` |
| Secondary label | white, 74% |
| Tertiary label | white, 52% |
| Text on focused controls | `#10131A` on white |
| Alert (confirmed incident, slippery roads) | `#FF453A` (system red) |
| Caution (delay, rain, waste) | `#FF9F0A` (system orange) |
| Info (clothing, weather) | `#64D2FF` (system cyan) |
| Good (relaxed departure, cheap window) | `#30D158` (system green) |
| Provenance: real / stale / unavailable / simulated | green / orange / dashed grey / lavender `#B4A7FF` |

Semantic colors come from the dark-appearance system palette. Color never
carries meaning alone: every tone also has an icon and a text label.

Road shields follow Dutch signage: red with white text for A roads, yellow with
black text for N roads, drawn as rounded rectangles on the route itself.
Traffic lines use green, orange and red for free, busy and jammed; alternative
routes are dotted, with their travel time in a pill. A suspected cause and the
normal rush hour use a neutral tone.

### Atmospheres

The background is a full-bleed gradient chosen from the time of day (night,
dawn, day, relative to sunrise) and the sky (clear, cloudy, rain, frost):
twelve palettes in total. Layers on top: a soft sun glow, slowly drifting
blurred clouds, particles (stars at night, rain streaks slanted by the wind)
and an icy vignette on frost. A scrim at the top and bottom keeps text readable.
The background shifts slightly between scenes for depth.

## Materials

| Layer | Material | Where |
| --- | --- | --- |
| Navigation and controls | Glass: 13% white fill, 36 pt blur, 170% saturation, specular top edge | Tab bar, control capsule |
| Content | Standard material: 46% dark fill, 28 pt blur, hairline border, no highlight | Advice cards, panels, stories |
| Modal | Thick material: 72% dark fill, 50 pt blur | Sheets |

Following the HIG, glass is reserved for the functional layer floating above
content. Content cards use a quieter standard material. On native tvOS, use the
system tab bar and buttons, which adopt Liquid Glass themselves, and standard
materials for content.

## Symbols

Every icon has a semantic name. The native client uses the mapped SF Symbol;
the browser prototype draws an original line icon under the repository license.
The prototype contains no Apple symbol artwork. Verify names and availability in
the SF Symbols app before native use, and follow the SF Symbols terms (no use in
app icons or logos).

| Semantic name | SF Symbol |
| --- | --- |
| `sun` | `sun.max.fill` |
| `moon`, `clear-night` | `moon.stars.fill` |
| `partly-cloudy` | `cloud.sun.fill` |
| `cloudy` | `cloud.fill` |
| `rain`, `raincoat` | `cloud.rain.fill` |
| `heavy-rain` | `cloud.heavyrain.fill` |
| `rain-ends` | `cloud.sun.rain.fill` |
| `fog` | `cloud.fog.fill` |
| `snow` | `snowflake` |
| `frost` | `thermometer.snowflake` |
| `wind` | `wind` |
| `umbrella` | `umbrella.fill` |
| `jacket` | `tshirt.fill` |
| `walk` | `figure.walk` |
| `sunrise` | `sunrise.fill` |
| `sunset` | `sunset.fill` |
| `daylight` | `sun.horizon.fill` |
| `car` | `car.fill` |
| `alternative` | `arrow.triangle.branch` |
| `incident` | `exclamationmark.triangle.fill` |
| `roadworks` | `cone.fill` |
| `congestion` | `car.2.fill` |
| `suspected` | `questionmark.circle` |
| `traffic-light` | `light.beacon.max` |
| `road` | `road.lanes` |
| `home-office` | `house.fill` |
| `clock` | `clock.fill` |
| `dishwasher` | `dishwasher.fill` |
| `dryer` | `dryer.fill` |
| `robot-vacuum` | `robotic.vacuum.fill` |
| `washer` | `washer.fill` |
| `waste` | `trash.fill` |
| `bolt` | `bolt.fill` |
| `newspaper` | `newspaper.fill` |
| `skate` | `figure.skating` |
| `star` | `star.fill` |
| `plug` | `powerplug.fill` |
| `music` | `music.note` |
| `play` | `play.fill` |
| `pause` | `pause.fill` |
| `volume-down` | `speaker.wave.1.fill` |
| `volume-up` | `speaker.wave.3.fill` |
| `info` | `info.circle` |
| `sliders` | `slider.horizontal.3` |
| `check` | `checkmark.circle.fill` |
| `phone` | `iphone` |

Icons sit inside an 84 pt rounded tile tinted with the advice tone at 22%.

## Focus and navigation

- **One focused item at all times** once the viewer interacts. Focus starts on
  the current tab.
- **Focus is not selection.** Arrow keys move focus only. Enter or Space
  selects. The selected tab is a soft pill; the focused item is white with dark
  text (controls) or lifts by 4% with a brighter border, a specular sheen and a
  deep shadow (cards).
- **Predictable movement.** Focus moves to the nearest item in the pressed
  direction. Entering a scene from the tab bar lands on its top row; leaving it
  upward returns to the current tab. Moving past a scene's left or right edge
  opens the neighbouring scene.
- **Nothing moves focus by itself.** Automatic rotation changes the scene but
  never the focus, and waits while focus is inside a scene.
- **Back** closes a sheet and restores focus to the item that opened it, or
  returns focus from content to the tab bar.
- **Highlight**: a short press animation acknowledges every selection.

## Motion

| Motion | Duration | Reduced motion |
| --- | --- | --- |
| Focus lift | 180 ms, ease out | Instant |
| Scene change | 700 ms crossfade with a 24 pt rise | 200 ms crossfade |
| Sheet | 360 ms rise and fade | No animation |
| Clouds | 140–220 s drift | Static |
| Particles | Continuous | One static frame |
| Background shift between scenes | 2.4 s | None |

The studio honours `prefers-reduced-motion` and the `motion=reduce` URL
parameter. Nothing flashes, and no animation carries information.

## Writing

- Dutch, informal *je*, short sentences. Lead with the action: "Vertrek uiterlijk
  08:28", "Zet de groene container buiten".
- State certainty in the sentence itself: *verwacht*, *mogelijk*. The
  explanation sheet labels it *Zeker*, *Verwachting* or *Vermoeden*.
- Name traffic events plainly: *Ongeval op de A9*, *Werk aan de weg op de N242*.
- Never present tomorrow's unpublished tariffs as known; say they are expected
  and when they will be published.
- Keep calendar details private. Advice may mention the time of the first
  commitment, never its title.
