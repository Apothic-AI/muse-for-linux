"""The surface capability map: what the Link can read, and what it cannot.

Swarm-72k asked for read methods for Feed, Ideas, Goals, Library and Spaces.
The discovery says there is nothing to read: the SDK's Link client names no
such path, its chat events carry no such content, and the service socket's ops
are only message / subscribe_chat / muse_name. So the honest half is a
capability answer with evidence, not a read method over invented paths.

Three gates keep that honest:

* the map covers the replica's whole rail and every entry says supported or not;
* an unsupported surface carries **no content key** — no empty list dressed as
  an answer;
* the SDK boundary is asserted against the clone itself, so the day upstream
  adds a feed/ideas/goals/library/spaces path this fails and points at the bead
  instead of quietly staying wrong.
"""

from __future__ import annotations

import pathlib
import re

import pytest

from muse_core import sdk, surfaces
from muse_core.agent import MuseAgent
from muse_core.extensions import EXTENSIONS, capability_meta
from muse_core.link import MockLinkTransport

SURFACES = "ai.apothic/muse/core/surfaces"

#: The replica rail (muse-tui/internal/ui/surfaces.go: SurfaceID). Mirrored as a
#: literal so this half does not read the other subrepo's files in its tests.
RAIL = {"chats", "feed", "ideas", "goals", "library", "devices", "spaces",
        "settings"}

#: The five the bead asks about, none of which the Link can supply.
UNREADABLE = {"feed", "ideas", "goals", "library", "spaces"}

#: Keys that would mean the map had started inventing content.
CONTENT_KEYS = {"items", "rows", "data", "posts", "entries", "results",
                "list", "messages"}


def test_the_map_covers_the_whole_rail():
    assert set(surfaces.capability_map()["surfaces"]) == RAIL | {"voice"}


def test_the_five_panels_are_reported_unreadable_with_their_reason():
    mapped = surfaces.capability_map()["surfaces"]
    for name in sorted(UNREADABLE):
        entry = mapped[name]
        assert entry["supported"] is False, name
        assert entry["reason"], name
        assert "no " in entry["reason"], name
        assert "Link" in entry["evidence"], name
        assert entry["would_close_it"], name


def test_the_supported_surfaces_name_extensions_that_exist():
    for name, entry in surfaces.capability_map()["surfaces"].items():
        if not entry["supported"]:
            continue
        assert entry["via"], name
        missing = [method for method in entry["via"] if method not in EXTENSIONS]
        assert missing == [], (name, missing)


def test_an_unreadable_surface_carries_no_content():
    """No empty list dressed as an answer — the rule this repo keeps."""
    for name, entry in surfaces.capability_map()["surfaces"].items():
        if entry["supported"]:
            continue
        assert not (CONTENT_KEYS & set(entry)), name


async def test_core_surfaces_is_advertised_and_answers():
    agent = MuseAgent(link=MockLinkTransport())

    answer = await agent.ext_method(SURFACES, {})

    assert answer["ok"] is True
    assert answer["surfaces"] == surfaces.capability_map("mock")["surfaces"]
    assert answer["checked"] == surfaces.CHECKED
    meta = capability_meta("mock")["ai.apothic/muse"]
    assert f"_{SURFACES}" in meta["extensions"]


def test_the_voice_entry_prices_each_transport_honestly():
    """Voice is supported only where a call can really run (swarm-rcmc.1).

    Mock always (scripted fake audio, labelled mock); the service socket
    never (CALL_GAP, no voice op); real only when the SDK voice stack and
    sounddevice import in this build, else the capability sentence.
    """
    from muse_core.service_link import CALL_GAP

    mapped = surfaces.capability_map("mock")["surfaces"]
    assert set(mapped) == RAIL | {"voice"}
    voice = mapped["voice"]
    assert voice["supported"] is True
    assert voice["transport"] == "mock"
    assert voice["via"] == list(surfaces.VOICE_METHODS)
    missing = [m for m in voice["via"] if m not in EXTENSIONS]
    assert missing == [], missing

    service = surfaces.capability_map("service")["surfaces"]["voice"]
    assert service["supported"] is False
    assert service["reason"] == CALL_GAP
    assert service["transport"] == "service"

    real = surfaces.capability_map("real")["surfaces"]["voice"]
    if real["supported"]:
        assert real["via"] == list(surfaces.VOICE_METHODS)
    else:
        assert real["reason"]
        assert not (CONTENT_KEYS & set(real))

# -- the SDK boundary, asserted against the clone ---------------------------

def _covered_sdk_src() -> pathlib.Path:
    """The developer checkout's ``src`` dir, or skip with the date it was checked.

    Deliberately not ``sdk.source_path()``: since swarm-erj.43 that is the
    bundle this artifact ships, which carries ``musegadget/fileops.py`` only.
    The boundary below is a claim about *upstream* - the paths and events the
    real SDK names - so it is asserted where upstream is, the developer clone,
    and the bundle is not allowed to stand in for it. If the clone is absent
    the claim is unchecked, and the skip says so instead of going green.
    """
    src = pathlib.Path(sdk.developer_checkout())
    directory = src / "musegadget"
    if not (directory / "link_client.py").exists():
        pytest.skip(f"no musegadget clone at {src}: the map records what "
                    f"was checked on 2026-12-01")
    return src


def _link_paths(src: pathlib.Path) -> set[str]:
    """Every quoted ``/path`` the SDK's Link client, voice and service name."""
    paths: set[str] = set()
    for name in ("link_client.py", "voice_call.py", "video_call.py",
                 "service.py"):
        path = src / "musegadget" / name
        if path.exists():
            paths.update(re.findall(r'"(/[A-Za-z0-9/_.?&={}-]+)"',
                                    path.read_text(encoding="utf-8")))
    return paths


def test_the_sdk_still_has_no_read_path_for_the_five_surfaces():
    """If this fails, upstream grew a surface: build the read method."""
    src = _covered_sdk_src()

    words = ("feed", "idea", "goal", "librar", "space")
    leaked = sorted(path for path in _link_paths(src)
                    if any(word in path.lower() for word in words))

    assert leaked == [], (
        f"the SDK now names surface paths {leaked}: the Link may expose "
        "feed/ideas/goals/library/spaces now, so swarm-72k's read methods can "
        "be built — until they are, this map is wrong and this gate says so")


def test_the_surface_events_are_still_the_ones_checked():
    """The event kinds the evidence names are still the SDK's own."""
    src = _covered_sdk_src()
    turn = (src / "musegadget" / "muse_turn.py").read_text(encoding="utf-8")
    named = set(re.findall(r'"((?:delta|agent|task)\.[a-z_.]+)"', turn))

    assert set(surfaces.EVENT_KINDS) <= named, sorted(named)
