# HVC waste collection

Habiwise can show scheduled waste collection dates for a Dutch household
served by HVC. It uses HVC directly and displays dates in the configured
home timezone. The adapter has been tested with fictional responses based
on the maintainer's capture of the [official HVC website](https://www.hvcgroep.nl/).

Standalone access was verified by the maintainer on Windows on 2026-12-13
for one Dutch household, retrieving collections for 2026 and 2027.
The maintainer allows Habiwise to fetch the calendar for their own household
(2026-12-26), but **HVC's own conditions for automated use remain unconfirmed.**
Keep requests rare (see the cooldown below) and check HVC's terms before
relying on it. Broader verification,
including address suffixes, holiday dates and unpublished calendar years,
remains tracked in [issue #29](https://github.com/GigaaG/habiwise/issues/29).
The captured routes are website endpoints with no published API guarantees
established for this integration.

## Configure and run

Use the shared [Home Profile](../configuration.md#home-profile) with country
code `NL`, an IANA timezone such as `Europe/Amsterdam`, and a Dutch address.
Set the postcode and house number in `[home.address]`. If the registered
address has a house letter, house number addition, or both, enter them in the
separate `house_letter` and `house_number_addition` fields with their exact
casing. Coordinates and a saved PDOK resolution are optional.

From the repository root, run the command below once the live-use prerequisites
above are met. Keep the household TOML outside version control, for example
as an ignored file named `household.local.toml`.

```sh
uv run --locked python -m habiwise.waste_calendar household.local.toml
```

The command shows upcoming collections in chronological order and marks
today and tomorrow using the home timezone. Dates have no collection time.
To run the same CLI logic offline with a fictional Home Profile, mocked HVC
responses and an injected reference date, run:

```sh
uv run --locked pytest tests/test_hvc.py -k cli_uses_shared_profile_and_prints_collections
```

### In Morning Studio

```sh
uv run --locked python -m habiwise.morning_studio household.local.toml --refresh-waste
```

stores the calendar in the studio snapshot (see [the waste block](../morning-studio.md#waste-block)).
It makes the address lookup, one calendar request for the current year, a second one only from
1 November (so a published next year is picked up) and the stream names. It asks at most every
12 hours, and 2 hours after a failed attempt, whatever other refresh options run alongside; a
plain run without the option makes no request and re-evaluates the stored calendar. It is
meant for a service to call; the service decides how often, and this cooldown is a lower bound.
The maintainer allowed Habiwise to fetch the calendar itself (2026-12-26). HVC's own
conditions for automated use are still unconfirmed (#29), so keep to the cooldown and do not
fetch more than needed. Unlike the CLI
above, an unpublished next year is not an error: the schedule is stored as covered until the
end of the current year and the studio says so, and a later result that covers less never
replaces a longer stored calendar of the same address. The snapshot keeps dates, stream numbers
and names plus a short fingerprint of the address (to avoid showing another home's calendar);
the address and HVC's identifier are not stored.

## Captured HVC website contract

The maintainer observed HTTP 200 JSON responses from `https://www.hvcgroep.nl`.
The following table summarizes the relevant fields. The capture is evidence
of browser behavior at the time and provides no guarantee of future access,
response formats, or coverage.

| Request | Observed shape and adapter behavior |
| --- | --- |
| `POST /proxy/api/app/v1/addresses/find` | Sends JSON `postal_code` and a string `house_number`. The response array contains a string `bagid`, a postcode, an integer house number, and the fields `house_number_letter` and `house_number_extension`. Empty strings indicate absent suffixes in the captured shape. An object with `success: false` indicates an unsuccessful address lookup even on HTTP 200. |
| `GET /proxy/api/app/v2/waste/pickup/calendar?bagid=<ID>&year=<YEAR>` | Returns an array of integer `afvalstroom_id` and local `ophaaldatum` dates in `YYYY-MM-DD` format. Responses can overlap and include dates outside the requested year. |
| `GET /api/waste-streams` | Returns an object keyed by stream ID with a `title` for each stream. The adapter ignores `#` metadata such as `#cache` and falls back to displaying the ID when a collection refers to an unknown stream. |

The expected mapping is `house_number_letter` → `house_letter` and
`house_number_extension` → `house_number_addition`. This follows the
captured field names and is covered by fictional suffix tests. Confirm
matching for real suffix-bearing addresses during live validation.
The lookup sends only the captured base address fields. Habiwise compares
the normalized postcode, house number, letter and addition locally and
requires one exact match. A usable match depends on HVC returning all
appropriate candidates for the base address. Habiwise treats HVC's `bagid`
as an opaque string, preserving leading zeros. Its equivalence to either
PDOK BAG identifier has not been established.

The adapter requests the local reference year and the following year.
It keeps dates on or after the reference date across both responses and
deduplicates by collection date and stream ID. Two different streams on
the same day remain separate. The result covers the dates HVC returns
for those requests and may change if HVC updates the schedule.

## Privacy and errors

Running the command sends the normalized postcode and house number to HVC
over HTTPS. The calendar requests send the matched HVC identifier and a
year. The waste streams request carries no household fields. The country
setting, timezone, address suffixes, coordinates and PDOK identifiers
stay local. The CLI above does not cache calendars; only the Morning Studio option stores one
(see above). Habiwise never contacts HVC when loading the Home Profile.

Each request uses a five-second socket timeout and a one MiB response limit.
The adapter does not follow redirects or retry failed requests. It sends
no Authorization or Cookie headers. Neither header appeared in the
exported capture, which may have omitted sensitive headers. Standalone
client requirements, usage terms and rate limits remain unconfirmed.
The earlier Cloud proxy denial prevented a live check in that environment;
the subsequent maintainer smoke test succeeded. Automated tests use
fictional data without contacting HVC.

The command exits with status 0 for a valid result, including an empty
calendar. It exits with status 2 when configuration is invalid, missing
or unsupported, and status 1 when HVC cannot supply a complete result.
Address failures, ambiguous matches, service failures and malformed
responses have distinct messages. If either calendar year fails, the
command reports an error without displaying a partial calendar. Ordinary
output and diagnostics omit the household address, HVC address identifier,
and raw provider errors.

## Waste kinds

`habiwise.waste.classify` maps a stream title to a kind. What each recognised kind rests on
(none of this was confirmed against HVC's live data from the development environment):

| Kind | Title words | Evidence |
| --- | --- | --- |
| GFT | gft, groente, organisch, etensrest | stream titles described for the HVC app ("gft & etensresten") |
| Restafval | restafval, or exactly "rest" | the same description ("restafval") |
| Papier | papier, karton | the same description ("papier en karton") |
| Plastic en blik | plastic, pmd, verpakking, drinkpak, blik | the same description ("plastic, blik & drinkpakken"); a municipal variant such as "Plastic gemeente ..." is read as the same kind |
| Textiel | textiel | a stream listing quoted in a community forum thread about an HVC address (second-hand, unverified) |

Everything else (for example Kerstbomen, Glas, Grofvuil, Snoeiafval, Luiers, Klein chemisch afval) is
`other`: shown under HVC's own name with the plain bin, and without a "put it out tonight" line,
because no source here shows whether such a stream is collected at the door, dropped off or taken
on appointment. HVC's own page lists bulky and pruning waste as collected on appointment. Textiel gets the same neutral card ("Staat morgen in de afvalkalender") until home collection is
confirmed. The first time a refresh sees an unrecognised title it prints it locally, by title only,
and remembers it in the snapshot's `lastRefresh.reportedTitles` so it is not repeated. Add a kind
only with a source, and keep the stream titles of a real address out of the repository.
