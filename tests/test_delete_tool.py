"""The delete tool says what happened: a missing memory is not found, and a
failure of the store is an error, never "Not found" (T-32wn6)."""
import unittest
from unittest.mock import patch

from imprint import server, vectorstore as vs

from tests.test_sync_deletions import StoreCase


class DeleteToolTests(StoreCase):
    def test_a_missing_memory_is_not_found_and_records_no_deletion(self):
        self.assertFalse(vs.delete('0123456789abcdef'))
        self.assertEqual(server.delete('0123456789abcdef'), 'Not found: 0123456789abcdef')
        self.assertEqual(self.recorded(), set())

    def test_a_stored_memory_is_deleted(self):
        (mid,) = self.store(['alpha'])
        self.assertEqual(server.delete(mid), f'Deleted {mid}')
        self.assertEqual(self.ids(), [])
        self.assertEqual(self.recorded(), {mid})

    def test_a_failure_of_the_store_is_an_error_and_a_retry_finishes_it(self):
        (mid,) = self.store(['alpha'])
        with patch.object(self.client, 'delete', side_effect=ConnectionError('qdrant down')):
            with self.assertRaisesRegex(ConnectionError, 'qdrant down'):
                vs.delete(mid)
            with self.assertRaisesRegex(RuntimeError, f'Could not delete {mid}: qdrant down'):
                server.delete(mid)
        self.assertEqual(self.ids(), [mid])
        self.assertEqual(server.delete(mid), f'Deleted {mid}')
        self.assertEqual(self.ids(), [])

    def test_a_store_that_cannot_be_read_is_an_error(self):
        with patch.object(self.client, 'retrieve', side_effect=ConnectionError('qdrant down')):
            with self.assertRaisesRegex(RuntimeError, 'Could not delete'):
                server.delete('0123456789abcdef')


if __name__ == '__main__':
    unittest.main()
