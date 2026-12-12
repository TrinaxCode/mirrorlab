/**
 * 2D canvas compositor for the browser MirrorLab Studio preview.
 *
 * Keeps the same privacy contract as the desktop app:
 * - When `covered` is true, no camera pixels reach the output canvas at all.
 *   The cover card is drawn from scratch with a vertical dark gradient and
 *   centred text, and reactions are never drawn over it.
 * - When a background effect is active and the segmentation mask is not ready
 *   yet, the whole frame blurs so the room is never exposed by accident.
 */

import type { BackgroundMode, ReactionKind } from "./studio-gestures";
import { REACTION_ICONS } from "./studio-gestures";
import type { Landmark, PersonMask } from "./vision";

export interface CropRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface StudioFrameParams {
  ctx: CanvasRenderingContext2D;
  video: HTMLVideoElement;
  width: number;
  height: number;
  background: BackgroundMode;
  bgImage: HTMLImageElement | null;
  mask: PersonMask | null;
  faceLandmarks: readonly Landmark[] | null;
  framing: boolean;
  light: boolean;
  covered: boolean;
  coverText: string;
  nowMs: number;
}

interface FloatingReaction {
  id: number;
  kind: ReactionKind;
  startedMs: number;
  durationMs: number;
  anchorX: number;
  swayPhase: number;
}

const CHROMA_GREEN = "#00b140";
const MASK_SMOOTHING = 0.55;
const REACTION_DURATION_MS = 2200;

/**
 * Draw the desktop-style privacy cover card from scratch: a calm dark vertical
 * gradient with the user's text centred horizontally and vertically.
 */
export function drawCoverCard(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  text: string,
): void {
  const gradient = ctx.createLinearGradient(0, 0, 0, height);
  gradient.addColorStop(0, "rgb(42, 38, 38)");
  gradient.addColorStop(1, "rgb(26, 22, 22)");
  ctx.save();
  ctx.filter = "none";
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, width, height);

  const label = text.trim();
  if (label) {
    let fontSize = Math.max(20, Math.round(width / 19));
    const fontFamily =
      '"Bricolage Grotesque Variable", ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif';
    ctx.font = `600 ${fontSize}px ${fontFamily}`;
    const measured = ctx.measureText(label).width;
    const maxWidth = width * 0.88;
    if (measured > maxWidth && measured > 0) {
      fontSize = Math.max(14, Math.floor(fontSize * (maxWidth / measured)));
      ctx.font = `600 ${fontSize}px ${fontFamily}`;
    }
    ctx.fillStyle = "rgb(220, 214, 214)";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(label, width / 2, height / 2);
  }
  ctx.restore();
}

/**
 * Compute a smooth face-centred crop rectangle in source video pixels.
 * When `framing` is off or no face is detected, eases smoothly back to full frame.
 */
export function nextFramingCrop(
  current: CropRect | null,
  faceLandmarks: readonly Landmark[] | null,
  videoWidth: number,
  videoHeight: number,
  framing: boolean,
  alpha = 0.12,
): CropRect {
  const full: CropRect = { x: 0, y: 0, width: videoWidth, height: videoHeight };
  let target: CropRect = full;

  if (framing && faceLandmarks && faceLandmarks.length > 0) {
    let minX = 1;
    let maxX = 0;
    let minY = 1;
    let maxY = 0;
    for (const point of faceLandmarks) {
      if (point.x < minX) minX = point.x;
      if (point.x > maxX) maxX = point.x;
      if (point.y < minY) minY = point.y;
      if (point.y > maxY) maxY = point.y;
    }
    const faceH = Math.max(0.08, maxY - minY);
    const desiredFaceH = 0.36;
    const zoom = Math.min(1.65, Math.max(1.15, desiredFaceH / faceH));
    const cropW = videoWidth / zoom;
    const cropH = videoHeight / zoom;
    const cx = ((minX + maxX) / 2) * videoWidth;
    // Place the face slightly above centre (upper-third feel).
    const cy = ((minY + maxY) / 2) * videoHeight + cropH * 0.06;
    const x = Math.min(Math.max(0, cx - cropW / 2), videoWidth - cropW);
    const y = Math.min(Math.max(0, cy - cropH / 2), videoHeight - cropH);
    target = { x, y, width: cropW, height: cropH };
  }

  if (!current || current.width <= 0 || current.height <= 0) {
    return target;
  }

  const blend = Math.min(1, Math.max(0.01, alpha));
  return {
    x: current.x + (target.x - current.x) * blend,
    y: current.y + (target.y - current.y) * blend,
    width: current.width + (target.width - current.width) * blend,
    height: current.height + (target.height - current.height) * blend,
  };
}

/**
 * Stateful 2D compositor that reuses offscreen canvases across animation frames
 * to avoid per-frame allocations.
 */
export class StudioCompositor {
  private maskCanvas: HTMLCanvasElement | null = null;
  private maskCtx: CanvasRenderingContext2D | null = null;
  private maskImageData: ImageData | null = null;
  private smoothedMask: Float32Array | null = null;

  private fgCanvas: HTMLCanvasElement | null = null;
  private fgCtx: CanvasRenderingContext2D | null = null;

  private blurCanvas: HTMLCanvasElement | null = null;
  private blurCtx: CanvasRenderingContext2D | null = null;

  private crop: CropRect | null = null;
  private reactions: FloatingReaction[] = [];
  private nextReactionId = 1;

  spawnReaction(kind: ReactionKind, nowMs: number = performance.now()): void {
    const spread = ((this.nextReactionId * 37) % 100) / 100;
    const anchorX = 0.25 + spread * 0.5;
    this.reactions.push({
      id: this.nextReactionId++,
      kind,
      startedMs: nowMs,
      durationMs: REACTION_DURATION_MS,
      anchorX,
      swayPhase: spread * Math.PI * 2,
    });
    if (this.reactions.length > 12) {
      this.reactions.splice(0, this.reactions.length - 12);
    }
  }

  reset(): void {
    this.crop = null;
    this.smoothedMask = null;
    this.reactions = [];
  }

  render(params: StudioFrameParams): void {
    const {
      ctx,
      video,
      width,
      height,
      background,
      bgImage,
      mask,
      faceLandmarks,
      framing,
      light,
      covered,
      coverText,
      nowMs,
    } = params;

    // Privacy shutter always wins and never reads video pixels.
    if (covered) {
      drawCoverCard(ctx, width, height, coverText);
      return;
    }

    const vw = video.videoWidth || width;
    const vh = video.videoHeight || height;
    this.crop = nextFramingCrop(this.crop, faceLandmarks, vw, vh, framing, framing ? 0.12 : 0.18);
    const crop = this.crop;
    const lightFilter = light ? "brightness(1.12) contrast(1.06) saturate(1.04)" : "none";

    if (background === "off") {
      this.drawMirroredVideo(ctx, video, crop, width, height, lightFilter);
    } else if (!mask) {
      // Fail closed: blur the full frame while the segmenter warms up.
      this.drawBlurredVideo(ctx, video, crop, width, height);
    } else {
      this.drawBackground(ctx, video, crop, width, height, background, bgImage);
      this.drawSegmentedForeground(ctx, video, crop, mask, width, height, lightFilter);
    }

    this.drawReactions(ctx, width, height, nowMs);
  }

  private drawMirroredVideo(
    ctx: CanvasRenderingContext2D,
    video: HTMLVideoElement,
    crop: CropRect,
    width: number,
    height: number,
    filter: string,
  ): void {
    ctx.save();
    ctx.filter = filter;
    ctx.translate(width, 0);
    ctx.scale(-1, 1);
    ctx.drawImage(video, crop.x, crop.y, crop.width, crop.height, 0, 0, width, height);
    ctx.restore();
  }

  private drawBlurredVideo(
    ctx: CanvasRenderingContext2D,
    video: HTMLVideoElement,
    crop: CropRect,
    width: number,
    height: number,
  ): void {
    const smallW = Math.max(48, Math.round(width / 10));
    const smallH = Math.max(27, Math.round(height / 10));
    if (!this.blurCanvas) {
      this.blurCanvas = document.createElement("canvas");
      this.blurCtx = this.blurCanvas.getContext("2d");
    }
    if (this.blurCanvas.width !== smallW || this.blurCanvas.height !== smallH) {
      this.blurCanvas.width = smallW;
      this.blurCanvas.height = smallH;
    }
    const bctx = this.blurCtx;
    if (bctx) {
      bctx.save();
      bctx.filter = "blur(4px)";
      bctx.translate(smallW, 0);
      bctx.scale(-1, 1);
      bctx.drawImage(video, crop.x, crop.y, crop.width, crop.height, 0, 0, smallW, smallH);
      bctx.restore();

      ctx.save();
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.filter = "blur(10px)";
      ctx.drawImage(this.blurCanvas, -16, -16, width + 32, height + 32);
      ctx.restore();
      return;
    }
    this.drawMirroredVideo(ctx, video, crop, width, height, "blur(18px)");
  }

  private drawBackground(
    ctx: CanvasRenderingContext2D,
    video: HTMLVideoElement,
    crop: CropRect,
    width: number,
    height: number,
    mode: BackgroundMode,
    bgImage: HTMLImageElement | null,
  ): void {
    ctx.save();
    ctx.filter = "none";
    if (mode === "green") {
      ctx.fillStyle = CHROMA_GREEN;
      ctx.fillRect(0, 0, width, height);
    } else if (mode === "black") {
      ctx.fillStyle = "#000000";
      ctx.fillRect(0, 0, width, height);
    } else if (mode === "replace" && bgImage && bgImage.naturalWidth > 0) {
      const imgRatio = bgImage.naturalWidth / bgImage.naturalHeight;
      const canvasRatio = width / height;
      let drawW = width;
      let drawH = height;
      let offsetX = 0;
      let offsetY = 0;
      if (imgRatio > canvasRatio) {
        drawW = height * imgRatio;
        offsetX = (width - drawW) / 2;
      } else {
        drawH = width / imgRatio;
        offsetY = (height - drawH) / 2;
      }
      ctx.drawImage(bgImage, offsetX, offsetY, drawW, drawH);
    } else if (mode === "replace") {
      ctx.fillStyle = "#161a1d";
      ctx.fillRect(0, 0, width, height);
    } else {
      ctx.restore();
      this.drawBlurredVideo(ctx, video, crop, width, height);
      return;
    }
    ctx.restore();
  }

  private drawSegmentedForeground(
    ctx: CanvasRenderingContext2D,
    video: HTMLVideoElement,
    crop: CropRect,
    mask: PersonMask,
    width: number,
    height: number,
    lightFilter: string,
  ): void {
    // 1. Update temporally smoothed alpha mask canvas.
    if (!this.maskCanvas) {
      this.maskCanvas = document.createElement("canvas");
      this.maskCtx = this.maskCanvas.getContext("2d");
    }
    if (this.maskCanvas.width !== mask.width || this.maskCanvas.height !== mask.height) {
      this.maskCanvas.width = mask.width;
      this.maskCanvas.height = mask.height;
      this.maskImageData = null;
      this.smoothedMask = null;
    }
    const mctx = this.maskCtx;
    if (!mctx) return;

    const count = mask.width * mask.height;
    if (!this.smoothedMask || this.smoothedMask.length !== count) {
      this.smoothedMask = new Float32Array(count);
      for (let i = 0; i < count; i += 1) {
        this.smoothedMask[i] = mask.pixels[i];
      }
    } else {
      const keep = MASK_SMOOTHING;
      const take = 1 - keep;
      for (let i = 0; i < count; i += 1) {
        this.smoothedMask[i] = this.smoothedMask[i] * keep + mask.pixels[i] * take;
      }
    }

    if (!this.maskImageData) {
      this.maskImageData = mctx.createImageData(mask.width, mask.height);
    }
    const rgba = this.maskImageData.data;
    for (let i = 0; i < count; i += 1) {
      const idx = i * 4;
      // Softly push confident foreground/background values for a cleaner edge.
      const raw = this.smoothedMask[i] / 255;
      const shaped = Math.min(1, Math.max(0, (raw - 0.32) / 0.36));
      rgba[idx] = 255;
      rgba[idx + 1] = 255;
      rgba[idx + 2] = 255;
      rgba[idx + 3] = Math.round(shaped * 255);
    }
    mctx.putImageData(this.maskImageData, 0, 0);

    // 2. Cut the person out of the mirrored/framed video onto fgCanvas.
    if (!this.fgCanvas) {
      this.fgCanvas = document.createElement("canvas");
      this.fgCtx = this.fgCanvas.getContext("2d");
    }
    if (this.fgCanvas.width !== width || this.fgCanvas.height !== height) {
      this.fgCanvas.width = width;
      this.fgCanvas.height = height;
    }
    const fctx = this.fgCtx;
    if (!fctx) return;

    fctx.save();
    fctx.globalCompositeOperation = "source-over";
    fctx.clearRect(0, 0, width, height);
    this.drawMirroredVideo(fctx, video, crop, width, height, lightFilter);

    // Map the same framing crop into mask coordinates so the cutout aligns with framing.
    const vw = video.videoWidth || width;
    const vh = video.videoHeight || height;
    const mx = (crop.x / vw) * mask.width;
    const my = (crop.y / vh) * mask.height;
    const mw = (crop.width / vw) * mask.width;
    const mh = (crop.height / vh) * mask.height;

    fctx.globalCompositeOperation = "destination-in";
    fctx.filter = "blur(2px)";
    fctx.translate(width, 0);
    fctx.scale(-1, 1);
    fctx.drawImage(this.maskCanvas, mx, my, mw, mh, 0, 0, width, height);
    fctx.restore();

    // 3. Draw person foreground over the background.
    ctx.drawImage(this.fgCanvas, 0, 0);
  }

  private drawReactions(ctx: CanvasRenderingContext2D, width: number, height: number, nowMs: number): void {
    if (this.reactions.length === 0) return;

    const active: FloatingReaction[] = [];
    const baseSize = Math.max(42, Math.round(height * 0.11));

    ctx.save();
    ctx.filter = "none";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";

    for (const item of this.reactions) {
      const progress = (nowMs - item.startedMs) / item.durationMs;
      if (progress >= 1) continue;
      active.push(item);

      const easeOut = 1 - Math.pow(1 - Math.max(0, progress), 2);
      const popIn = Math.min(1, progress / 0.14);
      const fadeOut = progress > 0.72 ? Math.max(0, 1 - (progress - 0.72) / 0.28) : 1;
      const alpha = popIn * fadeOut;
      const scale = 0.7 + 0.35 * popIn;

      const x = item.anchorX * width + Math.sin(progress * Math.PI * 3 + item.swayPhase) * (width * 0.025);
      const y = height * 0.84 - easeOut * (height * 0.62);

      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.translate(x, y);
      ctx.scale(scale, scale);
      ctx.font = `${baseSize}px "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", sans-serif`;
      ctx.fillText(REACTION_ICONS[item.kind], 0, 0);
      ctx.restore();
    }

    ctx.restore();
    this.reactions = active;
  }
}
