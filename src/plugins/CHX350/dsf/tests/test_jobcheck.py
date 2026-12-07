import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from chx350_jobcheck import (  # noqa: E402
    check_job,
    machine_tools,
    material_matches,
    slicer_meta,
    used_tools,
    virtual_path,
)

PLA_CONFIG = {
    "filament_settings_id": "Extrudr PLA NX2 Matt @0.8 nozzle",
    "filament_type": "PLA",
    "nozzle_diameter": "0.8",
    "filament_diameter": "2.85",
    "printer_model": "Meltingplot CHX 350",
    "required_nozzle_HRC": "3",
}
PACF_CONFIG = {
    "filament_settings_id": "Meltingplot PA6 CF HT @0.8 nozzle",
    "filament_type": "PA-CF",
    "nozzle_diameter": "0.8",
    "filament_diameter": "2.85",
    "printer_model": "Meltingplot CHX 350",
    "required_nozzle_HRC": "40",
}


def model(filament="PLA NX2 matt 0.8mm", nozzle=0.8, nozzle_type="brass", filament_diameter=2.85, tools=None):
    return {
        "tools": tools if tools is not None else [
            {"number": 0, "filamentExtruder": 0, "extruders": [0], "heaters": [1]},
            None,
        ],
        "move": {"extruders": [
            {"filament": filament, "filamentDiameter": 2.85},
            {"filament": "", "filamentDiameter": 2.85},
        ]},
        "global": {
            "nozzle_diameter": [nozzle, 0.6],
            "nozzle_type": [nozzle_type, "unknown"],
            "filament_diameter": [filament_diameter, 2.85],
        },
    }


def run(config, om, name="0:/gcodes/part.gcode", custom_info=None, filament=None):
    return check_job(slicer_meta(config, custom_info or {}, name), machine_tools(om), filament or [1000.0])


def test_material_matches_like_the_ui():
    assert material_matches("PA-CF", "Meltingplot PA6 CF HT 0.8mm") == "ok"
    assert material_matches("Meltingplot PA6 CF HT @0.8 nozzle", "Meltingplot PA6 CF HT 0.8mm") == "ok"
    assert material_matches("PLA", "PLA NX2 matt 0.8mm") == "ok"
    assert material_matches("Extrudr PLA NX2 Matt @0.8 nozzle", "PLA NX2 matt 0.8mm") == "mismatch"
    assert material_matches("PETG", "PLA NX2 matt 0.8mm") == "mismatch"
    assert material_matches("0.8mm", "PLA") == "unknown"
    assert material_matches("PLA", "") == "unknown"


def test_matching_job_passes():
    assert run(PLA_CONFIG, model()) == []


def test_material_type_alone_is_enough():
    # The settings name names the vendor, the profile on the machine does not: the type decides
    assert run(PLA_CONFIG, model(filament="PLA 1.2mm")) == []


def test_material_mismatch():
    findings = run(PLA_CONFIG, model(filament="PETG"))
    assert findings == ["T0: Material weicht ab (Datei PLA, geladen PETG)"]


def test_no_filament_loaded_is_no_finding():
    # The UI shows "unknown" and does not block; the load prompts of the job decide
    assert run(PLA_CONFIG, model(filament="")) == []


def test_nozzle_mismatch():
    findings = run(PLA_CONFIG, model(nozzle=0.4))
    assert findings == ["T0: Düsendurchmesser weicht ab (Datei 0.80 mm, eingebaut 0.40 mm)"]


def test_filament_diameter_mismatch():
    findings = run(dict(PLA_CONFIG, filament_diameter="1.75"), model())
    assert findings == ["T0: Filamentdurchmesser weicht ab (Datei 1.75 mm, Werkzeug 2.85 mm)"]


def test_without_slicer_data_nothing_blocks():
    assert run({}, model(filament="PETG", nozzle=0.4)) == []


def test_file_name_fallback():
    name = "0:/gcodes/3DBenchy_L0.36mm_N0.8_PETG_Meltingplot CHX 350_1h15m.gcode"
    assert run({}, model(), name=name) == ["T0: Material weicht ab (Datei PETG, geladen PLA NX2 matt 0.8mm)"]


def test_custom_info_fallback():
    findings = run({}, model(), custom_info={"filamentType": "PETG", "nozzle": 0.4})
    assert findings == [
        "T0: Material weicht ab (Datei PETG, geladen PLA NX2 matt 0.8mm)",
        "T0: Düsendurchmesser weicht ab (Datei 0.40 mm, eingebaut 0.80 mm)",
    ]


def test_used_tools_follow_the_filament_amounts():
    tools = machine_tools(model(tools=[
        {"number": 0, "filamentExtruder": 0, "extruders": [0]},
        {"number": 1, "filamentExtruder": -1, "extruders": [1]},
    ]))
    assert [t["number"] for t in used_tools(tools, [0, 1200.0])] == [1]
    assert [t["number"] for t in used_tools(tools, [])] == [0]
    # Tool 1 has nothing loaded and its own nozzle: only the diameter of tool 1 is compared
    findings = check_job(slicer_meta(PLA_CONFIG, {}, "x.gcode"), tools, [0, 1200.0])
    assert findings == ["T1: Düsendurchmesser weicht ab (Datei 0.80 mm, eingebaut 0.60 mm)"]


def test_abrasive_material_needs_a_hard_nozzle():
    pacf = "Meltingplot PA6 CF HT 0.8mm"
    assert run(PACF_CONFIG, model(filament=pacf, nozzle_type="hardened")) == []
    assert run(PACF_CONFIG, model(filament=pacf, nozzle_type="unknown")) == []
    assert run(PACF_CONFIG, model(filament=pacf, nozzle_type="other")) == []
    findings = run(PACF_CONFIG, model(filament=pacf, nozzle_type="brass"))
    assert findings == ["T0: Abrasives Material (PA-CF), gehärtete Düse erforderlich (eingebaut brass)"]


def test_abrasive_from_the_name_without_hrc():
    config = {k: v for k, v in PACF_CONFIG.items() if k != "required_nozzle_HRC"}
    assert len(run(config, model(filament="Meltingplot PA6 CF HT 0.8mm", nozzle_type="brass"))) == 1


def test_other_printer():
    findings = run(dict(PLA_CONFIG, printer_model="Generic Marlin Printer"), model())
    assert findings == ["Datei ist für einen anderen Drucker gesliced (Generic Marlin Printer)"]


def test_printer_from_the_file_name():
    name = "0:/gcodes/3DBenchy_L0.36mm_N0.8_PLA_Prusa MK4_1h15m.gcode"
    assert run({}, model(), name=name) == ["Datei ist für einen anderen Drucker gesliced (Prusa MK4)"]


def test_virtual_path_like_dsf():
    assert virtual_path("part.gcode", "0:/gcodes/") == "0:/gcodes/part.gcode"
    assert virtual_path("sub/part.gcode", "0:/gcodes") == "0:/gcodes/sub/part.gcode"
    assert virtual_path("0:/gcodes/part.gcode", "0:/gcodes/") == "0:/gcodes/part.gcode"
    assert virtual_path("/gcodes/part.gcode", None) == "/gcodes/part.gcode"
    assert virtual_path("part.gcode", None) == "0:/gcodes/part.gcode"
