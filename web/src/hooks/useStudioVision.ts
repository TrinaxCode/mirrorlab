/**
 * Render and MediaPipe loop for the browser Studio demo.
 *
 * Uses the existing `VisionEngine` (HandLandmarker, FaceLandmarker,
 * ImageSegmenter), `classifyGesture`, `StudioGestureController` and
 * `StudioCompositor` without touching React state on every frame.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { RefObject } from "react";

import { classifyGesture } from "../lib/gestures";
import { StudioCompositor } from "../lib/studio-canvas";
import {
  StudioGestureController,
  type BackgroundMode,
  type ReactionKind,
  type StudioGestureEvent,
} from "../lib/studio-gestures";
import type { VisionEngine, VisionStage } from "../lib/vision";

export interface HandChipInfo {
  gesture: string;
  progress: number;
}

export interface StudioStatusReadout {
  fps: number;
  width: number;
  height: number;
  handChip: HandChipInfo | null;
}

export interface UseStudioVisionOptions {
  videoRef: RefObject<HTMLVideoElement | null>;
  canvasRef: RefObject<HTMLCanvasElement | null>;
  active: boolean;
  background: BackgroundMode;
  bgImage: HTMLImageElement | null;
  framing: boolean;
  light: boolean;
  gestures: boolean;
  covered: boolean;
  coverText: string;
  onAction: (event: StudioGestureEvent) => void;
}

export interface UseStudioVisionResult {
  stage: VisionStage | null;
  modelError: string | null;
  status: StudioStatusReadout;
  retryModels: () => void;
  spawnReaction: (kind: ReactionKind) => void;
  captureSnapshot: () => Promise<Blob | null>;
}

const EMPTY_STATUS: StudioStatusReadout = {
  fps: 0,
  width: 0,
  height: 0,
  handChip: null,
};

const HUD_INTERVAL_MS = 100;
const PERCEPTION_INTERVAL_MS = 90;

export function useStudioVision(options: UseStudioVisionOptions): UseStudioVisionResult {
  const {
    videoRef,
    canvasRef,
    active,
    background,
    bgImage,
    framing,
    light,
    gestures,
    covered,
    coverText,
    onAction,
  } = options;

  const [engine, setEngine] = useState<VisionEngine | null>(null);
  const [stage, setStage] = useState<VisionStage | null>(null);
  const [modelError, setModelError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState<StudioStatusReadout>(EMPTY_STATUS);

  const compositorRef = useRef<StudioCompositor | null>(null);
  const stateRef = useRef({ background, bgImage, framing, light, gestures, covered, coverText });
  const onActionRef = useRef(onAction);

  useEffect(() => {
    stateRef.current = { background, bgImage, framing, light, gestures, covered, coverText };
    onActionRef.current = onAction;
  }, [background, bgImage, framing, light, gestures, covered, coverText, onAction]);

  // Lazy-load MediaPipe models only once the user turns the camera on.
  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    import("../lib/vision")
      .then(({ VisionEngine: Engine }) => {
        if (!cancelled) setStage("wasm");
        return Engine.create({
          onProgress: (progress) => {
            if (!cancelled) setStage(progress.stage);
          },
        });
      })
      .then((created) => {
        if (cancelled) {
          created.close();
          return;
        }
        setEngine(created);
        setStage("ready");
      })
      .catch((caught: unknown) => {
        if (cancelled) return;
        setModelError(caught instanceof Error ? caught.message : String(caught));
        setStage(null);
      });

    return () => {
      cancelled = true;
    };
  }, [active, attempt]);

  // Release WASM/GPU resources when unmounting or reloading models.
  useEffect(() => {
    if (!engine) return;
    return () => {
      engine.close();
    };
  }, [engine]);

  // Main render + inference loop. Runs whenever the camera is live so preview
  // works immediately even while MediaPipe models finish downloading.
  useEffect(() => {
    if (!active) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const compositor = compositorRef.current ?? new StudioCompositor();
    compositorRef.current = compositor;
    compositor.reset();

    const controller = new StudioGestureController({ enabled: stateRef.current.gestures });

    let raf = 0;
    let cancelled = false;
    let lastVideoTime = -1;
    let lastPerceptionAt = 0;
    let lastHudAt = 0;
    let frameCount = 0;
    let fpsWindowStart = performance.now();
    let fps = 0;
    let lastFace: ReturnType<VisionEngine["detect"]>["faceLandmarks"] = null;
    let lastMask: ReturnType<VisionEngine["detect"]>["mask"] = null;
    let segmenterRequested = false;

    const loop = (now: number) => {
      if (cancelled) return;
      raf = requestAnimationFrame(loop);

      const video = videoRef.current;
      if (!video || video.videoWidth === 0 || video.videoHeight === 0) return;

      const width = video.videoWidth;
      const height = video.videoHeight;
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }

      frameCount += 1;
      const elapsed = now - fpsWindowStart;
      if (elapsed >= 500) {
        fps = (frameCount * 1000) / elapsed;
        frameCount = 0;
        fpsWindowStart = now;
      }

      const current = stateRef.current;
      const isNewFrame = video.currentTime !== lastVideoTime;
      if (isNewFrame) lastVideoTime = video.currentTime;

      const needsMask = current.background !== "off" && !current.covered;
      if (engine && needsMask && !engine.segmenterReady && !segmenterRequested) {
        segmenterRequested = true;
        void engine.loadSegmenter().catch(() => {
          segmenterRequested = false;
        });
      }

      if (engine && isNewFrame && (now - lastPerceptionAt >= PERCEPTION_INTERVAL_MS || needsMask)) {
        const runFaceOrHands = now - lastPerceptionAt >= PERCEPTION_INTERVAL_MS;
        if (runFaceOrHands) lastPerceptionAt = now;

        const detection = engine.detect(video, now, {
          face: runFaceOrHands && current.framing && !current.covered,
          hands: runFaceOrHands && current.gestures,
          mask: needsMask && engine.segmenterReady,
        });

        if (runFaceOrHands) {
          lastFace = detection.faceLandmarks;
        }
        if (needsMask && engine.segmenterReady) {
          lastMask = detection.mask;
        } else if (!needsMask) {
          lastMask = null;
        }

        if (runFaceOrHands) {
          if (current.gestures) {
            controller.enabled = true;
            const matches = detection.hands.map((hand) => {
              const match = classifyGesture(hand);
              return { name: match.name, score: match.score };
            });
            const events = controller.update(matches, now / 1000);
            for (const event of events) {
              onActionRef.current(event);
            }
          } else {
            controller.enabled = false;
            controller.reset();
          }
        }
      }

      compositor.render({
        ctx,
        video,
        width,
        height,
        background: current.background,
        bgImage: current.bgImage,
        mask: lastMask,
        faceLandmarks: lastFace,
        framing: current.framing,
        light: current.light,
        covered: current.covered,
        coverText: current.coverText,
        nowMs: now,
      });

      if (now - lastHudAt >= HUD_INTERVAL_MS) {
        lastHudAt = now;
        const gestureName = current.gestures ? controller.gesture : "";
        const handChip = gestureName
          ? { gesture: gestureName, progress: controller.progress }
          : null;
        setStatus({ fps, width, height, handChip });
      }
    };

    raf = requestAnimationFrame(loop);
    return () => {
      cancelled = true;
      cancelAnimationFrame(raf);
      controller.reset();
    };
  }, [active, engine, videoRef, canvasRef]);

  const spawnReaction = useCallback((kind: ReactionKind) => {
    const compositor = compositorRef.current ?? new StudioCompositor();
    compositorRef.current = compositor;
    compositor.spawnReaction(kind, performance.now());
  }, []);

  const captureSnapshot = useCallback(async (): Promise<Blob | null> => {
    const canvas = canvasRef.current;
    if (!canvas || canvas.width < 2 || canvas.height < 2) return null;
    return new Promise<Blob | null>((resolve) => {
      canvas.toBlob((blob) => resolve(blob), "image/png");
    });
  }, [canvasRef]);

  const retryModels = useCallback(() => {
    setModelError(null);
    setStage("wasm");
    setEngine((current) => {
      current?.close();
      return null;
    });
    setAttempt((value) => value + 1);
  }, []);

  return useMemo(
    () => ({
      stage: active ? stage : null,
      modelError: active ? modelError : null,
      status: active ? status : EMPTY_STATUS,
      retryModels,
      spawnReaction,
      captureSnapshot,
    }),
    [active, stage, modelError, status, retryModels, spawnReaction, captureSnapshot],
  );
}
