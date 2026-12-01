"""Registration identity and the device guide.

Mock mode only (no pairing, no token): ``device_family``, ``model_id``,
``model_name`` and the guide describe this software, so they are set without a
gadget. ``node_id`` and ``display_name`` come from the pairing identity, which
mock mode does not have, so they stay empty rather than being invented.
"""

import pytest

import stand_in_sdk
from muse_core import identity
from muse_core.agent import MuseAgent
from muse_core.device import DeviceCommands
from muse_core.extensions import EXTENSIONS, capability_meta
from muse_core.link import MockLinkTransport


def test_description_carries_identity_and_a_guide():
    described = identity.describe(version="0.1.0", commands={})
    params = described.register_params()

    # DEVICE.md, "Identity in link.register".
    assert params["device_family"] == "gadget"
    assert params["model_id"] == identity.MODEL_ID
    assert params["metadata"]["model_name"] == identity.MODEL_NAME
    assert params["platform"] == "linux"
    assert params["version"] == "0.1.0"
    # Honest in mock mode: no pairing identity exists, so nothing is invented.
    assert params["node_id"] == ""
    assert params["display_name"] == ""

    # A guide is attached and advertised as an ordinary command.
    assert described.guide
    assert params["commands_v2"][identity.GUIDE_COMMAND]["description"]


def test_description_follows_the_seams_description_branch(seam):
    """When the seam resolved a DeviceDescription, describe() uses that class.

    The stand-in records its own construction, so this says which branch ran
    without each test inspecting types.
    """
    stand_in_sdk.Description.reset()
    seam(description=True)
    described = identity.describe(version="0.1.0", commands={})

    assert stand_in_sdk.Description.constructed, "the SDK branch did not run"
    params = described.register_params()
    # The same link.register payload the real DeviceDescription builds.
    assert params["device_family"] == "gadget"
    assert params["model_id"] == identity.MODEL_ID
    assert params["metadata"]["model_name"] == identity.MODEL_NAME
    assert params["commands_v2"][identity.GUIDE_COMMAND]["description"]


def test_guide_follows_the_protocols_device_md_rules():
    guide = identity.GUIDE
    assert 0 < len(guide.encode("utf-8")) <= identity.MAX_GUIDE_BYTES
    # One top-level heading on the first line; no links, HTML or code blocks.
    assert guide.splitlines()[0].startswith("# ")
    assert guide.count("\n# ") == 0
    for forbidden in ("http://", "https://", "```", "<", "\\"):
        assert forbidden not in guide, forbidden


def test_device_guide_is_advertised_in_capability_meta():
    meta = capability_meta("mock")["ai.apothic/muse"]
    assert "_ai.apothic/muse/device/guide" in meta["extensions"]
    assert "ai.apothic/muse/device/guide" in meta["device"]
    # The count the suite reports is the real dict length, not a constant.
    assert len(meta["extensions"]) == len(EXTENSIONS)
    assert len(meta["device"]) == sum(
        1 for spec in EXTENSIONS.values() if spec["group"] == "device")


def test_identity_values_pass_the_protocol_rules():
    identity.check_identity(identity.MODEL_ID, identity.MODEL_NAME,
                            identity.GUIDE)
    with pytest.raises(ValueError):
        identity.check_identity("Muse_Bad", identity.MODEL_NAME, None)
    with pytest.raises(ValueError):
        identity.check_identity(identity.MODEL_ID, 'a "quoted" name', None)
    with pytest.raises(ValueError):
        identity.check_identity(identity.MODEL_ID, identity.MODEL_NAME, "")


@pytest.mark.asyncio
async def test_device_guide_extension_serves_the_guide():
    agent = MuseAgent(link=MockLinkTransport(), device=DeviceCommands())
    reply = await agent.ext_method("ai.apothic/muse/device/guide", {})
    assert reply["ok"] is True
    assert reply["method"] == "device.guide"
    assert reply["payload"]["format"] == "markdown"
    assert reply["payload"]["guide"] == identity.GUIDE
