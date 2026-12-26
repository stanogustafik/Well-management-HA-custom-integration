"""Tests of the dialogs."""

import json
from pathlib import Path

from homeassistant.data_entry_flow import FlowResultType, InvalidData
import pytest

from custom_components.well_management.const import DOMAIN

from .test_init import RESERVOIR, WELL, entity, value
from .test_init import entry as entry  # noqa: F401  (fixture)


async def test_add_everything(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    flows = hass.config_entries.subentries

    result = await flows.async_init(
        (entry.entry_id, "well"), context={"source": "user"}
    )
    assert result["reason"] == "no_reservoir"

    result = await flows.async_init(
        (entry.entry_id, "reservoir"), context={"source": "user"}
    )
    data = {"name": "Tank", **RESERVOIR}
    data.pop("full_float")
    result = await flows.async_configure(result["flow_id"], data)
    assert result["errors"] == {"base": "no_full_detection"}
    result = await flows.async_configure(
        result["flow_id"], {"name": "Tank", **RESERVOIR}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    reservoir = next(iter(entry.subentries))

    result = await flows.async_init(
        (entry.entry_id, "well"), context={"source": "user"}
    )
    data = {"name": "Well", **WELL, "reservoir": reservoir}
    settings = data.pop("settings")
    result = await flows.async_configure(
        result["flow_id"], {key: item for key, item in data.items() if key != "level"}
    )
    assert result["errors"] == {"level": "level_required"}
    result = await flows.async_configure(result["flow_id"], data)
    assert result["step_id"] == "levels"
    with pytest.raises(InvalidData):
        await flows.async_configure(result["flow_id"], {"start_offset": 0.5})
    result = await flows.async_configure(
        result["flow_id"], {**settings, "stop_level": 0}
    )
    assert result["errors"] == {"stop_level": "stop_level_zero"}
    result = await flows.async_configure(result["flow_id"], settings)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert len(entry.runtime_data.wells) == 1
    assert next(iter(entry.runtime_data.wells.values())).reservoir


async def test_reconfigure_starts_from_current_values(hass, entry):  # noqa: F811
    async def set_stop(level):
        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entity(hass, "number", "well_stop_level"), "value": level},
            blocking=True,
        )

    await set_stop(4.0)
    result = await entry.start_subentry_reconfigure_flow(hass, "well")
    data = {"name": "Deep well", **WELL}
    settings = data.pop("settings")
    flows = hass.config_entries.subentries
    result = await flows.async_configure(result["flow_id"], data)
    shown = {str(key): key.default() for key in result["data_schema"].schema}
    assert shown["stop_level"] == 4.0
    # Going back to the value the dialog had originally must work too.
    result = await flows.async_configure(result["flow_id"], settings)
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert value(hass, "number", "well_stop_level") == "4.5"
    assert entry.subentries["well"].title == "Deep well"


def test_translations_match():
    def keys(data, path=""):
        if not isinstance(data, dict):
            return {path}
        return set().union(*(keys(v, f"{path}.{k}") for k, v in data.items()))

    folder = Path("custom_components/well_management")
    texts = [
        json.loads((folder / name).read_text(encoding="utf-8"))
        for name in ("strings.json", "translations/en.json", "translations/sk.json")
    ]
    assert texts[0] == texts[1]
    assert keys(texts[1]) == keys(texts[2])
