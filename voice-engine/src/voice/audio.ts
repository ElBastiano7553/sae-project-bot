/** PCM helpers. Discord decodes to 48 kHz stereo s16le; Whisper wants 16 kHz mono s16le. */

export const OUT_RATE = 16_000;
export const OUT_BYTES_PER_SEC = OUT_RATE * 2;

/**
 * Downmixes 48 kHz stereo to 16 kHz mono by averaging each group of 3 stereo frames
 * (a box filter: adequate anti-aliasing for speech recognition). Keeps any leftover
 * frames between calls so chunk boundaries never drop samples.
 */
export class Downsampler {
  private carry: Buffer = Buffer.alloc(0);

  push(chunk: Buffer): Buffer {
    const input = this.carry.length ? Buffer.concat([this.carry, chunk]) : chunk;
    const groupBytes = 3 * 4; // 3 frames × (2 channels × 2 bytes)
    const groups = Math.floor(input.length / groupBytes);
    const out = Buffer.alloc(groups * 2);
    for (let g = 0; g < groups; g++) {
      const base = g * groupBytes;
      let sum = 0;
      for (let k = 0; k < 6; k++) sum += input.readInt16LE(base + k * 2);
      out.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round(sum / 6))), g * 2);
    }
    this.carry = Buffer.from(input.subarray(groups * groupBytes));
    return out;
  }
}

/** Root-mean-square level of 16-bit PCM, 0..1. Used to skip near-silent segments. */
export function rms(pcm: Buffer): number {
  const n = Math.floor(pcm.length / 2);
  if (n === 0) return 0;
  let acc = 0;
  for (let i = 0; i < n; i++) {
    const v = pcm.readInt16LE(i * 2) / 32768;
    acc += v * v;
  }
  return Math.sqrt(acc / n);
}
