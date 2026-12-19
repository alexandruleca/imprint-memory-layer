#!/usr/bin/env python3
"""The Android app's release version, and the checks on its signed APK.

The android job of a release (``.github/workflows/android-apk.yml``) runs both;
docs/building.md#android-app describes them, and ADRs 0514 and 0515 decide them.

    python scripts/android_release.py version v0.81.0-dev.3
    python scripts/android_release.py check APK --version v0.81.0-dev.3 \\
        --verify apksigner-verify.txt --badging badging.txt --certificate-sha256 FILE

``version`` prints the APK's ``name=`` and ``code=`` lines for ``$GITHUB_OUTPUT``.
``check`` reads what ``apksigner verify --verbose --print-certs`` and ``aapt2 dump
badging`` said about the signed APK and fails unless exactly one certificate, the
one named, signed it with scheme v3 (and v2 where the APK's minimum is below
Android 9), its version is the release's, and it stays within the size budget.
"""
import argparse
import re
import sys
from pathlib import Path

PACKAGE = 'com.istaryo.satellite'
# The spike's release APK was 25.3 MiB (docs/evidence/2026-12-19-android-spike.md).
MAX_BYTES = 40 * 1024 * 1024
# The largest versionCode Google Play accepts.
MAX_CODE = 2_100_000_000
STABLE = 99
MAX_DEV = 98
VERSION = re.compile(r'v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-dev\.([1-9]\d*))?')
SIGNER = re.compile(r'^Signer #\d+ certificate SHA-256 digest: ([0-9a-f]{64})$', re.M)
BADGING = re.compile(r"^package: name='([^']*)' versionCode='(\d+)' versionName='([^']*)'", re.M)
MIN_SDK = re.compile(r"^minSdkVersion:'(\d+)'$", re.M)
# Android 9 (API 28) and later read scheme v3, and apksigner checks an APK for the
# lowest version it installs on: from there it no longer reports v2.
V3_READERS = 28


def version_code(version: str) -> tuple[str, int]:
    """The versionName and versionCode of a release version.

    ``((MAJOR * 1000 + MINOR) * 1000 + PATCH) * 100`` plus N for ``vX.Y.Z-dev.N``
    and 99 for the stable ``vX.Y.Z``, so each dev build sorts below the stable
    release of its version, and that below the next version's dev builds.
    """
    match = VERSION.fullmatch(version)
    if not match:
        raise ValueError(f'{version!r} is not a release version such as v0.81.0 or v0.81.0-dev.3')
    major, minor, patch = (int(part) for part in match.group(1, 2, 3))
    if minor > 999 or patch > 999:
        raise ValueError(f'{version}: the version code holds minor and patch numbers up to 999')
    slot = STABLE if match[4] is None else int(match[4])
    if match[4] is not None and slot > MAX_DEV:
        raise ValueError(f'{version}: the version code holds dev builds 1 to {MAX_DEV}; '
                         'a higher one needs ADR 0514 amended')
    code = ((major * 1000 + minor) * 1000 + patch) * 100 + slot
    if code > MAX_CODE:
        raise ValueError(f'{version}: version code {code} is above Google Play\'s {MAX_CODE:,}')
    return version.removeprefix('v'), code


def fingerprint(text: str) -> str:
    """A certificate's SHA-256 as lowercase hex, from a file holding it in hex,
    with or without colons, after any ``#`` comment lines."""
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
    value = lines[0].replace(':', '').lower() if len(lines) == 1 else ''
    if not re.fullmatch(r'[0-9a-f]{64}', value):
        raise ValueError('expected one SHA-256 fingerprint, 64 hexadecimal digits with or without colons')
    return value


def signature_problems(verify: str, expected: str, min_sdk: int) -> list[str]:
    """What is wrong with the signature ``apksigner verify --verbose --print-certs`` reported,
    for an APK that installs from API level ``min_sdk``."""
    lines = set(verify.splitlines())
    if 'Verifies' not in lines:
        return ['apksigner did not verify the APK']
    schemes = ('v3',) if min_sdk >= V3_READERS else ('v2', 'v3')
    problems = [f'the APK is not signed with scheme {scheme}' for scheme in schemes
                if f'Verified using {scheme} scheme (APK Signature Scheme {scheme}): true' not in lines]
    signers = SIGNER.findall(verify)
    if 'Number of signers: 1' not in lines or len(signers) != 1:
        problems.append(f'the APK has {len(signers)} signer certificates listed, not one')
    elif signers[0] != expected:
        problems.append(f'the APK is signed by certificate {signers[0]}, not the expected {expected}')
    return problems


def badging(text: str) -> tuple[str, int, str]:
    """The package name, versionCode and versionName ``aapt2 dump badging`` reported."""
    match = BADGING.search(text)
    if not match:
        raise ValueError('aapt2 dump badging named no package')
    return match[1], int(match[2]), match[3]


def min_sdk(text: str) -> int:
    """The lowest API level the APK installs on, as ``aapt2 dump badging`` reported it."""
    match = MIN_SDK.search(text)
    if not match:
        raise ValueError('aapt2 dump badging named no minSdkVersion')
    return int(match[1])


def check(apk: Path, version: str, verify: str, badging_text: str, expected: str,
          max_bytes: int = MAX_BYTES) -> list[str]:
    """Every reason the signed APK must not be released; empty when it may."""
    name, code = version_code(version)
    problems = signature_problems(verify, expected, min_sdk(badging_text))
    package, built_code, built_name = badging(badging_text)
    if package != PACKAGE:
        problems.append(f'the APK is the package {package}, not {PACKAGE}')
    if (built_name, built_code) != (name, code):
        problems.append(f'the APK is version {built_name} ({built_code}), not {name} ({code})')
    size = apk.stat().st_size
    if size > max_bytes:
        problems.append(f'the APK is {size:,} bytes, over the {max_bytes:,} byte budget')
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n', 1)[0])
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('version', help='print the name= and code= lines').add_argument('version')
    checking = commands.add_parser('check', help='check the signed APK before it is uploaded')
    checking.add_argument('apk', type=Path)
    checking.add_argument('--version', required=True)
    checking.add_argument('--verify', type=Path, required=True, help='apksigner verify --verbose --print-certs output')
    checking.add_argument('--badging', type=Path, required=True, help='aapt2 dump badging output')
    checking.add_argument('--certificate-sha256', type=Path, required=True,
                          help='file holding the SHA-256 of the certificate that must sign the APK')
    args = parser.parse_args(argv)
    try:
        if args.command == 'version':
            name, code = version_code(args.version)
            print(f'name={name}\ncode={code}')
            return 0
        expected = fingerprint(args.certificate_sha256.read_text(encoding='utf-8'))
        problems = check(args.apk, args.version, args.verify.read_text(encoding='utf-8'),
                         args.badging.read_text(encoding='utf-8'), expected)
    except (OSError, ValueError) as error:
        problems = [str(error)]
    # On standard error, so `version` sends only its answer to $GITHUB_OUTPUT.
    for problem in problems:
        print(f'::error::{problem}', file=sys.stderr)
    if problems:
        return 1
    name, code = version_code(args.version)
    print(f'{args.apk.name}: {name} ({code}), {args.apk.stat().st_size:,} bytes, signed by {expected}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
