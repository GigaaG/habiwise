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

Use a Dutch postcode and a positive integer house number. Habiwise stores
the postcode in uppercase without spaces. The optional single house letter
and optional house number addition are separate fields and are trimmed and
uppercased. Omit a suffix field when the address has no such suffix.
Omission matches a BAG address without that suffix.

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
reuse continues for a matching address. Startup performs no external lookup.

The command reports invalid or unsupported input, no exact match, multiple
exact matches, service unavailability, and malformed or incomplete responses.
It prints a status without printing the address. Exit status 2 indicates a
configuration or input problem. Exit status 1 indicates a lookup or save
failure.

## Source and privacy

The resolver calls PDOK Locatieserver's public v3.1 `/free` endpoint over
HTTPS without credentials. It sends the normalized postcode and house number
when you run the command. It compares house letters and additions locally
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
examples. The Cloud network policy blocked verification against the live
endpoint. Automated tests use fictional data. [PDOK Locatieserver API documentation](https://github.com/PDOK/locatieserver/wiki/API-Locatieserver)
