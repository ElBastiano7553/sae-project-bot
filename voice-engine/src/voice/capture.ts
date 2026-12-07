import { EndBehaviorType, type VoiceReceiver } from '@discordjs/voice';
import type { Logger } from 'pino';
import prism from 'prism-media';
import { Downsampler, OUT_BYTES_PER_SEC, rms } from './audio.js';

export interface CapturedSegment {
  userId: string;
  /** Wall-clock time of the first packet of this segment (ms since epoch). */
  startedAt: number;
  durationMs: number;
  pcm: Buffer; // 16 kHz mono s16le
}

export interface CaptureStats {
  packets: number;
  spanMs: number;
  errors: number;
}

export interface CaptureOptions {
  silenceMs: number; // end of utterance
  maxSegmentMs: number; // hard cut for long monologues
  minSegmentMs: number; // drop clicks/coughs
  minRms: number; // drop near-silence
}

export const DEFAULT_CAPTURE: CaptureOptions = {
  silenceMs: 800,
  maxSegmentMs: 30_000,
  minSegmentMs: 400,
  minRms: 0.003,
};

/**
 * Captures ONE utterance stream of ONE user: Opus packets → PCM 48k stereo → 16k mono.
 * Each Discord user has a separate stream, so speakers can never be mixed.
 * Memory is bounded: a segment is flushed at most every `maxSegmentMs` (~1 MB).
 */
export class UserCapture {
  private chunks: Buffer[] = [];
  private bytes = 0;
  private segStart = 0;
  private firstPacketAt = 0;
  private lastPacketAt = 0;
  private finished = false;
  readonly stats: CaptureStats = { packets: 0, spanMs: 0, errors: 0 };
  private readonly destroyStreams: () => void;

  constructor(
    receiver: VoiceReceiver,
    readonly userId: string,
    private readonly onSegment: (s: CapturedSegment) => void,
    private readonly onDone: (c: UserCapture) => void,
    private readonly log: Logger,
    private readonly opts: CaptureOptions = DEFAULT_CAPTURE,
  ) {
    const opus = receiver.subscribe(userId, {
      end: { behavior: EndBehaviorType.AfterSilence, duration: opts.silenceMs },
    });
    const decoder = new prism.opus.Decoder({ rate: 48_000, channels: 2, frameSize: 960 });
    const down = new Downsampler();

    opus.on('data', () => {
      const now = Date.now();
      if (!this.firstPacketAt) this.firstPacketAt = now;
      this.lastPacketAt = now;
      this.stats.packets++;
    });
    decoder.on('data', (pcm48: Buffer) => {
      if (!this.segStart) this.segStart = Date.now() - 20;
      const pcm = down.push(pcm48);
      this.chunks.push(pcm);
      this.bytes += pcm.length;
      if ((this.bytes / OUT_BYTES_PER_SEC) * 1000 >= this.opts.maxSegmentMs) this.flush();
    });
    const fail = (where: string) => (err: Error) => {
      this.stats.errors++;
      this.log.warn({ userId, where, err: err.message }, 'audio stream error');
      this.finish();
    };
    opus.on('error', fail('opus'));
    decoder.on('error', fail('decoder'));
    decoder.on('end', () => this.finish());
    opus.on('end', () => decoder.end());
    opus.pipe(decoder);

    this.destroyStreams = () => {
      opus.unpipe(decoder);
      opus.destroy();
      decoder.destroy();
    };
  }

  /** Stops capturing now (pause/stop/consent withdrawn) and flushes what was heard. */
  stop(): void {
    this.finish();
  }

  private flush(): void {
    if (!this.bytes) return;
    const pcm = Buffer.concat(this.chunks, this.bytes);
    const durationMs = Math.round((pcm.length / OUT_BYTES_PER_SEC) * 1000);
    const startedAt = this.segStart;
    this.chunks = [];
    this.bytes = 0;
    this.segStart = 0;
    if (durationMs < this.opts.minSegmentMs || rms(pcm) < this.opts.minRms) return;
    this.onSegment({ userId: this.userId, startedAt, durationMs, pcm });
  }

  private finish(): void {
    if (this.finished) return;
    this.finished = true;
    this.flush();
    if (this.firstPacketAt) this.stats.spanMs = this.lastPacketAt - this.firstPacketAt + 20;
    this.destroyStreams();
    this.onDone(this);
  }
}
