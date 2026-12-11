# Synthetic Camera Representation Probe

## Qwen3-VL Visual Budget: Conditional Calculation

The [Qwen3-VL reference README](https://github.com/QwenLM/Qwen3-VL/blob/96588727e44c78b25ba03ea03b8e12f7e64fd0da/README.md)
describes a 32-by-32 spatial factor and configurable image pixel budgets.
Its [image preparation source](https://github.com/QwenLM/Qwen3-VL/blob/96588727e44c78b25ba03ea03b8e12f7e64fd0da/qwen-vl-utils/src/qwen_vl_utils/vision_process.py)
rounds image dimensions to a factor and may resize to meet a minimum or maximum
pixel budget. Sources accessed 2026-12-10.

For illustration only, if that reference-style processor uses a 32-pixel
factor and leaves the following already-divisible dimensions unchanged, the
image area divided by 32 x 32 gives these visual-grid counts:

| Processed image | Conditional visual-grid count |
| --- | ---: |
| 256 x 192 | 48 |
| 512 x 384 | 192 |
| 1024 x 768 | 768 |

These are arithmetic examples, **not measured token usage**. In particular,
the README's illustrative minimum is 256 x 32 x 32 pixels: under that setting,
the first two inputs would be enlarged and the table would not apply. Other
limits can shrink an image. Actual processing, image framing tokens and usage
reporting depend on the runner, model and configuration; reference processor
behavior has not been measured here. Image bytes, request tokens and the main assistant's
context are separate quantities. Changing JPEG quality at fixed processed
dimensions does not change this grid arithmetic, but can change image detail
and encoded bytes. No accuracy or privacy conclusion follows from the count.
Measure actual usage and task accuracy under the chosen runner before choosing
an image size.

## Preview Detail Probe

### Local Model Observation

On 2026-12-11, `experiments/compare_local_preview.py --run` sent a generated
five-line chart, not a photograph, to a local Ollama `qwen3.5:2b` through its
native chat API. The Russian prompt asked how many vertical black lines were
visible and requested uncertainty when appropriate. The three requests used
JPEG quality 70, `think=false`, temperature 0 and a 64-token generation limit.
Server-reported counts are total prompt evaluation counts, not isolated image
tokens or the receiving assistant's context usage.

| Maximum dimension | JPEG bytes | Prompt evaluation count | Observation |
| ---: | ---: | ---: | --- |
| 256 | 2,912 | 84 | Said four lines and incorrectly described equal thickness. |
| 512 | 7,310 | 228 | Started enumerating lines; the response was cut off. |
| 1024 | 20,826 | 804 | Said five lines but incorrectly described equal thickness. |

All three responses had `done_reason=length` after 64 generated tokens, so none
establishes a complete answer. The 1024 result was right on the count in this
single run, not necessarily in a repeat; the 256 result was wrong on the
count. This one synthetic image does not establish real-room accuracy or an
optimal preview size. Reported counts depend on this runner, model and prompt;
when only the text description is forwarded, these are not tokens charged to
the receiving model. No real photo, phone or external endpoint was used.

An earlier invocation exited 1 with only a generic unavailable message; it
did not preserve individual response results or a request count. The console
encoding was observed as `cp1252`, which cannot encode Cyrillic, so output
encoding is a plausible explanation but was not proved for that invocation.
The script was changed to emit ASCII-escaped JSON before the single recorded
rerun above. The rerun values above were transcribed from tool output; no
separate raw response log was retained. This observation has not been
independently reproduced.

`experiments/compare_preview_detail.py` generates one 2048 x 1536 black-line
chart entirely in memory and passes it through the existing phone-image helper.
It measures `255 - minimum grayscale value` in a 7 x 7 window around the known
center of each line. In one local run on 2026-12-10 with Python 3.12.13 and
Pillow 13.0.0, the generated PNG was 12,797 bytes; the JPEG measurements were:

| Max Dimension | JPEG Quality | Dimensions | JPEG Bytes | Peak Contrast For Lines 2, 4, 8, 16, 32 px |
| ---: | ---: | --- | ---: | --- |
| 256 | 70 | 256 x 192 | 2,912 | 40, 110, 149, 255, 255 |
| 512 | 50 | 512 x 384 | 7,069 | 79, 152, 245, 255, 255 |
| 512 | 70 | 512 x 384 | 7,310 | 75, 148, 245, 255, 255 |
| 512 | 90 | 512 x 384 | 8,455 | 75, 148, 246, 255, 255 |
| 1024 | 70 | 1024 x 768 | 20,826 | 149, 244, 255, 255, 254 |

Reproduce from the repository root with Pillow installed:

```powershell
& .\.venv\Scripts\python.exe -B experiments/compare_preview_detail.py
```

For this fixture, the two-pixel line's measured contrast increased from 40 to
75 to 149 as the maximum dimension rose from 256 to 512 to 1024 at quality 70.
At 512 pixels, the smallest line's contrast was not monotonic in JPEG quality.
The outcome supports the dimension hypothesis only for this one chart and
alignment. Resampling, subpixel placement, JPEG blocks, window size and using
the darkest pixel all affect the result. It does not show whether a model or
person can identify a feature, how real photographs behave, or how many image
tokens a model consumes. No model, phone, network or real photo was used.
These observations have not been independently reproduced and do not select a
production size or quality.

DeepSeek suggested the line-window experiment from the supplied requirements,
without web search. Its example treated the helper's return as JPEG bytes;
the actual helper returns `(edges, jpeg)`, which this script handles explicitly.

## Synthetic Camera Representation Probe

This is one generated 320-by-240 RGB drawing, not a phone photograph. It
contains a colored rectangle and the word `TEST`. No camera, device, private
image, model or network is used. Reproduce in a checkout with Pillow installed:

```powershell
$env:PYTHONPATH = '.'
& .\.venv\Scripts\python.exe -B experiments/compare_synthetic_representations.py
```

On Python 3.12.13 and Pillow 13.0.0, the probe produced:

| Representation | Encoded bytes |
| --- | ---: |
| Original 320 x 240 PNG | 1095 |
| Resized 80 x 60 PNG | 618 |
| Resized 80 x 60 JPEG, quality 70 | 1162 |
| 18 x 12 text edges, UTF-8 | 227 |

Two distinct generated images with red and green rectangles yielded identical
text edges, despite differing PNG data and grayscale pixel bytes. The drawing
therefore demonstrates a concrete loss of color information; equal edge text
does not imply equal scenes. The small text in the drawing is not recovered as
recognized text or object descriptions. The initial local probe incorrectly
expected identical grayscale bytes and failed; the corrected assertion checks
only distinct input PNGs and equal edge text. This is a result, not a benchmark
of visual comprehension or privacy.

The exact byte counts depend on the fixture and encoders. PNG happened to be
smaller than JPEG for this flat graphic; that says nothing general about real
camera photographs. Image bytes, text bytes and model tokens are different
quantities. Actual model token cost and visual accuracy remain unmeasured.
Edges can still reveal sensitive information and are not anonymization. A
resized image can preserve color and detail that the text grid loses, but may
also reveal more; no real-image fallback or privacy decision is implied here.

## Text Encoding Probe

`experiments/compare_edge_encodings.py` generates 64 synthetic phone frames,
converts each to the current 18-by-12 edge grid, and round-trips a text RLE
alternative. On Python 3.12.13, Pillow 13.0.0, and tiktoken 0.12.0 with
`o200k_base`, the following counts exclude context headers and RLE decoding
instructions:

| Representation | UTF-8 bytes per grid | Tokens per grid, mean |
| --- | ---: | ---: |
| Existing grid | 227 | 71.66 |
| Text RLE | 156-186; mean 175.27 | 171.91 |

All 64 RLE strings used more tokens than their grid counterparts. No adjacent
edge grids were identical in this sample. The RLE result is therefore not
adopted; fewer bytes did not imply fewer tokens for this encoding and fixture.
It also requires decoding instructions, not included in the counts. This is
not a measurement of another tokenizer, real images, model comprehension,
image-input cost, or total chat cost. Identical edges do not imply identical
scenes. The full encoding details and source are in the script.

The script runs without tiktoken for byte counts. To add token counts, install
`tiktoken==0.12.0` separately and pass `--token-cache` pointing to an existing
cache with the verified `o200k_base` vocabulary. The script reads the vocabulary
once, checks its SHA-256, and supplies those bytes to the tokenizer without a
cache download. OpenAI's tokenizer and
encoding source: https://github.com/openai/tiktoken and
https://github.com/openai/tiktoken/blob/main/tiktoken_ext/openai_public.py
(accessed 2026-12-05).

## Edge Border Probe

The current 18-by-12 edge grid always marks its outermost cells `?` as
unassessed. A lossless alternative is to send the 16-by-10 interior with the
explicit label `[16x10 interior; border of 18x12 unassessed]`. On one local
run of `experiments.synthetic_delivery.run_demo()`, the four complete synthetic
camera contexts used 300, 300, 302 and 304 `o200k_base` tokens; replacing only
the grid with the labelled interior yielded 298, 299, 300 and 302 tokens.
That is a mean reduction of 1.75 tokens per full context in this run, excluding
request framing. The timestamps vary across runs and may alter counts. This
small sample does not establish a general saving or model comprehension. The
production format is unchanged.

To repeat with `tiktoken==0.12.0` and a locally cached `o200k_base` vocabulary,
run the following from the repository root. `run_demo()` uses a temporary SQLite
database and generated frames; it does not contact a device or model. A missing
tiktoken vocabulary may cause tiktoken itself to download it.

```python
from statistics import mean
import tiktoken
from experiments.synthetic_delivery import run_demo

tokenizer = tiktoken.get_encoding("o200k_base")
contexts = [text for text in run_demo()["contexts"] if "[SYNTHETIC_CAMERA]" in text]
savings = []
for context in contexts:
    rows = context.splitlines()[-12:]
    assert len(rows) == 12 and all(len(row) == 18 for row in rows)
    assert all(char == "?" for char in rows[0] + rows[-1])
    assert all(row[0] == row[-1] == "?" for row in rows)
    interior = [row[1:-1] for row in rows[1:-1]]
    assert ["?" * 18, *["?" + row + "?" for row in interior], "?" * 18] == rows
    original = "\n".join(rows)
    compact = "[16x10 interior; border of 18x12 unassessed]\n" + "\n".join(interior)
    replacement = context[:-len(original)] + compact
    savings.append(len(tokenizer.encode(context)) - len(tokenizer.encode(replacement)))
print({"contexts": len(savings), "tokens_saved_each": savings, "mean": mean(savings)})
```

An initial exploratory command accidentally used literal backslash-n characters
instead of newlines in the replacement; its counts are not used above. The
corrected command and reconstruction assertion produced the reported result.

## One Windows Memory Probe

An independent probe on source `10dfd9c` (tree `00ec54aa`) generated one
uniform 4160-by-3120 JPEG with EXIF orientation 6 in a parent process. The
203,464-byte synthetic input was sent through stdin to a fresh child running
Python 3.12.13 and Pillow 13.0.0. The child measured its own working set using
Windows `GetProcessMemoryInfo` after imports and input reading, then after
`prepare_phone_image` completed:

| Metric | Before | After |
| --- | ---: | ---: |
| Working set | 28,491,776 B | 29,671,424 B |
| Peak working set | 28,491,776 B | 81,723,392 B |

The output was 384-by-512 JPEG (3,700 bytes) and 227 UTF-8 bytes of edges.
The child exited successfully. Peak working set is a process-lifetime resident
peak, not an isolated function allocation; the parent's fixture generation is
excluded. This one low-entropy fixture is not a worst case for the 20-MiB input
limit, a universal memory bound, or evidence about a real phone.

## Image Tokens And Compression

The OpenAI API's [vision guide](https://developers.openai.com/api/docs/guides/images-vision)
and [image cost calculator](https://developers.openai.com/api/docs/guides/image-cost-calculator)
(accessed 2026-12-07) describe model- and detail-specific preprocessing. Some
models charge according to 32-by-32-pixel patches after resizing; others use
different fixed or tiled rules. The guide explicitly notes that `low` detail
does not always use fewer tokens than `high` for every model. JPEG quality and
encoded byte count therefore cannot, by themselves, establish token savings.

For example, a 512-by-384 image covers 192 such patches before any
model-specific multiplier, but that is not a token quote for an unspecified
model. These are API rules, not a measured cost or guarantee for a Codex
subscription, an MCP client, another provider or a local model. The current
512-pixel/JPEG-70 setting remains a working starting point, not an optimized
choice. Evaluating scene comprehension and missed details requires a vision
model and representative permitted images; no real photos or model calls
were used for this note.
