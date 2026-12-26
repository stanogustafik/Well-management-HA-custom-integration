# Well Management for Home Assistant

[Slovenská verzia](README.sk.md)

A custom integration that decides when a well pump may run, so that a weak well is neither overused nor left idle. It fills a reservoir, protects the pump and always says why the pump is on or off.

It works with any combination of wells and reservoirs. The matching dashboard card is [garden-well-ha-lovelace-card](https://github.com/stanogustafik/garden-well-ha-lovelace-card).

> [!WARNING]
> This is an early version. It does not replace hardware dry-run protection: if Home Assistant fails, nothing in this integration can stop the pump.

## Installation

Requires Home Assistant 2025.7 or newer.

1. In HACS, open the menu, choose **Custom repositories** and add this repository as an **Integration**.
2. Install **Well Management** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and choose **Well Management**.
4. On the integration's page add a **reservoir**, then a **well**.

## First steps

A new well starts in **Monitor only**. The integration evaluates everything and shows what it would do, but never touches the pump.

1. Watch the **Status** sensor for several fill cycles and compare it with what you expect.
2. Turn off your old pump automations. Two controllers must not use the same switch.
3. Set **Control** to **Active**.

## Strategies

| Strategy | Starts | Stops | For |
| --- | --- | --- | --- |
| Adaptive | Highest level of the last 24 h minus an offset | Stop level | Weak or seasonal wells |
| Fixed | Start level | Stop level | Strong wells |
| Timed | After a rest time | After a run time | Wells without a level sensor |

The start level is always at least the *minimum gap* above the stop level. If a weak well does not reach it, the pump stays off and the status is "Well has not recovered".

In the first 24 hours the highest level covers only the time since installation.

## Pumping modes

- **Economy:** starts only when the stored water falls below the reserve, and only while an optional condition is on (a schedule, a solar surplus).
- **Normal:** fills the reservoir whenever the well has enough water.
- **Maximum:** starts as soon as the level is the minimum gap above the stop level. Cycles are shorter, but the well stays low, and water flows into a low well faster.

The stop level, the rest period and the protections apply in every mode.

## Protections

The pump stops when

- the level falls below the stop level, or the rest period begins;
- the reservoir is full (it waits for the flow to stop first, so a frequency converter can stop gently);
- the level sensor or the full float is lost;
- no water flows although the pump is on;
- the level sensor sends nothing for a long time while pumping;
- the floats contradict each other, or the maximum run time is reached.

After several failed runs the pump is locked until you press **Reset fault**. If the pump does not stop when told to, a repair issue appears. In active control the pump is also switched off when Home Assistant shuts down normally or the integration is reloaded.

Set the plug or relay to stay **off** after a power failure, if it supports that.

## Stored water

The stored volume is counted from the water flowing in and out, so it needs a meter on both sides. The full and empty floats correct it. Until one of them has been reached, or after a meter was unavailable for a long time, the value is unknown. A continuous level sensor can replace the floats.

## Development

```sh
pip install -r requirements_test.txt
pytest
ruff check .
```

The pump rules are in `logic.py`, which does not depend on Home Assistant. The background is described in the [design document](https://github.com/stanogustafik/garden-well-ha-lovelace-card/blob/main/docs/DESIGN.md).
