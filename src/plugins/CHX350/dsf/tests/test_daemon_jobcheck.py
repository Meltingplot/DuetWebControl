"""The M23/M32 job check of chx350-daemon.py against a stand-in for DSF's intercept connection.
Needs dsf-python (the daemon imports it), skipped without it."""

import importlib.util
import json
import os
import sys
import tempfile
from types import SimpleNamespace

import pytest

pytest.importorskip("dsf")

DSF_DIR = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, DSF_DIR)
_spec = importlib.util.spec_from_file_location("chx350_daemon", os.path.join(DSF_DIR, "chx350-daemon.py"))
daemon = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(daemon)

ORCA_TAIL = """G1 X10 Y10
; CONFIG_BLOCK_START
; filament_diameter = 2.85
; filament_settings_id = "Extrudr PLA NX2 Matt @0.8 nozzle"
; filament_type = PLA
; nozzle_diameter = 0.8
; printer_model = Meltingplot CHX 350
; required_nozzle_HRC = 3
; CONFIG_BLOCK_END
"""


class FakeIntercept:
    """Records what the daemon does with each intercepted code"""

    def __init__(self, model, real_path, codes_in=(), file_info=None):
        self.model = model
        self.real_path = real_path
        self.codes_in = list(codes_in)
        self.file_info = file_info if file_info is not None else SimpleNamespace(filament=[1000.0], custom_info={})
        self.resolved_paths = []
        self.messages = []
        self.answers = []

    def get_serialized_object_model(self):
        return json.dumps(self.model)

    def resolve_path(self, name):
        self.resolved_paths.append(name)
        return self.real_path

    def get_file_info(self, name):
        if isinstance(self.file_info, Exception):
            raise self.file_info
        return self.file_info

    def write_message(self, message_type, message, output_message, log_level):
        self.messages.append((message_type, message, output_message, log_level))

    def receive_code(self):
        code = self.codes_in.pop(0)
        if not self.codes_in:
            daemon._shutdown = True
        return code

    def ignore_code(self):
        self.answers.append(("ignore", None, None))

    def resolve_code(self, rtype, content=None):
        self.answers.append(("resolve", rtype, content))


def m23(name, channel="HTTP", major=23):
    """An intercepted ``M23 "<name>"`` (or M32): DSF hands the file name over as the parameter '@'"""
    return SimpleNamespace(channel=channel, major_number=major, parameters=[SimpleNamespace(letter="@", string_value=name)])


def machine(filament, nozzle=0.8):
    return {
        "directories": {"gCodes": "0:/gcodes/"},
        "tools": [{"number": 0, "filamentExtruder": 0, "extruders": [0]}],
        "move": {"extruders": [{"filament": filament, "filamentDiameter": 2.85}]},
        "global": {"nozzle_diameter": [nozzle, 0.6], "filament_diameter": [2.85, 2.85]},
    }


@pytest.fixture
def job_file():
    with tempfile.NamedTemporaryFile("w", suffix=".gcode", delete=False) as handle:
        handle.write("; header\nG1 X1\n" + ORCA_TAIL)
        path = handle.name
    yield path
    os.unlink(path)


def serve(intercept):
    daemon._shutdown = False
    try:
        daemon._serve_job_checks(intercept)
    finally:
        daemon._shutdown = False


def test_matching_file_is_selected(job_file):
    intercept = FakeIntercept(machine("PLA NX2 matt 0.8mm"), job_file, [m23("part.gcode")])
    serve(intercept)
    assert intercept.resolved_paths == ["0:/gcodes/part.gcode"]
    assert intercept.answers == [("ignore", None, None)]
    assert intercept.messages == []


def test_finding_refuses_the_selection_and_warns_in_the_console(job_file):
    intercept = FakeIntercept(machine("PETG", nozzle=0.4), job_file, [m23("0:/gcodes/part.gcode")])
    serve(intercept)
    text = ("Druckdatei 0:/gcodes/part.gcode abgelehnt: T0: Material weicht ab (Datei PLA, geladen PETG); "
            "T0: Düsendurchmesser weicht ab (Datei 0.80 mm, eingebaut 0.40 mm)")
    assert intercept.answers == [("resolve", daemon.MESSAGE_ERROR, text)]
    assert intercept.messages == [(daemon.MESSAGE_WARNING, text, True, daemon.LOG_WARN)]


def test_failed_check_lets_the_file_through_with_a_warning():
    intercept = FakeIntercept(machine("PETG"), "/nonexistent/file.gcode", [m23("part.gcode")])
    serve(intercept)
    assert intercept.answers == [("ignore", None, None)]
    assert len(intercept.messages) == 1
    assert intercept.messages[0][1].startswith("Druckdatei part.gcode nicht geprüft")


def test_job_file_channels_are_left_alone(job_file):
    intercept = FakeIntercept(machine("PETG"), job_file, [m23("next.gcode", "File"), m23("next.gcode", "File2")])
    serve(intercept)
    assert intercept.answers == [("ignore", None, None), ("ignore", None, None)]
    assert intercept.resolved_paths == []


def test_without_dsf_file_info_only_the_first_tool_counts(job_file):
    intercept = FakeIntercept(machine("PETG"), job_file, [m23("part.gcode")], file_info=RuntimeError("no info"))
    serve(intercept)
    assert intercept.answers[0][0] == "resolve"
    assert "T0: Material weicht ab" in intercept.answers[0][2]


def test_unprecedented_name_without_the_letter():
    code = SimpleNamespace(parameters=[SimpleNamespace(letter="0", string_value=":/gcodes/part.gcode")])
    assert daemon._code_file_name(code) == "0:/gcodes/part.gcode"


def test_both_codes_are_intercepted():
    assert daemon.JOB_CHECK_FILTERS == ["M23", "M32"]


def test_m32_with_a_finding_is_refused(job_file):
    intercept = FakeIntercept(machine("PETG"), job_file, [m23("part.gcode", major=32)])
    serve(intercept)
    assert intercept.answers == [("resolve", daemon.MESSAGE_ERROR,
                                  "Druckdatei 0:/gcodes/part.gcode abgelehnt: T0: Material weicht ab (Datei PLA, geladen PETG)")]


def test_m32_of_a_job_file_is_left_alone(job_file):
    intercept = FakeIntercept(machine("PETG"), job_file, [m23("next.gcode", "File", major=32)])
    serve(intercept)
    assert intercept.answers == [("ignore", None, None)]


def test_p1_from_the_check_page_passes_unchecked(job_file):
    code = m23("part.gcode", major=32)
    code.parameters.append(SimpleNamespace(letter="P", string_value="1"))
    intercept = FakeIntercept(machine("PETG"), job_file, [code])
    serve(intercept)
    assert intercept.answers == [("ignore", None, None)]
    assert intercept.resolved_paths == []
    assert intercept.messages == []


def test_other_p_values_are_checked(job_file):
    code = m23("part.gcode", major=32)
    code.parameters.append(SimpleNamespace(letter="P", string_value="0"))
    intercept = FakeIntercept(machine("PETG"), job_file, [code])
    serve(intercept)
    assert intercept.answers[0][0] == "resolve"
