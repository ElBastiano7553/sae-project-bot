import { spawn, type ChildProcess } from 'node:child_process';
import { existsSync } from 'node:fs';
import { createInterface } from 'node:readline';
import type { Logger } from 'pino';
import { PATHS, type EngineConfig } from '../config.js';
import type { SttClient } from './client.js';

/**
 * Lance le service de transcription Python (faster-whisper) comme processus enfant, attend que /health
 * réponde et le relance (avec un délai croissant) s'il s'arrête. L'audio ne quitte jamais 127.0.0.1.
 */
export class SttSupervisor {
  private child: ChildProcess | null = null;
  private stopping = false;
  private restarts = 0;
  ready = false;

  constructor(
    private readonly cfg: EngineConfig,
    private readonly token: string,
    private readonly client: SttClient,
    private readonly log: Logger,
  ) {}

  async start(): Promise<void> {
    if (!existsSync(PATHS.sttPython)) {
      throw new Error(`Environnement Python introuvable (${PATHS.sttPython}) : voir docs/reunion-enregistrement.md.`);
    }
    this.spawn();
    await this.waitHealthy(180_000);
  }

  private spawn(): void {
    // Environnement minimal : aucun secret du système n'est transmis au service de transcription.
    const env: NodeJS.ProcessEnv = {
      SystemRoot: process.env.SystemRoot,
      PATH: process.env.PATH,
      HOME: process.env.HOME,
      TEMP: process.env.TEMP,
      TMP: process.env.TMP,
      STT_HOST: '127.0.0.1',
      STT_PORT: String(this.cfg.sttPort),
      STT_SHARED_TOKEN: this.token,
      WHISPER_MODEL: this.cfg.sttModel,
      WHISPER_DEVICE: this.cfg.sttDevice,
      WHISPER_COMPUTE_TYPE: 'float16', // carte graphique ; sur processeur, le service prend int8
      WHISPER_LANGUAGES: 'fr,en',
      WHISPER_CPU_THREADS: String(this.cfg.sttThreads),
      ENGINE_MODELS_DIR: PATHS.models,
      HF_HUB_OFFLINE: '1', // modèle déjà téléchargé (stt/download_model.py) : aucun accès réseau ensuite
      HF_HUB_DISABLE_TELEMETRY: '1',
      HF_HUB_DISABLE_SYMLINKS_WARNING: '1',
      PYTHONUNBUFFERED: '1',
      PYTHONIOENCODING: 'utf-8',
    };
    const child = spawn(PATHS.sttPython, ['server.py'], { cwd: PATHS.stt, env, windowsHide: true });
    this.child = child;
    const sttLog = this.log.child({ component: 'stt' });
    for (const stream of [child.stdout, child.stderr]) {
      if (!stream) continue;
      createInterface({ input: stream }).on('line', (line) => {
        if (line.trim()) sttLog.info(line.replace(/^\S+ \S+ /, ''));
      });
    }
    child.on('exit', (code, signal) => {
      this.ready = false;
      this.child = null;
      if (this.stopping) return;
      this.restarts++;
      const delay = Math.min(30_000, 2000 * this.restarts);
      this.log.error({ code, signal, restarts: this.restarts, delay }, 'STT service exited, restarting');
      setTimeout(() => {
        if (this.stopping) return;
        this.spawn();
        this.waitHealthy(180_000).catch((e) => this.log.error({ err: String(e) }, 'STT restart failed'));
      }, delay);
    });
  }

  private async waitHealthy(timeoutMs: number): Promise<void> {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      try {
        const h = await this.client.health(2000);
        this.ready = true;
        this.restarts = 0;
        this.log.info({ device: h.device, model: h.model, compute: h.compute_type }, 'STT service ready');
        return;
      } catch {
        await new Promise((r) => setTimeout(r, 1000));
      }
    }
    throw new Error('Le service de transcription ne répond pas (délai dépassé) : voir son journal ci-dessus.');
  }

  async stop(): Promise<void> {
    this.stopping = true;
    const child = this.child;
    if (!child) return;
    await new Promise<void>((resolve) => {
      child.once('exit', () => resolve());
      child.kill();
      setTimeout(resolve, 5000);
    });
  }
}
