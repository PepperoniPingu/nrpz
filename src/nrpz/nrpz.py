import math
import sys
import time
from typing import List

import usb.core
import usb.util

from nrpz.codec import RECORD_SIZE, decode_message, decode_record
from nrpz.enums import NrpRtype, NrpStatus

VID, PID = 0x0AAD, 0x000C
EP_OUT, EP_IN = 0x01, 0x82


class NrpError(Exception):
    pass


class NrpZ:
    def __init__(self, serial=None):
        match = (lambda d: usb.util.get_string(d, d.iSerialNumber) == serial) if serial else None
        self.dev = usb.core.find(idVendor=VID, idProduct=PID, custom_match=match)
        if self.dev is None:
            raise NrpError("NRP-Z sensor not found (0aad:000c). Plugged in? In 'dialout' group?")

    # ---- lifecycle -----------------------------------------------------
    def open(self):
        d = self.dev
        try:
            if d.is_kernel_driver_active(0):
                d.detach_kernel_driver(0)
        except (NotImplementedError, usb.core.USBError):
            pass
        # NB: do NOT set_configuration() -- SET_CONFIGURATION resets the sensor's
        # SCPI session and the first responses come back empty.
        try:
            usb.util.claim_interface(d, 0)
            self._drain()
        except BaseException:
            self.close()
            raise
        return self

    def close(self):
        usb.util.dispose_resources(self.dev)

    def __enter__(self):
        return self.open()

    def __exit__(self, *a):
        self.close()

    # ---- raw record I/O ------------------------------------------------
    def _drain(self):
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            try:
                self.dev.read(EP_IN, RECORD_SIZE, timeout=60)
            except usb.core.USBTimeoutError:
                return
        raise NrpError("sensor did not become idle while draining USB records")

    def _rec(self, timeout_ms):
        record = bytes(self.dev.read(EP_IN, RECORD_SIZE, timeout=timeout_ms))
        if len(record) != RECORD_SIZE:
            raise NrpError(f"invalid USB record length: expected {RECORD_SIZE}, got {len(record)}")
        return record

    def _read_records(self, idle_ms, max_ms) -> List[bytes]:
        """Read raw 16-byte records up to and including the 'R' terminator.
        Inactivity timeout: keeps waiting while records arrive (including 'z'
        keepalives during slow ops), raises if the terminator never arrives."""
        deadline = time.monotonic() + max_ms / 1000
        recs = []
        while (remaining_ms := math.ceil((deadline - time.monotonic()) * 1000)) > 0:
            try:
                rec = self._rec(min(math.ceil(idle_ms), remaining_ms))
            except usb.core.USBTimeoutError as exc:
                raise NrpError("timed out waiting for sensor acknowledgement") from exc
            recs.append(rec)
            if rec[0] == NrpRtype.END:
                return recs
        raise NrpError("timed out waiting for sensor acknowledgement")

    def _read_message(self, idle_ms=1500, max_ms=15000):
        """Read one response message and decode it -> (status, text, floats)."""
        return decode_message(self._read_records(idle_ms, max_ms))

    # ---- command layer -------------------------------------------------
    def _send(self, cmd):
        data = (cmd.rstrip("\n") + "\n").encode()
        if self.dev.write(EP_OUT, data, timeout=2000) != len(data):
            raise NrpError(f"incomplete USB write for {cmd!r}")

    def write(self, cmd):
        """Send a command and consume its ack. Raises on device error status."""
        self._send(cmd)
        status, _, _ = self._read_message(idle_ms=2000)
        if status.is_error:
            raise NrpError(f"{cmd!r} -> {status}")

    def ask(self, cmd, idle_ms=1500, max_ms=15000):
        """Query returning text (str) or, for numeric queries, a float."""
        if not all(math.isfinite(ms) and ms > 0 for ms in (idle_ms, max_ms)):
            raise ValueError("query timeouts must be finite and positive")
        self._send(cmd)
        status, text, floats = self._read_message(idle_ms=idle_ms, max_ms=max_ms)
        if status.is_error:
            raise NrpError(f"{cmd!r} -> {status}")
        if floats and not text:
            return floats[0]
        return text

    # ---- high level ----------------------------------------------------
    def idn(self):
        return self.ask("*IDN?")

    def info(self):
        """Parse SYSTEM:INFO? into a dict (cal dates, power/freq range, etc.)."""
        d = {}
        for line in self.ask("SYSTEM:INFO?").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                d[k.strip()] = v.strip()
        return d

    _flim = None

    def freq_limits(self):
        """(min_hz, max_hz) of the sensor's calibrated frequency range."""
        if self._flim is None:
            i = self.info()
            self._flim = (float(i["MinFreq"]), float(i["MaxFreq"]))
        return self._flim

    def selftest(self):
        return self.ask("TEST:SENS?")

    def zero(self):
        """Zero the sensor. The RF input must be quiet (below the auto-zero
        threshold, ~ -30 dBm). Blocks until the ~4s calibration completes and
        raises if the sensor rejects it (status 0x04 = CALZERO, i.e. too much
        power at the input to zero)."""
        self._send("CALibration:ZERO:AUTO ONCE")
        status, _, _ = self._read_message(idle_ms=2500, max_ms=20000)
        if status.is_error:
            raise NrpError(
                f"zero rejected ({status}); disconnect or "
                "terminate the RF input (needs < ~-30 dBm) and retry"
            )
        self._drain()

    def measure_power(self, freq_hz=1e9, count=4, timeout=8000, offset_dB=0, check_freq=True):
        """One-shot average-power measurement. Returns calibrated power in watts
        (signed float32 -- near the noise floor with no signal it can read
        slightly negative, which is normal). `freq_hz` sets the calibration
        frequency: the sensor applies its stored cal-factor at this frequency,
        so pass the actual carrier frequency for a calibrated reading. `count`
        is the averaging factor; integration time = 2 * aperture * count."""
        self._configure_power(freq_hz, count, offset_dB, "REPeat", check_freq)
        return self._acquire_power(timeout)

    def _configure_power(self, freq_hz, count, offset_dB, tcontrol, check_freq=True):
        if check_freq:
            lo, hi = self.freq_limits()
            if not (lo <= freq_hz <= hi):
                raise NrpError(
                    f"freq {freq_hz:g} Hz outside calibrated range "
                    f"{lo:g}-{hi:g} Hz; reading would be uncalibrated"
                )
        for c in (
            "*RST",
            'SENSe:FUNCtion "POWer:AVG"',
            f"SENSe:FREQuency {freq_hz:g}",
            "SENSe:AVERage:COUNt:AUTO OFF",
            f"SENSe:AVERage:COUNt {count}",
            f"SENSe:AVERage:TCONtrol {tcontrol}",
            "SENSe:AVERage:STATe ON",
            f"SENSe:CORRection:OFFSet {offset_dB:g}",
            "SENSe:CORRection:OFFSet:STATe ON",
            "INITiate:CONTinuous OFF",
            "TRIGger:SOURce IMMediate",
        ):
            self.write(c)

    def _acquire_power(self, timeout=8000):
        # INIT: ack is 'Z'+'R'; the result is pushed afterwards as an 'E' record.
        self._send("INITiate:IMMediate")

        deadline = time.monotonic() + timeout / 1000.0
        acknowledged = False
        last_error = None
        while (remaining_ms := math.ceil((deadline - time.monotonic()) * 1000)) > 0:
            try:
                rec = self._rec(min(1000, remaining_ms))
            except usb.core.USBTimeoutError:
                continue

            result = decode_record(rec)
            status = result.status
            if result.type == NrpRtype.END:
                if status.is_error:
                    raise NrpError(f"INITiate:IMMediate -> {status}")
                acknowledged = True
            elif result.type in (NrpRtype.STATE_CHANGED, NrpRtype.RESULT):
                # Valid legacy Z and E records can carry 0x09 in this byte.
                if status.is_fatal or status in (
                    NrpStatus.OVERRANGE,
                    NrpStatus.OVERLOAD,
                    NrpStatus.RESULT_QUESTIONABLE,
                ):
                    raise NrpError(f"measurement failed: {status}")
                if status.is_error and status != NrpStatus.HARDWARE and status != last_error:
                    last_error = status
                    print(f"WARNING: non-fatal error {status}", file=sys.stderr)

            if result.type == NrpRtype.RESULT:
                if not acknowledged:
                    raise NrpError("measurement result arrived before INIT acknowledgement")
                watts = result.payload.values[0]
                self._drain()
                if not math.isfinite(watts):
                    raise NrpError("sensor returned a non-finite power reading")
                return watts
        raise NrpError("measurement timed out (no result pushed)")
