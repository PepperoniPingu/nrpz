import sys

from usb.core import NoBackendError, USBError

from nrpz.cli import CliExec, build_argument_parser
from nrpz.nrpz import NrpError, NrpZ


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if args and args[0] == "help":
        args[0] = "--help"

    commands = {"id", "idn", "test", "selftest", "power", "meas", "measure", "monitor", "raw"}
    if args and args[0] not in commands and args[0] not in ("-h", "--help", "--version"):
        args.insert(0, "raw")

    try:
        parsed = build_argument_parser().parse_args(args)
    except SystemExit as exc:
        return exc.code

    try:
        with NrpZ() as device:
            CliExec(device, parsed, sys.stdout).run()
    except (NrpError, NoBackendError, USBError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
