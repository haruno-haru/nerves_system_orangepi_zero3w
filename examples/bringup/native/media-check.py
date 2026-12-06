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
CODECS = {
    'h264': {'extension': 'h264', 'decoder': 'h264', 'frames': FRAMES, 'range': 'limited'},
    'hevc': {'extension': 'hevc', 'decoder': 'hevc', 'frames': FRAMES, 'range': 'limited'},
    'jpeg': {'extension': 'jpeg', 'decoder': 'mjpeg', 'frames': 1, 'range': 'full'},
    'vp8': {'extension': 'ivf', 'decoder': 'vp8', 'frames': FRAMES, 'range': 'limited'},
    'vp9': {'extension': 'ivf', 'decoder': 'vp9', 'frames': FRAMES, 'range': 'limited'},
}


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
    command = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-threads', '1',
               '-filter_threads', '1', '-filter_complex_threads', '1', *map(str, args)]
    run(command)
    return command


def fixture(destination, codec='h264'):
    settings = CODECS[codec]
    frames = settings['frames']
    input_name = 'decode-input.' + settings['extension']
    require(not destination.exists(), 'Fixture destination must not exist')
    destination.mkdir(parents=True)
    raw = bytearray()
    for frame in range(frames):
        for y in range(HEIGHT):
            for x in range(WIDTH):
                inside = 32 + frame * 4 <= x < 96 + frame * 4 and 64 <= y < 160
                raw.append(210 if inside else 16 + (x // 2 + y // 2 + frame * 3) % 220)
        for y in range(HEIGHT // 2):
            for x in range(WIDTH // 2):
                raw.extend((64 + (x // 2 + frame) % 128, 64 + (y // 2 + frame * 2) % 128))
    (destination / 'encode-input.nv12').write_bytes(raw)
    options = {
        'h264': ['-c:v', 'libx264', '-threads', '1', '-profile:v', 'baseline', '-level:v', '3.0',
                 '-pix_fmt', 'yuv420p', '-bf', '0', '-g', frames, '-crf', '18', '-x264-params',
                 'threads=1:lookahead_threads=1:sync-lookahead=0:scenecut=0', '-f', 'h264'],
        'hevc': ['-c:v', 'libx265', '-threads', '1', '-profile:v', 'main', '-pix_fmt', 'yuv420p',
                 '-crf', '18', '-x265-params',
                 'pools=none:frame-threads=1:wpp=0:bframes=0:rc-lookahead=0:scenecut=0:keyint=24:repeat-headers=1',
                 '-f', 'hevc'],
        'jpeg': ['-vf', 'scale=in_range=full:out_range=full', '-c:v', 'mjpeg', '-threads', '1',
                 '-pix_fmt', 'yuvj420p', '-q:v', '2', '-f', 'mjpeg'],
        'vp8': ['-c:v', 'libvpx', '-threads', '1', '-pix_fmt', 'yuv420p', '-b:v', '2M',
                '-deadline', 'good', '-cpu-used', '2', '-lag-in-frames', '0',
                '-auto-alt-ref', '0', '-g', frames, '-f', 'ivf'],
        'vp9': ['-c:v', 'libvpx-vp9', '-threads', '1', '-pix_fmt', 'yuv420p', '-profile:v', '0',
                '-b:v', '2M', '-deadline', 'good', '-cpu-used', '2', '-lag-in-frames', '0',
                '-auto-alt-ref', '0', '-row-mt', '0', '-tile-columns', '0', '-tile-rows', '0',
                '-g', frames, '-f', 'ivf'],
    }[codec]
    commands = [ffmpeg('-f', 'rawvideo', '-pix_fmt', 'nv12', '-video_size', f'{WIDTH}x{HEIGHT}',
                      '-color_range', 'pc' if codec == 'jpeg' else 'tv',
                      '-framerate', FPS, '-i', destination / 'encode-input.nv12',
                      '-frames:v', frames, '-an', *options, destination / input_name)]
    bitstream = destination / input_name
    if codec == 'h264':
        # Retain the accepted H.264 fixture's explicit final-NAL delimiters.
        bitstream.write_bytes(bitstream.read_bytes() + H264_TRAILER)
    pixel_format = 'yuvj420p' if codec == 'jpeg' else 'yuv420p'
    commands.append(ffmpeg('-hwaccel', 'none', '-c:v', settings['decoder'], '-i', bitstream,
                           '-an', '-pix_fmt', pixel_format, '-f', 'rawvideo', destination / 'decode-reference.yuv420p'))
    require((destination / 'decode-reference.yuv420p').stat().st_size == FRAME_BYTES * frames,
            'Software decode did not produce the expected frame count')
    probe = None
    if codec in ['vp8', 'vp9']:
        probe = json.loads(run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v:0',
                               '-show_entries', 'stream=codec_name,width,height,pix_fmt,profile,nb_read_frames',
                               '-of', 'json', str(bitstream)]))['streams']
        require(len(probe) == 1 and probe[0]['codec_name'] == codec and
                (probe[0]['width'], probe[0]['height'], probe[0]['pix_fmt'], int(probe[0]['nb_read_frames'])) ==
                (WIDTH, HEIGHT, 'yuv420p', frames), 'Unexpected IVF codec or picture contract')
        if codec == 'vp9':
            require(probe[0]['profile'] == 'Profile 0', 'Expected VP9 Profile 0')
    manifest = {'schema_version': 2, 'codec': codec, 'sample_range': settings['range'],
                'width': WIDTH, 'height': HEIGHT, 'frames': frames, 'fps': FPS,
                'input_format': 'nv12', 'decode_output_format': 'yuv420p',
                'generator_sha256': digest(Path(__file__).read_bytes()),
                'h264_trailer_hex': H264_TRAILER.hex() if codec == 'h264' else None,
                'ffmpeg': run(['ffmpeg', '-version']).decode().splitlines()[0],
                'commands': commands, 'files': {}}
    if probe is not None:
        manifest['software_probe'] = probe[0]
        manifest['qualification_scope'] = 'decode only; visible frames with no alternate reference frames'
    for name in ['encode-input.nv12', input_name, 'decode-reference.yuv420p']:
        data = read(destination / name)
        manifest['files'][name] = {'size': len(data), 'sha256': digest(data)}
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return {'status': 'pass', 'fixture': str(destination), 'manifest': manifest}


def verify_fixture(directory, codec='h264'):
    settings = CODECS[codec]
    manifest = json.loads(read(directory / 'manifest.json'))
    require(manifest.get('codec', 'h264') == codec, 'Fixture codec differs from requested check')
    require(manifest.get('sample_range', 'limited') == settings['range'], 'Unexpected fixture sample range')
    require((manifest['width'], manifest['height'], manifest['frames'], manifest['fps']) ==
            (WIDTH, HEIGHT, settings['frames'], FPS), 'Unexpected fixture dimensions or frame count')
    for name in ['encode-input.nv12', 'decode-input.' + settings['extension'], 'decode-reference.yuv420p']:
        data = read(directory / name)
        expected = manifest['files'][name]
        require(len(data) == expected['size'] and digest(data) == expected['sha256'],
                f'Fixture hash mismatch: {name}')
    return manifest


def decode(directory, actual, codec='h264'):
    manifest = verify_fixture(directory, codec)
    reference, output = read(directory / 'decode-reference.yuv420p'), read(actual)
    require(len(output) == len(reference), f'Decoded byte count {len(output)} != {len(reference)}')
    count = sum(a != b for a, b in zip(reference, output))
    first = next((i for i, (a, b) in enumerate(zip(reference, output)) if a != b), None)
    max_error = max(abs(a - b) for a, b in zip(reference, output))
    psnr = quality(reference, output, planar=True)
    passed = count == 0
    if codec == 'jpeg':
        passed = max_error <= 2 and all(psnr[k] is None or psnr[k] >= 48 for k in ['y', 'u', 'v'])
        passed = passed and (psnr['all'] is None or psnr['all'] >= 50)
    return {'status': 'pass' if passed else 'fail', 'test': 'decode_output', 'codec': codec,
            'frames': manifest['frames'], 'bytes': len(output), 'byte_exact': count == 0,
            'mismatched_bytes': count, 'first_mismatch': first,
            'max_sample_error': max_error, 'psnr_db': psnr,
            'acceptance': ({'max_sample_error': 2, 'each_plane_psnr_db': 48, 'overall_psnr_db': 50}
                           if codec == 'jpeg' else {'byte_exact': True}),
            'sample_range': CODECS[codec]['range'],
            'reference_sha256': digest(reference), 'output_sha256': digest(output)}


def quality(reference, output, planar=False):
    require(len(reference) == len(output) and len(reference) > 0, 'Invalid quality sample counts')
    sums = [0, 0, 0]
    counts = [0, 0, 0]
    y_bytes = WIDTH * HEIGHT
    for index, (a, b) in enumerate(zip(reference, output)):
        offset = index % FRAME_BYTES
        plane = 0 if offset < y_bytes else 1 + ((offset - y_bytes) // (y_bytes // 4) if planar
                                               else (offset - y_bytes) % 2)
        sums[plane] += (a - b) ** 2
        counts[plane] += 1
    def psnr(error, count):
        return None if error == 0 else round(10 * math.log10(255 ** 2 * count / error), 4)
    values = dict(zip(['y', 'u', 'v'], [psnr(s, c) for s, c in zip(sums, counts)]))
    values['all'] = psnr(sum(sums), sum(counts))
    return values


def encode(directory, actual, codec='h264'):
    require(codec in ['h264', 'hevc', 'jpeg'], 'This runtime has no qualified VP8/VP9 encoder path')
    manifest = verify_fixture(directory, codec)
    settings = CODECS[codec]
    encoded = read(actual)
    require(len(encoded) > 0, 'Empty encoded bitstream')
    probe = json.loads(run(['ffprobe', '-v', 'error', '-f', settings['decoder'],
                           '-count_frames', '-select_streams', 'v:0',
                           '-show_entries', 'stream=codec_name,width,height,pix_fmt,nb_read_frames',
                           '-of', 'json', str(actual)]))
    require(len(probe['streams']) == 1, 'Expected one video stream')
    stream = probe['streams'][0]
    require(stream['codec_name'] == settings['decoder'], f'Output is not {codec}')
    require((stream.get('width'), stream.get('height'), int(stream.get('nb_read_frames', '0'))) ==
            (WIDTH, HEIGHT, manifest['frames']),
            f'Unexpected encoded dimensions/frame count: {stream}')
    with tempfile.TemporaryDirectory(prefix='cedar-encode-check-') as temp:
        decoded = Path(temp) / 'decoded.nv12'
        filters = ['-vf', 'scale=in_range=full:out_range=full'] if codec == 'jpeg' else []
        ffmpeg('-xerror', '-err_detect', 'explode', '-hwaccel', 'none',
               '-f', settings['decoder'], '-c:v', settings['decoder'], '-i', actual,
               '-an', *filters, '-pix_fmt', 'nv12',
               '-f', 'rawvideo', decoded)
        output = read(decoded)
    reference = read(directory / 'encode-input.nv12')
    require(len(reference) == len(output), 'Encoded stream software decode has incorrect byte count')
    psnr = quality(reference, output)
    passed = all(psnr[k] is None or psnr[k] >= 32 for k in ['y', 'u', 'v'])
    passed = passed and (psnr['all'] is None or psnr['all'] >= 35)
    return {'status': 'pass' if passed else 'fail', 'test': 'encode_output', 'codec': codec,
            'sample_range': settings['range'], 'stream': stream,
            'encoded_bytes': len(encoded), 'encoded_sha256': digest(encoded), 'psnr_db': psnr,
            'threshold_db': {'each_plane': 32, 'all': 35}, 'null_psnr_means': 'identical samples'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path)
    sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('fixture')
    create.add_argument('directory', type=Path)
    create.add_argument('--codec', choices=CODECS, default='h264')
    for name in ['decode', 'encode']:
        check = sub.add_parser(name)
        check.add_argument('directory', type=Path)
        check.add_argument('actual', type=Path)
        check.add_argument('--codec', choices=CODECS, default='h264')
    args = parser.parse_args()
    try:
        result = (fixture(args.directory, args.codec) if args.command == 'fixture'
                  else globals()[args.command](args.directory, args.actual, args.codec))
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        result = {'status': 'fail', 'error': str(error)}
    text = json.dumps(result, indent=2) + '\n'
    if args.report:
        args.report.write_text(text)
    print(text, end='')
    raise SystemExit(0 if result['status'] == 'pass' else 1)


if __name__ == '__main__':
    main()
