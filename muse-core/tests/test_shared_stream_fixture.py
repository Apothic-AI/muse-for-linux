"""The shared pi-rooms stream fixture, read from the Go side of the tree.

    muse-tui/internal/ui/testdata/fixtures/pi-rooms/pi-rooms-stream.jsonl

The two decoders differ on purpose: rooms.decode_stream keeps a line that is not
JSON as text, while the Go pump names it. What must not differ is the population -
every non-blank line must come back accounted for, on both sides. This file is the
Python half of that agreement; the Go half is internal/ui/watch_fixture_test.go.

The fixture is read across the package boundary rather than copied, because a copy
is exactly the thing that stops modelling the other reader when that reader changes.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from muse_core.dropins import rooms  # noqa: E402

FIXTURE = (
    ROOT.parent / "muse-tui" / "internal" / "ui" / "testdata"
    / "fixtures" / "pi-rooms" / "pi-rooms-stream.jsonl"
)


def test_the_fixture_exists_on_both_sides():
    # Positive control. The Go suite reads the same path, so an absent file would
    # otherwise make both suites quiet rather than wrong.
    assert FIXTURE.is_file(), "shared fixture missing at %s" % FIXTURE


def test_every_non_blank_line_comes_back():
    text = FIXTURE.read_text()
    lines = [line for line in text.splitlines() if line.strip()]
    items = rooms.decode_stream(text)
    assert len(items) == len(lines), "%d lines produced %d items" % (len(lines), len(items))


def test_the_body_bearing_event_decodes_to_a_dict_with_its_body():
    items = rooms.decode_stream(FIXTURE.read_text())
    bodies = [item["body"] for item in items if isinstance(item, dict) and item.get("body", "").strip()]
    assert bodies == ["run the eval"], bodies


def test_an_undecodable_line_is_kept_as_text_not_dropped():
    items = rooms.decode_stream(FIXTURE.read_text())
    assert "{not json" in items, items
    assert 123 in items, items
