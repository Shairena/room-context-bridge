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
