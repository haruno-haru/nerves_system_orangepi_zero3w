#!/usr/bin/env python3
"""Generate Cedar fixtures and validate device results with software FFmpeg."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import tempfile

WIDTH, HEIGHT, FRAMES, FPS = 320, 256, 24, 30
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2
MAX_BYTES = 16 * 1024 * 1024
H264_TRAILER = bytes.fromhex("000000010a80000000010b80")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    require(path.is_file() and path.stat().st_size <= MAX_BYTES, f'Invalid or oversized input: {path}')
    return path.read_bytes()


def run(command):
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
    require(result.returncode == 0, f'{command[0]} failed: {result.stderr.decode(errors="replace")[-3000:]}')
    return result.stdout


def ffmpeg(*args):
    command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-threads', '1', *map(str, args)]
    run(command)
    return command


def fixture(destination):
    require(not destination.exists(), 'Fixture destination must not exist')
    destination.mkdir(parents=True)
    raw = bytearray()
    for frame in range(FRAMES):
        for y in range(HEIGHT):
            for x in range(WIDTH):
                inside = 32 + frame * 4 <= x < 96 + frame * 4 and 64 <= y < 160
                raw.append(210 if inside else 16 + (x // 2 + y // 2 + frame * 3) % 220)
        for y in range(HEIGHT // 2):
            for x in range(WIDTH // 2):
                raw.extend((64 + (x // 2 + frame) % 128, 64 + (y // 2 + frame * 2) % 128))
    (destination / 'encode-input.nv12').write_bytes(raw)
    commands = [ffmpeg('-f', 'rawvideo', '-pix_fmt', 'nv12', '-video_size', f'{WIDTH}x{HEIGHT}',
                      '-framerate', FPS, '-i', destination / 'encode-input.nv12',
                      '-frames:v', FRAMES, '-an', '-c:v', 'libx264', '-threads', '1',
                      '-profile:v', 'baseline', '-level:v', '3.0', '-pix_fmt', 'yuv420p',
                      '-bf', '0', '-g', FRAMES, '-crf', '18', '-x264-params',
                      'threads=1:lookahead_threads=1:sync-lookahead=0:scenecut=0',
                      '-f', 'h264', destination / 'decode-input.h264')]
    bitstream = destination / 'decode-input.h264'
    # The pinned demo requires a following start code to emit its final buffered NAL.
    bitstream.write_bytes(bitstream.read_bytes() + H264_TRAILER)
    commands.append(ffmpeg('-hwaccel', 'none', '-c:v', 'h264', '-i', destination / 'decode-input.h264',
                           '-an', '-pix_fmt', 'yuv420p', '-f', 'rawvideo', destination / 'decode-reference.yuv420p'))
    require((destination / 'decode-reference.yuv420p').stat().st_size == FRAME_BYTES * FRAMES,
            'Software decode did not produce the expected frame count')
    manifest = {'schema_version': 1, 'width': WIDTH, 'height': HEIGHT, 'frames': FRAMES, 'fps': FPS,
                'input_format': 'nv12', 'decode_output_format': 'yuv420p',
                'generator_sha256': digest(Path(__file__).read_bytes()),
                'h264_trailer_hex': H264_TRAILER.hex(),
                'ffmpeg': run(['ffmpeg', '-version']).decode().splitlines()[0],
                'commands': commands, 'files': {}}
    for name in ['encode-input.nv12', 'decode-input.h264', 'decode-reference.yuv420p']:
        data = read(destination / name)
        manifest['files'][name] = {'size': len(data), 'sha256': digest(data)}
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return {'status': 'pass', 'fixture': str(destination), 'manifest': manifest}


def verify_fixture(directory):
    manifest = json.loads(read(directory / 'manifest.json'))
    require((manifest['width'], manifest['height'], manifest['frames'], manifest['fps']) ==
            (WIDTH, HEIGHT, FRAMES, FPS), 'Unexpected fixture dimensions or frame count')
    for name in ['encode-input.nv12', 'decode-input.h264', 'decode-reference.yuv420p']:
        data = read(directory / name)
        expected = manifest['files'][name]
        require(len(data) == expected['size'] and digest(data) == expected['sha256'],
                f'Fixture hash mismatch: {name}')
    return manifest


def decode(directory, actual):
    verify_fixture(directory)
    reference, output = read(directory / 'decode-reference.yuv420p'), read(actual)
    require(len(output) == len(reference), f'Decoded byte count {len(output)} != {len(reference)}')
    count = sum(a != b for a, b in zip(reference, output))
    first = next((i for i, (a, b) in enumerate(zip(reference, output)) if a != b), None)
    return {'status': 'pass' if count == 0 else 'fail', 'test': 'decode_output',
            'frames': FRAMES, 'bytes': len(output), 'byte_exact': count == 0,
            'mismatched_bytes': count, 'first_mismatch': first,
            'reference_sha256': digest(reference), 'output_sha256': digest(output)}


def quality(reference, output):
    sums = [0, 0, 0]
    counts = [0, 0, 0]
    y_bytes = WIDTH * HEIGHT
    for index, (a, b) in enumerate(zip(reference, output)):
        offset = index % FRAME_BYTES
        plane = 0 if offset < y_bytes else 1 + ((offset - y_bytes) % 2)
        sums[plane] += (a - b) ** 2
        counts[plane] += 1
    def psnr(error, count):
        return None if error == 0 else round(10 * math.log10(255 ** 2 * count / error), 4)
    values = dict(zip(['y', 'u', 'v'], [psnr(s, c) for s, c in zip(sums, counts)]))
    values['all'] = psnr(sum(sums), sum(counts))
    return values


def encode(directory, actual):
    verify_fixture(directory)
    encoded = read(actual)
    require(len(encoded) > 0, 'Empty encoded bitstream')
    probe = json.loads(run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v:0',
                           '-show_entries', 'stream=codec_name,width,height,pix_fmt,nb_read_frames',
                           '-of', 'json', str(actual)]))
    require(len(probe['streams']) == 1, 'Expected one video stream')
    stream = probe['streams'][0]
    require(stream['codec_name'] == 'h264', 'Output is not H.264')
    require((stream['width'], stream['height'], int(stream['nb_read_frames'])) == (WIDTH, HEIGHT, FRAMES),
            f'Unexpected encoded dimensions/frame count: {stream}')
    with tempfile.TemporaryDirectory(prefix='cedar-encode-check-') as temp:
        decoded = Path(temp) / 'decoded.nv12'
        ffmpeg('-hwaccel', 'none', '-c:v', 'h264', '-i', actual, '-an', '-pix_fmt', 'nv12',
               '-f', 'rawvideo', decoded)
        output = read(decoded)
    reference = read(directory / 'encode-input.nv12')
    require(len(reference) == len(output), 'Encoded stream software decode has incorrect byte count')
    psnr = quality(reference, output)
    passed = all(psnr[k] is None or psnr[k] >= 32 for k in ['y', 'u', 'v'])
    passed = passed and (psnr['all'] is None or psnr['all'] >= 35)
    return {'status': 'pass' if passed else 'fail', 'test': 'encode_output', 'stream': stream,
            'encoded_bytes': len(encoded), 'encoded_sha256': digest(encoded), 'psnr_db': psnr,
            'threshold_db': {'each_plane': 32, 'all': 35}, 'null_psnr_means': 'identical samples'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path)
    sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('fixture')
    create.add_argument('directory', type=Path)
    for name in ['decode', 'encode']:
        check = sub.add_parser(name)
        check.add_argument('directory', type=Path)
        check.add_argument('actual', type=Path)
    args = parser.parse_args()
    try:
        result = fixture(args.directory) if args.command == 'fixture' else globals()[args.command](args.directory, args.actual)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        result = {'status': 'fail', 'error': str(error)}
    text = json.dumps(result, indent=2) + '\n'
    if args.report:
        args.report.write_text(text)
    print(text, end='')
    raise SystemExit(0 if result['status'] == 'pass' else 1)


if __name__ == '__main__':
    main()
