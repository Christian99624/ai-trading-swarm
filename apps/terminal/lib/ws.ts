import { WS_URL } from "./api";

type Handler = (channel: string, data: any, kind?: string) => void;

/** One shared, auto-reconnecting socket; components subscribe to channel prefixes. */
class Hub {
  private ws: WebSocket | null = null;
  private handlers = new Map<number, { prefixes: string[]; fn: Handler }>();
  private nextId = 1;
  private retry = 0;
  connected = false;
  private statusListeners = new Set<(c: boolean) => void>();

  private channels(): string[] {
    return [...new Set([...this.handlers.values()].flatMap((h) => h.prefixes))];
  }

  private connect() {
    if (typeof window === "undefined" || this.ws) return;
    const ws = new WebSocket(WS_URL);
    this.ws = ws;
    ws.onopen = () => {
      this.retry = 0;
      this.setStatus(true);
      ws.send(JSON.stringify({ op: "subscribe", channels: this.channels() }));
    };
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      for (const h of this.handlers.values()) {
        if (h.prefixes.some((p) => msg.channel === p || msg.channel.startsWith(p + "."))) h.fn(msg.channel, msg.data, msg.kind);
      }
    };
    ws.onclose = () => {
      this.ws = null;
      this.setStatus(false);
      const delay = Math.min(15000, 500 * 2 ** this.retry++);
      setTimeout(() => this.connect(), delay);
    };
  }

  private setStatus(c: boolean) {
    this.connected = c;
    this.statusListeners.forEach((l) => l(c));
  }

  onStatus(l: (c: boolean) => void) {
    this.statusListeners.add(l);
    return () => this.statusListeners.delete(l);
  }

  subscribe(prefixes: string[], fn: Handler): () => void {
    const id = this.nextId++;
    this.handlers.set(id, { prefixes, fn });
    this.connect();
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ op: "subscribe", channels: prefixes }));
    }
    return () => {
      this.handlers.delete(id);
      const still = new Set(this.channels());
      const gone = prefixes.filter((p) => !still.has(p));
      if (gone.length && this.ws?.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ op: "unsubscribe", channels: gone }));
      }
    };
  }
}

export const hub = new Hub();
