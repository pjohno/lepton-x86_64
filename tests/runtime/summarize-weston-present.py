#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Count presentations of new Android surface damage on an isolated Weston output."""

import argparse
import json
from pathlib import Path
from statistics import median


def nanoseconds(parts):
    seconds, nanos = parts
    return seconds * 1_000_000_000 + nanos


def presentations(path):
    android = set()
    pending_damage = set()
    with path.open() as stream:
        for line in stream:
            event = json.loads(line)
            if event.get('type') == 'weston_surface':
                if 'Waydroid' in event.get('desc', '') or event.get('main_surface') in android:
                    android.add(event['id'])
                continue
            output = event.get('wo')
            name = event.get('N')
            if name == 'core_flush_damage' and event.get('ws') in android:
                pending_damage.add(output)
            elif name == 'core_repaint_finished' and output in pending_damage:
                pending_damage.remove(output)
                timestamp = event.get('vblank_monotonic')
                if timestamp is not None:
                    yield nanoseconds(timestamp)


def percentile(values, fraction):
    position = (len(values) - 1) * fraction
    index = int(position)
    return values[index] + (values[min(index + 1, len(values) - 1)] - values[index]) * (position - index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('timeline', type=Path, help='Private compositor weston-debug timeline')
    parser.add_argument('--start', type=float, required=True, help='Start on the host monotonic clock, in seconds')
    parser.add_argument('--end', type=float, required=True, help='End on the host monotonic clock, in seconds')
    args = parser.parse_args()
    if args.end <= args.start:
        parser.error('End must exceed start')
    start, end = args.start * 1e9, args.end * 1e9
    visible = sorted({t for t in presentations(args.timeline) if start <= t < end})
    if len(visible) < 2:
        parser.error('Insufficient Android presentations in the specified window')
    frame_ms = sorted((b - a) / 1e6 for a, b in zip(visible, visible[1:]))
    result = {
        'presentations': len(visible),
        'window_s': round(args.end - args.start, 3),
        'fps': round(len(visible) / (args.end - args.start), 3),
        'p50_frame_ms': round(median(frame_ms), 3),
        'p95_frame_ms': round(percentile(frame_ms, 0.95), 3),
        'p99_frame_ms': round(percentile(frame_ms, 0.99), 3),
    }
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
