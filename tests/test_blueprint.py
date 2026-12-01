"""Run the notification blueprint in a real automation."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import shutil

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    async_mock_service,
)

BLUEPRINT = (
    Path(__file__).parent.parent
    / "blueprints/automation/public_ev_chargers/notify_when_available.yaml"
)
CHARGER = "binary_sensor.gronsdorfer_available"
ARM = "input_boolean.charger_alarm"

# The arm switch's "for:" timeout trigger leaves a timer behind in most tests.
pytestmark = pytest.mark.parametrize("expected_lingering_timers", [True])


@pytest.fixture
async def calls(hass: HomeAssistant, tmp_path: Path):
    """Set up the blueprint automation; return the recorded notify calls."""
    hass.config.config_dir = str(tmp_path)
    target = tmp_path / "blueprints/automation/public_ev_chargers"
    target.mkdir(parents=True)
    shutil.copy(BLUEPRINT, target / BLUEPRINT.name)

    recorded = async_mock_service(hass, "test", "notify")
    hass.states.async_set(
        CHARGER,
        "off",
        {"available_charge_points": 0, "address": "Gronsdorfer Straße 2"},
    )
    assert await async_setup_component(
        hass, "input_boolean", {"input_boolean": {"charger_alarm": {}}}
    )
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "use_blueprint": {
                    "path": f"public_ev_chargers/{BLUEPRINT.name}",
                    "input": {
                        "charger": CHARGER,
                        "arm_helper": ARM,
                        "timeout": {"hours": 1},
                        "notify_actions": [
                            {
                                "action": "test.notify",
                                "data": {
                                    "message": "{{ charger_name }}: {{ free_count }} free, {{ address }}"
                                },
                            }
                        ],
                    },
                }
            }
        },
    )
    await hass.async_block_till_done()
    return recorded


async def _arm(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "input_boolean", "turn_on", {"entity_id": ARM}, blocking=True
    )
    await hass.async_block_till_done()


def _set_charger(hass: HomeAssistant, state: str, free: int) -> None:
    hass.states.async_set(
        CHARGER,
        state,
        {"available_charge_points": free, "address": "Gronsdorfer Straße 2"},
    )


async def test_notifies_once_and_disarms(hass: HomeAssistant, calls) -> None:
    """Armed and then available: one notification, then disarmed."""
    await _arm(hass)
    assert not calls

    _set_charger(hass, "on", 1)
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert (
        calls[0].data["message"]
        == "binary_sensor.gronsdorfer_available: 1 free, Gronsdorfer Straße 2"
    )
    assert hass.states.get(ARM).state == "off"

    # Further changes do not notify again while disarmed.
    _set_charger(hass, "off", 0)
    _set_charger(hass, "on", 2)
    await hass.async_block_till_done()
    assert len(calls) == 1


async def test_already_available_when_armed(hass: HomeAssistant, calls) -> None:
    """Arming while the charger is already available notifies at once."""
    _set_charger(hass, "on", 2)
    await hass.async_block_till_done()
    assert not calls
    await _arm(hass)
    assert len(calls) == 1
    assert hass.states.get(ARM).state == "off"


async def test_unknown_does_not_notify(hass: HomeAssistant, calls) -> None:
    """Unknown or unavailable never counts as available."""
    await _arm(hass)
    for state in ("unknown", "unavailable", "off"):
        _set_charger(hass, state, 0)
        await hass.async_block_till_done()
    assert not calls
    assert hass.states.get(ARM).state == "on"


async def test_timeout_disarms(hass: HomeAssistant, calls, freezer) -> None:
    """After the timeout the arm switch is turned off without notification."""
    await _arm(hass)
    freezer.tick(timedelta(hours=1, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ARM).state == "off"
    assert not calls
