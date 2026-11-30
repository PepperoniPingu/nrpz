"""Hardware-free tests for the framing parser and helpers.

The record vectors below are real bytes captured from NRP-Z11 sensors answering
SCPI queries and producing pushed measurement results, so these are genuine
regression tests of the observed wire protocol.
Run with `pytest`, or directly: `python tests/test_nrpz.py`.
"""

import pytest
from usb.core import USBError, USBTimeoutError

from nrpz import PID, VID, NrpError, NrpZ, __version__, dbm, decode_message, main

# Real *IDN? response: four 'T' text records (offset in bytes[4:6]) + 'R' end.
IDN_RECORDS = [
    bytes.fromhex("54000b030000524f4844452653434857"),  # off 0  "ROHDE&SCHW"
    bytes.fromhex("54000b030a0041525a2c4e52502d5a31"),  # off 10 "ARZ,NRP-Z1"
    bytes.fromhex("54000b031400312c3130313639392c30"),  # off 20 "1,101699,0"
    bytes.fromhex("54000b031e00342e3136000000000000"),  # off 30 "4.16"
    bytes.fromhex("52000b03000000000000000000000000"),  # 'R' end, status 0
]

# Real SENS:FREQ? response: one 'L' float record (1e9) + 'R' end.
FREQ_RECORDS = [
    bytes.fromhex("4c000309286b6e4e0000000000000000"),  # float32 LE 0x4e6e6b28 = 1e9
    bytes.fromhex("52000309000000000000000000000000"),
]

# Real records from NRP-Z11 / firmware 04.16.
#
# Important observation: byte[1] == 0x09 occurs on valid data/state records
# ('T', 'L', 'N', 'Z', 'E'). It must therefore not be interpreted generically
# as a standalone error/status byte for those record types.
FREQ_RECORDS_BYTE1_09 = [
    bytes.fromhex("4c09030920bcbe4c0000000000000000"),  # 100e6 float32
    bytes.fromhex("52000309000000000000000000000000"),
]

# Real SENS:RANG? response. 'N' carries a little-endian int32 at bytes[4:8].
RANGE_RECORDS_N = [
    bytes.fromhex("4e09030c020000000000000000000000"),  # integer 2
    bytes.fromhex("5200030c000000000000000000000000"),
]

# Abbreviated real *TST? response: keepalives, integer result, final ack.
SELFTEST_RECORDS_N = [
    bytes.fromhex("7a000000000000000000000000000000"),
    bytes.fromhex("7a000000000000000000000000000000"),
    bytes.fromhex("4e090b04010000000000000000000000"),  # integer 1
    bytes.fromhex("52000b04000000000000000000000000"),
]

# Real pushed average-power transaction at 100 MHz, range 0, averaging 16,
# with TinySA Ultra+ enabled at nominal -30 dBm.
# Sequence: Z(wait) -> R(ack) -> Z(measuring) -> z/z/z -> E(result) -> Z(idle).
# E payload = 7.776138204462768e-07 W (~ -31.092 dBm).
MEASUREMENT_RECORDS_MINUS_30_DBM = [
    bytes.fromhex("5a090200000000000000000000000000"),
    bytes.fromhex("52000903000000000000000000000000"),
    bytes.fromhex("5a090300000000000000000000000000"),
    bytes.fromhex("7a3f0300000000000000000000000000"),
    bytes.fromhex("7a8f0300000000000000000000000000"),
    bytes.fromhex("7adf0300000000000000000000000000"),
    bytes.fromhex("4509030037bd50350000000000000000"),
    bytes.fromhex("5a090000000000000000000000000000"),
]


def test_text_reassembly():
    status, text, floats = decode_message(IDN_RECORDS)
    assert status == 0
    assert text == "ROHDE&SCHWARZ,NRP-Z11,101699,04.16"
    assert floats == []


def test_numeric_query():
    status, text, floats = decode_message(FREQ_RECORDS)
    assert status == 0
    assert text == ""
    assert len(floats) == 1
    assert abs(floats[0] - 1e9) < 1.0  # exact float32 for 1e9




def test_data_record_byte1_09_is_not_query_error():
    status, text, floats = decode_message(FREQ_RECORDS_BYTE1_09)
    assert status == 0
    assert text == ""
    assert len(floats) == 1
    assert abs(floats[0] - 100e6) < 1.0


def test_integer_n_record():
    status, text, values = decode_message(RANGE_RECORDS_N)
    assert status == 0
    assert text == ""
    assert values == [2]


def test_integer_n_record_after_keepalives():
    status, text, values = decode_message(SELFTEST_RECORDS_N)
    assert status == 0
    assert text == ""
    assert values == [1]


def test_error_status_byte():
    # 'R' with a non-zero status (0x89 = unknown command) must surface.
    recs = [bytes.fromhex("52890000000000000000000000000000")]
    status, _, _ = decode_message(recs)
    assert status == 0x89




class _FakeDev:
    def __init__(self, records=()):
        self.writes = []
        self.records = iter(records)

    def read(self, endpoint, size, timeout):
        record = next(self.records, USBTimeoutError("timeout"))
        if isinstance(record, Exception):
            raise record
        return record

    def write(self, endpoint, data, timeout=None):
        self.writes.append((endpoint, bytes(data), timeout))
        return len(data)


def _sensor_for_pushed_records(records):
    sensor = NrpZ.__new__(NrpZ)
    sensor.dev = _FakeDev(records)
    return sensor


def test_measure_power_accepts_captured_e_record_byte1_09(capsys):
    sensor = _sensor_for_pushed_records(MEASUREMENT_RECORDS_MINUS_30_DBM)
    sensor.write = lambda cmd: None
    w = sensor.measure_power(100e6, count=16, timeout=2000, check_freq=False)
    assert abs(w - 7.776138204462768e-7) < 1e-15
    assert capsys.readouterr().err == ""


def test_query_rejects_partial_response_without_ack():
    sensor = _sensor_for_pushed_records(IDN_RECORDS[:-1])
    with pytest.raises(NrpError, match="acknowledgement"):
        sensor.idn()


def test_query_rejects_error_ack_even_with_payload():
    sensor = _sensor_for_pushed_records([FREQ_RECORDS[0], bytes.fromhex("5289" + "00" * 14)])
    with pytest.raises(NrpError, match="UNKNOWNCOMMAND"):
        sensor.ask("SENS:FREQ?")


def test_zero_rejects_missing_ack():
    with pytest.raises(NrpError, match="acknowledgement"):
        _sensor_for_pushed_records([]).zero()


def test_measurement_requires_init_ack():
    with pytest.raises(NrpError, match="before INIT acknowledgement"):
        _sensor_for_pushed_records(MEASUREMENT_RECORDS_MINUS_30_DBM[2:])._acquire_power()


@pytest.mark.parametrize("status", [0x02, 0x08, 0x40])
def test_measurement_rejects_invalid_readings(status):
    records = MEASUREMENT_RECORDS_MINUS_30_DBM.copy()
    result = records[6]
    records[6] = result[:1] + bytes([status]) + result[2:]
    with pytest.raises(NrpError, match="measurement failed"):
        _sensor_for_pushed_records(records)._acquire_power()


def test_measurement_reports_disconnect_immediately():
    sensor = _sensor_for_pushed_records([USBError("device disconnected")])
    with pytest.raises(USBError, match="device disconnected"):
        sensor._acquire_power()


def test_query_rejects_short_record():
    sensor = _sensor_for_pushed_records([b"R"])
    with pytest.raises(NrpError, match="invalid USB record length"):
        sensor.idn()


def test_query_rejects_short_write():
    sensor = _sensor_for_pushed_records(IDN_RECORDS)
    sensor.dev.write = lambda endpoint, data, timeout: len(data) - 1
    with pytest.raises(NrpError, match="incomplete USB write"):
        sensor.idn()


def test_cli_stops_when_requested_zero_fails(monkeypatch, capsys):
    import nrpz.__main__ as cli

    class Sensor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def zero(self):
            raise NrpError("zero failed")

    monkeypatch.setattr(cli, "NrpZ", Sensor)
    assert cli.main(["power", "--zero"]) == 1
    assert capsys.readouterr().err == "error: zero failed\n"


def test_public_usb_ids():
    assert (VID, PID) == (0x0AAD, 0x000C)


def test_measurement_fixture_contains_normal_init_ack():
    init_ack = MEASUREMENT_RECORDS_MINUS_30_DBM[1]
    result = MEASUREMENT_RECORDS_MINUS_30_DBM[6]
    assert init_ack[0] == ord("R")
    assert init_ack[1] == 0x00
    assert result[0] == ord("E")
    assert result[1] == 0x09


def test_help_no_device():
    # -h / --help must work without a sensor connected (no device access).
    assert main(["-h"]) == 0
    assert main(["--help"]) == 0
    assert main(["help"]) == 0


def test_version_no_device(capsys):
    assert main(["--version"]) == 0
    assert capsys.readouterr().out == f"nrpz {__version__}\n"


def test_dbm():
    assert abs(dbm(1e-3) - 0.0) < 1e-9  # 1 mW == 0 dBm
    assert abs(dbm(1.0) - 30.0) < 1e-9  # 1 W  == +30 dBm
    assert dbm(0.0) == float("-inf")
    assert dbm(-1e-9) == float("-inf")  # negative (below zero) -> -inf


from nrpz.codec import decode_record
from nrpz.enums import NrpRtype, NrpStatus, NrpDataType, NrpTriggerState

def test_decode_float_result():
    rec = decode_record(
        bytes.fromhex("4509030037bd50350000000000000000")
    )

    assert rec.type is NrpRtype.FLOAT_RESULT
    assert rec.status is NrpStatus.HARDWARE
    assert rec.group == 3
    assert rec.parameter == 0
    assert rec.payload.values[0] == pytest.approx(7.776138204462768e-7)
    assert rec.payload.values[1:] == (0.0, 0.0)

def test_still_alive_byte1_is_not_status():
    rec = decode_record(
        bytes.fromhex("7a8f0300000000000000000000000000")
    )

    assert rec.type is NrpRtype.STILL_ALIVE
    assert rec.status is None
    assert rec.payload.marker == 0x8F
    assert rec.payload.state is NrpTriggerState.MEASURING

@pytest.mark.parametrize("size", [0, 15, 17])
def test_record_requires_exactly_16_bytes(size):
    with pytest.raises(ValueError):
        decode_record(bytes(size))

if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
