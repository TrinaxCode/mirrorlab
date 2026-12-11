"""Tests for soft person masks, guided filtering, temporal smoothing, and model selection.

Deterministic and completely offline: no camera, no network, no display, and no
real model files are required.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import List, Optional

import cv2
import numpy as np
import pytest

from mirrorlab.detectors import segmentation
from mirrorlab.detectors.segmentation import (
    SelfieSegmenter,
    extract_person_mask,
    guided_filter,
    refine_mask,
    resolve_model_key,
)
from mirrorlab.studio.background import BackgroundProcessor, TemporalMask
from mirrorlab.studio.pipeline import StudioPipeline
from mirrorlab.studio.settings import SEGMENTATION_MODELS, StudioSettings


class _FakeMask:
    def __init__(self, array: np.ndarray) -> None:
        self._array = np.asarray(array, dtype=np.float32)

    def numpy_view(self) -> np.ndarray:
        return self._array


class _FakeResult:
    def __init__(self, masks: List[np.ndarray]) -> None:
        self.confidence_masks = [_FakeMask(m) for m in masks]
        self.category_mask = None


# --------------------------------------------------------------------------- #
# Soft edges, guided filter, core hole-closing, multi-person blobs
# --------------------------------------------------------------------------- #
class TestSoftMaskRefinement:
    def test_soft_edge_values_exist_between_0_and_1_at_boundaries(self):
        height, width = 64, 96
        guide = np.full((height, width, 3), 30, dtype=np.uint8)
        guide[:, :44] = 220
        # Soft ramp across columns 44..52
        for idx, col in enumerate(range(44, 52)):
            val = round(220 - (idx + 1) * (190 / 9.0))
            guide[:, col] = val

        prob = np.zeros((height, width), dtype=np.float32)
        prob[:, :44] = 1.0
        for idx, col in enumerate(range(44, 52)):
            prob[:, col] = 1.0 - (idx + 1) / 9.0

        refined = refine_mask(prob, guide=guide, guided_radius=3, guided_eps=1e-3)
        boundary = refined[:, 42:54]
        intermediate = (boundary > 0.05) & (boundary < 0.95)
        assert intermediate.any(), "boundary should contain soft alpha values strictly between 0 and 1"
        assert float(refined[:, :36].mean()) > 0.95
        assert float(refined[:, 60:].mean()) < 0.05

    def test_core_hole_closing_fills_interior_pinhole_without_binarising_edges(self):
        mask = np.zeros((64, 64), dtype=np.float32)
        mask[12:52, 12:52] = 1.0
        # Soft outer ring around the person
        mask[11, 12:52] = 0.4
        mask[52, 12:52] = 0.4
        mask[12:52, 11] = 0.4
        mask[12:52, 52] = 0.4
        # Interior pinhole inside the solid core
        mask[30:33, 30:33] = 0.0

        refined = refine_mask(mask, feather=1, keep_largest=True)
        assert float(refined[31, 31]) > 0.9, "interior pinhole should be closed"
        assert 0.3 <= float(refined[11, 32]) <= 0.5, "soft outer boundary must not be hard-thresholded"

    def test_guided_filter_preserves_step_edge_better_than_plain_blur(self):
        height, width = 96, 128
        edge_x = 64
        # Crisp synthetic foreground/background luminance step
        guide = np.full((height, width, 3), 25, dtype=np.uint8)
        guide[:, :edge_x] = 230

        gt = np.zeros((height, width), dtype=np.float32)
        gt[:, :edge_x] = 1.0

        # Deterministic noisy step mask (must denoise flat regions while keeping the edge sharp)
        rng = np.random.default_rng(42)
        noisy = np.clip(gt + rng.normal(0.0, 0.08, gt.shape).astype(np.float32), 0.0, 1.0)

        guided = guided_filter(guide, noisy, radius=4, eps=1e-3)
        plain_blur = cv2.GaussianBlur(noisy, (9, 9), 0)

        # Compare L1 error in a band around the step edge
        band = slice(edge_x - 10, edge_x + 10)
        guided_err = float(np.abs(guided[:, band] - gt[:, band]).mean())
        blur_err = float(np.abs(plain_blur[:, band] - gt[:, band]).mean())
        assert (
            guided_err < blur_err * 0.5
        ), f"guided filter error ({guided_err:.4f}) should be much lower than plain blur ({blur_err:.4f})"
        # Guided filter keeps a much sharper step drop right at edge_x
        guided_drop = float(guided[:, edge_x - 1].mean() - guided[:, edge_x].mean())
        blur_drop = float(plain_blur[:, edge_x - 1].mean() - plain_blur[:, edge_x].mean())
        assert guided_drop > blur_drop * 3.0

    def test_refine_mask_upsamples_after_working_resolution_refinement(self):
        mask = np.zeros((60, 80), dtype=np.float32)
        mask[:, :40] = 1.0
        guide = np.zeros((180, 240, 3), dtype=np.uint8)
        guide[:, :120] = 200

        refined = refine_mask(mask, guide=guide, guided_radius=3, output_size=(240, 180))
        assert refined.shape == (180, 240)
        assert refined.dtype == np.float32
        assert float(refined.min()) >= 0.0 and float(refined.max()) <= 1.0
        assert float(refined[:, :100].mean()) > 0.95
        assert float(refined[:, 140:].mean()) < 0.05

    def test_two_person_mask_keeps_both_blobs_and_drops_small_speck(self):
        mask = np.zeros((100, 160), dtype=np.float32)
        # Person 1: 40x40 = 1600 px
        mask[30:70, 15:55] = 1.0
        # Person 2: 30x30 = 900 px (56% of person 1)
        mask[35:65, 95:125] = 1.0
        # Stray background artifact: 4x4 = 16 px (1% of person 1)
        mask[5:9, 145:149] = 1.0

        refined = refine_mask(mask, feather=1, keep_largest=True, min_blob_ratio=0.15)
        assert float(refined[50, 35]) > 0.9, "primary person must be kept"
        assert float(refined[50, 110]) > 0.9, "second person above min_blob_ratio must be kept"
        assert float(refined[7, 147]) < 0.1, "tiny noise blob below min_blob_ratio must be dropped"

        # Raising min_blob_ratio above 0.56 drops the smaller second blob
        strict = refine_mask(mask, feather=1, keep_largest=True, min_blob_ratio=0.8)
        assert float(strict[50, 35]) > 0.9
        assert float(strict[50, 110]) < 0.1


# --------------------------------------------------------------------------- #
# Temporal stability
# --------------------------------------------------------------------------- #
class TestTemporalStability:
    def test_temporal_smoothing_converges_on_static_frame(self):
        frame = np.full((32, 32, 3), 120, dtype=np.uint8)
        temporal = TemporalMask(smoothing=0.65)
        temporal.update(np.zeros((32, 32), dtype=np.float32), frame=frame)

        values = []
        target = np.ones((32, 32), dtype=np.float32)
        for _ in range(12):
            out = temporal.update(target, frame=frame)
            values.append(float(out[16, 16]))

        assert all(values[i] < values[i + 1] for i in range(len(values) - 1))
        assert values[0] < 0.5
        assert values[-1] > 0.95

    def test_temporal_smoothing_cuts_flicker_on_static_frame(self):
        frame = np.full((32, 32, 3), 90, dtype=np.uint8)
        temporal = TemporalMask(smoothing=0.75)
        temporal.update(np.full((32, 32), 0.5, dtype=np.float32), frame=frame)

        outputs = []
        for idx in range(10):
            val = 0.8 if idx % 2 == 0 else 0.2
            out = temporal.update(np.full((32, 32), val, dtype=np.float32), frame=frame)
            outputs.append(float(out[16, 16]))

        # Raw peak-to-peak swing is 0.6; smoothed swing should be strongly damped
        swing = max(outputs[-4:]) - min(outputs[-4:])
        assert swing < 0.25

    def test_temporal_smoothing_reacts_to_frame_motion_without_ghosting(self):
        frame0 = np.full((40, 80, 3), 20, dtype=np.uint8)
        frame0[:, :40] = 220
        mask0 = np.zeros((40, 80), dtype=np.float32)
        mask0[:, :40] = 1.0

        # Subject moves sharply from left half to right half
        frame1 = np.full((40, 80, 3), 20, dtype=np.uint8)
        frame1[:, 40:] = 220
        mask1 = np.zeros((40, 80), dtype=np.float32)
        mask1[:, 40:] = 1.0

        moving = TemporalMask(smoothing=0.8)
        moving.update(mask0, frame=frame0)
        moved_out = moving.update(mask1, frame=frame1)

        static = TemporalMask(smoothing=0.8)
        static.update(mask0, frame=frame0)
        static_out = static.update(mask1, frame=frame0)

        # With real frame motion, vacated left drops quickly and new right rises quickly
        assert float(moved_out[:, :30].mean()) < 0.15
        assert float(moved_out[:, 50:].mean()) > 0.85
        # Compared to static frame, motion releases smoothing dramatically
        assert float(moved_out[:, 50:].mean()) > float(static_out[:, 50:].mean()) + 0.5

    def test_zero_mask_smoothing_disables_temporal_blend(self):
        frame = np.full((16, 16, 3), 100, dtype=np.uint8)
        temporal = TemporalMask(smoothing=0.0)
        temporal.update(np.zeros((16, 16), dtype=np.float32), frame=frame)
        out = temporal.update(np.ones((16, 16), dtype=np.float32), frame=frame)
        assert float(out.min()) == 1.0

    def test_background_processor_respects_smoothing(self):
        frame = np.full((32, 32, 3), 200, dtype=np.uint8)
        proc = BackgroundProcessor(mode="black", smoothing=0.7)
        proc.apply(frame, np.ones((32, 32), dtype=np.float32))
        out = proc.apply(frame, np.zeros((32, 32), dtype=np.float32))
        # Static frame with smoothing=0.7 keeps substantial previous alpha (~0.7 * 200 = 140)
        assert float(out.mean()) > 100.0


# --------------------------------------------------------------------------- #
# Multiclass extraction & fallback
# --------------------------------------------------------------------------- #
class TestModelChoiceAndFallback:
    def test_resolve_model_key(self):
        assert resolve_model_key("selfie") == "selfie_segmenter"
        assert resolve_model_key("multiclass") == "selfie_multiclass"
        assert resolve_model_key("selfie_segmenter") == "selfie_segmenter"
        assert resolve_model_key("selfie_multiclass") == "selfie_multiclass"

    def test_multiclass_extract_uses_one_minus_background(self):
        bg = np.full((16, 16, 1), 0.9, dtype=np.float32)
        bg[:, :8, 0] = 0.1
        hair = np.zeros((16, 16, 1), dtype=np.float32)
        body = np.zeros((16, 16, 1), dtype=np.float32)
        face = np.zeros((16, 16, 1), dtype=np.float32)
        clothes = 1.0 - bg
        others = np.zeros((16, 16, 1), dtype=np.float32)

        result = _FakeResult([bg, hair, body, face, clothes, others])
        mask = extract_person_mask(result, multiclass=True)
        assert mask is not None
        assert mask.shape == (16, 16)
        assert mask[4, 4] == pytest.approx(0.9, abs=1e-5)
        assert mask[4, 12] == pytest.approx(0.1, abs=1e-5)

    def test_multiclass_extract_supports_hair_weighting(self):
        bg = np.full((8, 8, 1), 0.5, dtype=np.float32)
        hair = np.zeros((8, 8, 1), dtype=np.float32)
        hair[:4, :, 0] = 0.4
        zeros = np.zeros((8, 8, 1), dtype=np.float32)

        result = _FakeResult([bg, hair, zeros, zeros, zeros, zeros])
        weighted = extract_person_mask(result, multiclass=True, hair_weight=1.25)
        assert weighted is not None
        # Top half has hair=0.4 -> 0.5 + 0.25 * 0.4 = 0.6
        assert weighted[2, 2] == pytest.approx(0.6, abs=1e-5)
        # Bottom half has hair=0.0 -> stays 0.5
        assert weighted[6, 2] == pytest.approx(0.5, abs=1e-5)

    def test_multiclass_falls_back_to_selfie_and_reports_reason(self, monkeypatch):
        fake_segmenter_instance = object()

        class _FakeBaseOptions:
            def __init__(self, model_asset_path: str) -> None:
                self.model_asset_path = model_asset_path

        class _FakeRunningMode:
            VIDEO = "VIDEO"

        class _FakeImageSegmenterOptions:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

        created_paths: List[str] = []

        class _FakeImageSegmenter:
            @classmethod
            def create_from_options(cls, options: _FakeImageSegmenterOptions) -> object:
                created_paths.append(options.kwargs["base_options"].model_asset_path)
                return fake_segmenter_instance

        fake_vision = types.SimpleNamespace(
            RunningMode=_FakeRunningMode,
            ImageSegmenterOptions=_FakeImageSegmenterOptions,
            ImageSegmenter=_FakeImageSegmenter,
        )
        fake_mp_python = types.SimpleNamespace(BaseOptions=_FakeBaseOptions, vision=fake_vision)
        monkeypatch.setitem(sys.modules, "mediapipe", types.SimpleNamespace())
        monkeypatch.setitem(sys.modules, "mediapipe.tasks", types.SimpleNamespace())
        monkeypatch.setitem(sys.modules, "mediapipe.tasks.python", fake_mp_python)

        def fake_ensure(key: str, auto_download: bool = True) -> Optional[Path]:
            if key == "selfie_multiclass":
                return None
            if key == "selfie_segmenter":
                return Path("/fake/selfie_segmenter.tflite")
            return None

        monkeypatch.setattr(segmentation, "ensure_model", fake_ensure)
        monkeypatch.setattr(
            segmentation,
            "last_download_error",
            lambda key: "Reason: offline" if key == "selfie_multiclass" else None,
        )

        seg = SelfieSegmenter(auto_download=True, model_key="multiclass")
        assert seg.available is True
        assert seg.requested_model == "selfie_multiclass"
        assert seg.active_model == "selfie_segmenter"
        assert seg.fell_back is True
        assert seg.reason_code == "model_fallback"
        assert "multiclass" in seg.reason.lower()
        assert "offline" in seg.reason.lower()
        assert created_paths == [str(Path("/fake/selfie_segmenter.tflite"))]

        # Pipeline surfaces the fallback via StudioState health issues
        settings = StudioSettings.from_mapping({"background": "blur", "segmentation_model": "multiclass"})
        pipeline = StudioPipeline(settings, segmenter=seg)
        issues = pipeline.state.health_snapshot()
        assert any(issue.code == "segmentation_model_fallback" for issue in issues)

    def test_multiclass_unavailable_and_fallback_also_unavailable(self, monkeypatch):
        fake_mp_python = types.SimpleNamespace(BaseOptions=object, vision=object)
        monkeypatch.setitem(sys.modules, "mediapipe", types.SimpleNamespace())
        monkeypatch.setitem(sys.modules, "mediapipe.tasks", types.SimpleNamespace())
        monkeypatch.setitem(sys.modules, "mediapipe.tasks.python", fake_mp_python)
        monkeypatch.setattr(segmentation, "ensure_model", lambda *a, **k: None)
        monkeypatch.setattr(segmentation, "last_download_error", lambda key: None)

        seg = SelfieSegmenter(auto_download=False, model_key="multiclass")
        assert seg.available is False
        assert seg.fell_back is False
        assert seg.reason_code == "model_missing"
        assert "selfie_multiclass" in seg.reason


# --------------------------------------------------------------------------- #
# Settings validation
# --------------------------------------------------------------------------- #
class TestSegmentationModelSettings:
    def test_default_segmentation_model_is_selfie(self):
        assert SEGMENTATION_MODELS == ("selfie", "multiclass")
        assert StudioSettings().segmentation_model == "selfie"

    def test_multiclass_setting_is_valid_and_roundtrips(self):
        settings = StudioSettings.from_mapping({"segmentation_model": "multiclass"})
        assert settings.segmentation_model == "multiclass"
        restored = StudioSettings.from_mapping(json.loads(settings.to_json()))
        assert restored == settings

    @pytest.mark.parametrize("bad_model", ["rvm", "u2net", "", "SELFIE"])
    def test_invalid_segmentation_model_is_rejected(self, bad_model):
        with pytest.raises(ValueError, match="segmentation_model"):
            StudioSettings.from_mapping({"segmentation_model": bad_model})


class TestPrivacyFloor:
    def test_far_background_plateau_is_zeroed_but_edges_stay_soft(self):
        prob = np.zeros((96, 128), np.float32)
        prob[20:76, 30:60] = 1.0  # the person
        prob[10:86, 100:124] = 0.3  # far-away plateau: the real room
        prob[20:76, 60:64] = 0.7  # soft edge next to the person
        alpha = refine_mask(prob, feather=3, guide=np.full((96, 128, 3), 128, np.uint8))
        assert float(alpha[10:86, 100:124].max()) == 0.0
        assert float(alpha[40:56, 36:54].min()) > 0.9
        assert float(alpha[40:56, 60:64].max()) > 0.0  # the soft edge next to the person survives

    def test_plateau_is_zeroed_without_a_guide_too(self):
        prob = np.zeros((64, 64), np.float32)
        prob[20:50, 10:25] = 1.0
        prob[5:60, 45:60] = 0.3
        alpha = refine_mask(prob, feather=5)
        assert float(alpha[5:60, 45:60].max()) == 0.0


class TestFailClosedResetsTemporalHistory:
    def test_recovered_alpha_ignores_the_pre_outage_mask(self):
        proc = BackgroundProcessor(mode="black", smoothing=0.7)
        frame = np.full((48, 64, 3), 128, np.uint8)
        person = np.zeros((48, 64), np.float32)
        person[10:40, 10:30] = 1.0
        for _ in range(3):
            proc.apply(frame, person)
        proc.apply(frame, None)  # fail-closed frame
        empty = np.zeros((48, 64), np.float32)
        out = proc.apply(frame, empty)
        # The first recovered alpha equals the new (empty) mask: all background, no ghost person.
        assert int(out.max()) == 0
