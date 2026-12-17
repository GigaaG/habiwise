# NDW traffic situations: discovery report (Task 028A)

Status: **discovery report.** The findings below are from Task 028A. Task 028C
uses them in the on-demand [commute estimate](../commute.md): the adapter
`habiwise.ndw_situations` filters the national feed locally, as recommended here.

The numbers come from one snapshot taken on 2026-12-17 at about 10:04 UTC
(a weekday morning, outside the peak), plus a one-time download of the VILD
location table. No credentials were used. No HERE request was made. Raw
responses are not committed. The analysis script is
[`scripts/ndw_discovery.py`](../../scripts/ndw_discovery.py) (offline,
standard library only, disposable).

Legend: **[V]** verified in this discovery, **[A]** assumption,
**[?]** unresolved.

## Summary

- **[V]** `actueel_beeld.xml.gz` is DATEX II **v3** (`modelBaseVersion="3"`,
  `SituationPublication`). Habiwise does not need to deal with v2.3.
- **[V]** It is small: 229 KB gzip, 2.7 MB XML, 524 situations, 754 records.
  Parsing takes about 0.07 s with the standard library.
- **[V]** The file is regenerated every minute and supports `ETag` and
  conditional requests (`304`), but the content changed on every regeneration
  that was observed, so expect a full 229 KB download per poll.
- **[V]** There is **no server-side geographic filter** for this feed.
  Download the national file and filter locally. At five-minute polling that
  is about 66 MB a day, which is acceptable.
- **[V]** Events carry coordinates, bearing (point events) and AlertC location
  codes, but **no road number, no road name and no free text**. Road numbers
  such as A7 come from joining the AlertC codes with the VILD table
  (`VILD6.14.A.zip`, 42 MB, updated a few times a year).
- **[V]** Jams, accidents, vehicle obstructions, lane closures, speed limits
  and roadworks are present. Road surface and weather conditions are
  supported by the format but **were absent** in this snapshot, so their
  availability is unverified. Road surface temperature and gritting are not
  published as open data by NDW.

## Feed facts

| Fact | Value |
| --- | --- |
| URL | `https://opendata.ndw.nu/actueel_beeld.xml.gz` |
| Transfer size | 229,144 and 229,714 bytes (two consecutive minutes) |
| Uncompressed | 2,736,818 bytes |
| Last-Modified cadence | 10:03:10 then 10:04:10 GMT: every minute |
| Situations / records | 524 / 754 |
| Bounding box of all coordinates | lat 50.76 to 53.35, lon 3.54 to 7.22 (national) |
| Records without coordinates | 5 |
| Validity | all `definedByValidityTimeSpec`; 431 of 754 have an end time |
| Source prefixes (situation ids) | `RWS01` 272, `NDW06` 137, `RWS10` 50, `NDW08` 22, `NLRWS` 20, others 21 |

Record types in this snapshot:

| Record type | Count | Use for a commute |
| --- | ---: | --- |
| `RoadOrCarriagewayOrLaneManagement` | 436 | Lane or carriageway closures, mostly roadworks (459 records have cause `roadMaintenance`) |
| `VehicleObstruction` | 127 | Broken-down vehicles, mostly `other` |
| `SpeedManagement` | 86 | Temporary speed limits (e.g. 70 km/h) |
| `ReroutingManagement` | 31 | Diversions, long polylines (avg 187 points) |
| `GeneralObstruction` | 26 | Objects on the road |
| `GeneralNetworkManagement` | 19 | Network measures |
| `AbnormalTraffic` | 18 | **Jams**: 11 live (`queueLength` 1.4 to 5.8 km, `slowTraffic`/`stationaryTraffic`), 7 long-lived `probable` risk-of-congestion records tied to roadworks |
| `Accident` | 10 | Accidents, `accidentType` `accident` or `other` |
| `MaintenanceWorks` | 1 | Emergency/short roadworks |

Freshness by type (median age of `situationRecordVersionTime`): accidents 6
min, jams 17 min, obstructions 13 to 17 min, speed management 49 days,
lane management 17 days, rerouting 152 days. Planned roadworks records are
old by design; use validity periods, not version time, to judge relevance.

## What the feed does and does not contain

| Question | Finding |
| --- | --- |
| Accidents and incidents | **[V]** `Accident`, `VehicleObstruction`, `GeneralObstruction`. `safetyRelatedMessage` flags urgent ones. No end time; they disappear when resolved. |
| Traffic jams | **[V]** `AbnormalTraffic` with `queueLength` (metres) and a polyline. Live jams have no end time. |
| Planned and active roadworks | **[V]** As lane-management and speed records with start and end times, `operatorActionStatus` and `numberOfLanesRestricted`. Richer planning data lives in `planningsfeed_wegwerkzaamheden_en_evenementen.xml.gz` (12 MB, not examined). |
| Road closures | **[V]** `RoadOrCarriagewayOrLaneManagement` with `numberOfOperationalLanes` 0 would presumably indicate a full closure **[A]**; none was checked. Dedicated feed: `tijdelijke_verkeersmaatregelen_afsluitingen.xml.gz` (74 KB, not examined). |
| Road surface and weather | **[?]** NDW documents these as part of Actueel beeld and of the SRTI feed (slippery road, exceptional weather, reduced visibility). Neither the Actueel beeld nor the SRTI snapshot contained such a record, so field names and frequency are unverified. |
| Validity and update times | **[V]** `validity/validityTimeSpecification/overallStartTime|overallEndTime`, `situationRecordCreationTime`, `situationRecordVersionTime`. |
| Road number, name, text | **[V]** Absent. Only via VILD. |
| Direction | **[V]** Point events: `bearing` in degrees. AlertC: `alertCDirectionCoded` (`positive`/`negative`) and `alertCAffectedDirection`. Linear events: polyline order. Mapping `positive`/`negative` to a compass direction needs VILD. |

## Road numbers and the corridors of interest

AlertC primary and secondary location codes resolve to a road number in the
VILD table (`ROADNUMBER`, e.g. `A7`, `N242`, plus names and hectometre
positions). In this snapshot a road number resolved for 706 of 754 records
(94%); the others are mostly `VehicleObstruction`,
`GeneralNetworkManagement` and a few `RoadOrCarriagewayOrLaneManagement`
records that have no AlertC code or code unknown to table 6.14.

VILD 6.14.A contains 25 locations on N242, 55 on A9, 14 on A5 and 162 on A7,
so the corridors are representable, including N roads. In this snapshot the
feed referenced A7 (44 records, including 2 jams) and A9 (22 records, 1 jam),
and **none on N242 or A5**. Whether the feed covers provincial N roads
consistently is **[?]**: 281 of the feed's AlertC references were to N roads
nationally (against 955 to A roads), so provincial and municipal roads may be
under-represented **[A]**. Unavailable data must not be presented as "no
disruption".

A generous 0.6 x 0.5 degree region (lon 4.6 to 5.2, lat 52.3 to 52.8,
roughly Alkmaar to Amsterdam) contained 82 of the 754 records (11%): 54 lane
management, 10 speed, 10 vehicle obstruction, 4 network management, 2
accidents, 1 obstruction and 1 rerouting. A local filter is cheap.

## Geographic filtering options

| Option | Result |
| --- | --- |
| Server-side bbox or region subscription for Actueel beeld | **[V]** None documented on [docs.ndw.nu situatieberichten v3](https://docs.ndw.nu/producten/situatieberichten-v3/) or the open data portal; it is a whole-country file pull. |
| Bbox API | **[V]** Only the charge-point (DOT-NL) GeoJSON API supports `bbox` (max 1 square degree, 1000 features, 10 requests/s). It is irrelevant for traffic. |
| Push or subscription | **[V]** Push (NCIS) is only for NDW partners and customers with a data agreement; not for a household project. |
| Conditional GET | **[V]** `ETag` plus `If-None-Match` returns `304`, useful only when nothing changed. |

**Recommendation: download the national feed and filter locally.** The cost
is 229 KB per poll; a geo API does not exist for this data and would add
dependencies. Cache the single file once per poll for all consumers.

## Correlating with HERE route geometry (not tested)

No HERE request was made. Assessment from the data only **[A]**:

- Linear events (lane management, speed, jams) carry WGS84 polylines
  (`gmlLineString`, `posList` as `lat lon` pairs). Matching a route polyline
  against them by distance (for example under 50 m) plus direction is
  feasible. Direction should compare the polyline orientation with the route
  heading, not rely on the road number.
- Point events (accidents, obstructions) carry a coordinate and a bearing.
  Bearing is needed to avoid flagging the opposite direction.
- Carriageway and lane context exist (`mainCarriageway`, `numberOfLanes`),
  but parallel roads and junctions at close range will cause false matches.
- Road number matching alone (A7 vs A7) is not enough: the road number comes
  from a separate table and has no direction.
- **[?]** Match quality needs a real route and a few days of snapshots; this is
  a suggested validation in Task 028B.

## Weather, road surface and gritting

- NDW documents weather and road-surface situation records (see above), but
  none were present in the snapshot. **[?]**
- No NDW open feed for road surface temperature or gritting was found.
- Web search found: Rijkswaterstaat's Gladheidmeldsysteem measurements
  (road and air temperature) on the
  [KNMI Data Platform](https://dataplatform.knmi.nl/dataset/gladheidmeldsysteem-measurements-1-0)
  are listed as not open (closed licence; only for the Ministry of
  Infrastructure and Water Management), with some data visible only on
  `rijkswaterstaatstrooit.nl`. The page was not fetched here, so the status
  is **[?]** until checked. Do not use undocumented website endpoints.
- KNMI already provides air temperature and warnings through existing
  integrations; a frost indication can be derived from those and the
  morning studio's existing frost advice rather than from road sensors.

## Licence, polling and migration

- Licence **[V]**: open data on opendata.ndw.nu is provided under **CC0 1.0**
  unless a dataset says otherwise
  ([terms](https://docs.ndw.nu/algemeen/data-gebruiksvoorwaarden/), 23
  October 2026). Attribution is not required but appreciated. The data is
  as-is, without warranty; NDW is not necessarily the owner of the source
  data. Show a credit such as "Source: NDW" anyway.
- Polling: NDW publishes no rate limit for the file; it refreshes every
  minute. Follow the repository rule: **at most once per five minutes**,
  with `If-None-Match`, bounded backoff on errors and a descriptive
  `User-Agent` without personal data. One poll for all consumers; never one
  per user or per request.
- Migration **[V]**: the portal announces that on **9 February 2027** NDW
  stops offering the *Actuele Verkeersgegevens* in DATEX II **v2.3**
  (`measurement.xml.gz`, `measurement_current.xml.gz`, `trafficspeed.xml.gz`,
  `traveltime.xml.gz`, and the measurement-location shapefile), replaced by
  v3 files (`reistijden_*`, `snelheden_en_intensiteiten_*`). Both versions
  are available from 31 August 2026. **`actueel_beeld.xml.gz` is already v3
  and is not on the list**, and "the other v2.3 data files remain unchanged".
  The migration affects only speed and travel-time measurements, which are
  not used here unless Task 028B+ adds them, in which case use the v3 files.

## Sanitised examples

Coordinates are rounded to two decimals, ids are shortened and times are
kept relative. Real values were not copied.

Accident (point, safety related, open-ended):

```xml
<situationRecord xsi:type="sit:Accident" id="NDW06_xxxx_1" version="5">
  <situationRecordCreationTime>T-27min</situationRecordCreationTime>
  <situationRecordVersionTime>T-9min</situationRecordVersionTime>
  <probabilityOfOccurrence>certain</probabilityOfOccurrence>
  <safetyRelatedMessage>true</safetyRelatedMessage>
  <validity><validityStatus>definedByValidityTimeSpec</validityStatus>
    <validityTimeSpecification><overallStartTime>T-27min</overallStartTime>
    </validityTimeSpecification></validity>
  <locationReference xsi:type="loc:PointLocation">
    <supplementaryPositionalDescription><carriageway>
      <carriageway>mainCarriageway</carriageway></carriageway>
    </supplementaryPositionalDescription>
    <pointByCoordinates><bearing>78</bearing>
      <pointCoordinates><latitude>52.53</latitude><longitude>6.13</longitude>
      </pointCoordinates></pointByCoordinates>
    <alertCPoint xsi:type="loc:AlertCMethod4Point">
      <alertCLocationTableNumber>6.14</alertCLocationTableNumber>
      <alertCDirection><alertCDirectionCoded>positive</alertCDirectionCoded>
      </alertCDirection>
      <alertCMethod4PrimaryPointLocation>
        <alertCLocation><specificLocation>8523</specificLocation></alertCLocation>
        <offsetDistance><offsetDistance>1200</offsetDistance></offsetDistance>
      </alertCMethod4PrimaryPointLocation></alertCPoint>
  </locationReference>
  <accidentType>accident</accidentType>
</situationRecord>
```

Jam (linear; the location is a polyline plus AlertC codes):

```text
AbnormalTraffic  certain  slowTraffic  queueLength=2600 m
  version time: 1 min before publication, no end time
  location: ItineraryByIndexedLocations -> LinearLocation,
            gmlLineString posList "52.31 4.90 52.31 4.89 ..." (29 points),
            AlertC primary/secondary codes, direction positive/negative
```

Planned roadworks (lane closure with end date):

```text
RoadOrCarriagewayOrLaneManagement  cause=roadMaintenance
  start 2026-11-16, end 2027-01-29, operatorActionStatus=implemented
  numberOfLanesRestricted=1, numberOfOperationalLanes=1, originalNumberOfLanes=2
  location: LinearLocation polyline (15 points) + SingleRoadLinearLocation (AlertC)
Related records in the same situation: SpeedManagement temporarySpeedLimit=70
```

## Recommendation for Task 028B and later

Smallest useful Task 028B, within the principles:

1. A **read-only, offline-first adapter** that polls the national feed at
   most every five minutes, keeps the last good file with its publication
   time, and reports stale or unavailable honestly. No database or
   scheduler beyond what Morning Studio already uses.
2. A **domain model of three event kinds**: jam, incident (accident and
   obstruction) and roadwork or closure, each with validity, geometry,
   bearing, last update and the raw record id. Ignore other record types.
3. **Local geographic filtering** to a configured corridor (a buffer around
   the commute route or a configured bounding box), then direction
   filtering by bearing or polyline orientation.
4. **Road numbers** via VILD only if the UI needs to say "A7"; otherwise use
   geometry only. Download VILD manually or as a pinned build asset, not on
   every start.
5. Show in Morning Studio only what the data supports: "jam of 2.6 km on your
   route, updated 3 minutes ago". Absent weather or surface data is shown as
   unavailable.

Later: route-geometry correlation with HERE (Task 028C, needs real routes and
a few days of snapshots to measure false positives), roadworks planning feed
for upcoming works, SRTI for slippery roads once a record is seen, and
evaluation of the NDW v3 speed and travel-time files for measured delays.

## Open questions

- **[?]** Are weather and road-surface records ever published in Actueel
  beeld, and with which field names? Requires a snapshot during frost or
  heavy rain, or a question to the NDW servicedesk.
- **[?]** How completely are provincial N roads (such as the N242) covered?
  Zero were seen in this snapshot.
- **[?]** Peak-hour jam volume (this snapshot was off-peak).
- **[?]** HERE-geometry match quality.
- **[?]** Current status of the Gladheidmeldsysteem data.
- **[?]** Whether CC0 applies unchanged to each feed (the terms page says so
  unless a dataset states otherwise; none did).
