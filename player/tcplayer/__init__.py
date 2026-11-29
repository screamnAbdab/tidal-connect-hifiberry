"""tcplayer: a Tidal Connect device (player) implementation.

A clean-room reimplementation of the Tidal Connect *device* side of the
protocol, written to fix the bugs in the closed `tdcn` binary (skip not
working, queue edits ignored, shuffle/repeat greyed out, IPv4-only). See
docs/PROTOCOL.md for the observed protocol and README.md for scope and the
certificate/TLS boundary this project deliberately does not cross.
"""

__version__ = "0.1.0"
