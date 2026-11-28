import io
import time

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


def test_hours_are_rounded_before_they_are_worded():
    def hours(h):
        return card.lines(SAMPLE.model_copy(update={"hours": h}))[1]
    assert hours(1.02) == "Reading them would take 1 hour."
    assert hours(0.96) == "Reading them would take 1 hour."
    assert hours(9.97) == "Reading them would take 10 hours."


@pytest.mark.parametrize("room", [360, 420, 560, 700])
def test_no_wrapped_row_ends_with_a_dot_or_splits_a_category(room):
    f = card.font(card.SANS, 40)
    text = "400 changes that mattered · 120 data sharing · 60 arbitration · 7 renewal"
    rows = card.wrap(text, f, room)
    assert len(rows) > 1 and not any(r.rstrip().endswith("·") for r in rows)
    assert not any(r.endswith("data") for r in rows) and not any(r.startswith("sharing") for r in rows)
    assert [w for r in rows for w in r.split() if w != "·"] == [w for w in text.split() if w != "·"]


@pytest.mark.parametrize("style", card.STYLES)
def test_a_very_long_harshest_change_is_drawn_quickly(style):
    long = SAMPLE.model_copy(update={"harshest": "Dispute resolution and arbitration " * 300})  # ~10,000 chars
    assert len(long.harshest) >= 10_000
    start = time.perf_counter()
    png = card.render(long, style)
    assert time.perf_counter() - start < 5  # it took minutes when the cut measured every shorter prefix
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and Image.open(io.BytesIO(png)).size == (1080, 1350)


def test_cut_measures_a_bounded_number_of_times(monkeypatch):
    f = card.font(card.SANS, 28)
    measured = []
    real = card.width
    monkeypatch.setattr(card, "width", lambda text, f_, tracking=0: measured.append(len(text)) or real(text, f_, tracking))
    out = card.cut("word " * 2_000, f, 700)  # 10,000 characters
    assert out.endswith(card.ELLIPSIS) and real(out, f) <= 700
    assert len(measured) <= 40 and max(measured) < 10_000  # a few dozen measurements, none of all of it


@pytest.mark.parametrize("text", ["Short", "Spotify · Dispute resolution", "x" * 50, "A" * 300, "Arbitration " * 900])
@pytest.mark.parametrize("room", [120, 360, 710])
def test_cut_fits_the_room_and_marks_what_it_cut(text, room):
    f = card.font(card.SANS, 28)
    out = card.cut(text, f, room)
    if card.width(text, f) <= room:
        assert out == text
    else:
        assert out.endswith(card.ELLIPSIS) and card.width(out, f) <= room
        assert text.startswith(out.removesuffix(card.ELLIPSIS))
        kept = len(out) - 1
        rest = text[kept:]
        more = kept + len(rest) - len(rest.lstrip()) + 1  # through the next character that is not a space
        assert card.width(text[:more].rstrip() + card.ELLIPSIS, f) > room  # it kept as much as fits
