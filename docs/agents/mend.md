---
title: Agents Mend
---

**Mend** shows this device's Mend log for the workspace on show, in the advanced dashboard ([ADR 0315](../adr/0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md)).
[`mend_log.py`](../../imprint/dispatch/mend_log.py) serves it at `/api/tasks/mend-log`.
A mending is a Dispatched session of the Mend role that diagnoses why the flow stopped moving a Task or the device ([Mending](../tasks.md#mending)).

- Each entry shows when it was recorded, what started it, its Task, its outcome, the diagnosis and the Tasks the mending filed with their status.
  It started from a symptom's kind, such as **Passed over**, **Failed runs** or **Not landed**, from **Waited for you** for what waited in Needs you, or from **Asked by you** for a mending you asked for.
  The outcomes are **Diagnosed**, **No diagnosis**, **Stopped**, **Repair performed**, **Repair refused**, **Decided for you**, **Decision refused** and **Left with you**, with what it needs from you ([Deciding for you](../tasks.md#deciding-for-you)).
- A long diagnosis folds behind **Show all**; an entry written to the session that holds the Task says so.
- A Task id opens the Task in the Board's drawer.
- The newest 20 entries refresh every 15 seconds; older ones load as the list scrolls, or with **Load older entries**.
- With no entries, the tab says how to start a mending: switch Mend on in the Board's Dispatcher strip, or choose **Mend this task** in a Task's menu.
- **Mend this task**, on a Task card's menu and at the top of its drawer, asks for a mending of that Task on this device now, with or without a symptom ([ADR 0314](../adr/0314-the-person-asks-for-a-mending-of-a-task-on-this-device.md)).
  A toast says it started, or why it did not, such as another mending already running or a daily limit reached.
  Features and Cancelled Tasks do not offer it.
- Each ended day with entries leaves one **Mend digest** in Needs you: the day's mendings, its repairs and decisions, done or refused, how many Tasks it left with you, each decision it made for you, its other first entries and the Tasks Mend filed.
  **See or change its decisions** opens what Mend settled in [Needs you](needs-you.md), and **Open the Mend log** opens this tab; dismissing the digest reads it.
- The simple dashboard has no Mend tab: the digest in Needs you lists the day's entries, and **Mend this task** is on its cards too.
