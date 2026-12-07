"""F12 (4.4.0): load AnyCam's integration in a real Home Assistant, against a fake AnyCam."""
from pathlib import Path

import pytest

# Home Assistant's test helpers import their own custom_components package first;
# put the copy of AnyCam's integration (run-ha-tests.sh) on its search path.
import custom_components

_HERE = str(Path(__file__).parent / "custom_components")
if _HERE not in custom_components.__path__:
    custom_components.__path__.insert(0, _HERE)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield
