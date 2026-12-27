# System overview

One picture of how Habiwise is built **today**, on `main`. It is a modular
monolith with hexagonal boundaries: the core knows rules and neutral values,
adapters translate providers, and thin entry points start bounded work. The
[architecture charter](architecture.md) holds the rules behind it; the
[feature guide](features.md) says what each part can do.

```mermaid
flowchart LR
  classDef ext fill:#f2f2f7,stroke:#8e8e93,color:#1c1c1e
  classDef adapter fill:#e8f0fe,stroke:#4a7bd0,color:#1c1c1e
  classDef core fill:#e6f4ea,stroke:#3d9a5a,color:#1c1c1e
  classDef store fill:#fff4e0,stroke:#d9922b,color:#1c1c1e
  classDef edge fill:#f3e8fd,stroke:#8a55c4,color:#1c1c1e

  subgraph SRC["External sources, contacted only when you ask"]
    direction TB
    S1["KNMI<br/>stations, notifications, radar"]:::ext
    S2["Open-Meteo<br/>forecast"]:::ext
    S3["WOW<br/>community stations"]:::ext
    S4["Zonneplan<br/>prices, P1"]:::ext
    S5["HERE and NDW<br/>routes, traffic"]:::ext
    S6["HVC<br/>waste calendar"]:::ext
    S7["RSS<br/>news"]:::ext
    S8["PDOK and 3DBAG<br/>address, map, roofs"]:::ext
  end

  subgraph ADP["Outbound adapters: translate providers into neutral values"]
    direction TB
    A1["knmi_edr, knmi_notifications,<br/>knmi_radar, wow"]:::adapter
    A2["open_meteo"]:::adapter
    A3["zonneplan_api"]:::adapter
    A4["here_routing,<br/>ndw_situations"]:::adapter
    A5["hvc, rss_news"]:::adapter
    A6["pdok*, bag3d"]:::adapter
  end

  subgraph CORE["Core: neutral values, rules and advice, no I/O"]
    direction TB
    C1["Home profile,<br/>solar geometry"]:::core
    C2["Weather observations<br/>and forecast"]:::core
    C3["Energy prices"]:::core
    C4["Solar installation,<br/>model, forecast"]:::core
    C5["Appliance planner<br/>and advice"]:::core
    C6["Commute and<br/>departure advisor"]:::core
    C7["Precipitation, waste,<br/>news, day context"]:::core
    C8["Time integrity<br/>(clock trust)"]:::core
  end

  subgraph EDGE["Entry points: you start them, each is bounded"]
    direction TB
    E1["Command lines<br/>archive, collection, recovery,<br/>forecasts, commute"]:::edge
    E2["morning_studio<br/>builds one snapshot"]:::edge
    E3["Solar and appliance wizards<br/>short-lived local web pages"]:::edge
  end

  subgraph UI["Clients"]
    direction TB
    U1["Morning Studio<br/>TV-style browser page"]:::edge
    U2["Wizard pages<br/>phone or desktop"]:::edge
  end

  subgraph STO["Local storage, kept out of Git"]
    direction TB
    D1[("Observation archive<br/>SQLite")]:::store
    D2[("Provider caches<br/>Zonneplan, forecast, map tiles")]:::store
    D3[/"Household configuration<br/>and .local.env"/]:::store
    D4[("Studio snapshot<br/>live.local.json")]:::store
  end

  SRC --> ADP
  ADP --> CORE
  CORE --> EDGE
  EDGE --> UI
  EDGE <--> STO
  ADP <--> STO
  C8 -. guards durable writes .-> STO
```

## How to read it

- Arrows follow the direction of data. Adapters depend on the core, never the
  reverse; vendor names stop at the adapter column.
- Nothing runs in the background. Every request to a provider comes from a
  command, and each has its own cooldown and request budget (see the table in
  [Morning Studio](morning-studio.md#local-data-snapshot)).
- The studio page reads one presentation-neutral snapshot. Future clients (iOS,
  tvOS, e-ink) are meant to read the same file; none exists yet.
- Nothing controls a device. Habiwise observes, advises and plans; commands to
  physical devices are a separate, not yet built step
  ([Physical control](architecture.md#physical-control)).
- Missing data is carried as unknown, never as zero, through every column.

## Not on main yet

Work that waits for the maintainer's live test and is **not** in the picture
above: a long-running home service with phone settings, a network health check
and a Growatt inverter connection. Each is added to the picture when it merges.

## Keeping this picture current

The diagram above is the only source (Mermaid renders on GitHub). Update it in
the same pull request whenever a change adds, removes or re-wires a provider,
adapter, core area, storage, entry point or client, and change nothing about it
otherwise. The rule is in [AGENTS.md](../AGENTS.md#documentation-policy).
