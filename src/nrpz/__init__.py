"""Native Linux driver for Rohde & Schwarz NRP-Z USB power sensors.

No VISA, no vendor DLLs -- talks the sensor's USB protocol directly via libusb.
The protocol was reverse-engineered from R&S libraries and verified against an
NRP-Z11 (readings checked against a reference source).

The sensor is a vendor-specific USB device (0aad:000c) with two 16-byte bulk
endpoints and speaks SCPI. Old sensors like the NRP-Z11 are "legacy-native":
just claim the interface and talk -- no vendor control transfer (newer sensors
booting in binary mode would need VRT_SET_LEGACY_OPEN, req 0x09, which the
NRP-Z11 STALLs).

Wire format
-----------
Write : SCPI text + '\\n' to EP 0x01 (bulk OUT).
Read  : stream of 16-byte records from EP 0x82 (bulk IN). byte[0] = record type:
          'T' 0x54  text     : byte[4:6]=uint16 LE offset, byte[6:16]=10 chars
          'L' 0x4c  parameter: float32 LE at byte[4:8]      (e.g. FREQ readback)
          'E' 0x45  result   : float32 LE at byte[4:8]; byte[1]=result status
          'N' 0x44  result   : integer LE at byte[4:8]; byte[1]=result status
          'Z' 0x5a  state    : byte[2]=trigger state (0 idle,2 wait,3 measuring)
          'R' 0x52  end/ack  : byte[1]=status/error code (0=OK, e.g. 0x89=unknown)
        The sensor answers EVERY command with one message ending in an 'R'; a
        query puts its data records before that 'R'. Read one full message per
        command written or the TX FIFO desyncs. Measurement results arrive as a
        separate pushed message ('Z' MEASURING -> 'E' result -> 'Z' IDLE) after
        the INIT command's own 'R' ack.

Scope: legacy text/scalar mode -- *IDN?, config, zeroing, average power. Trace/
CCDF waveform block reads (the native binary typed-queue protocol) are not
decoded.
"""

from importlib.metadata import PackageNotFoundError, version

from nrpz.codec import decode_message, decode_record
from nrpz.enums import NrpRtype
from nrpz.nrpz import PID, VID, NrpError, NrpZ
from nrpz.util import dbm, humanize

try:
    __version__ = version("nrpz")
except PackageNotFoundError:
    __version__ = "unknown"

__all__ = [
    "NrpZ",
    "NrpError",
    "NrpRtype",
    "decode_message",
    "decode_record",
    "dbm",
    "humanize",
    "VID",
    "PID",
    "main",
]


def main(argv=None):
    from nrpz.__main__ import main as cli_main

    return cli_main(argv)
