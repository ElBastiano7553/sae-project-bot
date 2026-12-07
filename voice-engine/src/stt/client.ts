import type { Logger } from 'pino';

export interface SttSegment {
  start: number;
  end: number;
  text: string;
  avg_logprob: number;
  no_speech_prob: number;
}

export interface SttResult {
  duration: number;
  language: string | null;
  language_probability: number;
  segments: SttSegment[];
}

export interface SttHealth {
  ok: boolean;
  model: string;
  device: string;
  compute_type: string;
  busy: boolean;
}

/** HTTP client for the local faster-whisper service (127.0.0.1 only). */
export class SttClient {
  constructor(
    private readonly baseUrl: string,
    private readonly token: string,
    private readonly log: Logger,
  ) {}

  async health(timeoutMs = 3000): Promise<SttHealth> {
    const res = await fetch(`${this.baseUrl}/health`, {
      headers: { 'X-STT-Token': this.token },
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) throw new Error(`STT /health HTTP ${res.status}`);
    return (await res.json()) as SttHealth;
  }

  /** pcm: Int16 LE, 16 kHz, mono. Retries transient failures (service restarting). */
  async transcribe(pcm: Buffer, opts: { hint?: string; lang?: string } = {}, attempts = 3): Promise<SttResult> {
    const params = new URLSearchParams();
    if (opts.hint) params.set('hint', opts.hint.slice(0, 1500));
    if (opts.lang) params.set('lang', opts.lang);
    let lastErr: unknown;
    for (let i = 0; i < attempts; i++) {
      try {
        const res = await fetch(`${this.baseUrl}/transcribe?${params}`, {
          method: 'POST',
          headers: { 'X-STT-Token': this.token, 'Content-Type': 'application/octet-stream' },
          body: new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength),
          signal: AbortSignal.timeout(120_000),
        });
        if (res.status === 401 || res.status === 413) throw new FatalSttError(`STT HTTP ${res.status}`);
        if (!res.ok) throw new Error(`STT HTTP ${res.status}`);
        return (await res.json()) as SttResult;
      } catch (err) {
        if (err instanceof FatalSttError) throw err;
        lastErr = err;
        this.log.warn({ err: String(err), attempt: i + 1 }, 'transcription failed, retrying');
        await new Promise((r) => setTimeout(r, 1500 * (i + 1)));
      }
    }
    throw lastErr instanceof Error ? lastErr : new Error(String(lastErr));
  }
}

export class FatalSttError extends Error {}
