#!/usr/bin/env python3
"""Decode and check a delivered film against explicit output requirements."""
import argparse
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('film', type=Path)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--height', type=int, required=True)
    parser.add_argument('--fps', type=Fraction, required=True)
    parser.add_argument('--seconds', type=float, required=True)
    parser.add_argument('--ffprobe', default='ffprobe')
    args = parser.parse_args()
    if min(args.width, args.height, args.fps) <= 0 or not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error('Dimensions, frame rate and duration must be finite and positive')
    target_count = args.seconds * float(args.fps)
    if abs(target_count - round(target_count)) > 1e-6:
        parser.error('Duration times frame rate must be an integer frame count')
    errors = []
    try:
        probe = subprocess.run([args.ffprobe, '-v', 'error', '-count_frames', '-show_streams',
            '-show_format', '-of', 'json', str(args.film)], capture_output=True, text=True, check=True)
        if probe.stderr.strip():
            raise ValueError('Decoder reported errors: ' + probe.stderr.strip())
        data = json.loads(probe.stdout)
        video = [s for s in data['streams'] if s['codec_type'] == 'video']
        audio = [s for s in data['streams'] if s['codec_type'] == 'audio']
        if len(video) != 1 or len(audio) != 1:
            raise ValueError('Expected exactly one video and one audio stream')
        v, a = video[0], audio[0]
        measured = {'width': v['width'], 'height': v['height'], 'fps': v['avg_frame_rate'],
            'nominal_fps': v['r_frame_rate'], 'decoded_frames': int(v['nb_read_frames']),
            'video_seconds': float(v['duration']), 'audio_seconds': float(a['duration']),
            'container_seconds': float(data['format']['duration'])}
        if (v['width'], v['height']) != (args.width, args.height):
            errors.append('Output dimensions differ from requirements')
        if Fraction(v['avg_frame_rate']) != args.fps or Fraction(v['r_frame_rate']) != args.fps:
            errors.append('Frame rate differs from requirements')
        if measured['decoded_frames'] != round(target_count):
            errors.append('Decoded frame count differs from requirements')
        tolerance = 1 / float(args.fps)
        for key in ('video_seconds', 'audio_seconds', 'container_seconds'):
            if abs(measured[key] - args.seconds) > tolerance + 1e-6:
                errors.append(f'{key} differs by more than one output frame')
        with args.film.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        report = {'passed': not errors, 'film': str(args.film.resolve()), 'sha256': digest,
            'expected': {'width': args.width, 'height': args.height, 'fps': str(args.fps),
                'seconds': args.seconds, 'frames': round(target_count)},
            'measured': measured, 'errors': errors,
            'scope': 'Checks decoded media properties; native animation sampling needs render receipts.'}
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError) as error:
        report = {'passed': False, 'errors': [str(error)]}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['passed'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
