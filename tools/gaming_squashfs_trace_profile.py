#!/usr/bin/env python3
"""Convert a recorded block_bio_queue trace into unsigned profile candidates.

Use an isolated trace instance and the verified data device, with speculative
prefetch disabled for the measured window. Never signs or modifies a profile.
"""
import argparse
import json
import re
from collections import Counter

BLOCK = 4 * 1024**2
EVENT = re.compile(r"block_bio_queue:\s+(\d+,\d+)\s+(\S+)\s+(\d+)\s+\+\s+(\d+)\s+\[")


def candidate(lines, device, size):
    if not re.fullmatch(r"\d+,\d+", device) or type(size) is not int or size <= 0:
        raise ValueError("invalid device or image size")
    hits = Counter()
    order = {}
    reads = 0
    for line in lines:
        match = EVENT.search(line)
        if not match or match[1] != device or not match[2].startswith("R"):
            continue
        start, length = int(match[3])*512, int(match[4])*512
        if not length:
            continue
        if start >= size or start+length > size:
            raise ValueError("read outside image: wrong device/trace")
        reads += 1
        for index in range(start//BLOCK, (start+length-1)//BLOCK+1):
            order.setdefault(index, len(order))
            hits[index] += 1
    if not reads:
        raise ValueError("no image reads recorded")
    blocks = list(order)
    if len(blocks) > 4096:
        raise ValueError("too many blocks for signed profile")
    return {"priority_blocks": blocks,
            "priority_bytes": sum(min(BLOCK, size-i*BLOCK) for i in blocks),
            "read_events": reads, "validated": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace")
    parser.add_argument("--device", required=True, help="major,minor as printed by ftrace")
    parser.add_argument("--image-bytes", type=int, required=True)
    args = parser.parse_args()
    with open(args.trace) as stream:
        print(json.dumps(candidate(stream, args.device, args.image_bytes), indent=2))


if __name__ == "__main__":
    main()
