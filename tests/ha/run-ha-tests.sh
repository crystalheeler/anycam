#!/bin/bash
# F12 (4.4.0): run the Home Assistant integration tests in WSL.
#   run-ha-tests.sh <repo path in WSL> [venv]
# The venv holds pytest-homeassistant-custom-component (Home Assistant's test helpers).
set -e
REPO="$1"
VENV="${2:-$HOME/anycam-ha-test/.venv314}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/custom_components"
touch "$WORK/custom_components/__init__.py"
cp -r "$REPO/ha_integration/anycam" "$WORK/custom_components/anycam"
cp "$REPO/tests/ha/conftest.py" "$REPO/tests/ha/pytest.ini" "$REPO"/tests/ha/test_*.py "$WORK/"
cd "$WORK"
"$VENV/bin/python" -c "import homeassistant.const as c; print('Home Assistant', c.__version__)"
"$VENV/bin/python" -m pytest -q -p no:cacheprovider "$WORK"
