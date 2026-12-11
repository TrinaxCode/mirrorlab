"""Person/background segmentation.

Powers the background-blur, background-replace and privacy filters. Wraps
MediaPipe's ``ImageSegmenter`` and normalises its output shapes
(binary ``selfie_segmenter`` and 6-class ``selfie_multiclass`` confidence masks,
or ``category_mask``) into a single continuous float mask in ``[0, 1]`` where 1
means "person".

Edge refinement keeps the soft probability mask instead of hard-thresholding it:
small pinholes are closed on the high-confidence core only, disconnected blobs
below a configurable fraction of the largest blob are suppressed (keeping a
second person in frame), and a fast luminance-guided filter (implemented with
``cv2.boxFilter``, no ``opencv-contrib`` dependency) sharpens boundaries at the
mask's working resolution before upsampling.

Segmentation is optional: when the model or the runtime is missing, every
consumer degrades to a sensible default (whole-frame blur, full-frame
pixelation) instead of failing. When the optional ``multiclass`` model is
unavailable, :class:`SelfieSegmenter` falls back to ``selfie_segmenter`` and
records the reason in :attr:`SelfieSegmenter.reason` and
:attr:`SelfieSegmenter.reason_code`.

A frame whose inference fails reuses the previous mask, so one hiccup does not
flash the whole picture. That reuse is bounded: after
:data:`STALE_MASK_MAX_FAILURES` consecutive failures, or once the last good mask
is older than :data:`STALE_MASK_MAX_AGE` seconds, :meth:`SelfieSegmenter.process`
returns ``None``. The background stage then fails closed (whole-frame blur), so a
mask from where you *were* can never reveal the room where you *are*.
"""

from __future__ import annotations

import threading
import time
from contextlib import suppress
from typing import Any, Callable, Dict, Optional, Tuple

import cv2
import numpy as np

from ..utils.logging import get_logger
from .models import ensure_model, last_download_error

__all__ = [
    "SEGMENTATION_MODEL_KEYS",
    "STALE_MASK_MAX_AGE",
    "STALE_MASK_MAX_FAILURES",
    "SelfieSegmenter",
    "create_segmenter",
    "extract_person_mask",
    "guided_filter",
    "refine_mask",
    "resolve_model_key",
]

log = get_logger("segmentation")

#: Consecutive failed frames that may still reuse the last good mask (~1/6 s at 30 fps).
STALE_MASK_MAX_FAILURES = 5
#: Seconds after which the last good mask is too old to reuse, whatever the count.
STALE_MASK_MAX_AGE = 0.5

#: Studio setting name -> model registry key in :mod:`mirrorlab.detectors.models`.
SEGMENTATION_MODEL_KEYS: Dict[str, str] = {
    "selfie": "selfie_segmenter",
    "multiclass": "selfie_multiclass",
}


def resolve_model_key(model: str) -> str:
    """Map a setting value (``selfie``, ``multiclass``) or raw key to a model registry key."""
    return SEGMENTATION_MODEL_KEYS.get(model, model)


def _luminance(guide: np.ndarray, size: Optional[Tuple[int, int]] = None) -> np.ndarray:
    """Convert a BGR or single-channel image to float32 luminance in ``[0, 1]``."""
    if guide.ndim == 3:
        gray = cv2.cvtColor(guide[..., :3], cv2.COLOR_BGR2GRAY) if guide.shape[2] >= 3 else guide[..., 0]
    else:
        gray = guide
    if size is not None and (gray.shape[1], gray.shape[0]) != size:
        interp = cv2.INTER_AREA if size[0] < gray.shape[1] else cv2.INTER_LINEAR
        gray = cv2.resize(gray, size, interpolation=interp)
    luma = gray.astype(np.float32, copy=False)
    if gray.dtype == np.uint8 or (luma.size > 0 and float(np.max(luma)) > 1.0):
        luma = luma * (1.0 / 255.0)
    return np.clip(luma, 0.0, 1.0)


def guided_filter(
    guide: np.ndarray,
    mask: np.ndarray,
    radius: int = 4,
    eps: float = 1e-3,
) -> np.ndarray:
    """Fast edge-preserving guided filter using ``cv2.boxFilter`` (no opencv-contrib).

    Refines ``mask`` at its own working resolution using the luminance of ``guide``
    so alpha transitions snap to real foreground/background edges without creating
    the halo of a plain Gaussian blur.
    """
    p = np.clip(np.asarray(mask, dtype=np.float32), 0.0, 1.0)
    if p.ndim == 3:
        p = p[..., 0]
    if p.size == 0 or radius <= 0:
        return p

    h, w = p.shape[:2]
    i_img = _luminance(guide, size=(w, h))
    ksize = (2 * int(radius) + 1, 2 * int(radius) + 1)

    mean_i = cv2.boxFilter(i_img, cv2.CV_32F, ksize)
    mean_p = cv2.boxFilter(p, cv2.CV_32F, ksize)
    mean_ip = cv2.boxFilter(i_img * p, cv2.CV_32F, ksize)
    cov_ip = mean_ip - mean_i * mean_p

    mean_ii = cv2.boxFilter(i_img * i_img, cv2.CV_32F, ksize)
    var_i = np.maximum(mean_ii - mean_i * mean_i, 0.0)

    a = cov_ip / (var_i + float(eps))
    b = mean_p - a * mean_i

    mean_a = cv2.boxFilter(a, cv2.CV_32F, ksize)
    mean_b = cv2.boxFilter(b, cv2.CV_32F, ksize)

    q = mean_a * i_img + mean_b
    return np.clip(q, 0.0, 1.0).astype(np.float32, copy=False)


def refine_mask(
    mask: np.ndarray,
    feather: int = 9,
    threshold: float = 0.5,
    keep_largest: bool = True,
    *,
    guide: Optional[np.ndarray] = None,
    guided_radius: int = 4,
    guided_eps: float = 1e-3,
    min_blob_ratio: float = 0.15,
    output_size: Optional[Tuple[int, int]] = None,
) -> np.ndarray:
    """Clean a raw probability mask into a soft alpha channel.

    Preserves continuous probabilities at object boundaries rather than
    hard-thresholding the entire mask:

    1. Connected-component pruning (when ``keep_largest`` is enabled) retains every
       blob whose area is at least ``min_blob_ratio`` of the largest blob, so a
       second person in frame stays while small background noise is removed.
    2. Morphological hole-closing operates on the high-confidence core only,
       filling interior pinholes without binarising the outer silhouette.
    3. When ``guide`` is supplied, a fast luminance-guided filter sharpens edges at
       working resolution; otherwise an optional gentle Gaussian feather is applied.
    4. When ``output_size`` ``(width, height)`` is supplied, the refined mask is
       upsampled after working-resolution refinement.
    """
    if mask is None or mask.size == 0:
        return mask

    prob = np.clip(np.asarray(mask, dtype=np.float32), 0.0, 1.0)
    if prob.ndim == 3:
        prob = prob[..., 0]

    core = (prob > float(threshold)).astype(np.uint8)
    if keep_largest and core.any():
        count, labels, stats, _ = cv2.connectedComponentsWithStats(core, connectivity=8)
        if count > 2:
            areas = stats[1:, cv2.CC_STAT_AREA]
            largest_area = int(areas.max())
            min_area = max(1, round(largest_area * max(0.0, float(min_blob_ratio))))
            keep_labels = np.where(areas >= min_area)[0] + 1
            if len(keep_labels) < count - 1:
                kept = np.isin(labels, keep_labels).astype(np.uint8)
                dropped = ((labels > 0) & (kept == 0)).astype(np.uint8)
                dilate_k = max(3, max(int(feather), 2 * int(guided_radius) + 1) | 1)
                dilate_kernel = np.ones((dilate_k, dilate_k), np.uint8)
                dropped_zone = cv2.dilate(dropped, dilate_kernel)
                kept_zone = cv2.dilate(kept, dilate_kernel)
                suppress_zone = (dropped > 0) | ((dropped_zone > 0) & (kept_zone == 0))
                prob = np.where(suppress_zone, 0.0, prob).astype(np.float32, copy=False)
                core = kept

    # Privacy floor: soft probabilities survive only in a narrow band around the
    # confident core. A far-away mid-probability plateau is the real room, and
    # keeping it would let it show through the replacement background.
    band_k = max(3, max(int(feather), 2 * int(guided_radius) + 1) | 1)
    if core.any():
        band = cv2.dilate(core, np.ones((band_k, band_k), np.uint8)) > 0
    else:
        band = np.zeros(core.shape, dtype=bool)
    prob = np.where(band, prob, 0.0).astype(np.float32, copy=False)

    # Close small interior pinholes on the confident core only, keeping outer edges soft.
    if core.any():
        closed_core = cv2.morphologyEx(core, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        holes = (closed_core > 0) & (core == 0)
        if holes.any():
            prob = np.where(holes, 1.0, prob).astype(np.float32, copy=False)

    if guide is not None and guided_radius > 0:
        alpha = guided_filter(guide, prob, radius=guided_radius, eps=guided_eps)
    elif feather > 1:
        k = int(feather) | 1
        alpha = cv2.GaussianBlur(prob, (k, k), 0)
    else:
        alpha = prob

    alpha = np.clip(alpha, 0.0, 1.0)
    if output_size is not None:
        out_w, out_h = int(output_size[0]), int(output_size[1])
        if (alpha.shape[1], alpha.shape[0]) != (out_w, out_h):
            alpha = cv2.resize(alpha, (out_w, out_h), interpolation=cv2.INTER_LINEAR)
            alpha = np.clip(alpha, 0.0, 1.0)
    return alpha.astype(np.float32, copy=False)


def _as_prob_array(mask_obj: Any) -> np.ndarray:
    raw = mask_obj.numpy_view() if hasattr(mask_obj, "numpy_view") else mask_obj
    arr = np.asarray(raw, dtype=np.float32)
    if arr.size > 0 and float(arr.max()) > 1.0:
        arr = arr * (1.0 / 255.0)
    return arr


def extract_person_mask(
    result: object,
    *,
    multiclass: bool = False,
    hair_weight: float = 1.0,
) -> Optional[np.ndarray]:
    """Normalise MediaPipe's mask representations into one float32 array in ``[0, 1]``.

    Handles:
    * 6-class ``selfie_multiclass`` outputs (``confidence_masks`` of length 6 or a
      packed 6-channel array where class 0 is background and class 1 is hair):
      computes ``1 - background_prob`` with optional ``hair_weight`` adjustment.
    * Binary ``selfie_segmenter`` outputs (single-channel person probability or
      2-channel ``[background, person]``).
    * Fallback ``category_mask`` outputs.
    """
    confidence = getattr(result, "confidence_masks", None)
    if confidence:
        if len(confidence) >= 2:
            # Multiclass (6 masks: bg, hair, body-skin, face-skin, clothes, others)
            # or 2-mask [background, person].
            bg = np.squeeze(_as_prob_array(confidence[0]))
            person = 1.0 - bg
            if hair_weight != 1.0 and (multiclass or len(confidence) >= 6):
                hair = np.squeeze(_as_prob_array(confidence[1]))
                person = person + (float(hair_weight) - 1.0) * hair
            return np.clip(person, 0.0, 1.0).astype(np.float32, copy=False)

        array = _as_prob_array(confidence[0])
        if array.ndim == 3:
            channels = array.shape[-1]
            if channels == 1:
                mask = array[..., 0]
            elif channels == 2:
                # Channel 0 is background, channel 1 is person.
                mask = array[..., 1]
            elif channels >= 6 or multiclass:
                mask = 1.0 - array[..., 0]
                if hair_weight != 1.0:
                    mask = mask + (float(hair_weight) - 1.0) * array[..., 1]
            else:
                mask = array[..., 1]
        else:
            mask = array
        return np.clip(mask, 0.0, 1.0).astype(np.float32, copy=False)

    category = getattr(result, "category_mask", None)
    if category is not None:
        raw = category.numpy_view() if hasattr(category, "numpy_view") else category
        array = np.squeeze(np.asarray(raw, dtype=np.float32))
        # Label 0 is background, everything else is the person.
        return (array > 0).astype(np.float32)

    return None


class SelfieSegmenter:
    """MediaPipe ``ImageSegmenter`` wrapper producing a person alpha mask.

    Attributes:
        available: Whether inference can run at all.
        requested_model: Resolved model key requested by the caller.
        active_model: Resolved model key currently loaded (may differ on fallback).
        fell_back: ``True`` when ``selfie_multiclass`` fell back to ``selfie_segmenter``.
        reason: Why it cannot run or why it fell back, in words (empty when healthy).
        reason_code: Stable code: ``runtime_unavailable``, ``model_download_failed``,
            ``model_missing``, ``init_failed`` or ``model_fallback``.
        consecutive_failures: Frames in a row whose inference failed.
        last_error: The most recent per-frame failure, for diagnostics.
    """

    def __init__(
        self,
        auto_download: bool = True,
        model_key: str = "selfie_segmenter",
        feather: int = 9,
        clock: Optional[Callable[[], float]] = None,
        *,
        guided_radius: int = 4,
        guided_eps: float = 1e-3,
        min_blob_ratio: float = 0.15,
        keep_largest: bool = True,
        hair_weight: float = 1.0,
    ) -> None:
        resolved_key = resolve_model_key(model_key)
        self.available = False
        self.requested_model = resolved_key
        self.active_model = ""
        self.fell_back = False
        self.reason = ""
        self.reason_code = ""
        self.consecutive_failures = 0
        self.last_error = ""
        self._segmenter: Any = None
        self._lock = threading.Lock()
        self._feather = int(feather)
        self._guided_radius = int(guided_radius)
        self._guided_eps = float(guided_eps)
        self._min_blob_ratio = float(min_blob_ratio)
        self._keep_largest = bool(keep_largest)
        self._hair_weight = float(hair_weight)
        self._clock = clock or time.monotonic
        self._last_mask: Optional[np.ndarray] = None
        self._last_mask_at = 0.0
        self._expiry_logged = False
        self._degraded = False

        try:
            from mediapipe.tasks.python import BaseOptions, vision
        except Exception as exc:  # pragma: no cover - environment dependent
            self.reason = f"MediaPipe Tasks API unavailable ({exc})"
            self.reason_code = "runtime_unavailable"
            log.info("Segmentation disabled: %s", self.reason)
            return

        seg, err_reason, err_code = self._load_model(resolved_key, auto_download, BaseOptions, vision)
        if seg is not None:
            self._segmenter = seg
            self.available = True
            self.active_model = resolved_key
            log.info("Segmentation ready (%s)", resolved_key)
            return

        if resolved_key == "selfie_multiclass":
            fb_seg, fb_reason, _fb_code = self._load_model(
                "selfie_segmenter", auto_download, BaseOptions, vision
            )
            if fb_seg is not None:
                self._segmenter = fb_seg
                self.available = True
                self.active_model = "selfie_segmenter"
                self.fell_back = True
                self.reason = f"multiclass model unavailable ({err_reason}); fell back to selfie_segmenter"
                self.reason_code = "model_fallback"
                log.warning("Segmentation fallback: %s", self.reason)
                return
            self.reason = f"{err_reason}; fallback selfie_segmenter unavailable ({fb_reason})"
            self.reason_code = err_code
            log.info("Segmentation disabled: %s", self.reason)
            return

        self.reason = err_reason
        self.reason_code = err_code
        log.info("Segmentation disabled: %s", self.reason)

    @staticmethod
    def _load_model(
        key: str,
        auto_download: bool,
        base_options_cls: Any,
        vision_mod: Any,
    ) -> Tuple[Optional[Any], str, str]:
        path = ensure_model(key, auto_download=auto_download)
        if path is None:
            error = last_download_error(key) if auto_download else None
            if error:
                summary = " ".join(line.strip() for line in error.splitlines() if line.strip())
                return None, f"model {key} could not be downloaded: {summary}", "model_download_failed"
            return None, f"model {key} is not cached", "model_missing"

        try:
            options = vision_mod.ImageSegmenterOptions(
                base_options=base_options_cls(model_asset_path=str(path)),
                running_mode=vision_mod.RunningMode.VIDEO,
                output_confidence_masks=True,
                output_category_mask=False,
            )
            return vision_mod.ImageSegmenter.create_from_options(options), "", ""
        except Exception as exc:  # pragma: no cover - environment dependent
            log.warning("Segmentation init failed for %s: %s", key, exc)
            return None, str(exc), "init_failed"

    def process_raw(self, frame_bgr: np.ndarray, timestamp_ms: int) -> Optional[np.ndarray]:
        """Run inference and return the unrefined person probability mask in ``[0, 1]``."""
        if not self.available or self._segmenter is None:
            return None
        import mediapipe as mp

        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
        with self._lock:
            try:
                result = self._segmenter.segment_for_video(image, int(timestamp_ms))
            except Exception as exc:
                log.debug("Segmentation frame failed: %s", exc)
                return None
        return self._extract(result)

    def process(self, frame_bgr: np.ndarray, timestamp_ms: int) -> Optional[np.ndarray]:
        """Return a soft, edge-refined person mask in ``[0, 1]`` at frame resolution."""
        if not self.available or self._segmenter is None:
            return None
        import mediapipe as mp

        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
        with self._lock:
            try:
                result = self._segmenter.segment_for_video(image, int(timestamp_ms))
            except Exception as exc:
                log.debug("Segmentation frame failed: %s", exc)
                return self._fallback(str(exc))

        mask = self._extract(result)
        if mask is None:
            return self._fallback("no mask in the segmentation result")

        height, width = frame_bgr.shape[:2]
        refined = refine_mask(
            mask,
            feather=self._feather,
            keep_largest=self._keep_largest,
            guide=frame_bgr,
            guided_radius=self._guided_radius,
            guided_eps=self._guided_eps,
            min_blob_ratio=self._min_blob_ratio,
            output_size=(width, height),
        )
        self._last_mask = refined
        self._last_mask_at = self._clock()
        if self._expiry_logged:
            log.info("Segmentation recovered after %d failed frames", self.consecutive_failures)
        self.consecutive_failures = 0
        self._expiry_logged = False
        self._degraded = False
        return refined

    @property
    def degraded(self) -> bool:
        """``True`` while the latest :meth:`process` call returned ``None`` because of failures.

        It reflects observed calls only: it clears on the next success or on
        :meth:`reset`, and never turns true just because time passed.
        """
        return self._degraded

    def reset(self) -> None:
        """Forget the failure streak; call it when the segmenter is not in use."""
        self.consecutive_failures = 0
        self._expiry_logged = False
        self._degraded = False

    def _mask_expired(self) -> bool:
        return (
            self._last_mask is None
            or self.consecutive_failures > STALE_MASK_MAX_FAILURES
            or (self._clock() - self._last_mask_at) > STALE_MASK_MAX_AGE
        )

    def _fallback(self, error: str) -> Optional[np.ndarray]:
        """The mask to use for a failed frame: the last one while it is fresh, else ``None``."""
        self.consecutive_failures += 1
        self.last_error = error
        if self._mask_expired():
            self._degraded = True
            if not self._expiry_logged:
                self._expiry_logged = True
                log.warning("Segmentation keeps failing (%s); hiding the whole background", error)
            return None
        self._degraded = False
        return self._last_mask

    def _extract(self, result: object) -> Optional[np.ndarray]:
        """Normalise MediaPipe's several mask representations into one array."""
        return extract_person_mask(
            result,
            multiclass=self.active_model == "selfie_multiclass",
            hair_weight=self._hair_weight,
        )

    def close(self) -> None:
        if self._segmenter is not None:
            with suppress(Exception):  # pragma: no cover - already torn down
                self._segmenter.close()
            self._segmenter = None
        self.available = False

    def __enter__(self) -> "SelfieSegmenter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def create_segmenter(
    auto_download: bool = True,
    model_key: str = "selfie_segmenter",
    *,
    feather: int = 9,
    guided_radius: int = 4,
    guided_eps: float = 1e-3,
    min_blob_ratio: float = 0.15,
    keep_largest: bool = True,
    hair_weight: float = 1.0,
) -> SelfieSegmenter:
    """Build a segmenter; the result may report ``available == False``."""
    return SelfieSegmenter(
        auto_download=auto_download,
        model_key=model_key,
        feather=feather,
        guided_radius=guided_radius,
        guided_eps=guided_eps,
        min_blob_ratio=min_blob_ratio,
        keep_largest=keep_largest,
        hair_weight=hair_weight,
    )
