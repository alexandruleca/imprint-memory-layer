#!/usr/bin/env python3
"""Fail packaging on missing runtime files, wrong native architecture, an unsigned
macOS desktop bundle, a desktop app without its microphone usage text or dev state."""
from __future__ import annotations

import hashlib
import os
import plistlib
import struct
import sys
from pathlib import Path


def architectures(path: Path) -> set[str]:
    with path.open('rb') as stream:
        header = stream.read(4096)
    if header[:4] == b'\x7fELF':
        machine = struct.unpack_from('<H' if header[5] == 1 else '>H', header, 18)[0]
        return { {62: 'amd64', 183: 'arm64'}.get(machine, 'unknown') }
    if header[:2] == b'MZ':
        offset = struct.unpack_from('<I', header, 60)[0]
        with path.open('rb') as stream:
            stream.seek(offset)
            pe = stream.read(6)
        if pe[:4] != b'PE\0\0':
            raise ValueError(f'Invalid PE header: {path}')
        return { {0x8664: 'amd64', 0xAA64: 'arm64'}.get(struct.unpack_from('<H', pe, 4)[0], 'unknown') }
    cpu = {0x01000007: 'amd64', 0x0100000C: 'arm64'}
    if header[:4] in (b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf'):
        endian = '<' if header[0] == 0xcf else '>'
        return {cpu.get(struct.unpack_from(endian + 'I', header, 4)[0], 'unknown')}
    if header[:4] in (b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf'):
        count = struct.unpack_from('>I', header, 4)[0]
        stride = 32 if header[3] == 0xbf else 20
        return {cpu.get(struct.unpack_from('>I', header, 8 + i * stride)[0], 'unknown') for i in range(count)}
    raise ValueError(f'Unrecognized executable: {path}')


_MACHO_CPU = {0x01000007: 'amd64', 0x0100000C: 'arm64'}
# CodeDirectory hash types: SHA-1, SHA-256, SHA-256 truncated to 20 bytes, SHA-384.
_CD_DIGESTS = {1: ('sha1', 20), 2: ('sha256', 32), 3: ('sha256', 20), 4: ('sha384', 48)}
DESKTOP_APP_ID = 'com.alexandruleca.imprint.desktop'
DESKTOP_APP_NAME = 'Istaryo'
_INFO_SLOT, _RESOURCES_SLOT = 1, 3


def code_directories(path: Path) -> dict[str, list[tuple[str, int, dict[int, bytes]]]]:
    """Map each Mach-O architecture to its CodeDirectories, as (identifier, hash
    type, special-slot hashes); an unsigned slice maps to an empty list."""
    data = path.read_bytes()
    slices = []
    if data[:4] in (b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf'):
        wide = data[3] == 0xbf
        for i in range(struct.unpack_from('>I', data, 4)[0]):
            if wide:
                cpu, _, offset, size = struct.unpack_from('>IIQQ', data, 8 + i * 32)
            else:
                cpu, _, offset, size = struct.unpack_from('>IIII', data, 8 + i * 20)
            slices.append((_MACHO_CPU.get(cpu, hex(cpu)), data[offset:offset + size]))
    elif data[:4] == b'\xcf\xfa\xed\xfe':
        slices.append((_MACHO_CPU.get(struct.unpack_from('<I', data, 4)[0], 'unknown'), data))
    else:
        raise ValueError(f'Not a 64-bit Mach-O executable: {path}')
    result = {}
    for arch, image in slices:
        directories = []
        commands, offset = struct.unpack_from('<I', image, 16)[0], 32
        for _ in range(commands):
            command, size = struct.unpack_from('<II', image, offset)
            if command == 0x1D:  # LC_CODE_SIGNATURE
                start, length = struct.unpack_from('<II', image, offset + 8)
                blob = image[start:start + length]
                for index in range(struct.unpack_from('>I', blob, 8)[0]):
                    slot, at = struct.unpack_from('>II', blob, 12 + index * 8)
                    if slot != 0 and not 0x1000 <= slot < 0x1005:  # primary or alternate CodeDirectory
                        continue
                    hash_offset, ident_offset, specials = struct.unpack_from('>III', blob, at + 16)
                    hash_size, hash_type = blob[at + 36], blob[at + 37]
                    identifier = blob[at + ident_offset:blob.index(b'\0', at + ident_offset)].decode()
                    hashes = {n: blob[at + hash_offset - n * hash_size:at + hash_offset - (n - 1) * hash_size]
                              for n in range(1, specials + 1)}
                    directories.append((identifier, hash_type, hashes))
            offset += size
        result[arch] = directories
    return result


def require_signed_bundle(bundle: Path, arch: str) -> None:
    """A bundle signature seals Info.plist and resources under the bundle's
    identity. macOS privacy consent (TCC) reads the usage descriptions through
    it; a binary with only the linker's ad-hoc signature has neither (ADR 0055)."""
    contents = bundle / 'Contents'
    info_bytes = (contents / 'Info.plist').read_bytes()
    info = plistlib.loads(info_bytes)
    resources = contents / '_CodeSignature' / 'CodeResources'
    if not resources.is_file():
        raise ValueError(f'Unsigned macOS bundle (no sealed resources): {bundle}')
    executable = contents / 'MacOS' / info['CFBundleExecutable']
    signatures = code_directories(executable)
    if arch not in signatures:
        raise ValueError(f'Wrong architecture for darwin/{arch}: {executable}')
    for slice_arch, directories in signatures.items():
        if not directories:
            raise ValueError(f'Unsigned {slice_arch} code in macOS bundle: {executable}')
        for identifier, hash_type, hashes in directories:
            if identifier != info['CFBundleIdentifier']:
                raise ValueError(f'{executable} is signed as {identifier!r}, not as its bundle {info["CFBundleIdentifier"]!r}')
            algorithm, size = _CD_DIGESTS.get(hash_type, (None, 0))
            if algorithm is None:
                raise ValueError(f'Unknown code signature hash type {hash_type}: {executable}')
            for slot, sealed in ((_INFO_SLOT, info_bytes), (_RESOURCES_SLOT, resources.read_bytes())):
                if hashes.get(slot) != hashlib.new(algorithm, sealed).digest()[:size]:
                    name = 'Info.plist' if slot == _INFO_SLOT else 'CodeResources'
                    raise ValueError(f'{slice_arch} signature of {executable} does not seal its {name}')


def require_desktop_app_names(info: dict, app: Path) -> None:
    """The desktop app shows the name Istaryo and keeps the identifier its
    privacy grants and settings belong to (ADRs 0179, 0430, 0434)."""
    if info.get('CFBundleIdentifier') != DESKTOP_APP_ID:
        raise ValueError(f'macOS desktop app is {info.get("CFBundleIdentifier")!r}, not {DESKTOP_APP_ID}: {app}')
    for key in ('CFBundleName', 'CFBundleDisplayName'):
        if info.get(key) != DESKTOP_APP_NAME:
            raise ValueError(f'macOS desktop app {key} is {info.get(key)!r}, not {DESKTOP_APP_NAME}: {app}')


def require_alias_command(root: Path, os_name: str) -> None:
    """bin/istaryo is the command, and bin/imprint its permanent alias, under
    which older releases find and update the binary (ADR 0433): a relative
    link to imprint on Linux and macOS, a byte-identical copy on Windows."""
    if os_name == 'windows':
        alias, binary = root / 'bin/istaryo.exe', root / 'bin/imprint.exe'
        if alias.is_symlink() or not alias.is_file():
            raise ValueError(f'Missing istaryo command: {alias} must be a copy of {binary.name}')
        if hashlib.sha256(alias.read_bytes()).digest() != hashlib.sha256(binary.read_bytes()).digest():
            raise ValueError(f'{alias} is not a copy of {binary.name}')
        return
    alias = root / 'bin/istaryo'
    if not alias.is_symlink() or os.readlink(alias) != 'imprint':
        raise ValueError(f'Missing istaryo command: {alias} must be a relative link to imprint')


def validate(root: Path, platform: str, *, require_voice: bool = False) -> None:
    os_name, arch = platform.split('/')
    ext = '.exe' if os_name == 'windows' else ''
    targets = {'linux/amd64': 'linux-x64', 'windows/amd64': 'windows-x64'}
    engine = root / 'imprint' / 'voice-engine'
    if engine.exists() or (require_voice and platform in targets):
        if platform not in targets:
            raise ValueError('Speech engine is not supported for this target')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from imprint.voice_runtime import verify_engine
        binary = verify_engine(engine, targets[platform])
        if architectures(binary) != {arch}:
            raise ValueError('Speech engine architecture does not match release')
        if not (engine / 'NOTICE.md').is_file():
            raise ValueError('Speech engine notices are missing')
        if os_name != 'windows' and not os.access(binary, os.X_OK):
            raise ValueError('Speech engine is not executable')
        if os_name == 'linux' and not all((engine / 'licenses/gcc' / name).is_file() for name in ('COPYING3', 'COPYING.RUNTIME')):
            raise ValueError('GCC runtime notices are missing')
        if list(engine.rglob('*.gguf')):
            raise ValueError('Voice model weights must not be bundled in releases')
    for rel in ('imprint/__main__.py', 'imprint/desktop_server.py', 'imprint/wsl_bridge.py', 'imprint/wsl_paths.py', 'requirements/base.txt', 'requirements/base.lock.txt', 'requirements/cpu.txt', 'requirements/cpu.lock.txt',
                'requirements/llm.txt', 'requirements/llm.lock.txt',
                'requirements/llm-gpu.txt', 'requirements/llm-gpu.lock.txt',
                'requirements/mlx.txt', 'requirements/mlx.lock.txt',
                'imprint/mlx_runtime.py', 'imprint/voice_mlx.py', 'imprint/embedding_migration.py',
                'requirements/kreuzberg.txt', 'requirements/kreuzberg.lock.txt',
                'requirements/onnx-cuda.txt', 'requirements/onnx-cuda.lock.txt',
                'requirements/onnx-directml.txt', 'requirements/onnx-directml.lock.txt',
                'requirements/onnx-rocm.txt', 'requirements/onnx-rocm.lock.txt', 'requirements/onnx-rocm.json',
                'requirements/runtime-manifest.json', 'LICENSE', 'licenses/uv/LICENSE-APACHE',
                'licenses/uv/LICENSE-MIT', 'imprint/ui/out/index.html'):
        path = root / rel
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f'Missing/empty runtime file: {path}')
    if not any((root / 'imprint/ui/out/_next').rglob('*.js')):
        raise ValueError('Dashboard JavaScript is missing')
    for rel in ('bin/imprint' + ext, 'bin/uv' + ext):
        path = root / rel
        if arch not in architectures(path):
            raise ValueError(f'Wrong architecture for {platform}: {path}')
        if os_name != 'windows' and not os.access(path, os.X_OK):
            raise ValueError(f'Not executable: {path}')
    require_alias_command(root, os_name)
    if os_name == 'linux' and (root / 'bin/imprint-ui').exists():
        if architectures(root / 'bin/imprint-ui') != {arch}:
            raise ValueError('Electron AppImage architecture does not match release')
    app = root / 'bin/imprint-ui.app'
    if os_name == 'darwin' and app.exists():
        for bundle in (app, *sorted((app / 'Contents/Frameworks').glob('*.app'))):
            require_signed_bundle(bundle, arch)
        # The app asks macOS for the microphone itself (ADR 0069); without this
        # text, privacy consent terminates it instead of asking (ADR 0055).
        info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
        # Without the system audio text, macOS 14.2+ hands a meeting recording an
        # ended track instead of asking (ADR 0131).
        for key, what in (('NSMicrophoneUsageDescription', 'microphone'), ('NSAudioCaptureUsageDescription', 'system audio')):
            purpose = info.get(key)
            if not isinstance(purpose, str) or not purpose.strip():
                raise ValueError(f'macOS desktop app has no {what} usage description: {app}')
        require_desktop_app_names(info, app)
    forbidden = {'.git', '.venv', 'node_modules', '.next', '__pycache__', '.uv-cache'}
    for directory, dirs, files in os.walk(root):
        bad = forbidden.intersection(dirs)
        if bad:
            raise ValueError(f'Development state in archive: {Path(directory) / sorted(bad)[0]}')
        if any(name == '.env' or name.startswith('.env.') for name in files):
            raise ValueError(f'Environment file in archive: {directory}')
    for name in ('data', 'python', '.first-run.done', '.setup-result', '.wsl-integrations.txt', 'first-run.log', 'uninstall-cleanup.log'):
        if (root / name).exists():
            raise ValueError(f'User state in archive: {name}')
    if any(root.glob('.wsl-integrations.txt*')) or any(root.glob('.wsl-registrations.json*')):
        raise ValueError('User state in archive: WSL selections or their backups')


if __name__ == '__main__':
    try:
        validate(Path(sys.argv[1]), sys.argv[2], require_voice=os.environ.get('REQUIRE_VOICE_ENGINE') == '1')
    except (ValueError, OSError, IndexError, struct.error) as exc:
        sys.exit(f'Release validation failed: {exc}')
    print(f'[+] Validated {sys.argv[2]} runtime tree')
