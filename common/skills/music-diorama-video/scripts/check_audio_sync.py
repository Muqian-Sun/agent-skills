#!/usr/bin/env python3
"""Measure cue offsets between an audio source and a rendered film."""

import argparse
from array import array
import json
from math import isfinite, sqrt
from pathlib import Path
import subprocess
import sys

RATE = 12000
SAMPLE_STRIDE = 4


def decode(path, seconds, ffmpeg):
    # Resampling to a common timebase with first_pts=0 preserves a leading
    # audio-stream gap in an exported movie. Decode only through the last cue.
    samples = subprocess.run(
        [ffmpeg, "-v", "error", "-xerror", "-i", str(path),
         "-t", str(seconds), "-map", "0:a:0", "-vn", "-ac", "1",
         "-af", f"aresample={RATE}:async=1:first_pts=0",
         "-c:a", "pcm_s16le", "-f", "s16le", "-"],
        check=True, stdout=subprocess.PIPE,
    ).stdout
    pcm = array("h")
    pcm.frombytes(samples)
    if sys.byteorder == "big":
        pcm.byteswap()
    return pcm


def best_match(source, film, anchor, expected, clip_start, half_window, search):
    source_center = round(anchor * RATE)
    film_center = round(expected * RATE)
    before = min(half_window, source_center - clip_start, film_center)
    after = min(half_window, len(source) - source_center, len(film) - film_center)
    if before + after < .08 * RATE:
        return None, None

    reference = source[source_center - before:source_center + after:SAMPLE_STRIDE]
    n = len(reference)
    mean = sum(reference) / n
    centered = [sample - mean for sample in reference]
    variance = sum(sample * sample for sample in centered)
    if variance < 16 * n:
        return None, None

    earliest = max(-search, before - film_center)
    latest = min(search, len(film) - film_center - after)
    best = (-1., 0)
    for offset in range(earliest, latest + 1):
        start = film_center + offset - before
        sample = film[start:start + before + after:SAMPLE_STRIDE]
        total = sum(sample)
        energy = sum(value * value for value in sample) - total * total / n
        if energy < 16 * n:
            continue
        agreement = sum(a * b for a, b in zip(centered, sample)) / sqrt(variance * energy)
        if agreement > best[0]:
            best = agreement, offset

    score, offset = best
    if score < .68 or offset in (-search, search):
        return None, score if score >= 0 else None
    return (film_center + offset) / RATE, min(1., score)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Local audio used in the cut.")
    parser.add_argument("--film", type=Path, required=True, help="Rendered film or final mix.")
    parser.add_argument("--media-in", type=float, default=0., help="Source clip start, in seconds.")
    parser.add_argument("--film-in", type=float, default=0., help="Clip placement in film seconds.")
    parser.add_argument("--anchors", type=float, nargs="+", required=True,
                        help="Recognizable transients, in source-file seconds.")
    parser.add_argument("--visual-frames", type=int, nargs="+",
                        help="Observed visual event frame for each anchor. Frame 1 is film time zero.")
    parser.add_argument("--fps", type=float, default=24., help="Frame rate for visual-frame comparison.")
    parser.add_argument("--search-ms", type=float, default=180., help="Maximum offset to look for in either direction.")
    parser.add_argument("--limit-ms", type=float,
                        help="Optional allowable absolute audio placement error.")
    parser.add_argument("--visual-limit-ms", type=float,
                        help="Optional allowable gap between observed visual frames and matched audio cues.")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    offsets = args.anchors + [args.media_in, args.film_in]
    if any(not isfinite(value) or value < 0 for value in offsets):
        parser.error("All times must be finite and nonnegative.")
    if any(anchor < args.media_in for anchor in args.anchors):
        parser.error("Every anchor must be inside the used source excerpt.")
    if not isfinite(args.search_ms) or not 0 < args.search_ms <= 2000:
        parser.error("--search-ms must be positive and at most 2000.")
    if not isfinite(args.fps) or args.fps <= 0:
        parser.error("--fps must be positive.")
    if args.limit_ms is not None and (not isfinite(args.limit_ms) or args.limit_ms < 0):
        parser.error("--limit-ms must be finite and nonnegative.")
    if args.visual_frames and (len(args.visual_frames) != len(args.anchors)
                               or min(args.visual_frames) < 1):
        parser.error("Provide one positive visual frame per audio anchor.")
    if args.visual_limit_ms is not None:
        if not args.visual_frames:
            parser.error("--visual-limit-ms requires --visual-frames.")
        if not isfinite(args.visual_limit_ms) or args.visual_limit_ms < 0:
            parser.error("--visual-limit-ms must be finite and nonnegative.")

    expected = [t - args.media_in + args.film_in for t in args.anchors]
    search = max(1, round(RATE * args.search_ms / 1000))
    half_window = round(.14 * RATE)
    clip_start = round(args.media_in * RATE)
    try:
        track = decode(args.source.expanduser(), max(args.anchors) + .20, args.ffmpeg)
        film = decode(args.film.expanduser(), max(expected) + .20 + args.search_ms / 1000, args.ffmpeg)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        print(f"Audio check could not decode the inputs. {error}", file=sys.stderr)
        return 1

    rows = []
    passed = True
    for i, (anchor, target) in enumerate(zip(args.anchors, expected)):
        at, correlation = best_match(track, film, anchor, target, clip_start, half_window, search)
        row = {
            "source_seconds": round(anchor, 5),
            "expected_film_seconds": round(target, 5),
            "measured_film_seconds": round(at, 5) if at is not None else None,
            "correlation": round(correlation, 4) if correlation is not None else None,
            "audio_offset_ms": round((at - target) * 1000, 2) if at is not None else None,
        }
        if args.visual_frames:
            frame = args.visual_frames[i]
            visual = (frame - 1) / args.fps
            row["visual_frame"] = frame
            row["visual_minus_audio_ms"] = round((visual - at) * 1000, 2) if at is not None else None
            if args.visual_limit_ms is not None:
                row["visual_within_limit"] = (abs(visual - at) * 1000 <= args.visual_limit_ms
                                              if at is not None else None)
        if at is None:
            row["status"] = "unmatched"
        elif args.limit_ms is not None and abs(at - target) * 1000 > args.limit_ms:
            row["status"] = "outside_limit"
        elif row.get("visual_within_limit") is False:
            row["status"] = "visual_outside_limit"
        else:
            row["status"] = "matched"
        passed = passed and row["status"] == "matched"
        rows.append(row)
    print(json.dumps({"passed": passed, "cues": rows}, indent=2))
    return 0 if passed else 2


if __name__ == "__main__":
    sys.exit(main())
