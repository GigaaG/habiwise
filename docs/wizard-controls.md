# Wizard controls

The appliance wizard and the solar wizard share one set of controls in
`prototypes/shared/controls.css` and `controls.js`, in the look of Apple's iOS
(Settings, Calendar, Reminders). Morning Studio keeps its own tvOS look and does not
load them. This page says which numbers come from Apple's documentation and which
are estimates, so nobody mistakes a guess for a rule.

## Which control for which question

| Question | Control | Why |
| --- | --- | --- |
| Is this on or off (an appliance, "I cook electrically", "an earliest start") | Switch in a list row | [HIG Toggles](https://developer.apple.com/design/human-interface-guidelines/toggles): on iOS use a switch in a list row |
| One option from a short list (daily habit) | List rows, the chosen row ends in a checkmark | [HIG Lists and tables](https://developer.apple.com/design/human-interface-guidelines/lists-and-tables): options in a list show a checkmark; radio buttons exist on macOS only |
| One of two or three closely related options (Today or Tomorrow, today or summer or winter) | Segmented control | [HIG Segmented controls](https://developer.apple.com/design/human-interface-guidelines/segmented-controls): up to about five segments on iPhone |
| One of three or four values in a form (mounting, shade) | Menu row: value plus an up-down chevron, the system picker opens | [HIG Pickers](https://developer.apple.com/design/human-interface-guidelines/pickers): a short list uses a pull-down button |
| A clock time | Grey pill that opens inline hour and minute wheels, always 24-hour (own control, so the browser language cannot switch it to AM/PM) | HIG Pickers: use a picker, offer less minute granularity; minutes step by a quarter hour |
| A small whole number (panels) | Stepper next to a number field | [HIG Steppers](https://developer.apple.com/design/human-interface-guidelines/steppers): pair with a text field when values vary |
| Reveal more | Row with a chevron that turns down | [HIG Disclosure controls](https://developer.apple.com/design/human-interface-guidelines/disclosure-controls) |

A checkbox is not used. On iOS it does not exist. On Windows 11 a toggle switch
exists, and [Microsoft's guidance](https://learn.microsoft.com/en-us/windows/apps/design/controls/toggles)
prefers a checkbox for choices that only take effect after Next. We chose one look on
every platform and the switch, because the wizard is iOS first and Morning Studio
already uses a switch.

## Sizes and colours: source or estimate

"HIG" means the number or value is on Apple's Human Interface Guidelines pages as
read on 2026-12-26. "Estimate" means it is recalled from the iOS look, not verified
against an Apple resource, because Apple's design files and the HIG pictures were not
reachable from the build environment (the picture host answers 403 without the
per-file address). Treat every estimate as open to correction.

| Item | Value | Source |
| --- | --- | --- |
| Touch target | at least 44 by 44 pt (28 minimum) | HIG Accessibility |
| Text sizes | body 17, subheadline 15, footnote 13, minimum 11 | HIG Typography |
| System colours (light, dark) | blue #0088ff, #0091ff; green #34c759, #30d158; orange #ff8d28, #ff9230; red #ff383c, #ff4245; purple #cb30e0, #db34f2; teal #00c3d0, #00d2e0; cyan #00c0e8, #3cd3fe | HIG Color (RGB of the swatches) |
| Contrast | 4.5:1 up to 17 pt, 3:1 for bold | HIG Accessibility |
| Both appearances | follow the system light or dark setting | HIG Dark Mode |
| Switch 63 by 28 capsule, knob 38 by 24 (widens while pressed) | iOS 26 proportions | Estimate; Apple publishes no numbers (WWDC25 only says UISwitch sizes changed slightly) |
| Knob shadow, stretch while pressed, spring | as in the CSS | Estimate |
| Row height 44, 52 with an icon, inset 16 | | Estimate (44 is the HIG minimum target) |
| List corner radius 24, row 48 / 56 with icon | | Estimate; shape rule (concentric, capsule) is sourced from WWDC25 "Get to know the new design system" |
| Label, grouped background and separator colours | black or white text, #f2f2f7 / #000 background, #fff / #1c1c1e rows | Estimate (the HIG names the colours without values) |
| Stepper 94 by 32 with a hairline | | Estimate |
| Segmented control 36 high, selected segment lifted | | Estimate |
| Time field 34 high, grey pill | | Estimate |
| Filled button 52 high, capsule, light top gradient (prominent glass look), pressed 75% | | Shape sourced (WWDC25: capsule buttons); size is an estimate |

## Licences

No Apple font, SF Symbol or other Apple file is included. Text uses the system font
stack, so an iPhone shows SF and Windows shows Segoe UI. Chevrons, the checkmark and
the up-down mark are drawn in CSS; the appliance icons are the repository's own.

## Accessibility

The switch is a button with `role="switch"` and `aria-checked`. The choice list and
the segmented control are radio groups with `aria-checked`, a single tab stop and
arrow keys. The menu row uses a real `select`, so VoiceOver and the keyboard behave
as the system does. Reduced motion removes the transitions.

## Known gaps

- Checked in Chromium on rendered screens, not on an iPhone, with VoiceOver, or on
  Windows. On iOS the time and menu pickers are the system's; here they were only seen
  in Chromium.
- The estimates above have not been compared pixel for pixel with Apple's own
  screens.
- The iOS 26 Liquid Glass look (a capsule knob, translucent controls) is not copied.

## Round 2 notes (iOS 26 shape language)

- Back is a floating glass circle (blur plus hairline), the only glass in the wizards besides the soft fade above the action button; content stays on plain surfaces, as Apple advises.
- Content scrolls under the action button through a soft edge (fade and slight blur), not a hard cut.
- Both wizards use one continuous progress track, one button height and the same chart style (hairline grid, smooth monotone sun curve).
- Text is centred on its cap height (`text-box: trim-both cap alphabetic`) in rows, pills and buttons; browsers without it fall back to flex centring.
- Switch rows never show a pressed background; only rows that open something do.
- Not verified: support.apple.com is not reachable from the build environment, so Apple's own screenshots could not be measured; sizes above stay estimates.

## Round 3 notes

- The filled button is flat accent (no gradient, no glow). The top of the scroll area fades under the back button like the bottom does above the action button.
- The solar wizard collapses its secondary link when a screen has none, so the primary button sits at the same height in both wizards.
- Separators in rows with an icon start at the text (60 px), not right of it. Roofs are two calm rows (name with chevron, count with stepper).
- Narrow charts drop the hour label next to an edge label.
- Morning Studio map labels were raised for TV distance: places 22, water 20, road numbers 19, scale and north 21 (measured in a render with fictional radar data in a temporary copy; the scenario itself is unchanged).
- Apple references: support.apple.com was allowed; its first request answered 429 (rate limit) and further requests were not made, so no side-by-side measurement exists. All sizes stay estimates, except system colours (HIG Color page) and the 44 pt touch target.
- HIGAgentSkills (third-party summary of the HIG, MIT licence for its own material, Apple's text remains Apple's; read as reference only, nothing copied): it confirms the 44 pt minimum hit region and that grouped forms may use a mini switch, but gives no iPhone sizes for switches, rows or list corners. The only size table in it (28/32/44/52/64 pt buttons) is for visionOS, so it is not used here.

## Round 4 notes

- The appliance chart labels every sixth hour on every width (lines stay every three hours); no width-dependent dropping.
- The icon-row separator inset follows `--row-x` (row padding plus icon and gap), so it also starts at the text on the smallest iPhone.
- Map labels in Morning Studio avoid each other, the map edge, the home marker, the time badge, the north arrow and the scale bar: a place name tries above its dot, then below, then is left out. Checked with fictional radar data that put names on the home marker, near the corners and close together; the temporary test copy is not committed.

## Round 5: contrast (computed from the real colour values)

| Text | Light | Dark | Choice |
|---|---|---|---|
| Secondary text (`--label-2`, hints, captions, chart labels, placeholders) | 4.98 on the grey page, 5.31 on a white row (alpha 0.76 instead of Apple's 0.6, which gave 3.3) | 5.95 to 6.36 | Darker than Apple's own secondary label in light, to reach 4.5:1 for text up to 17 pt (HIG Accessibility) |
| Warning text | `#9a4a00`, 5.61 on the page | system orange, 7.6 to 9.4 | Own text colour in light; the system orange gives only 2.1:1 |
| Destructive text | `#d70015`, 4.83 | system red, 4.96 | Own text colour in light; the system red gives 3.2:1 |
| White text on the filled button | 3.5:1 | 3.2:1 | Deliberate: semibold 17 pt text only needs 3:1 as large bold text, and the system blue stays as Apple draws it |
| Blue link text (`Mijn dak staat er niet bij`, time pill when open) | 3.15 to 3.5:1 | system blue on black is higher | Deliberate: system blue is how Apple draws links; it is below 4.5:1 for 17 pt regular text. Open item if the maintainer wants stricter than Apple |
| Pressed-row text | 2.9 to 3.8:1 | 4.6 | Transient state (a finger on the row), not measured against 4.5 |

Rows with a stepper or a text field no longer turn grey while the field has focus; only rows that open something grey while pressed.
