"""Check the generated .config, rather than buildLinux's feature metadata."""
import json
import re
import sys
from pathlib import Path

config = {}
for line in Path(sys.argv[1]).read_text().splitlines():
    if line.startswith("CONFIG_"):
        name, value = line[7:].split("=", 1)
        config[name] = value
    elif match := re.fullmatch(r"# CONFIG_(\w+) is not set", line):
        config[match[1]] = "n"
errors = []
for requirement in json.loads(Path(sys.argv[2]).read_text()):
    name, expected = requirement["name"], requirement["values"]
    if config.get(name) not in expected:
        errors.append(f"CONFIG_{name}: expected {expected}, got {config.get(name)}")
if errors:
    sys.exit("\n".join(errors))
print("Generated kernel configuration satisfies the NixOS and board requirements")
