"""Write the light and dark files of the system overview picture.

`docs/assets/system-overview.svg` (wide) and `system-overview-narrow.svg`
(phones) are the only sources: edit them by hand. GitHub follows its own theme
only for a `<picture>` with separate files, so this script derives a light and
a dark file from each source. Run it after each edit; `--check` only compares.
"""

import re
import sys
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "docs" / "assets"
DARK_BLOCK = re.compile(r"@media \(prefers-color-scheme:dark\)\{(.*)\}\n</style>", re.S)


def variants(source: str, stem: str) -> dict[str, str]:
    match = DARK_BLOCK.search(source)
    if match is None:
        raise SystemExit("no dark colour block found in the source picture")
    light = source[: match.start()] + "</style>" + source[match.end() :]
    dark = (
        source[: match.start()] + match.group(1) + "\n</style>" + source[match.end() :]
    )
    return {f"{stem}-light.svg": light, f"{stem}-dark.svg": dark}


def main() -> int:
    stale = []
    for stem in ("system-overview", "system-overview-narrow"):
        source = (ASSETS / f"{stem}.svg").read_text(encoding="utf-8")
        for name, text in variants(source, stem).items():
            path = ASSETS / name
            if "--check" in sys.argv:
                if not path.exists() or path.read_text(encoding="utf-8") != text:
                    stale.append(name)
            else:
                path.write_text(text, encoding="utf-8")
    if stale:
        print("out of date, run scripts/build_system_overview.py:", ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
