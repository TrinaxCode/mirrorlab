#!/usr/bin/env python3
"""Benchmark MirrorLab person-segmentation models and mask refinement settings.

Evaluates each ``(model, refinement)`` pair over a folder of images, a single
image, a video file, or MirrorLab's built-in ``SyntheticSource`` (default), and
prints a Markdown table with latency (p50 / p95 ms/frame), refinement overhead,
temporal flicker, and (when ``--gt`` is provided) IoU and Boundary F1.

Examples::

    python scripts/bench_mask.py --synthetic --frames 60
    python scripts/bench_mask.py --input /path/to/frames --gt /path/to/masks
    python scripts/bench_mask.py --input /path/to/clip.mp4 --frames 120
"""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from mirrorlab.camera import IMAGE_EXTENSIONS, SyntheticSource
from mirrorlab.detectors.segmentation import SelfieSegmenter, refine_mask
from mirrorlab.studio.background import TemporalMask

DEFAULT_MODELS = ("selfie", "multiclass")
DEFAULT_REFINEMENTS = ("legacy", "guided", "guided+temporal")
VALID_REFINEMENTS = ("raw", "legacy", "guided", "guided+temporal")


@dataclass(frozen=True)
class BenchRow:
    model: str
    refinement: str
    frames: int
    total_p50_ms: float
    total_p95_ms: float
    refine_p50_ms: float
    refine_p95_ms: float
    iou: Optional[float]
    boundary_f1: Optional[float]
    flicker: Optional[float]
    note: str = ""


def detect_cpu() -> str:
    """Best-effort human-readable CPU name across macOS, Linux, and Windows."""
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2,
            ).strip()
            if out:
                return out
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.lower().startswith("model name"):
                    _, _, value = line.partition(":")
                    if value.strip():
                        return value.strip()
        except Exception:
            pass
    return platform.processor() or platform.machine() or "unknown CPU"


def _shrink(frame: np.ndarray, width: int) -> np.ndarray:
    if frame.shape[1] <= width:
        return frame
    scale = width / frame.shape[1]
    return cv2.resize(frame, (width, max(8, round(frame.shape[0] * scale))), interpolation=cv2.INTER_AREA)


def _legacy_refine(mask: np.ndarray, feather: int = 9, threshold: float = 0.5) -> np.ndarray:
    """Previous hard-threshold + largest-blob + Gaussian blur pipeline (baseline)."""
    binary = (np.clip(mask, 0.0, 1.0) > threshold).astype(np.uint8)
    if binary.any():
        count, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
        if count > 2:
            largest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
            binary = (labels == largest).astype(np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    alpha = cv2.GaussianBlur(binary.astype(np.float32), (feather | 1, feather | 1), 0)
    return np.clip(alpha, 0.0, 1.0).astype(np.float32, copy=False)


def compute_iou(pred: np.ndarray, gt: np.ndarray, threshold: float = 0.5) -> float:
    """Binary Intersection-over-Union at ``threshold``."""
    p = pred >= threshold
    g = gt >= threshold
    inter = int(np.logical_and(p, g).sum())
    union = int(np.logical_or(p, g).sum())
    return 1.0 if union == 0 else float(inter) / float(union)


def compute_boundary_f1(
    pred: np.ndarray,
    gt: np.ndarray,
    threshold: float = 0.5,
    tolerance: Optional[int] = None,
) -> float:
    """Boundary F1 measure (DAVIS / meet-matting contour F-score)."""
    p_bin = (pred >= threshold).astype(np.uint8)
    g_bin = (gt >= threshold).astype(np.uint8)
    k3 = np.ones((3, 3), dtype=np.uint8)
    p_bound = cv2.morphologyEx(p_bin, cv2.MORPH_GRADIENT, k3) > 0
    g_bound = cv2.morphologyEx(g_bin, cv2.MORPH_GRADIENT, k3) > 0
    p_count = int(p_bound.sum())
    g_count = int(g_bound.sum())
    if p_count == 0 and g_count == 0:
        return 1.0
    if p_count == 0 or g_count == 0:
        return 0.0

    if tolerance is None:
        diag = float(np.hypot(pred.shape[0], pred.shape[1]))
        tolerance = max(1, round(0.008 * diag))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * tolerance + 1, 2 * tolerance + 1))
    p_dil = cv2.dilate(p_bound.astype(np.uint8), kernel) > 0
    g_dil = cv2.dilate(g_bound.astype(np.uint8), kernel) > 0

    precision = float(np.logical_and(p_bound, g_dil).sum()) / float(p_count)
    recall = float(np.logical_and(g_bound, p_dil).sum()) / float(g_count)
    denom = precision + recall
    return 0.0 if denom == 0.0 else (2.0 * precision * recall) / denom


def compute_flicker(masks: Sequence[np.ndarray]) -> Optional[float]:
    """Mean frame-to-frame absolute mask difference in ``[0, 1]`` (lower is steadier)."""
    if len(masks) < 2:
        return None
    diffs = [float(np.abs(masks[i] - masks[i - 1]).mean()) for i in range(1, len(masks))]
    return float(np.mean(diffs))


def _load_frames(
    source: Optional[Path],
    *,
    width: int,
    height: int,
    max_frames: int,
) -> Tuple[List[Tuple[str, np.ndarray]], str]:
    """Return ``[(name, frame_bgr), ...]`` resized to ``(width, height)`` and a source label."""
    frames: List[Tuple[str, np.ndarray]] = []
    if source is None:
        with SyntheticSource(width=width, height=height, fps=30.0, frame_limit=max_frames) as synthetic:
            for idx, frame in enumerate(synthetic):
                frames.append((f"synthetic_{idx:04d}", frame))
        return frames, f"synthetic ({width}x{height})"

    if source.is_dir():
        paths = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
        if not paths:
            raise ValueError(f"No images found in {source}")
        selected = paths[:max_frames] if max_frames > 0 else paths
        for path in selected:
            img = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if img is None:
                continue
            if img.shape[1] != width or img.shape[0] != height:
                img = cv2.resize(img, (width, height), interpolation=cv2.INTER_AREA)
            frames.append((path.stem, img))
        return frames, f"folder {source} ({len(frames)} images @ {width}x{height})"

    if source.suffix.lower() in IMAGE_EXTENSIONS:
        img = cv2.imread(str(source), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError(f"Could not read image: {source}")
        if img.shape[1] != width or img.shape[0] != height:
            img = cv2.resize(img, (width, height), interpolation=cv2.INTER_AREA)
        count = max(1, max_frames)
        for idx in range(count):
            frames.append((f"{source.stem}_{idx:04d}", img.copy()))
        return frames, f"image {source} ({width}x{height})"

    cap = cv2.VideoCapture(str(source))
    if not cap.isOpened():
        raise ValueError(f"Could not open video: {source}")
    try:
        idx = 0
        while max_frames <= 0 or idx < max_frames:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if frame.shape[1] != width or frame.shape[0] != height:
                frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
            frames.append((f"frame_{idx:04d}", frame))
            idx += 1
    finally:
        cap.release()
    if not frames:
        raise ValueError(f"Video produced no frames: {source}")
    return frames, f"video {source} ({len(frames)} frames @ {width}x{height})"


def _load_ground_truth(
    gt_dir: Optional[Path],
    frame_names: Sequence[str],
    *,
    width: int,
    height: int,
) -> Optional[List[np.ndarray]]:
    """Load ground-truth masks matching ``frame_names`` by stem (or sorted order)."""
    if gt_dir is None:
        return None
    if not gt_dir.is_dir():
        raise ValueError(f"Ground-truth path is not a directory: {gt_dir}")

    gt_paths = sorted(p for p in gt_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
    if not gt_paths:
        raise ValueError(f"No mask images found in {gt_dir}")

    by_stem: Dict[str, Path] = {p.stem: p for p in gt_paths}
    masks: List[np.ndarray] = []
    for idx, name in enumerate(frame_names):
        path = by_stem.get(name)
        if path is None and idx < len(gt_paths):
            path = gt_paths[idx]
        if path is None:
            raise ValueError(f"No ground-truth mask for frame {name!r} in {gt_dir}")
        raw = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if raw is None:
            raise ValueError(f"Could not read ground-truth mask: {path}")
        if raw.shape[1] != width or raw.shape[0] != height:
            raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_NEAREST)
        masks.append((raw.astype(np.float32) / 255.0).clip(0.0, 1.0))
    return masks


def benchmark_configuration(
    model_name: str,
    refinement: str,
    frames: Sequence[Tuple[str, np.ndarray]],
    gt_masks: Optional[Sequence[np.ndarray]],
    *,
    seg_width: int,
    smoothing: float,
    warmup: int,
    auto_download: bool,
) -> BenchRow:
    """Measure one ``(model, refinement)`` combination across ``frames``."""
    seg = SelfieSegmenter(auto_download=auto_download, model_key=model_name)
    if not seg.available:
        return BenchRow(
            model=model_name,
            refinement=refinement,
            frames=0,
            total_p50_ms=0.0,
            total_p95_ms=0.0,
            refine_p50_ms=0.0,
            refine_p95_ms=0.0,
            iou=None,
            boundary_f1=None,
            flicker=None,
            note=f"unavailable ({seg.reason or seg.reason_code})",
        )
    note = f"fell back to {seg.active_model}" if model_name == "multiclass" and seg.fell_back else ""

    temporal = TemporalMask(smoothing=smoothing)
    total_ms: List[float] = []
    refine_ms: List[float] = []
    ious: List[float] = []
    bf1s: List[float] = []
    collected_masks: List[np.ndarray] = []

    try:
        warmup_count = min(max(0, warmup), len(frames))
        # Warm-up passes so LiteRT / XNNPACK caches are hot before timing.
        for idx in range(warmup_count):
            _, frame = frames[idx]
            seg_frame = _shrink(frame, seg_width)
            seg.process_raw(seg_frame, idx * 33)

        temporal.reset()
        stamp_offset = warmup_count * 33 + 33
        for idx, (_, frame) in enumerate(frames):
            out_h, out_w = frame.shape[:2]
            seg_frame = _shrink(frame, seg_width)

            t_start = time.perf_counter()
            raw = seg.process_raw(seg_frame, stamp_offset + idx * 33)
            t_infer = time.perf_counter()

            if raw is None:
                continue

            if refinement == "raw":
                alpha = raw
            elif refinement == "legacy":
                alpha = _legacy_refine(raw, feather=9)
            elif refinement == "guided":
                alpha = refine_mask(raw, guide=seg_frame, guided_radius=4, guided_eps=1e-3)
            elif refinement == "guided+temporal":
                refined = refine_mask(raw, guide=seg_frame, guided_radius=4, guided_eps=1e-3)
                alpha = temporal.update(refined, frame=seg_frame)
            else:
                raise ValueError(f"Unknown refinement mode: {refinement!r}")

            if alpha.shape[:2] != (out_h, out_w):
                alpha = cv2.resize(alpha, (out_w, out_h), interpolation=cv2.INTER_LINEAR)
            t_end = time.perf_counter()

            total_ms.append((t_end - t_start) * 1000.0)
            refine_ms.append((t_end - t_infer) * 1000.0)
            collected_masks.append(alpha)

            if gt_masks is not None:
                gt = gt_masks[idx]
                ious.append(compute_iou(alpha, gt))
                bf1s.append(compute_boundary_f1(alpha, gt))
    finally:
        seg.close()

    if not total_ms:
        return BenchRow(
            model=model_name,
            refinement=refinement,
            frames=0,
            total_p50_ms=0.0,
            total_p95_ms=0.0,
            refine_p50_ms=0.0,
            refine_p95_ms=0.0,
            iou=None,
            boundary_f1=None,
            flicker=None,
            note="no masks produced",
        )

    return BenchRow(
        model=model_name,
        refinement=refinement,
        frames=len(total_ms),
        total_p50_ms=float(np.percentile(total_ms, 50)),
        total_p95_ms=float(np.percentile(total_ms, 95)),
        refine_p50_ms=float(np.percentile(refine_ms, 50)),
        refine_p95_ms=float(np.percentile(refine_ms, 95)),
        iou=float(np.mean(ious)) if ious else None,
        boundary_f1=float(np.mean(bf1s)) if bf1s else None,
        flicker=compute_flicker(collected_masks),
        note=note,
    )


def format_markdown_table(rows: Sequence[BenchRow]) -> str:
    """Render benchmark rows as a GitHub-flavoured Markdown table."""
    has_notes = any(r.note for r in rows)
    headers = [
        "Model",
        "Refinement",
        "Total p50 (ms)",
        "Total p95 (ms)",
        "Refine p50 (ms)",
        "Refine p95 (ms)",
        "IoU",
        "Boundary F1",
        "Flicker",
    ]
    if has_notes:
        headers.append("Notes")

    lines = [
        "| " + " | ".join(headers) + " |",
        "| "
        + " | ".join(
            ["---", "---", "---:", "---:", "---:", "---:", "---:", "---:", "---:"]
            + (["---"] if has_notes else [])
        )
        + " |",
    ]
    for row in rows:
        if row.frames == 0:
            cells = [row.model, row.refinement, "—", "—", "—", "—", "—", "—", "—"]
        else:
            cells = [
                row.model,
                row.refinement,
                f"{row.total_p50_ms:.2f}",
                f"{row.total_p95_ms:.2f}",
                f"{row.refine_p50_ms:.2f}",
                f"{row.refine_p95_ms:.2f}",
                f"{row.iou:.3f}" if row.iou is not None else "—",
                f"{row.boundary_f1:.3f}" if row.boundary_f1 is not None else "—",
                f"{row.flicker:.4f}" if row.flicker is not None else "—",
            ]
        if has_notes:
            cells.append(row.note)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Benchmark MirrorLab segmentation models and mask refinement settings.",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Path to an image folder, single image, or video file. Omit (or pass --synthetic) for SyntheticSource.",
    )
    parser.add_argument(
        "--synthetic",
        action="store_true",
        help="Use MirrorLab's built-in SyntheticSource (default when --input is not supplied).",
    )
    parser.add_argument(
        "--gt",
        type=Path,
        default=None,
        help="Optional folder of ground-truth binary/alpha masks to compute IoU and Boundary F1.",
    )
    parser.add_argument(
        "--frames",
        type=int,
        default=60,
        help="Number of frames to benchmark (default: 60).",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=5,
        help="Warm-up frames excluded from timing (default: 5).",
    )
    parser.add_argument(
        "--models",
        default=",".join(DEFAULT_MODELS),
        help=f"Comma-separated models to evaluate (default: {','.join(DEFAULT_MODELS)}).",
    )
    parser.add_argument(
        "--refinements",
        default=",".join(DEFAULT_REFINEMENTS),
        help=f"Comma-separated refinement modes from {','.join(VALID_REFINEMENTS)} (default: {','.join(DEFAULT_REFINEMENTS)}).",
    )
    parser.add_argument("--width", type=int, default=1280, help="Output frame width (default: 1280).")
    parser.add_argument("--height", type=int, default=720, help="Output frame height (default: 720).")
    parser.add_argument(
        "--seg-width",
        type=int,
        default=320,
        help="Working width fed to segmentation and refinement (default: 320).",
    )
    parser.add_argument(
        "--smoothing",
        type=float,
        default=0.55,
        help="Temporal mask smoothing factor in [0, 1) (default: 0.55).",
    )
    parser.add_argument(
        "--no-download",
        action="store_true",
        help="Do not download missing models automatically.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    # Keep MediaPipe's C++ info logs from cluttering the Markdown table where possible.
    os.environ.setdefault("GLOG_minloglevel", "2")
    args = build_parser().parse_args(argv)

    source = None if args.synthetic else args.input
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    refinements = [r.strip() for r in args.refinements.split(",") if r.strip()]
    for ref in refinements:
        if ref not in VALID_REFINEMENTS:
            raise SystemExit(f"Unknown refinement {ref!r}. Valid: {', '.join(VALID_REFINEMENTS)}")

    frames, source_label = _load_frames(
        source,
        width=args.width,
        height=args.height,
        max_frames=args.frames,
    )
    gt_masks = _load_ground_truth(
        args.gt,
        [name for name, _ in frames],
        width=args.width,
        height=args.height,
    )

    rows: List[BenchRow] = []
    for model_name in models:
        for refinement in refinements:
            rows.append(
                benchmark_configuration(
                    model_name,
                    refinement,
                    frames,
                    gt_masks,
                    seg_width=args.seg_width,
                    smoothing=args.smoothing,
                    warmup=args.warmup,
                    auto_download=not args.no_download,
                )
            )

    cpu = detect_cpu()
    print(
        f"CPU: {cpu} | Source: {source_label} | Frames: {len(frames)} | Working width: {args.seg_width}px\n"
    )
    print(format_markdown_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
