# Appliance setup wizard (design)

Status: **first version built** (Task 031E); the parts marked *not built* are
design only. It builds on the planning
settings of Task 031C (`planning.local.toml`, every value labelled `standard` or
`filled`) and follows the style of the [solar wizard](solar-wizard.md): one
question per screen, no jargon, estimates with a "Don't know" answer, Dutch and
English. Like the solar wizard it starts from the terminal; a button in Habiwise
needs a local Habiwise server, which does not exist yet.

```sh
uv run --locked python -m habiwise.appliance_wizard household.local.toml   
```

## Which appliances are relevant

Advice only helps when an appliance can be **moved in time** and uses **enough
energy** for the move to matter. Everything else is asked about as little as
possible or not at all.

| Kind | Examples | Treatment |
| --- | --- | --- |
| Movable and sizeable | dishwasher, washing machine, dryer, later EV charger | Asked in the wizard, planned with advice |
| Movable but small | robot vacuum (about 50 W), small chargers | Offered, off by default; saves cents, so never nags |
| Fixed, sizeable | induction hob, oven | Not planned. One question for the usual cooking window; counted as fixed use |
| Always on | fridge, router, standby | Not asked. Part of the base load (one estimate, "Don't know" allowed) |
| Small | lamps, TV, kettle, laptop | Never asked, never listed |
| Not controllable here | heat pump, boiler, airco | Out of scope; they appear only as base load until a later task |

Rule of thumb for the list shown in step 1: at least about 0.5 kWh per run and
the household decides when it runs. Maximum stays 8 appliances (existing limit).

## Information per appliance

Only what the planner uses, in the order a person can answer it.

| Field | Asked as | Default / "Don't know" | Origin label |
| --- | --- | --- | --- |
| Which appliance | tap in step 1 | none | filled |
| Finish by | "When must it be done?" | per-appliance default (`finish_by`) | standard or filled |
| Earliest start | "From when may it run?" (for example not at night) | now (**new, not in the planner yet**) | standard or filled |
| Delayed start | "Does it have a delayed-start function?" | assumed no; **only appliances that can wait get advice to start later** (**new**) | filled |
| Energy per run | pick a size or programme, or "Don't know" | default profile | standard or filled |
| Duration | same choice | default profile | standard or filled |

Energy and duration are estimates: a picture-based choice (eco, normal, intensive)
fills the existing `phases`; "Don't know" keeps the documented default. A later
self-learning task (#103) replaces them with measured values and labels them
`learned`. A user entry always wins.

For an EV charger (later) the questions differ: how much must be charged (kWh or
"to what percentage") and when you leave, instead of finish by and size.

Household-level questions, asked once:

- Cooking: when do you usually cook (window), "I don't cook with electricity" removes it.
- Main fuse: standard 25 A, or "Don't know" (a photo hint of the meter box is a later idea).
- Base load: not asked; a default of 300 W with the origin shown.

## Steps

1. **What do you have at home?** Tap your appliances. Large movable ones are
   pre-offered; small ones are not listed. An "Other appliance" tile opens the
   same add-appliance screen with a free name and the fields above.
2. **When must it be done?** One screen per chosen appliance: finish by, from
   when, delayed start, size. Then one screen for cooking times.
3. **This is your day.** A sample plan with your appliances on the price and sun
   curve, with the origin label ("assumed" / "yours") per value. Nothing is
   written until *Save*, which creates or updates `planning.local.toml` and keeps
   unknown comments and values intact where possible.

Reopening the wizard starts at step 3 with what was saved.

## Add appliance: two entry points, one screen

The **add appliance** screen is the same however you arrive:

- From step 1 or later from the wizard's start screen ("Add an appliance").
- From a **detection question** (below), pre-filled with what was observed.

## Detection: "what runs every day around 15:45?"

Backlog issue #103 covers learning from measurements. For the wizard only the
*question* is designed now; the *recognition* is not available yet.

What is honest today:

- Consumption is not measured directly. The available source is net power from
  the Zonneplan P1 at about 5-minute resolution, with solar production mixed in.
  Netting production against consumption needs Growatt data or a P1 dongle.
- With 5-minute data a recurring step (for example +2 kW starting around 15:45 on
  most days) can be seen, but not which appliance it is, and short or small loads
  disappear.
- **Therefore nothing is detected in this task.** The wizard shows no "we noticed"
  text until a detector exists and has enough consistent days.

Design of the question, for when #103 provides a pattern:

- Wording: "Around 15:45 your electricity use goes up most days. What are you doing then?"
- Answers: the appliance list, "Cooking", "Something else", "Ignore". Asking is
  rare, one question at a time; "Ignore" is remembered and the pattern is never asked again.
- An appliance answer opens *Add appliance* pre-filled with the observed time and
  power, labelled `learned` for those values; the person confirms or edits.
- "Cooking" adjusts the cooking window instead of adding an appliance.
- The pattern's measured values never leave the household and are not committed.

## Built, and what is not

Built: the wizard (`python -m habiwise.appliance_wizard`, options `--planning`,
`--lan`, `--port` default 8766, `--no-browser`), `start_after` per appliance in
the planner and `planning_setup.py` that writes the file. The wizard rewrites the
file from its choices and keeps base load and feed-in terms; comments are not
kept. The previous file is kept as `planning.previous.local.toml`. The example
day in step 3 uses invented prices and sun.

Not built: the delayed-start question (the advice cannot yet tell "set a timer"
from "press start", so asking would change nothing), appliances beyond the four
the planner knows, the car, "Add appliance" from a detection question, and all
detection.

## Planner changes this design needs (original list)

- Per-appliance earliest start and a delayed-start flag in `planning_settings.py`
  and the planner `Job.earliest` (today earliest is always "now").
- A `learned` origin alongside `standard` and `filled` (reserved already).
- A writer that updates `planning.local.toml` (today it is only read).

## Open questions

- Is the wizard allowed to ask for the fuse, or is "standard" enough until a meter reading exists?
- Should the robot vacuum appear in the default tiles, given the tiny saving?
