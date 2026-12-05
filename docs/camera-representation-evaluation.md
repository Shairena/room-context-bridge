# Synthetic Camera Representation Probe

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
