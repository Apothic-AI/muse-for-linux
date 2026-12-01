"""muse-core: ACP server for Muse over the gadget SDK Link channel."""

# The version literal lives in version.py and nowhere else; packaging reads it.
from .version import CORE_PROTOCOL, __version__  # noqa: F401

from .agent import MuseAgent  # noqa: F401
from .link import LinkNotPaired, LinkTransport, MockLinkTransport, RealLinkTransport, make_transport  # noqa: F401
