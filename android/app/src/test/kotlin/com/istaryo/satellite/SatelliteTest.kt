package com.istaryo.satellite

import javax.crypto.AEADBadTagException
import javax.crypto.KeyGenerator
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class SatelliteTest {
    @Test fun eachConfirmationAuthorizesOnlyOneAction() {
        val gate = Confirmation()
        val sent = mutableListOf<String>()
        val first = gate.request { sent.add("first") }!!
        assertNull(gate.request { sent.add("second") })
        assertTrue(sent.isEmpty())
        first()
        val second = gate.request { sent.add("second") }!!
        first()
        assertEquals(listOf("first"), sent)
        second()
        assertEquals(listOf("first", "second"), sent)
    }

    @Test fun backgroundOrCancelInvalidatesEvenAnIdenticalRetry() {
        val gate = Confirmation()
        var sent = 0
        val answer = { sent += 1 }
        val late = gate.request(answer)!!
        gate.cancel()
        val retry = gate.request(answer)!!
        late()
        assertEquals(0, sent)
        retry()
        assertEquals(1, sent)
    }

    @Test fun sealedSecretsAreRandomizedAndBoundToThePair() {
        val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
        val sealed = PairEnvelope.seal(key, "a", "secret")
        assertNotEquals(sealed, PairEnvelope.seal(key, "a", "secret"))
        assertEquals("secret", PairEnvelope.open(key, "a", sealed))
        assertThrows(AEADBadTagException::class.java) { PairEnvelope.open(key, "b", sealed) }
    }

    private fun state(next: Long?, vararg alerts: String) = JSONObject(
        """{"next": ${next ?: "null"}, "alerts": [${alerts.joinToString(",")}]}""")

    private fun alert(id: String, new: Boolean, snooze: Boolean = true) =
        """{"id": "$id", "entry": "e-$id", "kind": "reminder", "title": "Call the bank", "text": "Due 10:00",
           "snooze": $snooze, "new": $new}"""

    @Test fun theAlarmRingsAtTheNextWakeAndOnlyNewAlertsAreNotified() {
        val plan = AlarmPlan.of(state(1_900_000_600_000, alert("a", true), alert("b", false)), setOf("b"))
        assertEquals(1_900_000_600_000, plan.next)
        assertEquals(listOf("a"), plan.post.map { it.id })
        assertEquals("e-a", plan.post[0].entry)
        assertTrue(plan.post[0].snooze)
        assertEquals(emptySet<String>(), plan.cancel)
    }

    @Test fun anAlertDoneElsewhereTakesBackItsNotificationAndNoWakeCancelsTheAlarm() {
        val plan = AlarmPlan.of(state(null, alert("b", false, snooze = false)), setOf("a", "b"))
        assertNull(plan.next)
        assertEquals(setOf("a"), plan.cancel)
        assertTrue(plan.post.isEmpty())
    }

    @Test fun anAlertThatRingsAgainIsNotifiedAgainEvenWhileShowing() {
        val plan = AlarmPlan.of(state(null, alert("a", true)), setOf("a"))
        assertEquals(listOf("a"), plan.post.map { it.id })
        assertEquals(emptySet<String>(), plan.cancel)
    }

    @Test fun theRecorderWritesMonoOpusSmallEnoughForAnHourOnAPhone() {
        assertEquals(1, RecordingFormat.CHANNELS)
        assertEquals(48_000, RecordingFormat.SAMPLE_RATE)
        // About 14 MB an hour, well under audio.max_file_size_mb's default of 1 GiB.
        assertTrue(RecordingFormat.BIT_RATE / 8 * 3600 < 15_000_000)
    }
}
