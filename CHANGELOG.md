# Changelog

## Unreleased

- Read-only discovery for the Ziggo SmartWifi modem (#106, not confirmed live):
  `python -m habiwise.gateway_discovery` (step 1, no password) and `--login` (step 2, one
  login with `HABIWISE_MODEM_PASSWORD`, fixed list of 13 status pages, always logs out,
  stops at the first refusal). Only reads can be sent; the output holds no addresses,
  serial numbers, Wi-Fi or device names and marks itself unconfirmed. Interface facts follow
  the MIT-licensed community client `liberty-global-gateway`; see
  `docs/integrations/ziggo-modem.md`.
- Network health, first step of Network Intelligence (#106, issue stays open). The opt-in
  `python -m habiwise.network_check network.local.toml` checks reachability, connect time,
  connect failures and DNS every 3 or 6 hours with the standard library, keeps 14 days of
  local history, and reports only problems that last (default two runs) and their
  recovery, once each. A failed check is unknown, never healthy. Addresses and registered
  secrets are redacted before anything is stored. No modem or router adapter yet;
  see `docs/integrations/network-health.md`.
- Network health in the home service (#106): a *Netwerk* source, off by default, runs the
  check every 6 hours. The phone shows what it measures to, the current problems and checks
  that could not run; Studio *Thuis* shows one card only for a lasting problem or one just
  solved, and yields the slot to a due bin card. New `--network-state` option of
  `morning_studio` and `--defaults` of `network_check`. A bad run is re-measured after 5
  minutes (30 minutes after an hour of trouble); problems are dated by their first bad
  measurement; "no internet" outranks the bin card (both show when due) and silences the
  per-source problems on the phone ("Wacht op internet"). Two sources failing to connect
  start an extra network check (at most every 10 minutes); the morning headline says "er is
  geen internet" instead of asking to refresh the snapshot.
- Habiwise runs as a service (#99, first increment). `python -m habiwise.serve`
  refreshes weather, news, radar, Zonneplan and Growatt on their own rhythms (commute
  only after an explicit opt-in and inside the routine window), serves Morning Studio
  to the home network and reloads the snapshot in the open studio every minute. A
  phone pairs once with a six-digit code shown only on the host's screen (valid five
  minutes, one use, locked after five wrong guesses); devices outside the private
  network are refused. New files: `runtime.py`, `home_jobs.py`, `pairing.py`,
  `serve.py`, `qr.py`, `prototypes/pair/`, `prototypes/settings/`. The pairing screen is
  a dark Studio screen with a QR code (own encoder, checked once with OpenCV) and the
  address, reachable from Studio's settings sheet; a paired phone lands on a settings
  page with the solar and appliance wizards under `/setup/`, per-source status in plain
  language (judged on the snapshot, not the exit status), source switches and the list
  of paired devices with removal. Keys cannot be entered from a phone. The wizards use
  relative URLs now and leave back to the settings page. The settings page is laid
  out like iOS Settings and also sets the home address (confirmed before saving), work
  address, work days, commute window, days off and news feeds (`setup_config.py`,
  `config_edit.py`: line-level edits that keep unknown settings, checked by the real
  loaders, previous file kept). The HVC waste calendar is on by default (twice a day,
  needs a Dutch address). `scripts/install_service.py` installs a systemd service
  (Linux, Raspberry Pi) or a scheduled task (Windows); `scripts/measure_service.py`
  measures the service. The live studio no longer falls back to fictional news or
  simulated traffic: without a configuration the News tab says what to switch on and the
  commute tab is left out (`/studio/` also finds its files now). The service adds what it
  knows to the snapshot script, so the studio tells "still fetching", "not set up" ("Koppel
  Zonneplan voor stroomprijzen"), "not working now" and "off" apart, shows one calm empty
  state per tab and drops the rain card when no radar is set up. `serve --import-from FOLDER` copies an existing checkout's settings
  files (names only, nothing overwritten). No new dependency. See
  [Run it at home](docs/running-at-home.md).

- Morning Studio: the bin card (first scene and *Thuis*) shows a pictogram and colour per kind (GFT leaf green,
  paper document blue, PMD bottle orange, residual and other the grey bin); two kinds show both icons.
- Morning Studio: the bin card (first scene and *Thuis*) shows a pictogram and colour per kind (GFT apple core green,
  paper box blue, PMD bottle and can orange, residual a knotted bag, other the grey bin); two kinds show both icons.
  "Ophaaldagen onbekend" is a pale-yellow triangle with a white title (calm, not PMD orange).
  Two kinds in the first scene overlap at near full size. The greeting now follows the same day part as the
  first tab ("Goedenavond" under "Avond"; the day part comes from the routines, not the clock).
- Waste kinds are recognised for the names the HVC app is described to use ("gft & etensresten",
  "restafval", "plastic, blik & drinkpakken", "papier en karton"; unconfirmed against HVC's data) and
  PMD is titled "plastic en blik".
- Waste kind "textiel" (T-shirt, violet) and honest handling of unknown streams: they keep HVC's name with the
  plain bin, never read as restafval, and the card says only that the stream is in the calendar instead of
  "Zet vanavond buiten". Evidence per kind in `docs/integrations/hvc.md`.
- A refresh prints each unrecognised stream title once, locally and by title only (`reportedTitles`),
  so the list of kinds can later be extended from real data. Unrecognised streams and textile show
  "Staat morgen in de afvalkalender" in both scenes.
- Fix: a dishwasher run moved to the household's own habit window (for example a night run
  ending 23:45) no longer carries the price-only baseline's "klaar vóór 18:00" and
  "before dinner" claim; the habit's own deadline replaces it (`readyBefore`,
  `readyBeforeDay: "tomorrow"`). A dishwasher run that the habit or planner moved to later
  is now `dishwasher-planned` ("Vaatwasser om 21:00") instead of "kan nu aan"; `-anytime` is
  only used for a run that starts now. "Goedkoopste stroom" is only said when nothing cheaper exists in the shown prices; a run held inside a habit window reads "Goedkoopste moment vanavond" (`windowLimited`).
- Waste collection in Morning Studio. `python -m habiwise.morning_studio CONFIG
  --refresh-waste` asks HVC for the household's calendar (address lookup, one calendar
  year, the next one only from November, and the stream names), at most every 12 hours
  (2 hours after a failure), and stores dates, kinds and names in the snapshot's new
  `waste` block, never the address. The block lists the upcoming collection days with the
  windows in which a bin card belongs (the evening before from the start of dinner, and
  the morning of the collection until midday, taken from the routines), says how far
  HVC's calendar is known to reach (`coveredUntil`, `endsSoon`) and is `real` for seven
  days, `stale` until five weeks and not shown after that. The studio shows one card per
  day ("GFT en papier buiten zetten", "Worden morgen opgehaald") in the first scene
  during those windows and, on *Thuis*, one bin card beside narrower price and solar charts during
  those windows only (full-width charts and nothing about waste on other days). When the
  calendar is expired, unreachable, from another address or has ended, the same card
  reads "Ophaaldagen onbekend" with one line on the problem, so a missed collection cannot go
  unnoticed (a short outage with a still-valid stored calendar stays silent). The card is one appliance
  column wide, so its edges line up with the third appliance card above it. New
  `habiwise.hvc.fetch_schedule` reports the end of the published calendar instead of
  failing or implying completeness; `fetch_collections` and the CLI are unchanged.
  The maintainer allowed Habiwise to fetch the calendar automatically; HVC's own
  conditions remain unconfirmed (#29), and the home service asks twice a day (a manual run stays opt-in).
- Appliance advice marks a washer, dryer or robot run that quiet hours (before 07:00) kept
  out of a cheaper night with `daytimeOnly`; the studio then says "Goedkoopst overdag"
  instead of "Goedkoopste stroom". The map attribution no longer overlaps the scale bar.
- Morning Studio follows the day (Task 032, #85). A new `context` block in the snapshot
  lists the local date, the day type, the parts of the day (night, morning, midday,
  dinner, evening) with their start and end, tomorrow's day type and the window in which
  commute advice is relevant, so the studio follows the clock without another provider
  request. Dutch public holidays (Easter-based ones calculated; Bevrijdingsdag every five
  years) count as free days; `--routines routines.local.toml` changes workdays, the parts
  of the day and the commute window, switches holidays off and lists single days off.
  Screens (Vandaag): the first scene is named *Ochtend*, *Middag*, *Avond* or *Nacht*;
  commute advice, the stale-travel card and *Onderweg* disappear outside the commute
  window, on weekends, days off and holidays; a free day is greeted; from 20:00 the
  summary describes tomorrow's weather and free day, or says there is no forecast.
  The first scene shows at most three cards chosen for the part of the day (policy in
  `context.cards`, `day_context.select_cards`; no clothing or commute after the morning),
  stands alone centred when there is nothing to show, headlines use whole degrees and say
  "later tot" only when it still gets warmer, and the sky follows sunrise and sunset.
  Appliance cards now read the same everywhere (first scene and Thuis): the machine is
  always in the title ("Vaatwasser om 12:15", "Wasmachine morgen om 12:00", "Vaatwasser kan
  nu aan") and the line gives the planner's reason ("Goedkoopste stroom, klaar om 14:00",
  "Vooral eigen zon, klaar om 15:00"). Fix: a dishwasher or washer whose habit reaches into
  tomorrow ("at night, ready for breakfast") is planned in the evening even when the
  price-only baseline with its 18:00 deadline no longer exists; such cards have the new
  kind `dishwasher-planned` / `washer-planned`.
  The washing machine, dryer and robot vacuum are not started while people sleep when no
  start time is named: earliest 07:00 (`QUIET_START`), so "it does not matter" no longer
  means midnight; a postponed wash starts tomorrow at 07:00 at the earliest. Households
  that name a start (for example 21:00) keep it. Amounts appear only on Thuis. "Vertrek nu"
  and the alternatives compute their arrival from the clock, not from when the estimate was
  retrieved.
  Additive snapshot key, no version change. Not included: school holidays (#28),
  presence detection, other countries' holidays and a calendar.

- Wizard text contrast: darker secondary, warning and destructive text in light mode (4.5:1 and up, computed), and rows with a stepper or a field no longer turn grey while focused.
- Morning Studio map labels no longer overlap each other, the edge, the home marker or the map's own badge and scale. Appliance chart hour labels every six hours; icon-row separators start at the text on small phones.
- Wizard polish: flat accent button, soft fade under the back button, equal button height in both wizards, separators aligned with text, roofs as two calm rows, fewer hour labels on narrow charts. Morning Studio map labels enlarged for TV distance.
- Restyle the wizard controls after the iOS 26 shape language: capsule buttons and segments, 24 px list corners, 63 by 28 switches, a glass back button, a soft fade above the action button, a 24-hour wheel time picker that ignores the browser language, one progress track and one chart style in both wizards, lighter chart grid lines. No pressed highlight on switch rows. Morning Studio: no tab underline, one-line rain chart labels.
- Give both setup wizards one set of iOS-style controls (`prototypes/shared/`,
  [Wizard controls](docs/wizard-controls.md)): switches for on/off questions
  (appliances, cooking, an earliest start), a checkmark list for the daily habit,
  the system time picker instead of a stepper (minutes snap to a quarter hour),
  Today/Tomorrow and day choices as segmented controls, menu rows for mounting and
  shade (shade no longer cycles on tap), a stepper pill for the panel count, light and dark
  appearance, correct accessibility roles with arrow keys, and chart text that
  stays at its real size on a small phone. Morning Studio: text below 23 pt raised to
  23 pt except map labels, the sunset line wraps inside its panel, the "Fictieve route"
  label no longer covers the route attribution. Breaking: the wizards load
  `/controls.css` and `/controls.js` (served from `prototypes/shared`).
- Add measured solar production from Growatt (early, command line, read-only):
  `python -m habiwise.growatt check | fetch | compare`. The token
  (`HABIWISE_GROWATT_TOKEN`, optional `HABIWISE_GROWATT_SERVER` from a fixed list) lives
  in the credential file. `fetch` stores daily energy and five-minute power in
  `growatt.local.sqlite` with spaced, never-retried requests, a five-minute minimum
  between runs and a one-hour pause after a rate-limit or API error; `compare` sets
  measured against forecast hours. Offline tests only; the V1 response shapes are
  unverified against a live account, and household consumption is not available
  from this data. See [docs/integrations/growatt.md](docs/integrations/growatt.md).

- Planner tie-break: between equally cheap starts that the sun fully covers, the run now
  sits where the sun has the most spare (not simply the earliest start); without sun the
  earliest start stays.
- Add the appliance setup wizard (Task 031E, #103 design only), first version.
  `python -m habiwise.appliance_wizard household.local.toml` starts a short-lived
  local web page that writes `planning.local.toml`, in Dutch or English. Per
  appliance it asks a daily habit in plain words (daytime with the sun, at night
  ready for breakfast, in the evening, does not matter); exact times, the energy
  per run and the duration are optional. It also asks when you cook and, under
  "more about your home", the main fuse. The last screen plans your appliances for
  today or, late in the day, tomorrow, from the prices and the modelled solar
  production in the stored `live.local.json` (`--output-dir`, no request is made);
  what is missing is replaced by an example that fits the season and says so.
  New optional `appliances.<id>.start_after` (a quarter hour) and
  `appliances.<id>.finish_next_day` (the run ends by `finish_by` tomorrow morning).
  Runs may start after midnight when tomorrow's prices and sun are known; the advice
  cards get `params.startDay`/`finishDay` and print "(morgen)", and until tomorrow is
  known such an appliance is listed in `household.planning.awaitingTomorrow` with no
  claim about the best moment. Values the household leaves untouched
  are not written and stay `standard`; unasked values are kept and the previous
  file is kept as `planning.previous.local.toml`. Not included: delayed-start
  handling, other appliances or a car and any detection
  of appliances from consumption (backlog #103 needs real consumption data).
- Plan appliances together by the cost of the whole programme (Task 031C, #93). With
  a fresh `solarProduction` block the dishwasher, washing machine and, when listed in
  the optional `--planning planning.local.toml`, a dryer and a robot vacuum are placed
  by a pure planner (`appliance_planner.py`): per quarter hour the program's power
  profile draws on possible solar surplus (modelled gross production minus base load,
  cooking and earlier runs), valued at the feed-in price it replaces, and the rest on the
  purchase price; net import stays within the main fuse. The earlier threshold and price
  guard rules (and the `dryer-solar` / `robot-vacuum-solar` kinds) are gone. New kinds
  `dryer-today` and `robot-vacuum-today`, additive `params.solar` (`basis`, `baseLoadW`,
  `covers`), reason `planned-cost`, and `household.planning` with the settings and their
  origin. Settings and origins live in `planning_settings.py` (example:
  `planning.example.toml`); all defaults, including a feed-in price of market + €0.02 +
  10 %, a 25 A single-phase fuse, 2.5 kW cooking from 17:30 to 19:30 and a 2.5 kW dryer,
  are labelled assumptions and the feed-in price is unverified. Without a fresh
  forecast the advice is the unchanged price-only advice. Thuis shows one *Dagplanning*
  card from three planned appliances. Not included: a *Gestart* button, detecting a
  running appliance from consumption, P1 or Growatt sources and car charging.
- The solar file takes an optional `shade` (`none` or `some`) per array. The
  wizard saves it; the forecast does not count it yet.
- Add the visual solar setup wizard (Task 031D, #94), first version.
  `python -m habiwise.solar_wizard household.local.toml` starts a short-lived local
  web page that writes the same `solar.local.toml` the forecast reads, in three
  steps and the device's language (Dutch or English): confirm your home on a
  north-up aerial photo with its cadastral parcel, tap the roofs with panels and
  set their number (direction and slope from 3DBAG), and see your solar day before
  saving. A compass covers missing roof data and homes outside the Netherlands.
  Panel and inverter power may be left estimated; every value keeps its source,
  nothing is written without confirmation and the previous file is kept. `--lan`
  optionally serves a phone on your own network.

- Show modelled solar production in Morning Studio (Task 031B, #92). `morning_studio
  --solar solar.local.toml` adds a separate `solarProduction` snapshot block built by
  Python (hourly gross output in W and Wh with ten-minute slices, a clear-sky reference,
  per-day totals, provenance and sources); the page only adds up and words it, with no
  physics and no request. Weer shows the expected output under each hour of the weather
  strip and Dutch statements (best moment, energy still to come, full day only when
  complete); Thuis adds an hourly production chart under the price chart on exactly the
  same time axis, now marker and midnight divider. Nothing is shown without an
  installation; unknown hours stay empty. The single Open-Meteo request now also asks for
  the elapsed hours of the day (`past_hours=26`, same call weight), stored as `earlier`
  model estimates, never measurements, so today's full-day total can be complete. The
  stored snapshot gains `weather.earlier` (additive). Sources sheet lists the
  computation. The Thuis layout adapts to the content (advice, prices and solar render
  independently, compact unavailable lines), and an unavailable radar now reads
  "Neerslagverwachting niet beschikbaar" instead of implying dry weather.
  Fixed: solar freshness is judged after the weather request (a fresh forecast no
  longer reads as stale when the clock advances during the fetch, regression-tested);
  the solar chart heading shows the modelled energy of the visible 24 hours with the
  power scale stated separately; household advice descriptions get two lines.

- Add the solar forecast engine (Task 031A, #91): a provider-neutral, local
  `solar.local.toml` installation (arrays with capacity, azimuth clockwise from true
  north, tilt, mounting, losses; independent or shared inverters; per-value provenance
  confirmed, derived, estimated or assumed), a small published-model chain (Hay-Davies,
  ASHRAE, Sandia cell temperature, PVWatts DC and inverter with clipping, Ineichen-Perez
  clear sky) implemented without a new dependency and checked against pvlib 0.16.1, and
  `python -m habiwise.solar_forecast` reporting gross production for today and tomorrow
  from the stored weather, with per-array and per-hour detail, honest unknown, night and
  partial-day states and a clear-sky reference. The Morning Studio snapshot's hourly
  records gain `globalHorizontalIrradianceWm2`, `directNormalIrradianceWm2` and
  `diffuseHorizontalIrradianceWm2` (additive; refresh once to store them). No new
  requests. See the [guide](docs/solar-forecast.md).

- Add one shared geographic basemap to Morning Studio (Task 030): a provider-neutral
  `basemap` model and a PDOK BRT Achtergrondkaart adapter (vector tiles in the Dutch RD
  grid, no key, CC BY 4.0, attribution shown) replace the Natural Earth background in
  Weer and add a map under the Onderweg route. Tiles and the composed map are cached for
  30 days and fetched only by `--refresh-radar` and `--refresh-commute` (at most 16
  tiles); the page stays offline. Radar cells, map and route share one local plane, so
  nothing is stretched. Combining HERE routes with the PDOK map follows HERE Platform
  Terms section 2(a)(iii) with attribution; `base_map = false` in `commute.local.toml`
  keeps the route-only drawing. The precipitation chart now shows measured or forecast
  zero precipitation (green, legend "Droog") distinctly from missing data (hatched), and
  the two-line umbrella advice card no longer truncates. The North Sea, Wadden Sea and
  tidal flats are now drawn as water (the BRT `nederland` layer is an underlay that
  covers the sea; only `zee` and `droogvallend` were missing) and polygon holes such as
  islands are preserved (map schema 2; older stored maps are rebuilt from cached tiles). The map has more land/water
  contrast. Fresh data no longer shows green dots or provider labels (stale,
  unavailable and simulated data are still flagged), screens show short Dutch messages
  instead of command-line instructions, and a new **Bronnen & licenties** sheet in the
  settings lists every source, licence and modification, while compact attributions
  (Open-Meteo link, KNMI, Kadaster, HERE, publishers) stay where required. See the
  [guide](docs/integrations/pdok-basemap.md).

- Add real rain radar to Morning Studio (Task 030): a provider-neutral precipitation
  model (observed versus forecast steps, mm/h, freshness, provenance, rain advice that
  never turns missing data into dry weather), a KNMI `radar_forecast` 2.0 adapter (one
  file, three requests per refresh, cooldown 5 minutes, own Open Data API key
  `HABIWISE_KNMI_OPEN_DATA_API_KEY`), `--radar` and `--refresh-radar`, a bundled
  Natural Earth base map, and a redesigned Weer scene with a two-hour chart, a practical
  statement and an animated regional radar. New optional dependency `h5py` (extra
  `radar`). See [guide](docs/integrations/knmi-radar.md).

- Refine news relevance and presentation (Task 029): articles older than 24 hours
  (`national` scope) or 48 hours (other scopes) are left out by default, overridable
  per source with `max_age_hours`, and a source is never padded with old articles.
  Sources can opt in to photographs with `photos = true` (and an optional
  `photo_credit`): at most ten photograph requests per refresh, each photograph
  fetched once and kept as a local file next to the snapshot, so the studio still
  renders offline. The featured article is then photo-led with a dark translucent
  panel for headline, publisher and age; without a photograph the typography-led
  card remains. Photographs stay off by default pending publisher permission
  (issue #87).
- Bring real news into Morning Studio (Task 029): a provider-neutral news model
  (`habiwise.news`), an RSS 2.0 adapter (`habiwise.rss_news`), local source
  configuration (`news.local.toml`, see `news.example.toml`) and a `news` block in
  the studio snapshot. `python -m habiwise.morning_studio ... --news FILE
  --refresh-news` makes at most one request per enabled feed and none for a feed
  asked less than 30 minutes ago, failed attempts included, with conditional
  requests, no redirects, no retries and a size cap. The last result is kept when
  a request fails and labelled real (60 minutes), stale (12 hours) or dropped, per
  source. Selection is deterministic: recent, duplicate-free, sources take turns
  in priority order. The **Nieuws** scene keeps the lead-and-list carousel with a
  typography-led lead, optional local logo, status chip and a real link to the
  publisher's page; a configured news file never falls back to fictional news.
  Headlines, times, publisher names and links are used under the publishers'
  RSS terms; introductions, photographs and logos stay optional pending
  permission (issue #87); the feeds' descriptions often hold the complete article
  and are never stored in full. The maintainer's live smoke test with NOS and
  NH Nieuws succeeded. `scripts/news_discovery.py` gives a bounded look at
  feeds. Verified feed findings and usage conditions:
  [News feeds](docs/integrations/news-rss.md). No database, scheduler or new
  dependency; no Noordhollands Dagblad.
- Add a read-only commute estimate (Tasks 028B and 028C, still in review):
  `python -m habiwise.commute_cli` combines HERE Routing API v8 estimates
  (current, typical and free-flow duration, alternatives, your preferred route
  through `via` waypoints, optional later departures) with NDW traffic events
  that are valid, on the route and in your direction. Provider data is
  translated into a neutral model (`habiwise.commute`) by the adapters
  `habiwise.here_routing` and `habiwise.ndw_situations`. At most four HERE
  requests per explicit `--live` run, no retries, a stop at the first failure,
  missing values shown as unavailable, nothing from HERE stored, no coordinates
  or provider text in the output. New private setting `HABIWISE_HERE_API_KEY`.
  The discovery script `scripts/here_routing_discovery.py` and its
  [report](docs/integrations/here-routing.md) record the maintainer's live
  smoke test. No scheduler, database, new dependency, EV routing or Morning
  Studio change. [Commute guide](docs/commute.md)
- Polish Morning Studio (Task 028G): incident cards are shorter (*Ongeval gemeld op je route*, the uncertainty stays in the explanation), suspected causes use a traffic icon and are omitted when not actionable, *Snelste* only labels a route when no displayed alternative is faster, *Normaal 48 min* replaces the longer comparison, and the price chart drops appliance highlighting for a *morgen* day divider.
- Refine Morning Studio (Task 028F): the traffic screen shows journey time,
  arrival and the difference with typical first, with compact alternatives (road
  shields); later departures moved into the advice explanation; stale commute
  data is dimmed and never leads the advice; the map overlay text is gone. The
  household chart is now a rolling 24-hour window from the current quarter hour
  that includes tomorrow's published prices and leaves unknown intervals empty.
  Fixed advice sheets being dimmed by the news-card gradient.
- Show the commute in Morning Studio (Task 028E): `python -m
  habiwise.morning_studio ... --commute FILE --refresh-commute` makes one bounded
  request set (at most every ten minutes) and stores a display-neutral `commute`
  block: travel time, expected arrival, typical duration, your route,
  alternatives, later departures by arrival time, the advice and its cause as
  codes, and a route drawing in local metres (no coordinates). The studio shows
  the departure advice first on the morning screen and a new true-shape route
  drawing on the traffic screen, replacing the hand-drawn map. Real data is
  labelled fresh for 15 minutes and stale up to two hours, then dropped; a
  configured commute never falls back to simulated traffic. Reported situations
  appear only when relevant and are never presented as proven causes. Later
  departures are no longer labelled "same route", a latest arrival that has
  passed is reported as missed instead of moved to tomorrow, and the
  demonstration's "work from home first" advice compares arrival times. The map
  investigation (HERE rendering, MapKit, terms) is in the
  [commute guide](docs/commute.md#map-display). The 028D live smoke test passed.
- Add a departure advisor to the commute command (Task 028D):
  `habiwise.departure_advisor` recommends leave now, take the alternative,
  work from home first and leave later, or expect significant delays by
  comparing estimated arrival times of your route, alternatives and later
  departures, with documented thresholds and an optional `--arrive-by HH:MM`.
  Causes are reported, possible or unknown, never invented. Corrects 028C:
  NDW situations with unknown direction are kept apart from confirmed
  same-direction ones, and records of one NDW situation are shown once.
  Breaking change to the unstable commute model: `EventsOnRoute.candidates`
  became `confirmed` and `unconfirmed` situations. No new dependency.
- Add an NDW traffic data discovery report (Task 028A):
  [docs/integrations/ndw-traffic.md](docs/integrations/ndw-traffic.md) and the
  offline analysis script `scripts/ndw_discovery.py`. Exploratory only: no
  integration, no polling, no new dependency and no user-facing change.
- Connect the Morning Studio to actual household data (Task 027). The
  **Vandaag (lokaal)** mode now shows the snapshot's Open-Meteo forecast
  (temperature, feels-like, condition, wind, hourly strip), clothing, umbrella
  or raincoat and frost advice, a weather-dependent opening line and background,
  the solar times, and today's Zonneplan quarter-hour prices with dishwasher and
  washing-machine start times. `habiwise.energy_briefing` reads the Zonneplan
  cache offline and never requests or writes it; tomorrow's prices are used only
  once published, never estimated. The snapshot gains a `household` block,
  `--zonneplan-cache` and a WMO-derived `condition` and `freshUntil` in the
  weather block. The studio re-checks freshness every minute and shows stale or
  unavailable data as such, never as demonstration data; mobility and news stay
  simulated and labelled, waste reminders are hidden. The seven scenarios are
  unchanged. Breaking changes to the unstable briefing contract:
  `household.tariffs.today.hourly` became `slots[]` and `household.nowHour`
  became `nowMin`. Zero or negative prices never postpone the washing; appliance
  advice expires at its recommended start; the price marker follows the clock;
  after 13:00 a missing tomorrow reads as unknown. After the first real-data
  smoke test: morning cards move up as a notification stack, morning appliance
  cards give the start time without savings, the price chart places bars, hour
  labels and the *nu* marker on one time axis (fixing a misplaced marker and
  showing missing intervals as gaps) without the *eten* marker, the travel
  summary wraps inside its panel, the news list moves up as the lead slides
  out, and the audio ramp switch sits next to the volume with a one-line
  explanation when on. The tab bar's white capsule always marks the scene on
  screen; keyboard focus is a separate outline.
  No new dependency.
  [Morning Studio](docs/morning-studio.md#actual-household-mode)

- Add live weather to the Morning Studio snapshot. `python -m habiwise.morning_studio`
  now writes `live.local.json` beside `live.local.js` and re-evaluates the stored
  forecast offline. `--refresh` makes at most one Open-Meteo request, and none
  within 15 minutes of the previous attempt, also across `--simulate`, which
  stores a labelled demonstration forecast. A forecast stored for other home
  coordinates is never shown as current. The presentation-neutral weather block
  carries current conditions, a 12-hour outlook, future hourly points, clothing,
  rain and frost advice and a real, stale, unavailable or simulated provenance.
  `--output` is replaced by `--output-dir` (unstable contract). The studio's
  presentation is unchanged. Documents the minimal Zonneplan tariff path.
  [Local data snapshot](docs/morning-studio.md#local-data-snapshot)

- Add the Morning Studio prototype (Task 025): a Dutch, TV-style morning
  briefing for a future Apple TV app that runs locally and offline in Edge.
  Five scenes (morning, weather, mobility, household, news) rotate automatically
  and can be browsed with a Siri Remote-like keyboard focus model, paused and
  explained per advice. Seven demonstration scenarios run on clearly labelled
  simulated data. `python -m habiwise.morning_studio` optionally writes an
  ignored local snapshot with today's solar times, calculated offline. Includes
  a design specification and a SwiftUI migration outline. The briefing contract
  is unstable. No new dependency or provider request.
  [Morning Studio](docs/morning-studio.md) ·
  [Design specification](docs/morning-studio-design.md)

- Refine the Morning Studio design after review (Task 025, PR #79). Urgent advice
  stays visible while other relevant advice and the news lead story rotate.
  Certainty badges are gone from cards; the wording and the explanation sheet
  carry it. Sunrise and sunset move from the opening screen to the weather
  scene. The weather layout no longer overflows, household appliances share one
  card style in time order, and traffic events read as plain sentences. The
  mobility scene shows a hand-drawn, simplified route map with Dutch road shields
  and two alternative routes; it is not a map service or routing. The news scene
  leads with one rotating story with a drawn illustration, summary and source.
  Breaking changes to the unstable briefing contract (still `0.1.0`):
  `morning.advice` holds all relevant advice with `pinned`, `morning.solar` moved
  to `weather.solar`, `mobility.alternative` became `mobility.alternatives[]`,
  and route segments and news items gained `path` and `art`. Background animation
  is unchanged (#80). No new dependency or provider request.

- Complete the Zonneplan fair-use handling (Task 024A, additional work on #76).
  A persisted HTTP 429 pause now stops `login`, `select` and `refresh` before any
  prompt or request, while the cache-only `show` stays available. A 429 met by
  `login` or `select` is persisted like one met by `refresh`. A valid
  `Retry-After` is honored in full instead of being capped at 24 hours; a missing
  or invalid value keeps the 15-minute fallback. A window with zero totals and an
  explicit null `energy_delivered_sum` is reported unavailable rather than as a
  measured zero. Offline tests only. See the
  [Zonneplan guide](docs/integrations/zonneplan.md#fair-use-and-caching).
- Add the Zonneplan energy integration and portable local credentials (Task 024,
  #75, #76; part of #6). `python -m habiwise.zonneplan` logs in with the App
  API's OAuth authorization-code flow with PKCE and an emailed one-time code,
  keeps the rotating tokens in the credential file and selects one household
  without querying other addresses. It reads net power, P1 electricity and gas
  totals, quarter-hour electricity prices, the daily gas price and the provider's
  sustainability score into one shared local cache. `show` is cache-only and makes
  no request; `refresh` fetches only the requested sections and only when their
  conservative minimum interval has passed (5, 15 and 60 minutes for the meter
  sections, tariffs until their intervals expire), stops on failure and honors
  HTTP 429 `Retry-After`. Interval-based readings use new provider-independent
  records in `habiwise.energy` rather than the weather observation models. The
  optional `.local.env` (path in `HABIWISE_CREDENTIALS_FILE`, example in
  `.local.env.example`) can also supply the KNMI keys without changing their
  names or precedence; updates preserve other lines and replace the file
  atomically with owner-only permissions. Automated tests and guarded children
  never read it. Loaded Zonneplan tokens are redacted from protected output like
  the KNMI keys. No dependency, schema or database change. Offline tests only: no
  live request, real credential or OTP challenge was used, and Zonneplan's usage
  conditions for recurring use are unverified. README, [configuration](docs/configuration.md#local-credentials)
  and the [Zonneplan guide](docs/integrations/zonneplan.md) describe usage and
  limits.

- Close the isolation log reporting gap (Task 023D.7, #68). A permitted Python
  child started with a reduced environment, one without the violation-log variable
  or with it empty or pointing elsewhere, could catch a blocked network attempt and
  leave the enclosing validation run green. The log is now fixed when the guard
  installs and written into every permitted child's environment, through any number
  of generations. A guard without a writable log does not start, and a violation
  that cannot be recorded ends the process with status 97. Self-tests that provoke
  violations on purpose run in an explicit nested boundary with a log of their own.
  Test infrastructure only: no production, schema or dependency change.

- Correct the final accounting and validation findings (Task 023D.6, #65, #66,
  #67, #68). `Unrecorded responses` now counts only provider responses that
  arrived (of any HTTP status) and could not be recorded, so a timeout followed
  by a retry that the clock refuses is one dispatched request and no unrecorded
  response; a dispatched request stays counted. A retention transaction that the
  clock refuses at commit still rolls back, and the command now reports it and
  exits with status 3 instead of 0, keeping the acquisition that committed and
  starting nothing further; a retention skipped by policy is unchanged. The
  isolation harness no longer has a setting that enables child processes: it
  permits only a Python child that still loads the guard (not with `-I`, `-E` or
  `-S`) and one verified PowerShell fake-executable script, and rewrites the
  child's environment. The benchmark scripts label the platform without starting
  a process and run under the harness unchanged. CI runs the suite through the
  harness, requires the platform-specific tests to have run rather than skipped
  and checks the native `struct timex` layout on Ubuntu. No dependency or
  schema change. [Validation status](docs/validation-status.md) ·
  [Time integrity](docs/time-integrity.md)

- Make the time-integrity enforcement exact at the provider boundary (Task
  023D.4, #65, #66, #68). The clock is decided again immediately before
  every provider dispatch, not only at reservation: a step after a reservation
  now stops the request before any transport work (`Reserved but not dispatched`,
  exit status 3, hold and gate kept, no failure invented) in the loops and in the
  EDR, WOW and MQTT transports. A dispatched request stays counted whatever became
  of its response (`Unrecorded responses`). Every durable write is rechecked at
  commit and rolled back when the clock stopped being trustworthy, and settlement
  after an untrusted clock is allowed only for records this invocation created
  (in-memory ownership tokens; no schema change). `recover-knmi --admit
  --repair-future-cursor` now also caps the local planning stamps of untouched
  recovery work that a fast clock placed in the future, without deleting,
  backdating or rewriting any provider evidence. `protected_output` contexts that
  overlap share one redacting stream pair and redact a key split across writes
  (#65). The Windows validation helper compares the station case-sensitively
  (#68). The `struct timex` layout is pinned by tests and a read-only Linux probe
  test was added; the production ABI is unchanged. The shipped benchmark scripts
  were repaired, a time-integrity benchmark was added and a test guards their
  tracer signature. The test harness resolves the platform query before it blocks
  processes. The archive schema stays at version 1 and no dependency changed.
  Offline only: no provider, broker or time service was contacted, and no
  Raspberry Pi or live validation was performed (#50 remains open). Awaiting
  independent targeted review.
  [Time integrity](docs/time-integrity.md)

- Correct the Task 023D hardening after independent review (Task 023D.2, #65,
  #66, #68). Time integrity now fails closed: only a clock that the kernel
  reports as synchronized is trusted, a missing or unreadable report is
  `unknown` and refuses reception, admission and acquisition, and only a trusted
  clock may prune or delete history. `--trust-clock` is now a per-invocation
  operator attestation for reception, admission and acquisition that can no
  longer override a step, an implausible date, provider data ahead of the clock,
  an explicit unsynchronized report or recorded history. The time anchor is
  immutable for an invocation and a detected step latches. Every durable archive
  write names a time operation and is authorized inside its own write
  transaction with fresh evidence, including receipt-side pruning at capacity,
  which now defers instead of deleting history. In-flight accounting (holds,
  failure streaks) is still recorded after a step, but a response that arrives
  after one is not stored and no availability stamp is invented. Every clock
  refusal now exits with status 3, and `Unrecorded responses` is reported.
  Recovery scopes whose scan cursor lies ahead of the clock are held, and
  `recover-knmi --admit --repair-future-cursor` is a new explicit,
  non-destructive repair. The marker-file probe is replaced by a read-only
  `adjtimex` reading (not yet validated on Linux). Behavior changes: hosts
  without evidence, including Windows, now need `--trust-clock` for durable
  commands, where previously they ran. The credential redactor now covers every
  exception and output boundary, with a broad handler that prints only the
  exception type (#65). A refused `process-knmi --expect-group` is mutation-free
  and skips housekeeping, and the Windows validation procedure was corrected and
  tested (#68). The archive schema stays at version 1. The offline suite runs under
  an in-process network guard and, in the validation run, inside a
  self-verifying wrapper that also isolates Python child processes. No
  provider, broker or time service was contacted.
  [Time integrity](docs/time-integrity.md) ·
  [Validation status](docs/validation-status.md)

- Restore a product-oriented README Weather Intelligence section built around
  three questions (what is happening outside, what is coming next and what it
  means for your home), with repository-hosted illustrations that render in
  light and dark themes. Planned capabilities are labelled as planned and
  technical detail stays in the existing guides. Documentation only (Task 023D
  package E).

- Add operational hardening and time integrity (Task 023D, #65, #66, #67, #68).
  Each command now stamps durable state from one anchored clock and refuses
  time-dependent writes when the system clock is not trustworthy, with exit
  status 3 before anything is written. Reading and previewing always work. New
  `time-status` command and per-run `--trust-clock` option (new CLI surface). The
  clock policy was rewritten in Task 023D.2 (see above).
  `process-knmi --expect-group` confirms the previewed group inside the
  reservation transaction and refuses without requesting when it changed;
  previews show `origin` and `group` (#68). Both configured KNMI keys are
  rejected as station or parameter values and redacted in every command, and
  unexpected exceptions print only their type (#65). One MQTT message limit of
  100 now applies to every reception path; the former 1,000 bound for sessions
  is reduced (#67). Behavior change: a station option that contains a
  configured key is now rejected in preview and status commands instead of
  being redacted. The archive schema stays at version 1. Automated coverage is
  offline with injected clocks and no network access. No Raspberry Pi or live
  validation was performed and #50 remains open. Awaiting independent review.
  [Time integrity](docs/time-integrity.md)

- Add automatic gap recovery and reconciliation for KNMI collection (#44).
  `collect-knmi` runs a bounded session with classified MQTT failures,
  bounded reconnect backoff with jitter and persisted holds. `recover-knmi`
  previews or admits bounded recovery work for missing ten-minute ticks within
  the seven-day horizon, revisits partial and incomplete data with cooldowns and
  schedules recent reconciliation for all established scopes after a lost
  broker session. Sweeps align to the reporting grid, retain their place across
  restarts, and respect the recovery horizon and revisit cooldowns. Both
  commands reject configured credentials entered as station IDs. Immediate
  MQTT disconnects retain reconnect escalation. Recovery reuses the work
  model and shared request gate, never fabricates events or contacts the provider
  while planning. Persistent fairness alternates priority and longest-waiting
  work. Schema v1 evolves again (new `recovery_scopes` and `collection_state`
  tables, acquisition kind `recovery`): earlier development archives, including
  the Task 023B layout, are rejected unchanged and need a fresh path. Automated
  coverage is offline. The maintainer validated the workflow live on Windows
  within two MQTT connections and three EDR requests: a genuine event was
  acquired, a three-hour gap was admitted offline and then fetched, a
  resumed session received a second event that merged into pending recovery
  work, and the archive passed integrity checks. Broker redelivery,
  expired-session recovery, reconnect backoff, provider failures and
  Raspberry Pi operation remain unverified (#44). Follow-ups: #65, #66, #67
  and #68. [Gap recovery guide](docs/weather-data-recovery.md#live-validation-evidence)

- Add event-driven KNMI observation collection with explicit, bounded
  `receive-knmi`, `process-knmi` and `event-status` archive commands. Events
  are committed before manual QoS 1 acknowledgement and deduplicated by
  CloudEvents source and ID. Work for the selected stations and parameters is
  coalesced into closed-tick EDR requests, prioritized, retried within bounds
  and revisited for corrections. Only archived responses with missing ticks
  use the data-availability budget. Event admission is bounded, and event
  snapshots keep provenance separately from historical resume checkpoints.
  `refresh-knmi`, `process-knmi` and `import-knmi` share one KNMI request gate per archive;
  historical imports therefore space requests by ten seconds instead of four
  and defer across processes. Schema v1 evolves again: earlier development
  archives, including the initial Task 023B layout, are rejected unchanged and need a
  fresh path. Automated coverage is offline; maintainer live validation is
  pending (#44). [Weather data collection](docs/weather-data-collection.md)

- Add a bounded MQTT diagnostic for KNMI ten-minute observation file events
  with an offline subscription preview and an explicit live session. Automated
  coverage is offline. The maintainer verified both event types on Windows.
  Use the filename timestamp as the interval end for this dataset version,
  as verified against the source NetCDF file and EDR (#44).
  [KNMI notification guide](docs/integrations/knmi-notifications.md)

- Add an explicit KNMI observation refresh cycle with offline preview and status,
  shared archive freshness, concurrent request deduplication and persistent
  spacing and backoff. The current development schema stays at v1 and requires
  a fresh archive path (#44). The maintainer validated refresh on Windows with
  live KNMI EDR data.
  [KNMI refresh guide](docs/integrations/knmi-edr.md#refresh-selected-observations)

- Add resumable historical KNMI EDR imports with offline scope preview and
  record successful maintainer live validation on Windows. Stream selected
  WOW historical observations from local monthly gzip files, retaining source
  UUIDs, timestamps and reported locations. Earlier development archives are
  preserved and require a fresh path for the evolved schema v1 (#43).
  [Observation archive guide](docs/observation-archive.md)

- Adopt “Evolve before release. Migrate after release.” for persisted formats
  and internal contracts. [Engineering principles](docs/principles.md)

- Fill uncovered compass sectors in an oversubscribed local station network
  by replacing redundant picks within the initial radius (#57).
  [Station discovery guide](docs/integrations/weather-stations.md)

- Reject observation validity later than retrieval in WOW snapshots and new
  archive ingestion. Preserve nominal WOW bucket ends and timestamps already
  recorded by the corresponding development layout (#53).
  [Observation archive guide](docs/observation-archive.md)

- Add `stats --lightweight` to report exact archive record counts without
  calculating observation revision runs (#55).
  [Observation archive guide](docs/observation-archive.md)

- Paginate broad observation archive queries using the existing SQLite
  indexes, preserving latest and historical revision results (#54).
  [Observation archive guide](docs/observation-archive.md)

- Identify invalid options, missing arguments and unsupported choices in CLI
  diagnostics while keeping supplied values private. Report invalid archive
  and solar timestamps with UTC offset guidance (#56).

- Block unintended network access in ordinary pytest runs and share the
  in-memory redirect fixture across the provider transport tests (#49).
  [Offline test guide](CONTRIBUTING.md#offline-tests)

- Reject malformed UTC offsets in archive query bounds and retrieval cutoffs.
  Record Windows live archive validation and synthetic SQLite measurements
  through one million logical observations (#42).
  [Observation archive guide](docs/observation-archive.md)

- Added a local SQLite archive for selected station metadata and observations.
  Transactional ingestion preserves measurement revisions and retrieval times.
  The archive CLI supports offline inspection and explicit KNMI and WOW
  ingestion covered by offline tests (#42).
  [Observation archive guide](docs/observation-archive.md)

- Reject expired Open-Meteo forecast windows and current estimates outside the
  30-minute freshness tolerance. Keep the 48 source forecast points and mark
  elapsed points when an accepted response crosses an hour boundary.
- Reject malformed KNMI UTC offsets before normalization and escape station
  text that the terminal encoding cannot represent. Keep PDOK address
  requests on the documented HTTPS endpoint by rejecting redirects.
- Add offline regressions for measurement units and timing, geographic and
  recent measurement coverage, provider request privacy, cache replacement
  failures and repeatable HVC fixtures.

- Refined geographic station selection to keep a local core, reserve an
  official reference where eligible and expand to fill uncovered sectors
  within the configured limits. Compact output separates geographic and
  recent measurement coverage. Use `--verbose` for variable and exclusion
  details. Discovery uses fixed credential and configuration diagnostics.
  The maintainer verified combined KNMI EDR and WOW discovery on Windows at
  the pre-hardening baseline (#41). See the [validation record](docs/integrations/weather-stations.md#maintainer-live-validation).

- Added on-demand geographic station discovery and selection from the local
  Home Profile, with compass coverage, configurable radius, per-variable
  freshness and manual station preferences (#41).

- Added an on-demand WOW CLI for one bundled snapshot of community and
  official stations. It summarizes nine measurement types and station coverage.
  Offline tests cover the adapter. The maintainer verified retrieval and
  normalization of 1,282 stations on Windows on 2026-12-14 (#40).

- Added an on-demand KNMI EDR CLI for the official station catalogue and
  recent station measurements. The maintainer verified catalogue retrieval
  and nine Berkhout measurement parameters on Windows on 2026-12-14. The
  pressure mappings await live confirmation (#39).
- Kept station coordinates internal and redacted reflected credentials in
  quality flags before escaping terminal control characters. The CLI
  reports HTTP 404 and explicitly partial catalogues as provider errors.

- Added internal contracts for station metadata and weather observations,
  including measurement intervals, quality flags and distinct precipitation
  amounts, intensities and cumulative totals (#38).

- Added an on-demand Open-Meteo weather CLI with model-derived current
  conditions and a 48-hour hourly forecast from KNMI HARMONIE AROME Netherlands,
  using the shared Home Profile. The provider integration is covered by mocked
  tests and was live-tested on Windows on 2026-12-13 for one household (#36).

- Updated the product feature overview and documentation consistency checks.

- Added offline solar position, daily daylight and twilight, solar paths, and
  remaining daylight calculations through the Home Profile and solar CLI.

- Fixed Windows home timezone support with the locked `tzdata` dependency
  and added separate diagnostics for unavailable timezone data and invalid
  timezone identifiers.
- Allowed uv 0.13.9 through the remaining 0.13.x releases for local development.
  CI runs locked checks on Linux and Windows under the required `checks` status.

- Added an HVC waste collection CLI using the shared Dutch home address and
  timezone. The adapter is tested against mocked website responses.
  Standalone access was verified for one household on 2026-12-13;
  acceptable recurring automated use and broader verification remain pending (#29).

- Enforced BAG house number and suffix rules for Dutch addresses. Address
  resolution and cache reuse now preserve exact suffix casing.

- Added an optional local home profile and an explicit Dutch address
  resolution command backed by PDOK Locatieserver. Matching resolved profiles
  can be reused offline alongside manually configured coordinates.

- Reworked the README as a product landing page, moved technical setup
  into dedicated guides and established a repository documentation policy.

- Added local TOML startup configuration and explicit adapter routing.
  The fictional example runs two independent simulator instances and includes
  a disabled integration. Configuration errors identify invalid fields, and
  discovery isolates adapter initialization and read failures.

- Added read-only discovery for configured temperature and relative humidity
  capabilities, including source identity, availability and integration
  failure reporting. A deterministic simulator and runnable example are included.
- Added the initial installable Python package, locked development tooling and
  CI validation.
- Documented contribution, security and compatibility policies.
