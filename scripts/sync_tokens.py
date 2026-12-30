"""Write web CSS and mobile theme modules from design/tokens.json."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKENS = json.loads((ROOT / "design" / "tokens.json").read_text())
COLOR = TOKENS["color"]
DERIVED = TOKENS["derived"]


def css() -> str:
    return f"""/* Generated from design/tokens.json. Do not edit by hand. */
:root {{
  color-scheme: dark;
  --navy: {COLOR["navy"]};
  --rose: {COLOR["rose"]};
  --blush: {COLOR["blush"]};
  --white: {COLOR["white"]};
  --navy-raised: {DERIVED["navyRaised"]};
  --navy-line: {DERIVED["navyLine"]};
  --rose-fill: {DERIVED["roseFill"]};
  --rose-hover: {DERIVED["roseHover"]};
  --rose-pressed: {DERIVED["rosePressed"]};
  --rose-disabled: {DERIVED["roseDisabled"]};
  --rose-on-dark: {DERIVED["roseOnDark"]};
  --rose-soft: {DERIVED["roseSoft"]};
  --muted-on-dark: {DERIVED["mutedOnDark"]};
  --muted-on-blush: {DERIVED["mutedOnBlush"]};
  --danger-on-dark: {DERIVED["dangerOnDark"]};
  --danger-on-blush: {DERIVED["dangerOnBlush"]};
  --bg: var(--navy);
  --bg-raised: var(--navy-raised);
  --text: var(--white);
  --muted: var(--muted-on-dark);
  --card: var(--blush);
  --card-text: var(--navy);
  --card-muted: var(--muted-on-blush);
  --line: var(--navy-line);
  --accent: var(--rose);
  --accent-fill: var(--rose-fill);
  --accent-hover: var(--rose-hover);
  --accent-pressed: var(--rose-pressed);
  --accent-disabled: var(--rose-disabled);
  --link: var(--rose-on-dark);
  --chip: var(--rose-soft);
  --danger: var(--danger-on-dark);
  --ok: var(--ok-on-dark);
  --input-bg: var(--white);
  --input-text: var(--navy);
  --shadow: 0 12px 32px rgba(0, 0, 0, 0.28);
  --header: rgba(27, 27, 47, 0.94);
}}

:root[data-theme="light"] {{
  color-scheme: light;
  --bg: var(--blush);
  --bg-raised: var(--white);
  --text: var(--navy);
  --muted: var(--muted-on-blush);
  --card: var(--white);
  --card-text: var(--navy);
  --card-muted: var(--muted-on-blush);
  --line: #e4cfd3;
  --link: var(--rose-fill);
  --chip: var(--blush);
  --danger: var(--danger-on-blush);
  --ok: var(--ok-on-blush);
  --header: rgba(245, 230, 232, 0.94);
  --shadow: 0 10px 30px rgba(27, 27, 47, 0.08);
}}
"""


def mobile() -> str:
    payload = {
        "name": TOKENS["name"],
        "navy": COLOR["navy"],
        "rose": COLOR["rose"],
        "blush": COLOR["blush"],
        "white": COLOR["white"],
        **DERIVED,
    }
    body = json.dumps(payload, indent=2)
    return (
        "/* Generated from design/tokens.json. Do not edit by hand. */\n"
        f"export const theme = {body};\n"
        "export default theme;\n"
    )


def main() -> None:
    (ROOT / "web" / "src" / "tokens.css").write_text(css())
    (ROOT / "mobile" / "theme.js").write_text(mobile())
    print("Wrote web/src/tokens.css and mobile/theme.js")


if __name__ == "__main__":
    main()
