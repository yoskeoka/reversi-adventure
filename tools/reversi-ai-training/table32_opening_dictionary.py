#!/usr/bin/env python3
"""Build or verify the byte-for-byte Table32 runtime opening dictionary."""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
import time
from pathlib import Path

import table32_corpus as corpus
import table32_labels as labels
import table32_store as store
from progress_time import format_elapsed
from training import sha256_file

ROOT = Path(__file__).resolve().parents[2]
CORPUS_ROOT = ROOT / "data/table32-opening-corpus"
# PR #392 archives project-generated, bookless Egaroucid Console 7.8.1 level 21
# scalar scores. See docs/references/table32-0058-opening-label-results.md.
# The embedded dictionary contains our corpus bitboards and derived integer
# scores. It distributes no Oracle code, model, book, moves or solver output.
LABEL_ROOT = ROOT / "data/table32-opening-labels/labels-v7.8.1-level21"
CORPUS_MANIFEST_SHA = "37230249461972b00db141cd43315141d0248bc32ab08185b0d2ec27c3abb652"
LABEL_INVENTORY_SHA = "3fe89eecce6c53b5d68c54f59c7acb1ed9d858c223635849e747a0c5260291d0"
OUTPUT = ROOT / "rust/reversi-ai/data/table32-opening-dictionary.bin"

MAGIC = b"T32OPN01"
RECORD = struct.Struct("<QQb")
PHASE_COUNTS = corpus.PHASE_COUNTS


def verify_sources():
    inventory = LABEL_ROOT / "SHA256SUMS"
    labels.require(sha256_file(CORPUS_ROOT / "manifest.json") == CORPUS_MANIFEST_SHA,
                   "opening corpus manifest changed")
    labels.require(sha256_file(inventory) == LABEL_INVENTORY_SHA,
                   "opening label archive inventory changed")
    for line in inventory.read_text(encoding="ascii").splitlines():
        digest, name = line.split("  ", maxsplit=1)
        labels.require(sha256_file(LABEL_ROOT / name) == digest,
                       f"opening label archive file changed: {name}")


def build():
    started = time.monotonic()
    total = sum(PHASE_COUNTS)
    buckets = [bytearray() for _ in range(2 * len(PHASE_COUNTS))]
    previous = [None] * len(buckets)
    counts = [0] * len(PHASE_COUNTS)
    completed = 0
    next_report = 50_000

    verify_sources()
    for row in labels.iter_labeled(CORPUS_ROOT, LABEL_ROOT, range(len(PHASE_COUNTS))):
        phase = row["phase"]
        bucket = 2 * phase + int(row["turn"] == "white")
        key = (int(row["black"], 16), int(row["white"], 16))
        score = row["score"]
        labels.require(previous[bucket] is None or previous[bucket] < key,
                       f'opening dictionary duplicate or unordered key: {row["id"]}')
        labels.require(type(score) is int and -64 <= score <= 64,
                       f'opening dictionary score out of range: {row["id"]}')
        previous[bucket] = key
        buckets[bucket] += RECORD.pack(*key, score)
        counts[phase] += 1
        completed += 1
        if completed == next_report or counts[phase] == PHASE_COUNTS[phase]:
            print(f"phase={phase} records={completed}/{total} "
                  f"elapsed={format_elapsed(time.monotonic() - started)}",
                  file=sys.stderr, flush=True)
            if completed == next_report:
                next_report += 50_000
    labels.require(tuple(counts) == PHASE_COUNTS, "opening dictionary has incomplete phase coverage")

    # The directory contains cumulative record offsets for black, then white
    # per phase, with an extra offset at the end. Empty buckets repeat offsets.
    offsets = [0]
    for bucket in buckets:
        offsets.append(offsets[-1] + len(bucket) // RECORD.size)
    payload = b"".join((
        struct.pack("<II", len(PHASE_COUNTS), total),
        bytes.fromhex(CORPUS_MANIFEST_SHA),
        bytes.fromhex(LABEL_INVENTORY_SHA),
        struct.pack(f"<{len(offsets)}I", *offsets),
        *buckets,
    ))
    return MAGIC + hashlib.sha256(payload).digest() + payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("generate", "verify"))
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    try:
        expected = build()
        if args.operation == "generate":
            store.atomic_bytes(args.output, expected)
        else:
            labels.require(args.output.read_bytes() == expected,
                           "opening dictionary differs from the verified source records")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(f"records={sum(PHASE_COUNTS)} bytes={len(expected)}")


if __name__ == "__main__":
    main()
