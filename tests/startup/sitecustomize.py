"""Hides this computer's Tailscale from the tests, so that none listens there.

Python loads a module of this name as it starts, and conftest.py puts this
folder on PYTHONPATH: a process that a test starts is covered without the test
having to remember it. Not covered is one started with -I or -E, or with an
environment not made from os.environ: such a test needs a stand-in of its own.
`cli.tailscale_address` itself stays the real one.
"""

import socket

_real = socket.if_nameindex


def without_tailscale():
    return [(index, name) for index, name in _real() if not name.startswith("tailscale")]


socket.if_nameindex = without_tailscale
