# Dutch address resolution

Add a Dutch address to your [local home profile](../configuration.md).
These values are fictional:

```toml
[home]
country_code = "NL"
timezone = "Europe/Amsterdam"

[home.address]
postal_code = "1234 ZX"
house_number = 27
house_letter = "A"
house_number_addition = "BIS"
```

Use these rules for Dutch addresses:

| Field | Supported input |
| --- | --- |
| `postal_code` | Four digits and two ASCII letters, starting with a nonzero digit. Habiwise accepts lowercase and whitespace around the postcode or between its digits and letters, then stores it in uppercase without spaces. |
| `house_number` | An integer from 1 to 99999 inclusive. |
| `house_letter` | Optional. Exactly one ASCII letter, uppercase or lowercase. |
| `house_number_addition` | Optional. One to four ASCII letters or digits, such as `bis`, `12`, or `A123`. |

House letter and house number addition are separate fields. Omit a suffix
field when it is absent from the registered address. Suffixes with whitespace
or punctuation are invalid. The same rules apply to configured and returned
address fields. The examples describe accepted syntax and are fictional.

Enter suffixes with their registered casing. The BAG definitions allow both
cases, and equivalence for address identity could not be established.
Habiwise preserves suffix casing and compares it exactly when resolving
addresses and reusing saved results.

Kadaster BAG catalog definitions:

- [Huisnummer](https://catalogus.kadaster.nl/bag/nl/page/Huisnummer)
- [Huisletter](https://catalogus.kadaster.nl/bag/nl/page/Huisletter)
- [Huisnummertoevoeging](https://catalogus.kadaster.nl/bag/nl/page/Huisnummertoevoeging)
- [Postcode](https://catalogus.kadaster.nl/bag/nl/page/Postcode)
- [Nummeraanduiding](https://catalogus.kadaster.nl/bag/nl/page/Nummeraanduiding)

The field patterns were cross-checked against the BAG catalog source.
[BAG catalog source](https://github.com/Geonovum/IMBAG/blob/7156659c47ee699ef992def5fc4871fba6f7bb19/section_007.md#L1050-L1300)

## Resolve and reuse the address

Run the resolver explicitly from the repository root with your local
configuration path:

```sh
uv run --locked python -m habiwise.resolve_home household.local.toml
```

The example shows the file format. Resolving a fictional address can return
no match. A successful lookup creates or replaces
`household.local.toml.home.local.json` beside the TOML file. Keep both files
private. Git ignores filenames ending in `.local.toml` or `.local.json`.

Habiwise can reuse a saved result offline while its normalized address matches
the configured address. After editing the address, run the command again
to validate it. Until then the profile uses the new address and any manually
configured coordinates. You can also run the command to refresh an unchanged
address. A failed refresh leaves the previous saved result on disk. Local
reuse continues for a matching address. Saved results with suffixes from
versions that uppercased suffixes require one explicit resolution before they
can be reused. Startup performs no external lookup.

The command reports invalid or unsupported input, no exact match, multiple
exact matches, service unavailability, and malformed or incomplete responses.
It prints a status without printing the address. Exit status 2 indicates a
configuration or input problem. Exit status 1 indicates a lookup or save
failure.

## Source and privacy

The resolver calls PDOK Locatieserver's public v3.1 `/free` endpoint over
HTTPS without credentials. It sends the normalized postcode and house number
when you run the command. Unexpected redirects are treated as service
unavailability so the address query stays on the documented endpoint.
It compares house letters and additions locally
and does not send them, manually configured coordinates, the timezone, or
integration settings.

Habiwise filters for BAG address records and checks each candidate's fields.
Several exact candidates are ambiguous. It requires a complete result set
to confirm a unique match. The adapter follows the documented
`response.docs` and pagination contract and reads `centroide_ll` as WGS84
longitude followed by latitude. The saved data includes the canonical display
address, street, locality, municipality, province and coordinates where
PDOK provides them. The BAG number designation ID and addressable object
ID are distinct strings. Missing values stay missing. The saved result
includes the source and UTC validation timestamp.

The request and response shape were checked against PDOK's published
examples. The Cloud network policy initially blocked live verification.
On 2026-12-13 the maintainer successfully resolved and saved one Dutch
household address on Windows, then used the cached coordinates for local
solar calculations. This smoke test does not establish coverage of all
address variants. Automated tests use fictional data. [PDOK Locatieserver API documentation](https://github.com/PDOK/locatieserver/wiki/API-Locatieserver)
