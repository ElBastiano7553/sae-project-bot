/**
 * Configuration du moteur vocal : seulement les clés ENGINE_* (fichier voice-engine.env ou variables
 * d'environnement). Le moteur ne lit JAMAIS de token Discord : il n'a pas de client gateway.
 */
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

/** Dossier voice-engine/ (résolu depuis src/ ou dist/). */
export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const STT_DIR = path.join(ROOT, 'stt');

export const PATHS = {
  root: ROOT,
  env: process.env.ENGINE_ENV_FILE || path.join(ROOT, 'voice-engine.env'),
  stt: STT_DIR,
  sttPython: path.join(STT_DIR, '.venv', process.platform === 'win32' ? 'Scripts' : 'bin',
    process.platform === 'win32' ? 'python.exe' : 'python'),
  models: path.join(ROOT, 'models'),
} as const;

const allowedKey = (key: string) => key.startsWith('ENGINE_');

/** Lit un fichier KEY=valeur ; seules les clés ENGINE_* sont gardées. */
export function readEnvFile(file: string): Record<string, string> {
  const out: Record<string, string> = {};
  if (!existsSync(file)) return out;
  for (const raw of readFileSync(file, 'utf8').split(/\r?\n/)) {
    const line = raw.trim();
    const i = line.indexOf('=');
    if (!line || line.startsWith('#') || i < 0) continue;
    const key = line.slice(0, i).trim();
    if (!allowedKey(key)) continue;
    out[key] = line.slice(i + 1).trim().replace(/^["']|["']$/g, '');
  }
  return out;
}

export interface EngineConfig {
  bridgeUrl: string;
  bridgeToken: string;
  sttEnabled: boolean;
  sttPort: number;
  sttModel: string;
  sttDevice: 'auto' | 'cuda' | 'cpu';
  sttThreads: number; // 0 : choix automatique (tous les cœurs sauf un)
  logLevel: 'info' | 'debug';
}

export function loadConfig(): EngineConfig {
  const env = readEnvFile(PATHS.env);
  for (const [k, v] of Object.entries(process.env)) if (v && allowedKey(k)) env[k] = v; // variables > fichier
  const device = (env.ENGINE_STT_DEVICE || 'auto').toLowerCase();
  const cfg: EngineConfig = {
    bridgeUrl: env.ENGINE_BRIDGE_URL || 'ws://127.0.0.1:8095/voice-bridge',
    bridgeToken: env.ENGINE_BRIDGE_TOKEN || '',
    sttEnabled: (env.ENGINE_STT_ENABLED ?? 'true').toLowerCase() !== 'false',
    sttPort: Number(env.ENGINE_STT_PORT || 8765),
    sttModel: env.ENGINE_STT_MODEL || 'small',
    sttDevice: device === 'cuda' || device === 'cpu' ? device : 'auto',
    sttThreads: Number(env.ENGINE_STT_THREADS || 0),
    logLevel: (env.ENGINE_LOG_LEVEL || 'info').toLowerCase() === 'debug' ? 'debug' : 'info',
  };
  const problems: string[] = [];
  if (cfg.bridgeToken.length < 32) problems.push(`ENGINE_BRIDGE_TOKEN manquant ou trop court (au moins 32 caractères) dans ${PATHS.env}`);
  if (!/^wss?:\/\//.test(cfg.bridgeUrl)) problems.push('ENGINE_BRIDGE_URL doit commencer par ws:// ou wss://');
  if (!Number.isInteger(cfg.sttPort) || cfg.sttPort < 1 || cfg.sttPort > 65535) problems.push('ENGINE_STT_PORT invalide');
  if (!/^[\w.\-/]{1,100}$/.test(cfg.sttModel)) problems.push('ENGINE_STT_MODEL invalide');
  if (!Number.isInteger(cfg.sttThreads) || cfg.sttThreads < 0 || cfg.sttThreads > 256) problems.push('ENGINE_STT_THREADS invalide');
  if (problems.length) throw new Error(problems.join(' ; '));
  return cfg;
}
