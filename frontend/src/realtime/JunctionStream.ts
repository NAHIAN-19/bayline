import { isApiError } from '@/api/errors';
import { wsMessageSchema, type AuditItem, type Snapshot } from '@/api/schemas';

export interface SocketLike {
  onmessage: ((ev: MessageEvent) => void) | null;
  onclose: ((ev: CloseEvent) => void) | null;
  onerror: ((ev: Event) => void) | null;
  close(code?: number): void;
}

export interface StreamDeps {
  fetchTicket: () => Promise<string>;
  fetchSnapshot: (junctionId: string) => Promise<Snapshot>;
  createSocket: (url: string) => SocketLike;
  buildUrl: (junctionId: string, ticket: string) => string;
  random: () => number;
}

/** connecting: first attempt. live: socket delivering. polling: socket down, REST polling every 2 s. */
export type StreamStatus = 'connecting' | 'live' | 'polling' | 'gone' | 'auth';

export interface StreamHandlers {
  onSnapshot: (snapshot: Snapshot) => void;
  onAudit: (item: AuditItem) => void;
  onStatus: (status: StreamStatus) => void;
}

export const STREAM_TIMING = {
  deadAfterMs: 35_000,
  pollMs: 2_000,
  backoffBaseMs: 500,
  backoffCapMs: 15_000,
  tooManyMinMs: 5_000,
} as const;

const CLOSE_BAD_TICKET = 4401;
const CLOSE_NOT_FOUND = 4404;
const CLOSE_TOO_MANY = 4429;

/**
 * One read-only socket for one junction, with a REST polling fallback while the socket is down.
 * Framework-free so it can be tested with a fake socket and fake timers.
 */
export class JunctionStream {
  private stopped = false;
  private generation = 0;
  private socket: SocketLike | null = null;
  private attempt = 0;
  private ticketRetries = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private pollTimer: ReturnType<typeof setInterval> | null = null;
  private watchdog: ReturnType<typeof setTimeout> | null = null;
  private polling = false;

  constructor(
    private readonly junctionId: string,
    private readonly deps: StreamDeps,
    private readonly handlers: StreamHandlers,
  ) {}

  start(): void {
    this.handlers.onStatus('connecting');
    void this.connect();
  }

  stop(): void {
    this.stopped = true;
    this.generation += 1;
    this.clearTimers();
    this.detachSocket(1000);
  }

  /** "Retry now" button: skip the backoff wait. */
  reconnectNow(): void {
    if (this.stopped) return;
    this.attempt = 0;
    this.ticketRetries = 0;
    this.clearReconnect();
    this.clearWatchdog();
    this.detachSocket(1000);
    void this.connect();
  }

  private async connect(): Promise<void> {
    const gen = ++this.generation;
    let ticket: string;
    try {
      ticket = await this.deps.fetchTicket();
    } catch (error) {
      if (this.stopped || gen !== this.generation) return;
      if (isApiError(error) && (error.status === 401 || error.code === 'SESSION_EXPIRED')) {
        // The API client already tried to refresh and failed: the session is over, the app will route to /login.
        this.clearTimers();
        this.handlers.onStatus('auth');
        return;
      }
      this.goDown();
      return;
    }
    if (this.stopped || gen !== this.generation) return;

    const socket = this.deps.createSocket(this.deps.buildUrl(this.junctionId, ticket));
    this.socket = socket;
    socket.onmessage = (ev) => {
      if (this.socket === socket) this.onMessage(ev.data);
    };
    socket.onclose = (ev) => {
      if (this.socket === socket) this.onClose(ev.code);
    };
    socket.onerror = () => {
      // A close event always follows; handled there.
    };
    this.armWatchdog();
  }

  private onMessage(raw: unknown): void {
    this.armWatchdog(); // any frame, heartbeat included, proves the stream is alive
    let json: unknown;
    try {
      json = typeof raw === 'string' ? JSON.parse(raw) : null;
    } catch {
      return;
    }
    const parsed = wsMessageSchema.safeParse(json);
    if (!parsed.success) return; // unknown frame types are ignored on purpose
    const msg = parsed.data;
    if (msg.type === 'snapshot') {
      this.attempt = 0;
      this.ticketRetries = 0;
      this.stopPolling();
      this.handlers.onStatus('live');
      this.handlers.onSnapshot(msg.data);
    } else if (msg.type === 'audit') {
      this.handlers.onAudit(msg.data);
    }
  }

  private onClose(code: number): void {
    this.clearWatchdog();
    this.socket = null;
    if (this.stopped) return;
    if (code === CLOSE_NOT_FOUND) {
      this.clearTimers();
      this.handlers.onStatus('gone');
      return;
    }
    this.handlers.onStatus('polling');
    this.startPolling();
    if (code === CLOSE_BAD_TICKET && this.ticketRetries < 1) {
      this.ticketRetries += 1; // expired/invalid ticket: fetch a fresh one straight away, once
      void this.connect();
      return;
    }
    this.scheduleReconnect(code === CLOSE_TOO_MANY ? STREAM_TIMING.tooManyMinMs : 0);
  }

  private goDown(): void {
    this.handlers.onStatus('polling');
    this.startPolling();
    this.scheduleReconnect(0);
  }

  private scheduleReconnect(minMs: number): void {
    this.clearReconnect();
    const ceiling = Math.min(STREAM_TIMING.backoffCapMs, STREAM_TIMING.backoffBaseMs * 2 ** this.attempt);
    const jittered = ceiling / 2 + (this.deps.random() * ceiling) / 2; // "equal jitter"
    this.attempt += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.connect();
    }, Math.max(minMs, jittered));
  }

  private armWatchdog(): void {
    this.clearWatchdog();
    this.watchdog = setTimeout(() => {
      this.watchdog = null;
      this.detachSocket(4000);
      this.goDown();
    }, STREAM_TIMING.deadAfterMs);
  }

  private startPolling(): void {
    if (this.pollTimer) return;
    this.pollTimer = setInterval(() => void this.poll(), STREAM_TIMING.pollMs);
    void this.poll();
  }

  private async poll(): Promise<void> {
    if (this.polling) return;
    this.polling = true;
    try {
      const snapshot = await this.deps.fetchSnapshot(this.junctionId);
      if (!this.stopped && this.pollTimer) this.handlers.onSnapshot(snapshot);
    } catch (error) {
      if (!this.stopped && isApiError(error) && error.status === 404) {
        this.clearTimers();
        this.detachSocket(1000);
        this.handlers.onStatus('gone');
      }
      // Anything else: the next tick tries again; the API client already flagged connectivity.
    } finally {
      this.polling = false;
    }
  }

  private stopPolling(): void {
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.pollTimer = null;
  }

  private detachSocket(code: number): void {
    const socket = this.socket;
    this.socket = null;
    if (!socket) return;
    socket.onmessage = null;
    socket.onclose = null;
    socket.onerror = null;
    try {
      socket.close(code);
    } catch {
      // already closed
    }
  }

  private clearReconnect(): void {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
  }

  private clearWatchdog(): void {
    if (this.watchdog) clearTimeout(this.watchdog);
    this.watchdog = null;
  }

  private clearTimers(): void {
    this.clearReconnect();
    this.clearWatchdog();
    this.stopPolling();
  }
}
