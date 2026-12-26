# Appliance setup wizard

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

The wizard asks one plain question per appliance, a **daily habit**. The habit
sets the times; exact times are optional.

| Habit | Dishwasher | Washer, dryer | Robot vacuum | Times written |
| --- | --- | --- | --- | --- |
| In the daytime, with the sun | yes | yes | yes ("when I am out") | from 09:00, done by 17:00 |
| At night, done by breakfast | yes | no | no | from 21:00, done by 07:00 tomorrow |
| In the evening | no | yes | no | from 17:00, done by 22:00 |
| Does not matter | done by 07:00 tomorrow | done by 22:00 | done by 17:00 | no start limit |

Optional under "Prefer an exact time?": from when (`start_after`, behind a switch
"An earliest start") and done by (`finish_by`, with a Today/Tomorrow choice for
`finish_next_day`), set with the system time picker; the minutes snap to a quarter
hour. Optional under "Do you know how much it uses?": energy per run and
duration. Both are estimates unless the household fills them in, and they stay
labelled `standard` otherwise. A habit is recognised again only by its times;
other times show as "My own times".

A run may **start after midnight** when it must finish tomorrow morning, once
tomorrow's prices and sun are known. Until then the wizard and the advice say they
are waiting and claim nothing about the best moment.

Household-level questions: when you cook (or not electrically); the main fuse is
under "More about your home", optional. Base load is not asked.

## Steps

One question per screen; the progress bar is one continuous line.

1. **What do you have at home?** Icons for the four appliances the planner knows.
2. **When does it usually run?** One screen per chosen appliance, then one for
   cooking.
3. **This is your day.** The appliances planned for today (or tomorrow, late in
   the day, when tomorrow's prices are known) with one plain sentence per
   appliance saying why that moment. Nothing is written until *Save*. The saved
   screen lists what was stored and what Habiwise does with it (shows advice, never
   switches anything on).

The day uses the prices and modelled solar production of the stored
`live.local.json` (`--output-dir`, default as Morning Studio) and makes no
request. Prices and sun are replaced independently by an example that fits the
season when they are missing; the screen says which it used. Why runs often sit
early in the sun: once the sun covers the whole run, later is not cheaper, and the
planner breaks that tie in favour of the earliest start.

Input survives a reload (kept in the browser tab until saved); reopening a saved
file shows its habits.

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

Built: the wizard (`python -m habiwise.appliance_wizard`; `--planning`,
`--output-dir`, `--lan`, `--port` default 8766, `--no-browser`), `start_after`,
`finish_next_day` in the planner and advice, `planning_setup.py` that
writes the file and `planning_preview.py` for the day. The wizard rewrites the
file from its choices and keeps base load and feed-in terms; comments are not
kept. The previous file is kept as `planning.previous.local.toml`.

Not built: the delayed-start question (the advice cannot yet tell "set a timer"
from "press start"), appliances beyond the four the planner knows, the car, "Add appliance" from a detection question, and all detection.

## Open questions

- Should the example day also show the day after tomorrow when it is known?
