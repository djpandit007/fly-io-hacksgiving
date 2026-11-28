"""Render the Agreed Wrapped card in each look from sample numbers, to compare them by eye.

    uv run python scripts/wrapped_mockups.py <out_dir>

Writes wrapped-docket.png, wrapped-poster.png and wrapped-receipt.png into <out_dir>.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import card
from app.wrapped import WrappedStats

SAMPLE = WrappedStats(
    year=2026, services=14, documents=31, words=412_000, hours=28.9, changes=37,
    top=[("arbitration", 9), ("data", 6), ("renewal", 5)], deadlines=4, harshest="Spotify · Dispute resolution",
)


def main(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for style in card.STYLES:
        path = out / f"wrapped-{style}.png"
        path.write_bytes(card.render(SAMPLE, style))
        print(path)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
