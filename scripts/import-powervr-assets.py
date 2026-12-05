#!/usr/bin/env python3
"""Import or verify pinned, local-only PowerVR runtime assets."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tempfile
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'package/orangepi-powervr/manifest.json'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def relative(name):
    path = PurePosixPath(name)
    require(bool(path.parts) and not path.is_absolute() and '..' not in path.parts and str(path) == name,
            f'Unsafe asset path: {name}')
    return path


def verify_bytes(data, size, digest, name):
    require(len(data) == size, f'Size mismatch: {name}')
    require(hashlib.sha256(data).hexdigest() == digest, f'SHA256 mismatch: {name}')


def metadata(manifest):
    return {
        'SHA256SUMS': ''.join(f"{item['sha256']}  {item['path']}\n"
                             for item in manifest['files'] if item['type'] == 'file'),
        'PROVENANCE.json': json.dumps({
            'manifest_sha256': hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
            'source': manifest['source'], 'ddk_version': manifest['ddk_version'],
            'gpu_bvnc': manifest['gpu_bvnc'], 'redistribution': manifest['redistribution'],
        }, indent=2) + '\n',
    }


def check(destination, manifest):
    require(destination.is_dir() and not destination.is_symlink(), 'Expected a real asset directory')
    expected = set()
    for item in manifest['files']:
        name = item['path']
        relative(name)
        require(name not in expected, f'Duplicate destination: {name}')
        expected.add(name)
        path = destination / name
        if item['type'] == 'symlink':
            require(path.is_symlink() and str(path.readlink()) == item['link'], f'Link mismatch: {name}')
            require(path.resolve(strict=True).is_relative_to(destination.resolve()), f'Link escapes assets: {name}')
        else:
            require(path.is_file() and not path.is_symlink(), f'Expected regular file: {name}')
            data = path.read_bytes()
            verify_bytes(data, item['size'], item['sha256'], name)
            require(path.stat().st_mode & 0o777 == int(item['mode'], 8), f'Mode mismatch: {name}')
            if item.get('elf') == 'aarch64':
                require(data[:6] == b'\x7fELF\x02\x01' and int.from_bytes(data[18:20], 'little') == 183,
                        f'Expected AArch64 ELF: {name}')
    actual = {str(p.relative_to(destination)) for base in ['rootfs', 'staging']
              for p in (destination / base).rglob('*') if p.is_file() or p.is_symlink()}
    require(actual == expected, f'Unexpected/missing payload paths: {sorted(actual ^ expected)}')
    for name, content in metadata(manifest).items():
        path = destination / name
        require(path.is_file() and not path.is_symlink() and path.read_text() == content,
                f'Metadata mismatch: {name}')


def data_tar(data):
    require(data.startswith(b'!<arch>\n'), 'Expected Debian ar archive')
    offset = 8
    while offset + 60 <= len(data):
        header = data[offset:offset + 60]
        name = header[:16].decode('ascii').strip().rstrip('/')
        size = int(header[48:58])
        offset += 60
        require(offset + size <= len(data), 'Truncated ar member')
        if name.startswith('data.tar.'):
            return tarfile.open(fileobj=io.BytesIO(data[offset:offset + size]), mode='r:*')
        offset += size + size % 2
    raise ValueError('No data archive in Debian package')


def import_assets(destination, manifest, deb):
    if destination.exists() or destination.is_symlink():
        check(destination, manifest)
        return
    source = manifest['source']
    if deb:
        require(deb.stat().st_size == source['size'], 'Size mismatch: vendor.deb')
        data = deb.read_bytes()
    else:
        with urllib.request.urlopen(source['url'], timeout=60) as response:
            data = response.read(source['size'] + 1)
    verify_bytes(data, source['size'], source['sha256'], 'vendor.deb')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with data_tar(data) as archive, tempfile.TemporaryDirectory(prefix='.powervr-import-', dir=destination.parent) as temp:
        members = {m.name.removeprefix('./'): m for m in archive.getmembers()}
        prepared = Path(temp) / 'assets'
        prepared.mkdir()
        for item in manifest['files']:
            path = prepared / relative(item['path'])
            path.parent.mkdir(parents=True, exist_ok=True)
            if item['type'] == 'symlink':
                if 'source' in item:
                    member = members[item['source']]
                    require(member.issym() and member.linkname == item['link'], f"Archive link mismatch: {item['source']}")
                path.symlink_to(item['link'])
                continue
            if 'source' in item:
                content = archive.extractfile(members[item['source']]).read()
                verify_bytes(content, item['source_size'], item['source_sha256'], item['source'])
                if item.get('transform') == 'prefix-usr':
                    content = content.replace(b'prefix=/usr/local\n', b'prefix=/usr\n')
            elif 'input' in item:
                content = (MANIFEST.parent / relative(item['input'])).read_bytes()
            else:
                content = item['content'].encode()
            verify_bytes(content, item['size'], item['sha256'], item['path'])
            path.write_bytes(content)
            path.chmod(int(item['mode'], 8))
        for name, content in metadata(manifest).items():
            (prepared / name).write_text(content)
        check(prepared, manifest)
        require(not destination.exists(), 'Destination appeared during import')
        prepared.rename(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, default=ROOT / '.local-powervr-assets')
    parser.add_argument('--deb', type=Path, help='Use an existing pinned archive instead of downloading')
    parser.add_argument('--check', action='store_true', help='Verify local assets without downloads or writes')
    args = parser.parse_args()
    try:
        manifest = json.loads(MANIFEST.read_text())
        require(manifest['schema_version'] == 1, 'Unsupported manifest version')
        if args.check:
            check(args.destination, manifest)
        else:
            import_assets(args.destination, manifest, args.deb)
        print(f"Verified {len(manifest['files'])} pinned PowerVR paths at {args.destination}")
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        parser.exit(1, f'PowerVR asset import failed: {error}\n')


if __name__ == '__main__':
    main()
