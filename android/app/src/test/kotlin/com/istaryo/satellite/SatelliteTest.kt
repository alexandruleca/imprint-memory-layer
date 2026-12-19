package com.istaryo.satellite

import javax.crypto.AEADBadTagException
import javax.crypto.KeyGenerator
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
}
