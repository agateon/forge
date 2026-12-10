import subprocess
import sys

# contract: G49-C1
result = subprocess.run([sys.executable, "health.py"], check=True, capture_output=True, text=True)
assert result.stdout == "forge-f4-ready\n", result.stdout
