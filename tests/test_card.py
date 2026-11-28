import io

import pytest
from PIL import Image

from app import card
from app.wrapped import WrappedStats

SAMPLE = WrappedStats(year=2026, services=14, documents=31, words=412_000, hours=28.9, changes=37,
                      top=[("arbitration", 9), ("data", 6), ("renewal", 5)], deadlines=4, harshest="Spotify · Dispute resolution")


def test_lines_say_the_year_in_plain_sentences():
    assert card.lines(SAMPLE) == [
        "You agreed to 412,000 words across 14 services.",
        "Reading them would take 29 hours.",
        "37 changes that mattered · 9 arbitration · 6 data · 5 renewal",
        "4 opt-out deadlines caught",
    ]


def test_lines_for_a_quiet_or_tiny_year():
    quiet = WrappedStats(year=2026, services=1, documents=1, words=900, hours=0.1)
    assert card.lines(quiet) == [
        "You agreed to 900 words across 1 service.",
        "Reading them would take under an hour.",
        "Nothing that mattered changed this year.",
    ]
    one = WrappedStats(year=2026, services=2, documents=2, words=14_280, hours=1.0, changes=1, top=[("fees", 1)], deadlines=1)
    assert card.lines(one)[1:] == ["Reading them would take 1 hour.", "1 change that mattered · 1 fees", "1 opt-out deadline caught"]
    assert card.lines(one.model_copy(update={"hours": 2.5}))[1] == "Reading them would take 2.5 hours."


@pytest.mark.parametrize("style", card.STYLES)
def test_every_look_renders_the_same_portrait_png_each_time(style):
    png = card.render(SAMPLE, style)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and Image.open(io.BytesIO(png)).size == (1080, 1350)
    assert len(png) < 2_000_000 and card.render(SAMPLE, style) == png


def test_long_text_is_drawn_and_unknown_looks_are_refused():
    long = SAMPLE.model_copy(update={
        "words": 9_876_543, "harshest": "A" * 300,
        "comparison": "Your services force arbitration more often than most: 79% against 61%."})
    for style in card.STYLES:
        assert card.render(long, style)[:4] == b"\x89PNG"
    with pytest.raises(ValueError):
        card.render(SAMPLE, "neon")


@pytest.mark.parametrize("style", card.STYLES)
def test_a_harshest_change_the_fonts_cannot_draw_is_left_out(style):
    undrawable = SAMPLE.model_copy(update={"harshest": "微信 · 服务条款"})
    assert card.render(undrawable, style) == card.render(SAMPLE.model_copy(update={"harshest": ""}), style)
    assert card.render(SAMPLE, style) != card.render(SAMPLE.model_copy(update={"harshest": ""}), style)
