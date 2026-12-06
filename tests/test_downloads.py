import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint.downloads import expected_digest, verify_archive
from imprint import qdrant_runner


class DownloadTests(unittest.TestCase):
    def test_bundled_uv_version_and_every_packaged_target_have_pinned_checksums(self):
        root = Path(__file__).resolve().parents[1]
        entry = json.loads((root / 'requirements/runtime-manifest.json').read_text())['uv']
        version = entry['version']
        for name in ('Makefile', 'scripts/fetch-uv.sh', 'scripts/fetch-uv.ps1'):
            self.assertIn(version, (root / name).read_text(), name)
        for target, suffix in (
            ('x86_64-unknown-linux-gnu', 'tar.gz'), ('aarch64-unknown-linux-gnu', 'tar.gz'),
            ('aarch64-apple-darwin', 'tar.gz'),
            ('x86_64-pc-windows-msvc', 'zip'), ('aarch64-pc-windows-msvc', 'zip'),
        ):
            digest = expected_digest('uv', version, f'uv-{target}.{suffix}')
            self.assertRegex(digest, r'^[0-9a-f]{64}$')

    def test_corrupted_download_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'asset.zip'
            archive.write_bytes(b'valid artifact')
            verify_archive(archive, hashlib.sha256(b'valid artifact').hexdigest())
            archive.write_bytes(b'corrupted artifact')
            with self.assertRaisesRegex(ValueError, 'Checksum mismatch'):
                verify_archive(archive, hashlib.sha256(b'valid artifact').hexdigest())

    def test_unknown_version_never_silently_downloads(self):
        with self.assertRaisesRegex(ValueError, 'No pinned checksum'):
            expected_digest('qdrant', 'unverified', 'asset.tar.gz')

    def test_linux_arm_asset_exists_in_pinned_manifest(self):
        with patch('platform.system', return_value='Linux'), patch('platform.machine', return_value='aarch64'):
            asset = qdrant_runner._platform_asset()
        self.assertIn('musl', asset)
        self.assertEqual(len(expected_digest('qdrant', qdrant_runner.QDRANT_VERSION, asset)), 64)

    def test_intel_mac_has_no_qdrant_asset(self):
        # Intel Macs are not supported (ADR 0111).
        with patch('platform.system', return_value='Darwin'), patch('platform.machine', return_value='x86_64'):
            with self.assertRaisesRegex(RuntimeError, 'Intel Macs are not supported'):
                qdrant_runner._platform_asset()
        with patch('platform.system', return_value='Darwin'), patch('platform.machine', return_value='arm64'):
            asset = qdrant_runner._platform_asset()
        self.assertEqual(len(expected_digest('qdrant', qdrant_runner.QDRANT_VERSION, asset)), 64)


class QdrantDownloadFailureTests(unittest.TestCase):
    """A device that cannot download Qdrant learns why at once on later calls,
    instead of every call waiting out the network (docs/evaluation/reliability.md)."""

    def setUp(self):
        import os
        import urllib.error
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for item in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': directory.name}),
                     patch.object(qdrant_runner.shutil, 'which', return_value=None)):
            item.start()
            self.addCleanup(item.stop)
        os.environ.pop('IMPRINT_QDRANT_BIN', None)
        self.offline = urllib.error.URLError('timed out')

    def test_a_failed_download_names_its_cause_and_later_calls_fail_at_once(self):
        with patch.object(qdrant_runner.urllib.request, 'urlopen', side_effect=self.offline) as urlopen:
            with self.assertRaises(RuntimeError) as first:
                qdrant_runner._find_or_download_binary()
            self.assertIn('Could not download Qdrant', str(first.exception))
            self.assertIn('timed out', str(first.exception))
            self.assertEqual(urlopen.call_args.kwargs['timeout'], qdrant_runner._DOWNLOAD_CONNECT_TIMEOUT_S)
            with self.assertRaises(RuntimeError) as later:
                qdrant_runner._find_or_download_binary()
        self.assertEqual(urlopen.call_count, 1, 'a later call waited on the network again')
        message = str(later.exception)
        self.assertIn('downloading it failed', message)
        self.assertIn('timed out', message)
        self.assertIn('IMPRINT_QDRANT_BIN', message)

    def test_the_download_is_tried_again_once_the_wait_is_over(self):
        with patch.object(qdrant_runner.urllib.request, 'urlopen', side_effect=self.offline) as urlopen:
            with self.assertRaises(RuntimeError):
                qdrant_runner._find_or_download_binary()
            later = qdrant_runner.time.time() + qdrant_runner._DOWNLOAD_RETRY_S + 1
            with patch.object(qdrant_runner.time, 'time', return_value=later), self.assertRaises(RuntimeError):
                qdrant_runner._find_or_download_binary()
        self.assertEqual(urlopen.call_count, 2)

    def test_a_start_the_person_asks_for_downloads_at_once(self):
        with patch.object(qdrant_runner.urllib.request, 'urlopen', side_effect=self.offline) as urlopen:
            for _ in range(2):
                with self.assertRaises(RuntimeError) as raised:
                    qdrant_runner._find_or_download_binary(download_now=True)
                self.assertIn('Could not download Qdrant', str(raised.exception))
        self.assertEqual(urlopen.call_count, 2)

    def test_a_binary_put_in_place_by_hand_is_used_despite_a_failed_download(self):
        with patch.object(qdrant_runner.urllib.request, 'urlopen', side_effect=self.offline):
            with self.assertRaises(RuntimeError):
                qdrant_runner._find_or_download_binary()
        binary = qdrant_runner._binary_path()
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_bytes(b'')
        self.assertEqual(qdrant_runner._find_or_download_binary(), binary)

    def test_a_download_that_succeeds_forgets_the_failure(self):
        with patch.object(qdrant_runner.urllib.request, 'urlopen', side_effect=self.offline):
            with self.assertRaises(RuntimeError):
                qdrant_runner._find_or_download_binary()
        target = qdrant_runner._binary_path()
        def downloaded():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'')
            return target
        later = qdrant_runner.time.time() + qdrant_runner._DOWNLOAD_RETRY_S + 1
        with patch.object(qdrant_runner.time, 'time', return_value=later), \
                patch.object(qdrant_runner, '_fetch_binary', side_effect=downloaded):
            self.assertEqual(qdrant_runner._download_binary(), target)
        self.assertIsNone(qdrant_runner._recent_download_failure())
