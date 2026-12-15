"""Agents know the platform they run on (ADR 0436)."""

import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from imprint import config, platform_profile


class PlatformCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.proc = self.data / 'proc-version'
        self.proc.write_text('Linux version 6.8.0-49-generic (buildd@lcy02) #49-Ubuntu SMP\n')
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(platform_profile, 'PROC_VERSION', str(self.proc)),
                        patch.object(platform_profile, '_name', return_value='Dalaran'),
                        patch.dict(os.environ, {}, clear=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        for key in ('IMPRINT_WSL_DISTRO', 'WSL_DISTRO_NAME'):
            os.environ.pop(key, None)
        platform_profile._translated_on_arm.cache_clear()
        self.addCleanup(platform_profile._translated_on_arm.cache_clear)

    def on(self, system, machine, *, release='', version='', mac='', os_release=None, rosetta=False):
        """Pretend to run on ``system``/``machine`` for the rest of the test."""
        stack = ExitStack()
        self.addCleanup(stack.close)
        target = platform_profile.platform
        stack.enter_context(patch.object(target, 'system', return_value=system))
        stack.enter_context(patch.object(target, 'machine', return_value=machine))
        stack.enter_context(patch.object(target, 'release', return_value=release))
        stack.enter_context(patch.object(target, 'version', return_value=version))
        stack.enter_context(patch.object(target, 'mac_ver', return_value=(mac, ('', '', ''), machine)))
        if os_release is None:
            stack.enter_context(patch.object(target, 'freedesktop_os_release', side_effect=OSError))
        else:
            stack.enter_context(patch.object(target, 'freedesktop_os_release', return_value=os_release))
        answer = type('Done', (), {'stdout': '1\n' if rosetta else '0\n'})()
        stack.enter_context(patch.object(platform_profile.subprocess, 'run', return_value=answer))


class FactsTests(PlatformCase):
    def test_native_windows_11_on_x64(self):
        self.on('Windows', 'AMD64', release='10', version='10.0.26100')
        facts = platform_profile.current()
        self.assertEqual((facts['os'], facts['os_version'], facts['arch'], facts['apple_silicon']),
                         ('windows', '11 (10.0.26100)', 'x64', False))
        self.assertEqual((facts['wsl_distribution'], facts['session_os']), ('', 'windows'))
        self.assertEqual(platform_profile.task_platform(), ('windows', 'x64'))
        self.assertEqual(platform_profile.describe(facts), 'Windows 11 (10.0.26100), x64')

    def test_windows_10_keeps_its_release(self):
        self.on('Windows', 'AMD64', release='10', version='10.0.19045')
        self.assertEqual(platform_profile.current()['os_version'], '10 (10.0.19045)')

    def test_windows_server_keeps_its_own_release(self):
        self.on('Windows', 'AMD64', release='2025Server', version='10.0.26100')
        self.assertEqual(platform_profile.current()['os_version'], '2025Server (10.0.26100)')

    def test_a_python_that_names_windows_11_is_believed(self):
        self.on('Windows', 'AMD64', release='11', version='10.0.26100')
        self.assertEqual(platform_profile.current()['os_version'], '11 (10.0.26100)')

    def test_a_wsl_client_of_a_windows_server_counts_as_linux(self):
        self.on('Windows', 'AMD64', release='10', version='10.0.26100')
        os.environ['IMPRINT_WSL_DISTRO'] = 'Ubuntu'
        facts = platform_profile.current()
        self.assertEqual((facts['os'], facts['wsl_distribution'], facts['session_os']), ('windows', 'Ubuntu', 'linux'))
        self.assertEqual(platform_profile.task_platform(), ('linux', 'x64'))
        self.assertEqual(platform_profile.describe(facts),
                         'Windows 11 (10.0.26100), x64; this session runs in WSL (Ubuntu), Linux')

    def test_a_server_inside_wsl_names_its_distribution(self):
        self.on('Linux', 'x86_64', release='6.6.87.2-microsoft-standard-WSL2',
                os_release={'PRETTY_NAME': 'Ubuntu 24.04.1 LTS', 'NAME': 'Ubuntu'})
        os.environ['WSL_DISTRO_NAME'] = 'Ubuntu-24.04'
        facts = platform_profile.current()
        self.assertEqual((facts['os'], facts['os_version'], facts['wsl_distribution'], facts['session_os']),
                         ('linux', 'Ubuntu 24.04.1 LTS', 'Ubuntu-24.04', 'linux'))
        self.assertEqual(platform_profile.describe(facts), 'Linux Ubuntu 24.04.1 LTS, x64 in WSL (Ubuntu-24.04)')

    def test_wsl_is_known_from_the_kernel_without_its_variables(self):
        self.on('Linux', 'x86_64', release='6.6.87.2-microsoft-standard-WSL2')
        self.proc.write_text('Linux version 6.6.87.2-microsoft-standard-WSL2 (root@...)\n')
        self.assertEqual(platform_profile.current()['wsl_distribution'], 'WSL')

    def test_linux_on_arm64(self):
        self.on('Linux', 'aarch64', release='6.8.0-1015-raspi',
                os_release={'PRETTY_NAME': 'Debian GNU/Linux 12 (bookworm)'})
        facts = platform_profile.current()
        self.assertEqual((facts['os'], facts['arch'], facts['apple_silicon'], facts['wsl_distribution']),
                         ('linux', 'arm64', False, ''))
        self.assertEqual(platform_profile.task_platform(), ('linux', 'arm64'))
        self.assertEqual(platform_profile.describe(facts), 'Linux Debian GNU/Linux 12 (bookworm), arm64')

    def test_linux_without_os_release_names_the_kernel(self):
        self.on('Linux', 'x86_64', release='6.8.0-49-generic')
        self.assertEqual(platform_profile.current()['os_version'], '6.8.0-49-generic')

    def test_apple_silicon(self):
        self.on('Darwin', 'arm64', release='24.2.0', mac='15.2')
        facts = platform_profile.current()
        self.assertEqual((facts['os'], facts['os_version'], facts['arch'], facts['apple_silicon']),
                         ('macos', '15.2', 'arm64', True))
        self.assertEqual(platform_profile.task_platform(), ('macos', 'arm64'))
        self.assertEqual(platform_profile.describe(facts), 'macOS 15.2, arm64 (Apple Silicon)')

    def test_an_x64_build_under_rosetta_reports_the_macs_own_architecture(self):
        self.on('Darwin', 'x86_64', mac='15.2', rosetta=True)
        self.assertEqual(platform_profile.task_platform(), ('macos', 'arm64'))
        self.assertTrue(platform_profile.current()['apple_silicon'])

    def test_an_intel_mac(self):
        self.on('Darwin', 'x86_64', mac='13.6')
        facts = platform_profile.current()
        self.assertEqual((facts['arch'], facts['apple_silicon']), ('x64', False))

    def test_another_cpu_keeps_its_own_name(self):
        self.on('Linux', 'riscv64')
        self.assertEqual(platform_profile.current()['arch'], 'riscv64')


class AcceleratorTests(PlatformCase):
    def test_none_before_the_runtime_ever_loaded(self):
        self.assertEqual(platform_profile.accelerator(), '')

    def test_the_runtime_records_where_embeddings_run(self):
        platform_profile.record_accelerator('GPU: NVIDIA GeForce RTX 4080')
        self.assertEqual(platform_profile.accelerator(), 'GPU: NVIDIA GeForce RTX 4080')
        self.assertEqual(json.loads((self.data / 'platform.json').read_text()),
                         {'accelerator': 'GPU: NVIDIA GeForce RTX 4080'})

    def test_an_unchanged_label_is_not_written_again(self):
        platform_profile.record_accelerator('CPU')
        stamp = (self.data / 'platform.json').stat().st_mtime_ns
        with patch.object(platform_profile.os, 'replace') as replace:
            platform_profile.record_accelerator('CPU')
        replace.assert_not_called()
        self.assertEqual((self.data / 'platform.json').stat().st_mtime_ns, stamp)

    def test_a_damaged_file_reads_as_unknown(self):
        (self.data / 'platform.json').write_text('{not json')
        self.assertEqual(platform_profile.accelerator(), '')
        platform_profile.record_accelerator('MLX GPU (Apple Silicon)')
        self.assertEqual(platform_profile.accelerator(), 'MLX GPU (Apple Silicon)')

    def test_the_embedding_load_records_its_place_without_failing_on_it(self):
        from imprint import embeddings
        embeddings._record_accelerator('CPU')
        self.assertEqual(platform_profile.accelerator(), 'CPU')
        with patch.object(platform_profile, 'record_accelerator', side_effect=OSError('disk full')):
            embeddings._record_accelerator('GPU')  # must not raise
        self.assertEqual(embeddings._llama_label(False), 'CPU')
        gpu = type('Gpu', (), {'name': 'AMD Radeon RX 7900'})()
        with patch('imprint.llama_runtime.gpus', return_value=[gpu]), \
                patch('imprint.llama_runtime.choose', return_value=gpu):
            self.assertEqual(embeddings._llama_label(True), 'GPU: AMD Radeon RX 7900')
        with patch('imprint.llama_runtime.gpus', side_effect=ImportError('no llama_cpp')):
            self.assertEqual(embeddings._llama_label(True), 'GPU')


class EmbeddingLoadTests(PlatformCase):
    def test_loading_the_model_records_where_it_runs(self):
        from imprint import embeddings
        model = type('Model', (), {'tokenize': lambda self, text, add_bos=True: [1, 2] if add_bos else [2]})()
        with patch.object(embeddings, '_model', None), patch.object(embeddings, '_on_gpu', False), \
                patch('imprint.mlx_runtime.enabled', return_value=False), \
                patch.object(embeddings, '_model_file', return_value=Path('model.gguf')), \
                patch('imprint.downloads.verify_once'), \
                patch.object(embeddings, '_pooling', return_value=0), \
                patch('imprint.llama_runtime.load', return_value=(model, False)):
            # _pooling imports llama_cpp, which Apple Silicon installs leave out (they embed on MLX).
            embeddings._load()
        self.assertEqual(platform_profile.accelerator(), 'CPU')

    def test_loading_on_mlx_records_the_apple_gpu(self):
        from imprint import embeddings
        mlx = type('Mlx', (), {'on_gpu': True})()
        with patch.object(embeddings, '_model', None), patch.object(embeddings, '_on_gpu', False), \
                patch('imprint.mlx_runtime.enabled', return_value=True), \
                patch('imprint.mlx_runtime.EmbeddingModel', return_value=mlx, create=True):
            embeddings._load()
        self.assertEqual(platform_profile.accelerator(), 'MLX GPU (Apple Silicon)')


class NoteTests(PlatformCase):
    def test_the_note_names_device_platform_and_accelerator(self):
        self.on('Darwin', 'arm64', mac='15.2')
        platform_profile.record_accelerator('MLX GPU (Apple Silicon)')
        self.assertEqual(platform_profile.note(),
                         'This device: Dalaran, macOS 15.2, arm64 (Apple Silicon); embeddings on MLX GPU (Apple Silicon).')

    def test_the_note_stays_within_200_characters(self):
        self.on('Windows', 'AMD64', release='10', version='10.0.26100')
        os.environ['IMPRINT_WSL_DISTRO'] = 'Ubuntu-24.04'
        platform_profile.record_accelerator('GPU: ' + 'NVIDIA GeForce RTX 4080 Laptop GPU with a very long name ' * 3)
        with patch.object(platform_profile, '_name', return_value='a-device-with-a-long-host-name-' * 3):
            note = platform_profile.note()
        self.assertLessEqual(len(note), 200)
        self.assertTrue(note.startswith('This device: a-device-with-a-long-host-name-'))

    def test_the_handshake_carries_the_note_for_every_client(self):
        from imprint import server
        from imprint.tasks.actors import CLIENT_NAMES
        self.on('Linux', 'aarch64', os_release={'PRETTY_NAME': 'Debian GNU/Linux 12 (bookworm)'})
        with patch('imprint.core_memories.guidance', return_value=''), \
                patch('imprint.skills_tool.index', return_value=''):
            for client in (None, *sorted(set(CLIENT_NAMES.values()))):
                with self.subTest(client=client):
                    text = server._instructions(client)
                    line = 'This device: Dalaran, Linux Debian GNU/Linux 12 (bookworm), arm64.'
                    self.assertIn('\n' + line + '\n', text)
                    # After Imprint's own instructions, before the user's guidelines.
                    self.assertTrue(text.rstrip('\n').endswith(line))

    def test_the_handshake_comes_before_the_users_guidelines(self):
        from imprint import server
        self.on('Darwin', 'arm64', mac='15.2')
        with patch('imprint.core_memories.guidance', return_value="\n# The user's guidelines\n- Be brief\n"), \
                patch('imprint.skills_tool.index', return_value=''):
            text = server._instructions('codex')
        self.assertLess(text.index('This device: Dalaran'), text.index("# The user's guidelines"))

    def test_a_device_that_cannot_be_read_leaves_the_line_out(self):
        from imprint import server
        with patch.object(platform_profile, 'note', side_effect=OSError('no data dir')):
            self.assertEqual(server._with_device('Base.\n'), 'Base.\n')

    def test_device_context_returns_the_platform(self):
        from imprint import server
        self.on('Darwin', 'arm64', mac='15.2')
        platform_profile.record_accelerator('MLX GPU (Apple Silicon)')
        reply = json.loads(server.device_context())
        self.assertEqual(reply['platform'], {
            'device': 'Dalaran', 'os': 'macos', 'os_version': '15.2', 'arch': 'arm64', 'apple_silicon': True,
            'wsl_distribution': '', 'session_os': 'macos', 'accelerator': 'MLX GPU (Apple Silicon)'})


if __name__ == '__main__':
    unittest.main()
