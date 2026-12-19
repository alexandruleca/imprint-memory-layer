"""Reminders sync between paired devices (ADR 0513): newest change wins,
done on one device is done on all, and a job or prompt runs only where it
was made."""
import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from imprint import config, peer_clock, schedule, sync_delta, sync_deletions, sync_ws

NOW = time.time()  # deletion retention uses the wall clock, so tests share a current stamp


class Pair(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dirs = {"a": Path(directory.name, "a"), "b": Path(directory.name, "b")}
        for path in self.dirs.values():
            path.mkdir()
        self.side = "a"
        for item in (patch.object(config, "get_data_dir", side_effect=lambda: self.dirs[self.side]),
                     patch.object(schedule, "_device", side_effect=lambda: "device-" + self.side),
                     patch.object(schedule, "local_zone_name", return_value="UTC"),
                     patch.dict(os.environ, {"IMPRINT_WORKSPACE": ""})):
            item.start()
            self.addCleanup(item.stop)

    def on(self, side, fn, *args, **kwargs):
        previous, self.side = self.side, side
        try:
            return fn(*args, **kwargs)
        finally:
            self.side = previous

    def exchange(self):
        """One paired exchange of reminders and their deletions, both ways."""
        for src, dst in (("a", "b"), ("b", "a")):
            local = {"reminders": self.on(src, schedule.manifest)}
            remote = {"reminders": self.on(dst, schedule.manifest)}
            asked = self.on(src, sync_deletions.doomed, "default", local, remote)
            if asked.get("reminders"):
                copies = self.on(src, sync_deletions.copies_of, "default", asked)
                self.on(dst, sync_deletions.apply, "default", asked, remote, copies)
            local = {"reminders": self.on(src, schedule.manifest)}
            remote = {"reminders": self.on(dst, schedule.manifest)}
            keys = [key for key, version in local["reminders"].items()
                    if key not in remote["reminders"] or version > remote["reminders"][key]]
            records = self.on(src, schedule.export, keys)
            if records:
                self.on(dst, schedule.import_records, records)

    def test_a_reminder_created_on_one_device_appears_on_the_other(self):
        entry = self.on("a", schedule.create, "reminder", message="call Dan", in_="1h", now=NOW)
        self.exchange()
        got = self.on("b", schedule.get, entry["id"], NOW)
        self.assertEqual(got["message"], "call Dan")
        self.assertEqual(got["created_on"], "device-a")

    def test_an_edit_or_delete_reaches_the_other_device(self):
        entry = self.on("a", schedule.create, "reminder", message="tea", in_="1h", now=NOW)
        self.exchange()
        self.on("b", schedule.update, entry["id"], {"message": "coffee", "title": "coffee"}, now=NOW + 10)
        self.exchange()
        self.assertEqual(self.on("a", schedule.get, entry["id"], NOW)["message"], "coffee")
        held = self.on("b", schedule.export, list(self.on("b", schedule.manifest)))
        self.on("a", schedule.delete, entry["id"], now=NOW + 20)
        self.exchange()
        with self.assertRaises(schedule.NotFound):
            self.on("b", schedule.get, entry["id"])
        # A device that was offline still holds the old copy and must not bring it back.
        self.on("b", schedule.import_records, held)
        with self.assertRaises(schedule.NotFound):
            self.on("b", schedule.get, entry["id"])

    def test_done_on_one_device_is_done_on_the_other_and_a_late_snooze_does_not_reopen_it(self):
        entry = self.on("a", schedule.create, "reminder", message="stand up", in_="10m", now=NOW)
        self.exchange()
        due = NOW + 600
        self.on("a", schedule.run_due, Mock(return_value={}), due)
        self.on("b", schedule.run_due, Mock(return_value={}), due)
        self.assertEqual([alert["entry_id"] for alert in self.on("a", schedule.alerts)], [entry["id"]])
        self.assertEqual([alert["entry_id"] for alert in self.on("b", schedule.alerts)], [entry["id"]])
        self.on("a", schedule.done, entry["id"], now=due + 10)
        # B snoozes before it hears of the done.
        self.on("b", schedule.snooze, entry["id"], 5, now=due + 20)
        self.exchange()
        self.assertEqual(self.on("a", schedule.alerts), [])
        self.assertEqual(self.on("b", schedule.alerts), [])
        self.assertEqual(self.on("b", schedule.get, entry["id"])["status"], "done")

    def peer_edits_before_it_fires(self, entry, due):
        """A fires the occurrence due; B, still scheduled at that time, saves an
        edit, and the next exchange brings B's newer copy back to A."""
        self.on("a", schedule.run_due, Mock(return_value={}), due)
        self.on("b", schedule.update, entry["id"], {"message": "edited on b"}, now=due + 5)
        self.exchange()
        reopened = self.on("a", schedule.get, entry["id"])
        self.assertEqual((reopened["status"], reopened["due_at"], reopened["message"]),
                         ("scheduled", due, "edited on b"))

    def test_a_newer_peer_edit_does_not_reopen_an_occurrence_already_fired(self):
        entry = self.on("a", schedule.create, "reminder", message="call Dan", in_="10m", now=NOW)
        self.exchange()
        due = NOW + 600
        self.peer_edits_before_it_fires(entry, due)
        act = Mock(return_value={})
        self.assertEqual(self.on("a", schedule.run_due, act, due + 30), [])
        act.assert_not_called()
        settled = self.on("a", schedule.get, entry["id"])
        self.assertEqual((settled["status"], settled["message"]), ("fired", "edited on b"))
        self.assertIsNone(self.on("a", schedule.next_wake))
        self.assertEqual([alert["entry_id"] for alert in self.on("a", schedule.alerts)], [entry["id"]])
        self.on("a", schedule.done, entry["id"], now=due + 40)
        self.assertEqual(self.on("a", schedule.get, entry["id"])["status"], "done")
        self.assertIsNone(self.on("a", schedule.next_wake))
        self.exchange()
        self.assertEqual(self.on("b", schedule.get, entry["id"])["status"], "done")

    def test_done_settles_a_one_time_entry_a_peer_edit_reopened(self):
        entry = self.on("a", schedule.create, "reminder", message="water", in_="10m", now=NOW)
        self.exchange()
        due = NOW + 600
        self.peer_edits_before_it_fires(entry, due)
        self.on("a", schedule.done, entry["id"], now=due + 30)
        self.assertEqual(self.on("a", schedule.get, entry["id"])["status"], "done")
        self.assertIsNone(self.on("a", schedule.next_wake))
        self.assertEqual(self.on("a", schedule.run_due, Mock(return_value={}), due + 60), [])

    def test_a_peer_edit_after_done_leaves_the_entry_done_as_it_arrives(self):
        entry = self.on("a", schedule.create, "reminder", message="bins", in_="10m", now=NOW)
        self.exchange()
        due = NOW + 600
        self.on("a", schedule.run_due, Mock(return_value={}), due)
        self.on("a", schedule.done, entry["id"], now=due + 3)
        self.on("b", schedule.update, entry["id"], {"message": "edited on b"}, now=due + 5)
        self.exchange()
        settled = self.on("a", schedule.get, entry["id"])
        self.assertEqual((settled["status"], settled["message"]), ("done", "edited on b"))
        self.assertIsNone(self.on("a", schedule.next_wake))
        act = Mock(return_value={})
        self.assertEqual(self.on("a", schedule.run_due, act, due + 30), [])
        act.assert_not_called()
        self.assertEqual(self.on("a", schedule.alerts), [])

    def test_a_newer_peer_edit_does_not_hold_a_repeating_entry_at_a_fired_time(self):
        entry = self.on("a", schedule.create, "reminder", message="stretch", in_="1h",
                        recurrence="daily", now=NOW)
        self.exchange()
        due = self.on("a", schedule.get, entry["id"])["due_at"]
        self.peer_edits_before_it_fires(entry, due)
        act = Mock(return_value={})
        self.assertEqual(self.on("a", schedule.run_due, act, due + 30), [])
        act.assert_not_called()
        moved = self.on("a", schedule.get, entry["id"])
        self.assertEqual(moved["status"], "scheduled")
        self.assertGreater(moved["due_at"], due + 30)
        self.assertEqual(self.on("a", schedule.next_wake), moved["due_at"])

    def test_a_snooze_moves_the_alert_on_every_device(self):
        entry = self.on("a", schedule.create, "timer", in_="10m", now=NOW)
        self.exchange()
        due = NOW + 600
        self.on("a", schedule.run_due, Mock(return_value={}), due)
        self.on("b", schedule.run_due, Mock(return_value={}), due)
        self.on("a", schedule.snooze, entry["id"], 5, now=due + 10)
        self.exchange()
        self.assertEqual(self.on("b", schedule.alerts), [])
        self.assertEqual(self.on("b", schedule.next_wake), due + 10 + 300)

    def test_two_devices_through_a_due_occurrence_do_not_ping_pong(self):
        entry = self.on("a", schedule.create, "reminder", message="stretch", at=None, in_="1h",
                        recurrence="daily", now=NOW)
        self.exchange()
        due = self.on("a", schedule.get, entry["id"])["due_at"]
        self.on("a", schedule.run_due, Mock(return_value={}), due)
        self.on("b", schedule.run_due, Mock(return_value={}), due)
        self.exchange()
        self.exchange()
        a = self.on("a", schedule.get, entry["id"])
        b = self.on("b", schedule.get, entry["id"])
        self.assertEqual(a["due_at"], b["due_at"])
        self.assertGreater(a["due_at"], due)
        # Each device fired the occurrence once: a second run_due does nothing.
        self.assertEqual(self.on("a", schedule.run_due, Mock(return_value={}), due + 1), [])
        self.assertEqual(self.on("b", schedule.run_due, Mock(return_value={}), due + 1), [])
        self.assertEqual(len(self.on("a", schedule.alerts)), 1)
        self.assertEqual(len(self.on("b", schedule.alerts)), 1)

    def test_an_occurrence_missed_while_off_fires_late_unless_already_done(self):
        entry = self.on("a", schedule.create, "reminder", message="pills", in_="10m", now=NOW)
        self.exchange()
        due = NOW + 600
        fired = self.on("a", schedule.run_due, Mock(return_value={}), due + 120)
        self.assertTrue(fired[0]["late"])
        self.on("a", schedule.done, entry["id"], now=due + 130)
        self.exchange()
        late = self.on("b", schedule.run_due, Mock(return_value={}), due + 180)
        self.assertEqual(late, [])
        self.assertEqual(self.on("b", schedule.alerts), [])

        other = self.on("a", schedule.create, "reminder", message="water", in_="10m", now=NOW)
        self.exchange()
        missed = self.on("b", schedule.run_due, Mock(return_value={}), NOW + 600 + 120)
        self.assertEqual(len(missed), 1)
        self.assertTrue(missed[0]["late"])
        self.assertEqual([alert["entry_id"] for alert in self.on("b", schedule.alerts)], [other["id"]])

    def test_a_job_or_prompt_runs_only_on_the_device_that_created_it(self):
        job = self.on("a", schedule.create, "job", payload={"command": "learn"}, in_="5m", now=NOW)
        prompt = self.on("a", schedule.create, "prompt", payload={"question": "What did I do?"}, in_="5m", now=NOW)
        self.exchange()
        submit = Mock(return_value={"job_id": "j", "merged": False})
        run_prompt = Mock(return_value={"chat": "c1"})
        with patch("imprint.queue.submit", submit):
            self.assertEqual(self.on("b", schedule.run_due, schedule.default_act(run_prompt), NOW + 300), [])
        submit.assert_not_called()
        run_prompt.assert_not_called()
        self.assertEqual(self.on("b", schedule.get, job["id"])["status"], "scheduled")
        with patch("imprint.queue.submit", submit):
            fired = self.on("a", schedule.run_due, schedule.default_act(run_prompt), NOW + 300)
        self.assertEqual(len(fired), 2)
        submit.assert_called_once()
        run_prompt.assert_called_once()
        self.exchange()
        self.assertEqual(self.on("b", schedule.get, job["id"])["status"], "fired")
        self.assertEqual(self.on("b", schedule.get, prompt["id"])["status"], "fired")
        self.assertEqual({alert["entry_id"] for alert in self.on("b", schedule.alerts)}, {job["id"], prompt["id"]})

    def test_a_job_a_peer_could_make_this_device_run_is_refused(self):
        job = self.on("a", schedule.create, "job", payload={"command": "learn"}, in_="5m", now=NOW)
        [record] = self.on("a", schedule.export, [schedule.entry_key(job["id"])])
        forged = [{**record, "id": "f" * 32, "created_on": "device-b"},  # names b, which never held it
                  {**record, "id": "e" * 32, "created_on": ""},  # nobody's: would run everywhere
                  {**record, "id": "d" * 32, "payload": json.dumps({"command": "purge"})}]  # not a job
        self.assertEqual(self.on("b", schedule.import_records, forged)["skipped"], 3)
        self.assertEqual(self.on("b", schedule.list_entries, "upcoming")["entries"], [])
        self.assertEqual(self.on("b", schedule.import_records, [record])["inserted"], 1)

    def test_an_alert_another_device_deleted_stays_gone_after_the_database_reopens(self):
        entry = self.on("a", schedule.create, "reminder", message="x", in_="1m", now=NOW)
        self.on("a", schedule.run_due, schedule.default_act(), NOW + 120)
        [alert] = self.on("a", schedule.alerts)
        self.on("a", schedule.delete_local, schedule.alert_key(entry["id"], alert["occurrence_at"]))
        self.assertEqual(self.on("a", schedule.alerts), [])
        self.assertEqual(self.on("a", schedule.alerts), [])  # a second open copies nothing back from firings

    def test_a_received_change_stamp_is_held_to_a_day_past_this_clock(self):
        entry = self.on("a", schedule.create, "reminder", message="x", in_="1h", now=NOW)
        records = self.on("a", schedule.export, [schedule.entry_key(entry["id"])])
        far = time.time() + 10 * 86400
        records[0]["changed_at"] = far
        records[0]["due_at"] = far  # a due time is the person's data and stays
        self.on("b", schedule.import_records, records)
        got = self.on("b", schedule.get, entry["id"])
        self.assertLessEqual(got["changed_at"], peer_clock.latest() + 1)
        self.assertEqual(got["due_at"], far)

    def test_a_peer_that_does_not_offer_reminders_is_sent_none(self):
        self.assertNotIn("reminders", sync_delta.extras_of({"core": True, "core_tiers": True, "notes": True}))
        self.assertIn("reminders", sync_delta.extras_of({"reminders": True}))
        sent = []

        async def send(channel, workspace, keys, cancel, peer_identity=None):
            sent.append(keys)
            yield {"type": "progress"}

        class Channel:
            async def send(self, frame):
                pass

            async def recv(self, timeout=None):
                return {"kind": "manifest", "data": sync_delta.encode({"memories": {}, "facts": {}, "sources": {}})}

        local = {dataset: {} for dataset in sync_delta.DATASETS}
        local["reminders"] = {"e:" + "r" * 32: 1.0}

        async def run(extras):
            async for _ in sync_delta.reconcile(Channel(), "ws", local, provider=True, provider_sends=True,
                                                consumer_sends=False, cancel=asyncio.Event(), result={},
                                                extras=extras):
                pass

        with patch.object(sync_delta, "_send", send):
            asyncio.run(run(frozenset()))
            asyncio.run(run(frozenset({"reminders"})))
        self.assertEqual([keys["reminders"] for keys in sent], [[], ["e:" + "r" * 32]])
        # An older importer refuses the dataset rather than failing the stream check of memories.
        self.assertFalse(sync_ws._stream_line_ok(
            {"kind": "batch", "dataset": "reminders", "records": [{}]}, True))
        path = Path(self.dirs["a"], "stream.jsonl")
        path.write_text("\n".join(json.dumps(line) for line in (
            {"kind": "meta", "vectors": True, "datasets": {"reminders": 1}},
            {"kind": "batch", "dataset": "reminders", "records": [{"id": "r"}]},
            {"kind": "done"})) + "\n", encoding="utf-8")
        stats = sync_ws.process_import_buffer(str(path), "default")
        self.assertEqual(stats["refused"], {"reminders": 1})
