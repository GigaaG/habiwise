# News feeds (RSS)

Habiwise reads the headlines of public RSS 2.0 feeds that you configure and shows
a balanced selection in the Morning Studio **Nieuws** scene. The news model
(`habiwise.news`) knows no publisher; `habiwise.rss_news` is the only module that
knows the feed format. Nothing is requested while the studio renders, rotates or
changes scene.

> **Status: early, smoke-tested.** Offline tests, a one-time look at the three
> initial feeds and fixture-based screen checks. The maintainer's Windows smoke
> test (2026-12-17) succeeded with real NOS and NH Nieuws headlines and
> photographs, see [below](#smoke-test-on-windows).

## Configure

Copy [`news.example.toml`](../../news.example.toml) to `news.local.toml` (ignored
by git) and list your feeds. Nothing in the code names a publisher, so another
region or country only needs different `[[sources]]` entries.

| Setting | Meaning |
| --- | --- |
| `id`, `name`, `url` | Required. `url` must be `https`. The name is shown when there is no logo. |
| `language`, `region`, `scope` | Descriptive; `scope` (`national`, `regional`, `local`) is the label on screen. |
| `priority` | Lower first. Sources take turns in this order and win duplicates. |
| `max_articles`, `max_age_hours` | At most this many articles per source (default 4) and none older than this. The default is **24 hours for `national`** and **48 hours for any other scope**; set `max_age_hours` for a quiet feed. Older articles are never used to keep a source represented. |
| `enabled` | `false` keeps the entry without ever requesting it. |
| `introductions` | `true` shows the first paragraph of the feed description, shortened to 240 characters. Default `false`. |
| `photos`, `photo_credit` | `photos = true` fetches and shows the photograph the feed references for each shown article, [see below](#photographs). Default `false`. `photo_credit` is an optional caption on the photograph (for example the credit the publisher requires). |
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
Shown: headline, publisher (a configured local logo at the size of the surrounding
text, else the name), age of the article and the link to the original page. The
header says when the feeds were last read (*Bijgewerkt HH:MM*) and carries the
freshness label; an article is never called outdated because of its own
publication date, only its feed can be stale. A time in the future is not trusted and shown as
undated. Nothing is categorised, summarised, ranked by a model or invented.

**Photographs are off unless a source sets `photos = true`**, see
[below](#photographs). Without one the lead is a typography-led card, which is an
intentional layout of its own, not an error state.

Selecting an article opens its sheet with a real link to the publisher's page
(`target="_blank"`, `rel="noopener noreferrer"`), the place to read the full
article. There is no QR code or other decoration.

## Photographs

Both feeds reference one photograph per article (`enclosure`). Reusing a photograph
is not covered by the terms found for headlines (see [Usage
conditions](#usage-conditions)), so every source starts with `photos = false` and
you enable it per source only where you are allowed to. Personal,
non-commercial use is the intended deployment, which by itself is not blanket
permission to reproduce photographs.

With `photos = true`:

- A refresh downloads the photograph of each article **about to be shown** that has
  none yet: at most ten photograph requests per refresh, each photograph once
  (cached by article id, never requested again, a failed one is not retried), https
  only, no redirects, 1 MiB cap, and the file type is checked from its content, not
  its label. Nothing is requested while the studio renders, rotates or changes scene.
- Files live in `news/` next to the snapshot (by default
  `prototypes/morning-studio/data/news/`, git-ignored with the snapshot) and the
  studio loads them as local files. Files no stored article refers to are deleted
  at the next refresh; setting `photos = false` removes them and the photograph
  references.
- The featured article becomes **photo-led**: the photograph fills the card and a dark
  translucent panel over its lower part holds the headline, the publisher (logo or
  name) and the age. An article without a photograph, or whose download failed,
  gets the typography-led card. No page is scraped and no substitute picture is
  generated.
- There is no publisher-specific frontend code; the neutral article carries a local
  `photo` path and an optional `photoCredit`.

Remaining permissions per publisher are tracked in
[issue #87](https://github.com/GigaaG/habiwise/issues/87).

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
introduction reads only the first paragraph. Regional feeds are quiet (the Noordkop
newest item was two days old), so with the 48 hour default such a feed can show
nothing for a while; raise `max_age_hours` for it if you prefer older items. The NOS feed also lists podcast episodes;
no filtering is applied.

## Usage conditions

- **NOS.** The NOS terms of 2025, section 7
  ([PDF](https://over.nos.nl/wp-content/uploads/2025/10/NOS-Algemene-Voorwaarden-2025.pdf))
  explicitly allow personal, non-commercial use of the official RSS feeds with
  unchanged headlines and clear attribution. The shorter summary on
  [over.nos.nl](https://over.nos.nl/organisatie/algemene-voorwaarden-nos/) allows
  personal, non-commercial viewing, sharing and linking, and forbids copying,
  republishing and automated data collection by bots or AI without permission;
  [nos.nl/feeds](https://nos.nl/feeds) lists the official feeds.
- **NH Nieuws.** The [NH Media disclaimer](https://nhmedia.nl/disclaimer/)
  explicitly makes an exception for headlines distributed through its official,
  unchanged RSS feeds. NH Nieuws [offers regional feeds](https://www.nhnieuws.nl/rss/)
  itself and sells image licences (*Beeldaankopen*).

The two section 7 and disclaimer findings were supplied by the maintainer after
reading the documents; they were not fetched in the cloud session (those hosts are
not allowed there), so re-read them when the terms change.

**What Habiwise therefore uses:** unchanged headlines, publication times, the
publisher's name and links to the original articles, for a private household
display. Nothing is scraped from article pages and no paywall is touched.

**Still subject to permission, so optional and off by default:** short
introductions (`introductions = true`), editorial photographs (`photos = true` per
source, see [Photographs](#photographs)) and publisher logos (only a local file you supply).
The terms found cover headlines, not these. They are tracked in
[issue #87](https://github.com/GigaaG/habiwise/issues/87). The studio ships no
publisher logos. Noordhollands Dagblad (subscription) is deliberately not
integrated.

## Smoke test on Windows

One bounded look and one refresh: at most one request per feed each (plus the
photograph requests of sources with `photos = true`).

**Result, 2026-12-17:** the maintainer ran this with NOS and NH Nieuws Noordkop and
Alkmaar on Windows: real headlines and photographs appeared, the second run made no
request, and the visual design was approved.

```powershell
# 1. Config: copy the example and use the three initial feeds.
Copy-Item news.example.toml news.local.toml
# Edit news.local.toml: NOS https://feeds.nos.nl/nosnieuwsalgemeen (scope national),
# NH Nieuws https://rss.nhnieuws.nl/rss/noordkop and .../alkmaar (scope regional).
# National articles up to 24 hours old and regional up to 48 hours are used; set
# max_age_hours on a quiet regional feed if it shows nothing.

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
