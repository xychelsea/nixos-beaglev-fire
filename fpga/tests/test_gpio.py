"""Run the actual GPIO v2 state machine with fake chips and a virtual clock."""
import json
import os
from pathlib import Path
import subprocess
import sys

vendor = Path(sys.argv[1]) / "script_support/components/CAPE/DEFAULT"
cape = (vendor / "CAPE.tcl").read_text()
constraints = (vendor / "constraints/cape.pdc").read_text()
for pad, index, ball in (("P8_PIN31", 0, "D13"), ("P9_PIN12", 1, "C5")):
    assert f'GPIO_{index}_PAD" "{pad}"' in cape
    block = constraints.split(f"-port_name {pad}", 1)[1].split("set_io", 1)[0]
    for value in (f"-pin_name {ball}", "-io_std LVCMOS33", "-DIRECTION INOUT"):
        assert value in block
    wiring = (vendor / ("P8_GPIO_LCD.tcl" if index == 0 else "P9_GPIO.tcl")).read_text()
    for signal, pin in (("OUT", "D"), ("IN", "Y"), ("OE", "E")):
        assert f'GPIO_{signal}[{index}:{index}]" "GPIO_{index}_BIBUF:{pin}"' in wiring

for n in (8, 19, 44):
    Path(f"chip{n}").touch()
marker = Path("armed")
loop = ["--loopback", "--confirm-wiring"]


# Exercise both the shipped command and its direct worker before any discovery.
for binary in ("./guarded", sys.argv[2]):
    for mode in (["--inputs"], loop):
        blocked = subprocess.run([binary, *mode, "--json"], capture_output=True, text=True, timeout=5)
        assert blocked.returncode == 1 and "suspended" in blocked.stderr, blocked
        assert json.loads(blocked.stdout) == {"passed": False, "error": "direction-unverified"}
assert subprocess.run(["./guarded", "--cleanup"], capture_output=True).returncode == 1


def run(case, mode=loop, status=0):
    result = subprocess.run(["./worker", *mode], env=dict(os.environ, SCENARIO=case),
                            text=True, capture_output=True, timeout=5)
    assert result.returncode == status, (case, mode, result)
    return result


for bad in ([], ["--loopback"], loop + ["--force"], ["--inputs", "--confirm-wiring"]):
    assert not run("invalid", bad, 2).stderr
assert not run("inspect", ["--inspect"]).stderr
inputs = run("inputs", ["--inputs"])
assert "drive" not in inputs.stderr and inputs.stderr.count("release") == 2
normal = run("normal", loop + ["--json"])
stats = json.loads(normal.stdout)
assert stats["passed"] and stats["released"] and stats["samples"] == 602
assert stats["P8_31"] == stats["P9_12"] == dict(slow=10, repeated=100)
assert "drive 0\ninput 0\ndrive 1\ninput 1" in normal.stderr
assert not marker.exists()
for case in ("duplicate", "width", "mapping", "busy", "race", "mismatch",
             "timeout", "signal", "write", "cleanup"):
    failure = run(case, loop + ["--json"], 1)
    stats = json.loads(failure.stdout)
    assert not stats["passed"] and stats["error"] != "none"
    if case in ("duplicate", "width", "mapping", "busy", "race"):
        assert "drive" not in failure.stderr
    else:
        assert failure.stderr.count("drive") == 1
    if case == "mismatch":
        assert stats["samples"] == 6 and stats["expected"] != stats["observed"]
    if case == "cleanup":
        assert marker.exists() and not stats["released"]
        run("recover", ["--cleanup"])
    assert not marker.exists()
run("crash", loop, 99)
assert marker.exists()
assert run("recover", ["--cleanup"]).stderr.count("release") == 2
assert not marker.exists()
assert not run("idle", ["--cleanup"]).stderr
print("PASS GPIO loopback, direction changes, failures and emergency cleanup")
