import os
import unittest
from unittest import mock

from imprint import satellite


class SatelliteTests(unittest.TestCase):
    def test_off_by_default_and_on_from_the_environment(self):
        env = {k: v for k, v in os.environ.items() if k != 'IMPRINT_SYNC_SATELLITE'}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch('imprint.config_schema.read_config', return_value={}):
            self.assertFalse(satellite.enabled())
        with mock.patch.dict(os.environ, {'IMPRINT_SYNC_SATELLITE': 'true'}):
            self.assertTrue(satellite.enabled())

    def test_only_a_handshake_that_said_true_makes_a_satellite_peer(self):
        self.assertTrue(satellite.paired_with({'peer_satellite': True}))
        for value in (None, False, 'true', 1):
            self.assertFalse(satellite.paired_with({'peer_satellite': value}))
        self.assertFalse(satellite.paired_with({}))


if __name__ == '__main__':
    unittest.main()
