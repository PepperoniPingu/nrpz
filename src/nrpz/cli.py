import argparse
import sys
import time
from collections import deque
from math import isfinite
from typing import Callable, TextIO

from nrpz import __version__
from nrpz.nrpz import NrpError, NrpZ
from nrpz.util import dbm, humanize

MONITOR_WINDOW = 20
MEASURE_MSG_TEMPLATE = "{value: 8.3f} {prefix:1}W    {dbm: 7.2f} dBm"

HELP = """\
nrpz - native Linux driver for R&S NRP-Z USB power sensors

usage:
  nrpz [idn]                  print sensor identity (*IDN?)  [default]
  nrpz power <freq_hz> [--zero]
                              average-power measurement at <freq_hz> Hz;
                              --zero runs a zero calibration first
  nrpz monitor <freq_hz> [--rate HZ] [--window N]
                              continuously monitor power; update HZ times/second
  nrpz test                   run the sensor self-test
  nrpz '<SCPI>'               send raw SCPI; queries (with ?) print the reply
  nrpz -h | --help            show this help
  nrpz --version              show the package version

examples:
  nrpz
  nrpz power 2.4e9 --zero
  nrpz monitor 2.4e9 --rate 2
  nrpz 'SENS:FREQ?'
"""


def build_argument_parser():
    parser = argparse.ArgumentParser(
        prog="nrpz",
        description="Native Linux driver for R&S NRP-Z USB power sensors",
        epilog="examples:\n  nrpz\n  nrpz power 2.4e9 --zero\n  nrpz 'SENS:FREQ?'",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")
    commands.add_parser("idn", aliases=["id"], help="print sensor identity (*IDN?)")
    commands.add_parser("test", aliases=["selftest"], help="run the sensor self-test")

    power = commands.add_parser("power", aliases=["meas", "measure"], help="measure average power")
    power.add_argument("freq_hz", type=float, nargs="?", default=1e9, help="frequency in Hz")
    power.add_argument("--offset", "-o", type=float, default=0, help="external offset in dB")
    power.add_argument("--zero", action="store_true", help="run zero calibration first")

    monitor = commands.add_parser("monitor", help="continuously monitor average power")
    monitor.add_argument("freq_hz", type=float, nargs="?", default=1e9, help="frequency in Hz")
    monitor.add_argument(
        "--rate",
        "-r",
        type=float,
        default=1.0,
        metavar="HZ",
        help="monitoring updates per second (default: 1)",
    )
    monitor.add_argument(
        "--window",
        "-w",
        type=int,
        default=1,
        metavar="N",
        help="smooth over the last N readings (default: 1)",
    )
    monitor.add_argument("--offset", "-o", type=float, default=0, help="external offset in dB")
    monitor.add_argument("--zero", action="store_true", help="run zero calibration first")

    raw = commands.add_parser("raw", help=argparse.SUPPRESS)
    raw.add_argument("scpi", nargs="+", metavar="SCPI")
    return parser


class CliExec:
    device: NrpZ
    args: argparse.Namespace
    command: Callable
    sink: Callable

    def __init__(self, device: NrpZ, args: argparse.Namespace, file: TextIO = None):
        self.device = device
        self.args = args

        def sink(*args, **kwargs):
            kwargs.setdefault("file", file)
            print(*args, **kwargs)

        self.sink = sink

        if args.command is None or args.command in ("id", "idn"):
            self.command = lambda: self.sink(device.idn())
        elif args.command in ("test", "selftest"):
            self.command = lambda: self.sink(device.selftest())
        elif args.command in ("power", "meas", "measure"):
            self.command = self.measure
        elif args.command == "monitor":
            self.command = self.monitor
        else:  # raw SCPI passthrough
            self.command = self.scpi_passthrough

    def run(self):
        self.command()

    def scpi_passthrough(self):
        for c in self.args.scpi:
            if "?" in c:
                self.sink(self.device.ask(c))
            else:
                self.device.write(c)
                self.sink(f"{c} (sent)")

    def measure(self):
        if self.args.zero:
            self.device.zero()
        watts = self.device.measure_power(self.args.freq_hz, offset_dB=self.args.offset)
        value, prefix = humanize(watts)
        self.sink(MEASURE_MSG_TEMPLATE.format(value=value, prefix=prefix, dbm=dbm(watts)))

    def monitor(self):
        if not isfinite(self.args.rate) or self.args.rate <= 0:
            raise NrpError("monitoring rate must be finite and greater than zero")
        if self.args.window <= 0:
            raise NrpError("smoothing window must be greater than zero")
        if self.args.zero:
            self.device.zero()
        interval = 1.0 / self.args.rate
        readings = deque(maxlen=MONITOR_WINDOW)
        self.device._configure_power(
            self.args.freq_hz, self.args.window, self.args.offset, "MOVing"
        )
        rendered_lines = 0
        try:
            while True:
                started = time.monotonic()
                watts = self.device._acquire_power()
                value, prefix = humanize(watts)
                readings.append(
                    MEASURE_MSG_TEMPLATE.format(value=value, prefix=prefix, dbm=dbm(watts))
                )
                if rendered_lines > 1:
                    self.sink(f"\033[{rendered_lines - 1}F", end="")
                for index, reading in enumerate(readings):
                    end = "\n" if index + 1 < len(readings) else ""
                    self.sink(f"\r\033[2K{reading}", end=end)
                rendered_lines = len(readings)
                sys.stdout.flush()
                time.sleep(max(0.0, interval - (time.monotonic() - started)))
        except KeyboardInterrupt:
            self.sink()
