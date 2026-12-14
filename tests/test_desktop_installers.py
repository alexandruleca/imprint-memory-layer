"""The installers name the desktop app Istaryo and retire what a release from
before the rename installed, only where it is theirs (ADR 0434)."""
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MACOS = ROOT / 'installers/macos'
POSTINSTALL = MACOS / 'scripts/postinstall'
INNO = ROOT / 'installers/windows/imprint.iss'
# The Uninstall Imprint.command that releases up to v0.75 installed names its app on this line.
LEGACY_UNINSTALL = '#!/bin/bash\n# Double-click to uninstall Imprint.\nset -eu\n\nAPP="/Applications/Imprint.app"\n'


def app(path: Path, identifier: str = 'com.alexandruleca.imprint') -> Path:
    """A package app bundle as build-pkg.sh lays it out, from the template's Info.plist."""
    contents = path / 'Contents'
    (contents / 'MacOS').mkdir(parents=True)
    (contents / 'Resources/imprint/bin').mkdir(parents=True)
    info = (MACOS / 'Imprint.app.template/Contents/Info.plist').read_text()
    (contents / 'Info.plist').write_text(info.replace('com.alexandruleca.imprint', identifier))
    (contents / 'MacOS/imprint-launcher').write_text('#!/bin/bash\n')
    binary = contents / 'Resources/imprint/bin/imprint'
    binary.write_text(f'#!/bin/sh\necho "{path.name}"\n')
    binary.chmod(0o755)
    return path


@unittest.skipIf(os.name == 'nt' or not shutil.which('bash'), 'the package scripts run on macOS')
class MacPackagePostinstallTests(unittest.TestCase):
    def postinstall(self, applications: Path, commands: Path) -> None:
        env = {**os.environ, 'IMPRINT_PKG_APPLICATIONS': str(applications), 'IMPRINT_PKG_COMMANDS': str(commands)}
        subprocess.run(['bash', str(POSTINSTALL)], env=env, check=True, capture_output=True, text=True)

    def test_an_update_from_imprint_app_leaves_istaryo_app_and_a_link_for_the_old_updater(self):
        with tempfile.TemporaryDirectory() as directory:
            applications, commands = Path(directory, 'Applications'), Path(directory, 'bin')
            app(applications / 'Istaryo.app')
            app(applications / 'Imprint.app')
            (applications / 'Uninstall Imprint.command').write_text(LEGACY_UNINSTALL)
            (applications / 'Uninstall Istaryo.command').write_text('#!/bin/bash\n')
            self.postinstall(applications, commands)

            legacy = applications / 'Imprint.app'
            self.assertTrue(legacy.is_symlink())
            self.assertEqual(os.readlink(legacy), 'Istaryo.app')
            # The older release's updater reads this binary's version once Installer closes.
            old_path = legacy / 'Contents/Resources/imprint/bin/imprint'
            self.assertEqual(subprocess.run([str(old_path)], capture_output=True, text=True).stdout.strip(), 'Istaryo.app')
            self.assertFalse((applications / 'Uninstall Imprint.command').exists())
            self.assertTrue((applications / 'Uninstall Istaryo.command').exists())
            for command in ('istaryo', 'imprint'):
                self.assertEqual(os.readlink(commands / command), str(applications / 'Istaryo.app/Contents/Resources/imprint/bin/imprint'))

            self.postinstall(applications, commands)  # Installing again changes nothing.
            self.assertEqual(os.readlink(legacy), 'Istaryo.app')
            self.assertTrue((applications / 'Istaryo.app/Contents/Info.plist').is_file())

    def test_an_imprint_app_or_uninstall_command_that_is_not_ours_stays(self):
        with tempfile.TemporaryDirectory() as directory:
            applications, commands = Path(directory, 'Applications'), Path(directory, 'bin')
            app(applications / 'Istaryo.app')
            app(applications / 'Imprint.app', identifier='com.example.imprint')
            (applications / 'Uninstall Imprint.command').write_text('#!/bin/bash\necho someone else\n')
            self.postinstall(applications, commands)
            self.assertFalse((applications / 'Imprint.app').is_symlink())
            self.assertTrue((applications / 'Imprint.app/Contents/Info.plist').is_file())
            self.assertTrue((applications / 'Uninstall Imprint.command').exists())

            # Nor is an Imprint.app without the release tree the package put inside.
            shutil.rmtree(applications / 'Imprint.app')
            shutil.rmtree(app(applications / 'Imprint.app') / 'Contents/Resources')
            self.postinstall(applications, commands)
            self.assertFalse((applications / 'Imprint.app').is_symlink())

    def test_a_fresh_install_makes_no_imprint_app(self):
        with tempfile.TemporaryDirectory() as directory:
            applications, commands = Path(directory, 'Applications'), Path(directory, 'bin')
            app(applications / 'Istaryo.app')
            self.postinstall(applications, commands)
            self.assertFalse(os.path.lexists(applications / 'Imprint.app'))


class MacPackageNamesTests(unittest.TestCase):
    def test_the_package_installs_istaryo_app_under_the_old_identifier(self):
        info = plistlib.loads((MACOS / 'Imprint.app.template/Contents/Info.plist').read_bytes())
        self.assertEqual((info['CFBundleName'], info['CFBundleDisplayName']), ('Istaryo', 'Istaryo'))
        self.assertEqual(info['CFBundleIdentifier'], 'com.alexandruleca.imprint')
        build = (MACOS / 'build-pkg.sh').read_text()
        self.assertIn('APP_DIR="$ROOT/Applications/Istaryo.app"', build)
        # Installer must not move the payload into an earlier release's Imprint.app.
        self.assertIn('BundleIsRelocatable bool false', build)
        self.assertIn('--component-plist "$COMPONENT_PLIST"', build)
        self.assertTrue((MACOS / 'Uninstall Istaryo.command').is_file())
        self.assertFalse((MACOS / 'Uninstall Imprint.command').exists())


class WindowsInstallerTests(unittest.TestCase):
    def setUp(self):
        self.script = INNO.read_text()

    def setting(self, name: str) -> str:
        match = re.search(rf'^{name}=(.*)$', self.script, re.MULTILINE)
        self.assertIsNotNone(match, name)
        return match.group(1).strip()

    def test_an_update_replaces_the_installation_in_place_under_the_new_name(self):
        self.assertIn('#define AppName        "Istaryo"', self.script)
        self.assertIn('#define LegacyAppName  "Imprint"', self.script)
        # The same AppId and folder: Inno updates in place, and the WSL bridge keeps its paths.
        self.assertEqual(self.setting('AppId'), '{{8B6DFB4E-2C6B-4F1B-9E9D-6D6D2A7A2B71}')
        self.assertEqual(self.setting('DefaultDirName'), r'{localappdata}\Programs\{#LegacyAppName}')
        self.assertEqual(self.setting('DefaultGroupName'), '{#AppName}')
        self.assertEqual(self.setting('UsePreviousGroup'), 'no')
        self.assertEqual(self.setting('UninstallDisplayName'), '{#AppName} {#ImprintVersion}')

    def test_an_update_removes_only_the_old_shortcuts_that_start_this_installation(self):
        removal = self.script[self.script.index('procedure RemoveLegacyShortcuts();'):]
        removal = removal[:removal.index('end;') + 4]
        for shortcut in (r"Group + '\{#LegacyAppName}.lnk'", r"Group + '\Repair {#LegacyAppName}.lnk'",
                         r"Group + '\Uninstall {#LegacyAppName}.lnk'", r"'{userdesktop}\{#LegacyAppName}.lnk'"):
            self.assertIn(shortcut, removal)
        self.assertIn('RemoveDir(Group)', removal)
        check = self.script[self.script.index('function ShortcutOpensThisInstall'):self.script.index('procedure RemoveLegacyShortcut(')]
        self.assertIn("ExpandConstant('{app}')", check)
        self.assertIn('Link.TargetPath', check)
        self.assertIn('Link.Arguments', check)
        self.assertRegex(self.script, r"if CurStep = ssPostInstall then\s+RemoveLegacyShortcuts\(\);")


if __name__ == '__main__':
    unittest.main()
