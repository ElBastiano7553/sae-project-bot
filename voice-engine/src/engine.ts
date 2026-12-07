/**
 * Moteur vocal de Samae : rejoint le salon vocal d'une réunion et transcrit chaque personne séparément.
 *
 * - AUCUN client gateway ici : pas de discord.js, pas de token Discord (seul le jeton du pont est lu). Samae
 *   garde l'unique connexion Gateway et relaie la session vocale par le pont (comme Lavalink).
 * - @discordjs/voice ouvre la connexion vocale grâce à un adaptateur personnalisé : les VOICE_STATE_UPDATE /
 *   VOICE_SERVER_UPDATE arrivent par le pont, et les op 4 repartent par le pont vers la gateway de Samae.
 * - Accord : le lancement par un administrateur vaut accord ; tout le monde est écouté SAUF les personnes qui
 *   refusent (bouton) et les bots. Un flux par personne ; AUCUN audio ni texte écrit sur le disque.
 * - Chaque segment transcrit part au pont avec son texte et reste en mémoire jusqu'à l'accusé « segment_ack »
 *   (renvoyé après une coupure). Après le départ du salon, « recording_done » annonce que tout le texte de
 *   l'enregistrement a été transcrit et acquitté (Samae envoie alors la transcription en message privé).
 *
 * Lancer : npm start (ou npx tsx src/engine.ts). Configuration : voice-engine.env (clés ENGINE_* seulement).
 * Protocole du pont : version 2 (hello.protocol), doit être la même que PROTOCOL_VERSION côté Samae.
 */
import { randomBytes } from 'node:crypto';
import {
  entersState,
  joinVoiceChannel,
  VoiceConnectionStatus,
  type DiscordGatewayAdapterCreator,
  type DiscordGatewayAdapterLibraryMethods,
  type VoiceConnection,
} from '@discordjs/voice';
import { pino } from 'pino';
import { loadConfig, PATHS, type EngineConfig } from './config.js';
import { SttClient } from './stt/client.js';
import { SttSupervisor } from './stt/supervisor.js';
import { UserCapture, type CapturedSegment } from './voice/capture.js';

export const PROTOCOL_VERSION = 2;
// Segments non acquittés gardés au plus (une réunion de 2 h fait quelques centaines de segments).
const MAX_PENDING_SEGMENTS = 2000;

let cfg: EngineConfig;
try {
  cfg = loadConfig();
} catch (err) {
  console.error(`Configuration du moteur vocal invalide : ${(err as Error).message}`);
  process.exit(1);
}

// Journal sur la sortie standard seulement (le service le redirige) : jamais de jeton, jamais de texte transcrit.
const log = pino({
  level: cfg.logLevel,
  base: undefined,
  redact: { paths: ['token', 'd.token', '*.token', 'secret_key', '*.secret_key'], censor: '«secret»' },
});

/** Les messages de débogage de @discordjs/voice contiennent le jeton de session vocale et la clé de chiffrement. */
export function scrubVoiceDebug(message: string): string {
  return message
    .replace(/("token"\s*:\s*)"[^"]*"/g, '$1"«secret»"')
    .replace(/("secret_key"\s*:\s*)\[[^\]]*\]/g, '$1"«secret»"')
    .slice(0, 300);
}

// ---------------------------------------------------------------- mesures (en mémoire, envoyées sur demande)

const T0 = Date.now();
interface UserStat {
  rtpReceived: number;
  rtpLost: number;
  delivered: number; // paquets Opus livrés après déchiffrement (transport + DAVE)
  streamErrors: number; // flux détruits (échec de déchiffrement DAVE)
  resubscribes: number;
  segments: number;
  speechMs: number;
}
const users = new Map<string, UserStat>();
const userStat = (userId: string): UserStat => {
  let u = users.get(userId);
  if (!u) {
    u = { rtpReceived: 0, rtpLost: 0, delivered: 0, streamErrors: 0, resubscribes: 0, segments: 0, speechMs: 0 };
    users.set(userId, u);
  }
  return u;
};
const lastSeqBySsrc = new Map<number, number>();
const conn = { status: 'aucune', daveProtocol: null as number | null, transitions: 0, decryptFailures: 0, readyCount: 0,
  gatewayOps: 0, gatewayOpsRefusedOffline: 0 };
const stt = { device: '?', model: '?', segments: 0, audioMs: 0, processingMs: 0, failures: 0, queueMax: 0 };
const bridgeStats = { connects: 0, drops: 0 };

// ---------------------------------------------------------------- pont (client, reconnexion automatique)

const ENGINE_ID = randomBytes(3).toString('hex');
let ws: WebSocket | null = null;
let bridgeReady = false;
let backoff = 1000;

function bridgeSend(msg: unknown): boolean {
  if (!bridgeReady || !ws || ws.readyState !== WebSocket.OPEN) return false;
  ws.send(JSON.stringify(msg));
  return true;
}

function bridgeConnect(): void {
  const sock = new WebSocket(cfg.bridgeUrl);
  ws = sock;
  sock.onopen = () => {
    sock.send(JSON.stringify({ t: 'hello', token: cfg.bridgeToken, protocol: PROTOCOL_VERSION, engine_id: ENGINE_ID,
      active_guilds: activeGuilds() }));
  };
  sock.onmessage = (ev) => {
    let msg: Record<string, any>;
    try {
      msg = JSON.parse(String(ev.data));
    } catch {
      return;
    }
    if (msg.t === 'welcome') {
      bridgeReady = true;
      backoff = 1000;
      bridgeStats.connects++;
      log.info({ bridge: msg.bridge_id, url: cfg.bridgeUrl, pending: pending.size }, 'pont connecté');
      resendPending();
      return;
    }
    if (bridgeReady) onBridgeMessage(msg);
  };
  sock.onclose = (ev) => {
    if (ws !== sock) return;
    const wasReady = bridgeReady;
    bridgeReady = false;
    ws = null;
    if (wasReady) {
      bridgeStats.drops++;
      log.warn({ code: ev.code, reason: ev.reason }, 'pont perdu : reconnexion automatique');
    }
    if (ev.code === 4003) log.error('le pont a refusé le jeton (jeton différent des deux côtés ?)');
    if (ev.code === 4004) log.error({ reason: ev.reason }, 'version du protocole refusée par le pont : mettez à jour le moteur ou Samae');
    const delay = Math.round(backoff * (0.8 + Math.random() * 0.4));
    backoff = Math.min(backoff * 2, 30_000);
    setTimeout(bridgeConnect, delay);
  };
  sock.onerror = () => {}; // onclose suit toujours
}

// ---------------------------------------------------------------- adaptateur personnalisé (sans discord.js)

const adapters = new Map<string, DiscordGatewayAdapterLibraryMethods>();
const adapterFor =
  (guildId: string): DiscordGatewayAdapterCreator =>
  (methods) => {
    adapters.set(guildId, methods);
    return {
      sendPayload(payload) {
        const ok = bridgeSend({ t: 'gateway', d: payload });
        if (ok) conn.gatewayOps++;
        else conn.gatewayOpsRefusedOffline++;
        log.info({ ok }, 'op 4 envoyé à la gateway via le pont');
        return ok;
      },
      destroy() {
        adapters.delete(guildId);
      },
    };
  };

// ---------------------------------------------------------------- connexion vocale et réception

const optOut = new Set<string>(); // personnes qui ont refusé + bots (envoyés par Samae)
const listened = (userId: string) => !optOut.has(userId);
const captures = new Map<string, UserCapture>();
let voice: VoiceConnection | null = null;
let guildIdActive: string | null = null;
let recordingId: number | null = null;
let currentUdp: any = null;
let currentUdpListener: ((msg: Buffer) => void) | null = null;
let currentNetworking: any = null;

function activeGuilds(): string[] {
  return voice && voice.state.status !== VoiceConnectionStatus.Destroyed && guildIdActive ? [guildIdActive] : [];
}

function onBridgeMessage(msg: Record<string, any>): void {
  switch (msg.t) {
    case 'join':
      join(msg);
      break;
    case 'voice_state':
      log.info({ hasSession: Boolean(msg.d?.session_id), channel: msg.d?.channel_id ? 'oui' : 'aucun' }, 'VOICE_STATE_UPDATE reçu par le pont');
      adapters.get(String(msg.d?.guild_id))?.onVoiceStateUpdate(msg.d);
      break;
    case 'voice_server':
      log.info({ endpoint: String(msg.d?.endpoint ?? '?').split(':')[0] }, 'VOICE_SERVER_UPDATE reçu par le pont');
      adapters.get(String(msg.d?.guild_id))?.onVoiceServerUpdate(msg.d);
      break;
    case 'consent':
      setConsent(String(msg.user_id), Boolean(msg.granted));
      break;
    case 'members':
      if (msg.change) log.info({ user: tail(msg.change.user_id), joined: msg.change.joined }, 'changement de participant');
      break;
    case 'leave':
      leave('demande du pont');
      break;
    case 'metrics_request':
      bridgeSend({ t: 'metrics', ...snapshot() });
      break;
    case 'segment_ack':
      pending.delete(`${msg.recording_id}:${msg.seq}`);
      checkDone();
      break;
    case 'done_ack':
      doneToAnnounce.delete(Number(msg.recording_id));
      break;
  }
}

function join(msg: Record<string, any>): void {
  const id = Number(msg.recording_id);
  if (!Number.isInteger(id) || id <= 0) {
    log.warn('demande de connexion vocale sans numéro d\'enregistrement : ignorée');
    return;
  }
  recordingId = id;
  leaving.delete(id);
  optOut.clear();
  for (const uid of msg.optout ?? []) optOut.add(String(uid));
  guildIdActive = String(msg.guild_id);
  log.info({ recording: id, channel: tail(msg.channel_id), refus: optOut.size }, 'demande de connexion vocale');
  voice = joinVoiceChannel({
    guildId: guildIdActive,
    channelId: String(msg.channel_id),
    adapterCreator: adapterFor(guildIdActive),
    selfDeaf: Boolean(msg.self_deaf),
    selfMute: msg.self_mute !== false,
    debug: true,
    daveEncryption: true,
    decryptionFailureTolerance: 24,
  });
  const vc = voice;
  vc.on('debug', (m: string) => {
    if (/Failed to decrypt/.test(m) && !/pending transition|reinitializing/.test(m)) conn.decryptFailures++;
    else if (/Transition executed/.test(m)) conn.transitions++;
    log.debug({ voice: scrubVoiceDebug(m) }, 'débogage voix');
  });
  vc.on('error', (err) => log.error({ err: err.message }, 'erreur de connexion vocale'));
  vc.on('stateChange', (oldS, newS) => {
    conn.status = newS.status;
    log.info({ from: oldS.status, to: newS.status }, 'état de la connexion vocale');
    const networking = (newS as any).networking;
    if (networking && networking !== currentNetworking) {
      currentNetworking = networking;
      networking.on('stateChange', (_o: unknown, n: any) => attachUdp(vc, n));
      attachUdp(vc, networking.state);
    }
    if (newS.status === VoiceConnectionStatus.Ready && oldS.status !== VoiceConnectionStatus.Ready) {
      conn.readyCount++;
      conn.daveProtocol = currentNetworking?.state?.dave?.protocolVersion ?? 0;
      log.info({ dave: conn.daveProtocol }, conn.daveProtocol ? 'connexion vocale prête, chiffrement DAVE actif' : 'connexion vocale prête, SANS DAVE');
      bridgeSend({ t: 'ready', guild_id: guildIdActive, dave_protocol: conn.daveProtocol });
    }
    if (newS.status === VoiceConnectionStatus.Disconnected) {
      bridgeSend({ t: 'disconnected', guild_id: guildIdActive, reason: (newS as any).reason });
      Promise.race([
        entersState(vc, VoiceConnectionStatus.Signalling, 5_000),
        entersState(vc, VoiceConnectionStatus.Connecting, 5_000),
      ]).catch(() => {
        log.warn('connexion vocale non récupérée en 5 s : abandon');
        if (vc.state.status !== VoiceConnectionStatus.Destroyed) vc.destroy();
      });
    }
    if (newS.status === VoiceConnectionStatus.Destroyed) stopCaptures();
  });
  vc.receiver.speaking.on('start', (userId: string) => ensureCapture(vc, userId));
}

function attachUdp(vc: VoiceConnection, netState: any): void {
  const udp = netState?.udp ?? null;
  if (udp === currentUdp) return;
  if (currentUdp && currentUdpListener) currentUdp.off('message', currentUdpListener);
  currentUdp = udp;
  currentUdpListener = onUdp;
  // Enregistré APRÈS l'écouteur du récepteur : on observe chaque paquet juste après son traitement.
  udp?.on('message', onUdp);
  function onUdp(msg: Buffer): void {
    if (msg.length <= 12 || (msg[1]! & 0x7f) !== 120) return;
    const ssrc = msg.readUInt32BE(8);
    const owner = (vc.receiver as any).ssrcMap.get(ssrc) as { userId: string } | undefined;
    if (!owner) return;
    // Numéros de séquence suivis pour tous (sinon un refus apparaît comme une perte) ; compteurs seulement
    // pour les personnes écoutées.
    const seq = msg.readUInt16BE(2);
    const counted = listened(owner.userId);
    const prev = lastSeqBySsrc.get(ssrc);
    if (prev !== undefined && counted) {
      const gap = (seq - prev - 1 + 65536) % 65536;
      if (gap > 0 && gap < 1000) userStat(owner.userId).rtpLost += gap;
    }
    if (prev === undefined || (seq - prev + 65536) % 65536 < 32768) lastSeqBySsrc.set(ssrc, seq);
    if (!counted) return;
    const u = userStat(owner.userId);
    if (vc.receiver.subscriptions.has(owner.userId)) u.rtpReceived++;
    else ensureCapture(vc, owner.userId); // flux détruit par un échec DAVE : on se réabonne au paquet suivant
  }
}

function ensureCapture(vc: VoiceConnection, userId: string): void {
  if (!listened(userId) || captures.has(userId) || vc.receiver.subscriptions.has(userId)) return;
  const u = userStat(userId);
  if (u.streamErrors > 0 || u.delivered > 0) u.resubscribes++;
  const cap = new UserCapture(
    vc.receiver,
    userId,
    (seg) => onSegment(seg),
    (c) => {
      captures.delete(userId);
      u.delivered += c.stats.packets;
      u.streamErrors += c.stats.errors;
      checkDone();
    },
    log.child({ component: 'capture' }) as any,
  );
  captures.set(userId, cap);
}

function setConsent(userId: string, granted: boolean): void {
  if (granted) optOut.delete(userId);
  else {
    optOut.add(userId);
    captures.get(userId)?.stop();
  }
  log.info({ user: tail(userId), granted }, granted ? 'écoute (ré)activée' : 'refus : plus écouté');
}

function stopCaptures(): void {
  for (const c of [...captures.values()]) c.stop();
}

// ---------------------------------------------------------------- transcription (file série)

type QueuedSegment = CapturedSegment & { recordingId: number };
const queue: QueuedSegment[] = [];
// Segments envoyés à Samae et pas encore acquittés : renvoyés après une coupure du pont, jamais écrits sur disque.
const pending = new Map<string, Record<string, unknown>>();
// Enregistrements quittés dont le texte n'est peut-être pas encore entièrement transcrit et acquitté.
const leaving = new Set<number>();
// Fin annoncée à Samae (« recording_done »), renvoyée à chaque reconnexion jusqu'à son accusé « done_ack ».
const doneToAnnounce = new Set<number>();
let seqCounter = 0;
// Numéro unique même après un redémarrage du moteur pendant l'enregistrement (heure en ms × 1000 + compteur).
const nextSeq = () => Date.now() * 1000 + (seqCounter++ % 1000);
let busyWith: number | null = null; // enregistrement du segment en cours de transcription

function resendPending(): void {
  for (const msg of pending.values()) if (!bridgeSend(msg)) return;
  for (const id of doneToAnnounce) bridgeSend({ t: 'recording_done', recording_id: id });
}

function sendSegment(msg: Record<string, unknown>): void {
  const key = `${msg.recording_id}:${msg.seq}`;
  pending.set(key, msg);
  if (pending.size > MAX_PENDING_SEGMENTS) {
    const oldest = pending.keys().next().value as string;
    pending.delete(oldest);
    log.warn('trop de segments non acquittés : le plus ancien est abandonné');
  }
  bridgeSend(msg);
}

/** Annonce la fin d'un enregistrement quitté quand plus rien n'est en cours pour lui (capture, file, accusés). */
function checkDone(): void {
  for (const id of leaving) {
    const capturing = recordingId === id && captures.size > 0;
    const queued = queue.some((s) => s.recordingId === id) || busyWith === id;
    const unacked = [...pending.keys()].some((k) => k.startsWith(`${id}:`));
    if (capturing || queued || unacked) continue;
    leaving.delete(id);
    doneToAnnounce.add(id);
    log.info({ recording: id }, 'transcription de l\'enregistrement terminée');
    bridgeSend({ t: 'recording_done', recording_id: id });
  }
}

let sttClient: SttClient | null = null;
let supervisor: SttSupervisor | null = null;

function onSegment(seg: CapturedSegment): void {
  const u = userStat(seg.userId);
  u.segments++;
  u.speechMs += seg.durationMs;
  if (!sttClient || recordingId === null) {
    seg.pcm.fill(0);
    return;
  }
  queue.push({ ...seg, recordingId });
  stt.queueMax = Math.max(stt.queueMax, queue.length);
  void drain();
}

async function drain(): Promise<void> {
  if (busyWith !== null || !sttClient) return;
  while (queue.length) {
    const seg = queue.shift()!;
    busyWith = seg.recordingId;
    const t = Date.now();
    try {
      const r = await sttClient.transcribe(seg.pcm, { lang: undefined });
      const ms = Date.now() - t;
      stt.segments++;
      stt.audioMs += seg.durationMs;
      stt.processingMs += ms;
      const text = r.segments.map((s) => s.text.trim()).join(' ').trim();
      log.info({ user: tail(seg.userId), lang: r.language, audioMs: seg.durationMs, sttMs: ms, chars: text.length, queue: queue.length },
        'segment transcrit');
      // Le texte part au pont (seul destinataire) et n'est gardé ici que jusqu'à l'accusé.
      if (text && !optOut.has(seg.userId)) {
        sendSegment({ t: 'segment', recording_id: seg.recordingId, seq: nextSeq(), user_id: seg.userId,
          started_at: new Date(seg.startedAt).toISOString(), duration_ms: seg.durationMs, lang: r.language, text });
      }
    } catch (err) {
      stt.failures++;
      log.error({ err: String(err) }, 'transcription échouée');
    }
    seg.pcm.fill(0); // aucun audio conservé
  }
  busyWith = null;
  checkDone();
}

// ---------------------------------------------------------------- mesures

function snapshot() {
  return {
    engine_id: ENGINE_ID,
    elapsed_s: Math.round((Date.now() - T0) / 1000),
    connection: { status: conn.status, dave_protocol: conn.daveProtocol, transitions: conn.transitions,
      decrypt_failures: conn.decryptFailures, ready_count: conn.readyCount, op4_sent: conn.gatewayOps,
      op4_refused_bridge_offline: conn.gatewayOpsRefusedOffline },
    users: [...users.entries()].map(([userId, u]) => {
      const expected = u.rtpReceived + u.rtpLost;
      return { user_id: userId, rtp_received: u.rtpReceived, rtp_lost: u.rtpLost,
        network_loss_pct: expected ? round((u.rtpLost / expected) * 100) : 0, delivered: u.delivered,
        stream_errors: u.streamErrors, resubscribes: u.resubscribes, segments: u.segments, speech_s: round(u.speechMs / 1000) };
    }),
    stt: { ...stt, realtime_factor: stt.processingMs ? round(stt.audioMs / stt.processingMs) : null, queue: queue.length },
    bridge: { connected: bridgeReady, connects: bridgeStats.connects, drops: bridgeStats.drops, pending_segments: pending.size },
  };
}

function leave(why: string): void {
  log.info({ why }, 'départ du salon vocal');
  if (recordingId !== null) leaving.add(recordingId);
  if (voice && voice.state.status !== VoiceConnectionStatus.Destroyed) voice.destroy();
  stopCaptures(); // la parole en cours est encore transcrite
  checkDone();
}

const round = (n: number) => Math.round(n * 10) / 10;
const tail = (id: unknown) => `…${String(id ?? '').slice(-4)}`;

// ---------------------------------------------------------------- démarrage

async function main(): Promise<void> {
  log.info({ bridge: cfg.bridgeUrl, model: cfg.sttEnabled ? cfg.sttModel : 'aucun', protocol: PROTOCOL_VERSION },
    'moteur vocal de Samae — aucun client gateway');
  if (cfg.sttEnabled) {
    const token = randomBytes(24).toString('hex');
    sttClient = new SttClient(`http://127.0.0.1:${cfg.sttPort}`, token, log as any);
    supervisor = new SttSupervisor(cfg, token, sttClient, log.child({ component: 'stt-sup' }) as any);
    await supervisor.start();
    const h = await sttClient.health();
    Object.assign(stt, { device: h.device, model: h.model });
    log.info({ device: h.device, model: h.model, dir: PATHS.models }, 'transcription locale prête');
  } else {
    log.warn('ENGINE_STT_ENABLED=false : aucune transcription (test du pont seulement)');
  }
  bridgeConnect();
  const stop = async () => {
    // Arrêt du moteur ≠ fin de réunion : on coupe le pont AVANT de fermer la voix localement, sans op 4 de départ.
    // Samae reste dans le salon et relance la connexion quand le moteur revient.
    bridgeReady = false;
    ws?.close();
    if (voice && voice.state.status !== VoiceConnectionStatus.Destroyed) voice.destroy(false);
    await supervisor?.stop();
    setTimeout(() => process.exit(0), 300);
  };
  process.on('SIGINT', () => void stop());
  process.on('SIGTERM', () => void stop());
}

main().catch((err) => {
  log.fatal({ err: String(err) }, 'démarrage impossible');
  process.exit(1);
});
