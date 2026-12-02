"""The Muse gadget SDK subset this artifact ships.

Everything under ``musegadget/`` is upstream code, copied byte for byte from
facebookincubator/muse-gadget-sdk at the commit recorded in ``PROVENANCE.json``,
and is not modified here. That file also names the parts this bundle
deliberately does not carry, and why; :mod:`muse_core.sdk` reports each part's
branch from those facts rather than guessing.

A vendored tree keeps upstream's version, not muse-core's: ``musegadget/__init__.py``
declaring its own ``__version__`` is expected. The core's version literal lives in
``muse_core/version.py`` and nowhere else.
"""
