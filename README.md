<p align="center">
  <img src="docs/logo.png" width="128" alt="Zapny Well">
</p>

<h1 align="center">Zapny Well</h1>

<p align="center">
  English · <a href="README.sk.md">Slovensky</a> · <a href="https://zapny.eu">zapny.eu</a>
</p>

<p align="center">
  <a href="https://www.home-assistant.io/integrations/marketplace/"><img src="https://img.shields.io/badge/Marketplace-Custom-orange.svg" alt="Marketplace: custom repository"></a>
  <a href="https://github.com/zapny-ha/zapny-well/releases"><img src="https://img.shields.io/github/v/release/zapny-ha/zapny-well" alt="Release"></a>
</p>

**Zapny Well** is a Home Assistant integration that decides when a well pump may run, so that a weak well is neither overused nor left idle. It fills a reservoir, protects the pumps and always says why a pump is on or off.

The matching dashboard card is [Zapny Well Card](https://github.com/zapny-ha/zapny-well-card).

> [!WARNING]
> This is an early version. It does not replace hardware dry-run protection: if Home Assistant fails, nothing in this integration can stop the pump.

## Installation

Requires Home Assistant 2025.7 or newer.

1. Go to **Settings → Marketplace**, select **Add from link** and enter `https://github.com/zapny-ha/zapny-well`.
2. Install **Zapny Well** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and choose **Zapny Well**.
4. Choose where your water comes from. The dialog then asks only for what your system needs.

| Water source | What the integration does |
| --- | --- |
| Well that is its own storage | Keeps the pump from running dry |
| Well with a reservoir | Fills the reservoir, and can protect the pump behind it |
| Rainwater reservoir | Protects the pump behind the reservoir |

A well with a reservoir can have a name of its own, such as "Borehole". You can add several systems, and more wells to one reservoir. To change something later, choose **Reconfigure** in the menu of the entry.

On Home Assistant 2026.10 or older, add the same link in HACS under **Custom repositories**, type **Integration**.

If you used **version 0.6 or older**, follow [Updating from version 0.6](#updating-from-version-06). If you used version 0.1, remove the integration and add it again.

## Updating from version 0.6

The technical name changed from `well_management` to `zapny_well`. Home Assistant takes this for another integration, so your system has to be moved once. Settings, irrigation plans, entity IDs, history, names and areas stay as they are.

1. Restart Home Assistant and only then update **Zapny Well** and **Zapny Well Card** in the Marketplace. Without the restart it may report that it found no `manifest.json`.
2. Restart Home Assistant again. Until the next step, your system keeps running under the old name.
3. Go to **Settings → Devices & services → Add integration**, choose **Zapny Well** and then **Take over my system**. Do not delete the old entry yourself, that would delete your settings.
4. In your own automations and scripts, change actions such as `well_management.run_program` to `zapny_well.run_program`.
5. When everything works, you can delete the folder `custom_components/well_management`. The Marketplace leaves it there.

## First steps

A new pump starts in **Monitor only**. The integration evaluates everything and shows what it would do, but never touches the pump.

1. Watch the **Status** sensor for several fill cycles and compare it with what you expect.
2. Turn off your old pump automations. Two controllers must not use the same switch.
3. Set **Control** to **Active**.

## Level sensors

A well and a reservoir can each have a numeric sensor (height, distance from the top, percent or litres), a low float and a high float, in any combination.

- The stricter one wins: a dry low float stops the pump whatever the number says.
- If the number is lost, the floats take over. If they are not enough, the pump stops.
- If the sensors contradict each other, for example "full" and "dry" at once, a repair issue names the suspect after two minutes and the **Problem** sensor turns on. Meanwhile the safer reading applies.
- With meters on both sides of the reservoir, a stuck float is found by the water that has passed.
- Until you repair a sensor, you can turn on its **Ignore** switch. This is refused if nothing would protect the pump any more.

## Pump properties

All are optional.

- **Switch:** without one, the pump is only watched.
- **Has its own dry-run protection:** missing flow is shown but does not lock the pump. The stop level still applies.
- **Stops by itself** (float valve, pressure switch, frequency converter): being on without flow is normal.

The integration never starts a pump that takes water directly for the garden. It only switches it on again after switching it off itself, and only if the pump stops by itself.

## Strategies

| Strategy | Starts | Stops | For |
| --- | --- | --- | --- |
| Adaptive | Highest level of the last 24 h minus an offset | Stop level | Weak or seasonal wells |
| Fixed | Start level | Stop level | Strong wells |
| Floats | High float, or a set time | Low float | Wells without a numeric sensor |
| Timed | After a rest time | After a run time | Wells without any level sensor that fill a reservoir |

The start level is always at least the *minimum gap* above the stop level. If a weak well does not reach it, the pump stays off and the status is "Well has not recovered".

In the first 24 hours the highest level covers only the time since installation.

## Pumping modes

For wells that fill a reservoir:

- **Economy:** starts only when the stored water falls below the reserve, and only while an optional condition is on (a schedule, a solar surplus).
- **Normal:** fills the reservoir whenever the well has enough water.
- **Maximum:** starts as soon as the level is the minimum gap above the stop level. Cycles are shorter, but the well stays low, and water flows into a low well faster.

The stop level, the rest period and the protections apply in every mode.

## Protections

The pump stops when

- the level falls below the stop level, the low float is dry, or the rest period begins;
- the reservoir is full (a pump that stops by itself gets time to do so first);
- not enough sensors are left to judge the water;
- no water flows although the pump is on, unless it has its own dry-run protection;
- the level sensor sends nothing for a long time while pumping, and there is no low float;
- the sensors of the reservoir contradict each other, or the maximum run time is reached.

After several failed runs the pump is locked until you press **Reset fault**. If the pump does not stop when told to, a repair issue appears. In active control the pump is also switched off when Home Assistant shuts down normally or the integration is reloaded. The exception is a pump for the garden with its own dry-run protection.

Set the plug or relay to stay **off** after a power failure, if it supports that.

## Low water alarm

A well and a reservoir each have a **Low water** sensor. The card then shows their water in red, and you can use the sensor in your own notifications.

- A reservoir raises the alarm when its low float is dry, when it is empty, or when the stored water falls below **Alarm below** (10 % at first).
- A well raises it when its low float is dry, or when the level comes close to the stop level (0.1 m at first). A weak well that is pumped down in every cycle may raise it each time.
- To do without the alarm, turn off **Low water alarm**. This is possible for each place.

## Sprinklers and valves

Choose the water consumers in the dialog. If you turn on **Close consumers when empty**, the integration closes them once the reservoir has been empty for ten seconds, and closes them again if something opens them meanwhile. A well without a reservoir counts as empty at its stop level or when its low float is dry.

- The protection is off at first and works whatever **Control** is set to.
- It opens nothing again when the water is back.
- It does nothing while the level sensors contradict each other or are unavailable.

## Irrigation

If you have chosen consumers, the integration can water them by a weekly plan. Turn it on in the dialog under **Reconfigure → Irrigation**, and make the plan on the irrigation card.

> [!IMPORTANT]
> Turn off other schedules for the same valves first. Two controllers must not use the same valve.

A program has a start time, days, and minutes for each zone. Zones run one after another. Zones with the same number in the order run together.

| Condition | What happens |
| --- | --- |
| It rains | The program does not start |
| It starts to rain | The running program stops, and the rest is left out |
| The soil moisture or rain switch is on | The program does not start |
| Heavy rain is forecast within the chosen hours | The program does not start |
| The reservoir or well is empty | The program does not start |
| The water runs out | The running program stops |

Each condition can be turned off. The last two belong together.

- A program starts even if the stored water may not last for all of it. The litres are only an estimate, and the well refills the reservoir meanwhile. The card warns you.
- If the water runs out, the zones that got none are the first ones next time, so no zone stays dry for long.
- A sensor or forecast that is unavailable prevents nothing.
- The forecast service has to tell the amount of rain, not only its probability.
- A program that you start by hand ignores the weather. It stops at the next rain.
- If you close a valve by hand, the integration does not open it again in that program. Valves that you open yourself are left alone, unless a program uses them.
- A start that was missed by more than five minutes is left out.
- The integration learns the flow of a zone while the zone runs alone for more than a minute. You can also enter it on the card.
- The integration opens valves in every **Control** mode, including **Monitor only**, because that setting is only about the pumps.

When Home Assistant shuts down or the integration is reloaded, the valves it has opened are closed. After a crash they are closed at the next start. Until then nothing closes them, so set a time limit in the valve itself if it has one.

## Stored water

The stored volume is counted from the water flowing in and out, so it needs a meter on both sides. The floats correct it. Until one of them has been reached, or after a meter was unavailable for a long time, the value is unknown. With a numeric sensor the litres come from the level instead. If rain also flows in, only a numeric sensor can tell the litres.

## Development

```sh
pip install -r requirements_test.txt
pytest
ruff check .
```

The pump rules are in `logic.py` and the sensor checks in `gauge.py`, the irrigation plan is in `schedule.py`. None depends on Home Assistant. The background is described in the [design document](https://github.com/zapny-ha/zapny-well-card/blob/main/docs/DESIGN.md).

## Support

- Bugs and ideas: [Issues](https://github.com/zapny-ha/zapny-well/issues)
- Please include the versions of Home Assistant and of this add-on, and the log from **Settings → System → Logs**.

---
<sub>Zapny is an independent project and is not affiliated with Home Assistant or Nabu Casa.</sub>
