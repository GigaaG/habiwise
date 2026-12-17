# News feeds (RSS)

Habiwise reads the headlines of public RSS 2.0 feeds that you configure and shows
a balanced selection in the Morning Studio **Nieuws** scene. The news model
(`habiwise.news`) knows no publisher; `habiwise.rss_news` is the only module that
knows the feed format. Nothing is requested while the studio renders, rotates or
changes scene.

> **Status: early.** Offline tests, a one-time look at the three initial feeds
> (2026-12-17) and fixture-based screen checks. The maintainer's own smoke test
> is pending, see [below](#smoke-test-on-windows).

## Configure

Copy [`news.example.toml`](../../news.example.toml) to `news.local.toml` (ignored
by git) and list your feeds. Nothing in the code names a publisher, so another
region or country only needs different `[[sources]]` entries.

| Setting | Meaning |
| --- | --- |
| `id`, `name`, `url` | Required. `url` must be `https`. The name is shown when there is no logo. |
| `language`, `region`, `scope` | Descriptive; `scope` (`national`, `regional`, `local`) is the label on screen. |
| `priority` | Lower first. Sources take turns in this order and win duplicates. |
| `max_articles`, `max_age_hours` | At most this many articles per source (default 4) and none older than this (default 72). Quiet regional feeds need a larger `max_age_hours`. |
| `enabled` | `false` keeps the entry without ever requesting it. |
| `introductions` | `true` shows the first paragraph of the feed description, shortened to 240 characters. Default `false`. |
| `logo` | Optional local image file (png, svg, jpg, webp, up to 100 KB) that you are allowed to use. It is read from disk, never downloaded. |

```powershell
uv run --locked python -m habiwise.morning_studio household.local.toml --news news.local.toml --refresh-news
```

## Fair use

- `--refresh-news` makes **at most one request per enabled source**, and none for
  a source asked less than **30 minutes** ago. A failed attempt counts, so a
  broken feed is not retried more often. No automatic retries.
- Requests are conditional (`If-None-Match`, `If-Modified-Since`) when the feed
  supplied validators; `304 Not Modified` keeps the stored articles. Redirects are
  not followed (reported as `redirect`), the size is capped at 1 MiB, and article
  pages are never requested.
- Without `--refresh-news` the command only reads the stored result. The studio
  page contacts nothing (its content security policy forbids it).
- The last result is kept when a request fails. It is labelled **real** for 60
  minutes after retrieval, **stale** until 12 hours, then dropped. Each source is
  judged on its own, so one failing feed shows as *niet beschikbaar* beside the
  others. When no source is usable the scene says so; **fictional examples are
  shown only when no news file is configured at all**.
- A changed feed address never reuses the old feed's articles.

## What is stored and shown

Stored in `live.local.json`/`.js`: a stable article id (hash of source and the
feed's `guid` or link), the original headline, the original link, the publication
time when the feed gives a timezone-aware one, and optionally the introduction.
Shown: headline, publisher (logo if configured, else name), scope and age, and the
link to the original page. A time in the future is not trusted and shown as
undated. Nothing is categorised, summarised, ranked by a model or invented.

**Images are not stored or shown.** The feeds carry an image URL per article
(parsed into the model as a reference, never emitted), but no permission to
reproduce the photographs was found (see below), the studio renders offline and
unrelated pictures are not used. The lead is a typography-led card instead.

Selecting an article opens its sheet with a real link to the publisher's page
(`target="_blank"`, `rel="noopener noreferrer"`), the place to read the full
article. There is no QR code or other decoration.

## Selection

Deterministic and simple: per source newest first, older than `max_age_hours`
dropped, duplicates removed (same link after removing fragments, tracking
parameters and trailing slash, or the same headline) with the higher-priority
source keeping it. Sources then take turns in priority order up to
`max_articles` each and ten in total, so a busy feed cannot fill the carousel.
Undated articles come after dated ones.

## Verified findings (2026-12-17)

One request per feed from the cloud environment; sample output below is for the
structure only, nothing was saved or committed.

| | NOS Nieuws Algemeen | NH Nieuws Noordkop / Alkmaar |
| --- | --- | --- |
| URL | `https://feeds.nos.nl/nosnieuwsalgemeen` | `https://rss.nhnieuws.nl/rss/noordkop`, `.../alkmaar` |
| Format | RSS 2.0, UTF-8, no DTD | RSS 2.0, UTF-8, no DTD |
| Items | 20 | 25 each |
| Fields | title, link, description, enclosure (image), pubDate, guid | title, link, guid, description, enclosure (image), pubDate |
| Times | RFC 822 with `+0100` | RFC 822 in `GMT` |
| Validators | No `ETag` or `Last-Modified`; `Cache-Control: max-age=60` | `Last-Modified` equal to the request time; `Cache-Control: max-age=300`; no `ETag` |
| Descriptions | HTML, usually the **complete article** (19 of 20 over 1500 characters) | HTML, often the complete article (11 of 25) |
| Freshness | Newest minutes old | Noordkop newest two days old, spanning two weeks; Alkmaar newest hours old |

Consequences: conditional requests rarely help with these feeds, so the 30 minute
interval is the real limit. Descriptions are never stored in full; the optional
introduction reads only the first paragraph. Regional feeds are quiet, hence the
longer `max_age_hours` in the example. The NOS feed also lists podcast episodes;
no filtering is applied.

## Usage conditions

- **NOS** (algemene voorwaarden, summarised on
  [over.nos.nl](https://over.nos.nl/organisatie/algemene-voorwaarden-nos/)):
  NOS content may be viewed and shared for personal, non-commercial use; linking
  to NOS pages is allowed provided they are not adapted, republished or used
  commercially; copying, editing or distributing content without permission and
  using bots or AI to collect data automatically are not allowed *unless NOS
  explicitly permits it*. [nos.nl/feeds](https://nos.nl/feeds) offers the feeds
  but states no conditions for descriptions or images.
- **NH Nieuws** ([RSS page](https://www.nhnieuws.nl/rss/)): the page lists the
  feeds and states no conditions. The site sells image licences (*Beeldaankopen*).

**Assumptions and open questions.** Reading a published RSS feed on demand,
at a low rate, for a private household display, and showing the headline with a
link and the publisher's name, is treated as within the intent of publishing the
feed. Introductions, photographs and logos are **not** assumed to be covered, so
introductions are off by default and images are not used. Open for the maintainer
(and a question to the publishers if wanted): whether NOS explicitly permits
automated retrieval of its feeds for this use; whether short introductions may be
shown; whether logos may be used and under what conditions; and whether NH Nieuws
images can be licensed. The studio ships no publisher logos. Noordhollands
Dagblad (subscription) is deliberately not integrated.

## Smoke test on Windows

One bounded look and one refresh: at most one request per feed each.

```powershell
# 1. Config: copy the example and use the three initial feeds.
Copy-Item news.example.toml news.local.toml
# Edit news.local.toml: NOS https://feeds.nos.nl/nosnieuwsalgemeen (scope national),
# NH Nieuws https://rss.nhnieuws.nl/rss/noordkop and .../alkmaar (scope regional,
# max_age_hours = 168). Remove or disable the example entries you do not use.

# 2. Optional: one bounded look at the feeds, nothing is saved.
uv run --locked python scripts/news_discovery.py news.local.toml

# 3. Snapshot with one request per enabled feed. Expect "news: real".
uv run --locked python -m habiwise.morning_studio household.local.toml --news news.local.toml --refresh-news

# 4. Again at once: no request ("requested less than 30 minutes ago").
uv run --locked python -m habiwise.morning_studio household.local.toml --news news.local.toml --refresh-news

# 5. Open the studio, choose Nieuws. Check lead, list, sources, times and that
#    Enter on a story offers a link that opens the publisher's page.
Start-Process msedge "$PWD\prototypes\morning-studio\index.html"

# 6. Unavailable: a broken feed address shows the honest state, never fictional news.
(Get-Content news.local.toml) -replace 'https://', 'https://invalid.' | Set-Content news-broken.local.toml
Remove-Item prototypes\morning-studio\data\live.local.* -ErrorAction SilentlyContinue
uv run --locked python -m habiwise.morning_studio household.local.toml --news news-broken.local.toml --refresh-news
```

After step 6 the Nieuws scene reads *Geen nieuws beschikbaar*. Delete
`news-broken.local.toml` and repeat step 3 to restore the real snapshot.
