"""Compare lossless text encodings of generated phone edges, never real images."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from itertools import groupby
from pathlib import Path
from statistics import mean
from unittest.mock import patch

from room_context_bridge.phone_image import prepare_phone_image
from room_context_bridge.synthetic_camera import EDGE_HEIGHT, EDGE_WIDTH, render_simulated_phone_frame


_RUN = re.compile(r"([.#?])([1-9][0-9]?)")
_MAX_RLE = EDGE_HEIGHT * EDGE_WIDTH * 2 + EDGE_HEIGHT - 1
_ENCODING_URL = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
_ENCODING_SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"


def encode(grid: str) -> str:
    if not isinstance(grid, str) or len(grid) != EDGE_HEIGHT * EDGE_WIDTH + EDGE_HEIGHT - 1:
        raise ValueError("invalid_grid")
    rows = grid.split("\n")
    if len(rows) != EDGE_HEIGHT or any(len(row) != EDGE_WIDTH or set(row) - set(".#?") for row in rows):
        raise ValueError("invalid_grid")
    return ";".join("".join(f"{char}{sum(1 for _ in group)}" for char, group in groupby(row)) for row in rows)


def decode(encoded: str) -> str:
    if not isinstance(encoded, str) or len(encoded) > _MAX_RLE:
        raise ValueError("invalid_encoding")
    rows = encoded.split(";")
    if len(rows) != EDGE_HEIGHT:
        raise ValueError("invalid_encoding")
    result = []
    for row in rows:
        position, length, parts = 0, 0, []
        while position < len(row):
            match = _RUN.match(row, position)
            if match is None:
                raise ValueError("invalid_encoding")
            char, count_text = match.groups()
            count = int(count_text)
            length += count
            if length > EDGE_WIDTH:
                raise ValueError("invalid_encoding")
            parts.append(char * count)
            position = match.end()
        if length != EDGE_WIDTH:
            raise ValueError("invalid_encoding")
        result.append("".join(parts))
    return "\n".join(result)


def compare(tokenizer=None) -> dict:
    grids = [prepare_phone_image(render_simulated_phone_frame(i), "image/png")[0] for i in range(1, 65)]
    encoded = [encode(grid) for grid in grids]
    if any(decode(compact) != grid for compact, grid in zip(encoded, grids)):
        raise AssertionError("edge_roundtrip_failed")
    raw_bytes = [len(grid.encode("utf-8")) for grid in grids]
    rle_bytes = [len(grid.encode("utf-8")) for grid in encoded]
    report = {"frames": len(grids), "adjacent_identical": sum(a == b for a, b in zip(grids, grids[1:])),
              "raw_bytes": {"min": min(raw_bytes), "max": max(raw_bytes), "mean": mean(raw_bytes)},
              "rle_bytes": {"min": min(rle_bytes), "max": max(rle_bytes), "mean": mean(rle_bytes)}}
    if tokenizer is not None:
        raw_tokens = [len(tokenizer.encode(grid)) for grid in grids]
        rle_tokens = [len(tokenizer.encode(grid)) for grid in encoded]
        report["tokens"] = {"encoding": "o200k_base", "raw_mean": mean(raw_tokens),
                            "rle_mean": mean(rle_tokens),
                            "rle_smaller": sum(rle < raw for raw, rle in zip(raw_tokens, rle_tokens)),
                            "rle_equal": sum(rle == raw for raw, rle in zip(raw_tokens, rle_tokens)),
                            "rle_larger": sum(rle > raw for raw, rle in zip(raw_tokens, rle_tokens))}
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-cache", type=Path, help="existing tiktoken cache; never downloaded by this script")
    args = parser.parse_args()
    tokenizer = None
    if args.token_cache is not None:
        cache_key = hashlib.sha1(_ENCODING_URL.encode("utf-8")).hexdigest()
        cache_file = args.token_cache / cache_key
        try:
            with cache_file.open("rb") as stream:
                vocabulary = stream.read(5 * 1024 * 1024 + 1)
        except OSError:
            parser.error("o200k_base cache is missing or invalid; no download was attempted")
        if (len(vocabulary) > 5 * 1024 * 1024
                or hashlib.sha256(vocabulary).hexdigest() != _ENCODING_SHA256):
            parser.error("o200k_base cache is missing or invalid; no download was attempted")
        import tiktoken
        with patch("tiktoken.load.read_file_cached", return_value=vocabulary):
            tokenizer = tiktoken.get_encoding("o200k_base")
    print(json.dumps(compare(tokenizer), indent=2))


if __name__ == "__main__":
    main()
