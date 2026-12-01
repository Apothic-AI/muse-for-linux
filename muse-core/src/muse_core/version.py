"""The core's version and the wire-protocol integer, in one place.

``__version__`` is the *only* place this string is written: pyproject.toml reads
it (``dynamic = ["version"]`` under ``[project]``, resolved by
``[tool.setuptools.dynamic]``), and both ``initialize`` (``agent_info.version``
and ``_meta.core_version``) and ``core/ping`` report it. Bumping it here changes
what a client sees on the wire and what packaging records, with no second
literal to drift.

``CORE_PROTOCOL`` is the only compatibility gate. It is an integer, and it
changes only when the extension surface changes in a way that makes an older
client wrong. ``core_version`` is diagnostic: a client may show it, and must not
refuse to talk over a difference in it. See ``docs/design/lifecycle.md`` section
5 for the negotiation this supports.
"""

from __future__ import annotations

__version__ = "0.1.0"

#: Bumped only for an incompatible change to the Muse extension surface.
CORE_PROTOCOL = 1
