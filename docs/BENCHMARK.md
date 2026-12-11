# Person Segmentation & Mask Refinement Benchmark

MirrorLab includes a reproducible benchmark script at [`scripts/bench_mask.py`](../scripts/bench_mask.py) that compares segmentation models (`selfie` vs `multiclass`) and mask refinement modes (`raw`, `legacy`, `guided`, `guided+temporal`) on CPU.

## What Is Measured

- **Total p50 / p95 (ms)**: end-to-end segmentation inference at working resolution (`320px` wide by default) plus mask refinement, optional motion-adaptive temporal smoothing, and upsampling to output resolution (`1280x720`).
- **Refine p50 / p95 (ms)**: mask post-processing only (refinement + temporal smoothing + 720p upsample), isolating the overhead added on top of model inference.
- **IoU**: binary Intersection-over-Union at threshold `0.5` (computed when `--gt` is supplied).
- **Boundary F1**: contour F-measure around the foreground/background boundary with a `0.8%`-diagonal tolerance, matching DAVIS / `meet-matting` conventions (computed when `--gt` is supplied).
- **Flicker**: mean frame-to-frame absolute alpha difference across consecutive frames (lower is steadier).

Refinement modes:

| Mode | Description |
| --- | --- |
| `raw` | Unrefined probability mask upsampled directly to output resolution. |
| `legacy` | Previous pipeline: hard threshold at `0.5`, single largest connected component, `7x7` morphological close, `9x9` Gaussian blur, upsample. |
| `guided` | Soft probability mask, multi-person blob pruning (`min_blob_ratio=0.15`), core-only hole closing, fast luminance-guided filter (`cv2.boxFilter`, `radius=4`, `eps=1e-3`) at working resolution, then upsample. |
| `guided+temporal` | Full MirrorLab default: `guided` plus motion-adaptive exponential smoothing (`mask_smoothing=0.55`). |

## How to Run

### Quick synthetic benchmark (no camera or dataset required)

```bash
python scripts/bench_mask.py --synthetic --frames 60
```

### Benchmark against a video clip or image folder

```bash
# Video file
python scripts/bench_mask.py --input /path/to/clip.mp4 --frames 120

# Image folder with ground-truth alpha/binary masks (computes IoU and Boundary F1)
python scripts/bench_mask.py --input /path/to/frames --gt /path/to/masks
```

### Useful flags

- `--models selfie,multiclass` — select which models to evaluate.
- `--refinements raw,legacy,guided,guided+temporal` — choose refinement modes.
- `--width 1280 --height 720 --seg-width 320` — output and working resolutions.
- `--smoothing 0.55` — temporal smoothing factor (`mask_smoothing`).
- `--no-download` — use cached models only (fail over / report unavailable if not cached).

## Measured Results (Apple M4)

Measured on **Apple M4** (macOS, Python 3.11, CPU / XNNPACK delegate, `1280x720` output, `320px` working width, `mask_smoothing=0.55`, 5 warm-up frames):

### Synthetic 720p source (`--synthetic --frames 60`)

```bash
.venv/bin/python scripts/bench_mask.py --synthetic --frames 60
```

| Model | Refinement | Total p50 (ms) | Total p95 (ms) | Refine p50 (ms) | Refine p95 (ms) | IoU | Boundary F1 | Flicker |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| selfie | legacy | 2.32 | 2.48 | 0.37 | 0.48 | — | — | 0.0003 |
| selfie | guided | 2.56 | 2.66 | 0.59 | 0.64 | — | — | 0.0004 |
| selfie | guided+temporal | 2.68 | 2.75 | 0.71 | 0.76 | — | — | 0.0003 |
| multiclass | legacy | 16.07 | 16.65 | 0.32 | 0.51 | — | — | 0.0036 |
| multiclass | guided | 16.43 | 16.83 | 0.68 | 0.92 | — | — | 0.0043 |
| multiclass | guided+temporal | 16.57 | 17.05 | 0.79 | 1.03 | — | — | 0.0024 |

### Key takeaways from the measurement

- **Refinement budget (`< 3 ms` target)**: the full `guided+temporal` post-processing + 720p upsample costs **0.71–0.79 ms p50** (**0.76–1.03 ms p95**) on synthetic 720p frames (~0.34–0.47 ms over `legacy`), and **0.91–1.09 ms p50** on a full-foreground portrait frame — well within the 3 ms budget.
- **Temporal stability**: on `multiclass`, motion-adaptive temporal smoothing (`guided+temporal`) cuts frame-to-frame flicker from `0.0043` to `0.0024` (~44% reduction) while adding ~0.11 ms.
- **Real-time headroom at 30 fps (33.3 ms frame budget)**: `selfie` runs at ~2.7 ms/frame (~370 fps theoretical) and `multiclass` runs at ~16.6 ms/frame (~60 fps theoretical), leaving headroom for the rest of the studio pipeline on modern laptop CPUs.

## Comparison with Published `meet-matting` Figures

The open-source [`suitenumerique/meet-matting` benchmark](https://github.com/suitenumerique/meet-matting/tree/main/benchmark) evaluates video-call segmentation and matting models on labelled portrait datasets using IoU, Boundary F, and per-frame latency:

| Model | License | Published `meet-matting` Quality | Published Latency | MirrorLab Measured p50 (Apple M4, 720p) | Availability in MirrorLab |
| --- | --- | --- | --- | --- | --- |
| MediaPipe Selfie Segmenter (`selfie`) | Apache-2.0 | Lower IoU / Boundary F than multiclass (faster, binary model) | Fastest | **2.68 ms** (`guided+temporal`) | Default (`segmentation_model="selfie"`) |
| MediaPipe Selfie Multiclass 256x256 (`multiclass`) | Apache-2.0 | **IoU 0.930**, **Boundary F 0.878** | ~19 ms | **16.57 ms** (`guided+temporal`) | Opt-in (`segmentation_model="multiclass"`) |
| Robust Video Matting (RVM) | GPL-3.0 | Higher matting quality | Heavier | Not included | **Excluded** (GPL-3.0 is incompatible with MirrorLab's MIT core) |

### Why MirrorLab ships both `selfie` and `multiclass`

1. **`selfie` remains the default** (`0.25 MB`, ~2.7 ms p50): lightweight download, minimal CPU draw on older laptops and fanless machines, now paired with soft probability preservation, core-only hole closing, fast luminance-guided edge refinement, multi-person support, and motion-adaptive temporal smoothing.
2. **`multiclass` is opt-in** (`16.0 MB`, ~16.6 ms p50, Apache-2.0): delivers the higher `meet-matting` IoU (`0.930`) and Boundary F (`0.878`) via `1 - background_prob` (with optional hair weighting), downloaded on demand with SHA-256 verification. If the multiclass model cannot be loaded or downloaded, MirrorLab automatically falls back to `selfie` and surfaces the reason through the segmenter's health status.
3. **License boundary**: GPL-3.0 models such as RVM are intentionally excluded so MirrorLab's core remains strictly MIT-compatible.
