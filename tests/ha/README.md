# Home Assistant integration tests (F12, 4.4.0)

These tests load AnyCam's integration (`ha_integration/anycam`) in a real Home Assistant
and run it against a fake AnyCam add-on on 127.0.0.1. Home Assistant runs only on Linux,
so on Windows they run in WSL.

`tests/run_tests.py` (release gate 8) runs them with `run-ha-tests.sh`.

## One-time setup in WSL (Ubuntu)

```bash
python3 -m pip install --user uv
export PATH="$HOME/.local/bin:$PATH"
mkdir -p ~/anycam-ha-test && cd ~/anycam-ha-test
uv venv --python 3.14 .venv314
uv pip install --python .venv314/bin/python pytest-homeassistant-custom-component PyTurboJPEG
```

`pytest-homeassistant-custom-component` installs the newest Home Assistant that its
version supports. To test an older Home Assistant, make a second venv and pass its path
as the second argument of `run-ha-tests.sh`.
