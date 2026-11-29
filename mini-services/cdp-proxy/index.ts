/**
 * CDP Rewriting Proxy
 *
 * Bridges ai-manus backend to an InstaBox sandbox Chromium over its public
 * published-port URL. Chromium's DevTools endpoint advertises
 * webSocketDebuggerUrl as ws://127.0.0.1:9222/... (it only knows its local
 * host), so remote clients cannot use it directly.
 *
 * This proxy fixes that:
 *  - HTTP /json/* responses get webSocketDebuggerUrl rewritten from the
 *    upstream host to this proxy's address.
 *  - WebSocket /devtools/* connections are accepted locally and piped
 *    (both directions) to the upstream wss endpoint.
 *
 * Env:
 *   CDP_UPSTREAM  - e.g. https://9222-xxxx.instabox.tech (default below)
 *   PORT          - listen port (default 3010)
 */

const UPSTREAM = (process.env.CDP_UPSTREAM || "https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech").replace(/\/$/, "");
const PORT = Number(process.env.PORT || 3010);

// Map of server ws -> upstream ws for piping frames both ways.
const upstreamMap = new WeakMap<object, WebSocket>();

const server = Bun.serve({
  port: PORT,
  async fetch(req, srv) {
    const url = new URL(req.url);

    // --- WebSocket upgrade for CDP devtools paths ---
    if (url.pathname.startsWith("/devtools/")) {
      console.log(`[cdp-proxy] ws upgrade request: ${url.pathname}`);
      const ok = srv.upgrade(req, {
        data: { upstreamPath: url.pathname + url.search },
      });
      console.log(`[cdp-proxy] upgrade result: ${ok}`);
      if (ok) return; // handled by ws handlers
      return new Response("Upgrade failed", { status: 400 });
    }

    // --- HTTP passthrough ---
    const upstreamUrl = UPSTREAM + url.pathname + url.search;
    const headers = new Headers(req.headers);
    headers.delete("host");
    headers.delete("connection");

    try {
      const upstreamRes = await fetch(upstreamUrl, {
        method: req.method,
        headers,
        body: ["GET", "HEAD"].includes(req.method) ? undefined : await req.arrayBuffer(),
        redirect: "follow",
      });

      const ctype = upstreamRes.headers.get("content-type") || "";

      // Rewrite DevTools JSON payloads so WS URLs point back to this proxy.
      if (url.pathname.startsWith("/json") || ctype.includes("application/json")) {
        let text = await upstreamRes.text();
        // Upstream host (may be 127.0.0.1:9222 or the proxy host) -> this proxy
        text = text.replaceAll(`ws://127.0.0.1:9222`, `ws://localhost:${PORT}`);
        text = text.replaceAll(`http://127.0.0.1:9222`, `http://localhost:${PORT}`);
        const upHost = new URL(UPSTREAM).host;
        text = text.replaceAll(`ws://${upHost}`, `ws://localhost:${PORT}`);
        text = text.replaceAll(`http://${upHost}`, `http://localhost:${PORT}`);
        return new Response(text, {
          status: upstreamRes.status,
          headers: { "content-type": ctype || "application/json" },
        });
      }

      const resHeaders = new Headers(upstreamRes.headers);
      resHeaders.delete("content-encoding");
      resHeaders.delete("content-length");
      resHeaders.delete("transfer-encoding");
      return new Response(upstreamRes.body, {
        status: upstreamRes.status,
        headers: resHeaders,
      });
    } catch (err: any) {
      return new Response(`CDP proxy upstream error: ${err?.message || err}`, {
        status: 502,
      });
    }
  },

  websocket: {
    open(ws) {
      const { upstreamPath } = (ws.data as any) || {};
      // Buffer client messages that arrive before the upstream WS is open.
      const queue: (string | Uint8Array)[] = [];
      (ws.data as any).queue = queue;

      const upstream = new WebSocket(`${UPSTREAM}${upstreamPath || ""}`);

      upstream.binaryType = "arraybuffer";
      upstream.onopen = () => {
        console.log(`[cdp-proxy] upstream connected: ${upstreamPath}`);
        // Flush any messages queued while connecting.
        while (queue.length) {
          const item = queue.shift()!;
          try {
            upstream.send(item);
          } catch (e) {
            console.error(`[cdp-proxy] queue flush send error: ${e}`);
          }
        }
      };
      upstream.onmessage = (ev) => {
        const data = ev.data as string | ArrayBuffer;
        try {
          if (typeof data === "string") {
            ws.send(data);
          } else {
            ws.send(new Uint8Array(data));
          }
        } catch {
          /* client gone */
        }
      };
      upstream.onclose = () => {
        try {
          ws.close(1000, "upstream closed");
        } catch {
          /* already closed */
        }
      };
      upstream.onerror = () => {
        try {
          ws.close(1011, "upstream error");
        } catch {
          /* already closed */
        }
      };
      upstreamMap.set(ws, upstream);
    },
    message(ws, msg) {
      const upstream = upstreamMap.get(ws);
      const queue = ((ws.data as any) || {}).queue as
        | (string | Uint8Array)[]
        | undefined;
      if (upstream && upstream.readyState === WebSocket.OPEN) {
        if (typeof msg === "string") {
          upstream.send(msg);
        } else {
          upstream.send(msg as unknown as ArrayBuffer);
        }
      } else if (queue) {
        // Upstream still connecting — buffer the message.
        queue.push(typeof msg === "string" ? msg : new Uint8Array(msg as unknown as ArrayBuffer));
      }
    },
    close(ws) {
      const upstream = upstreamMap.get(ws);
      if (upstream) {
        try {
          upstream.close();
        } catch {
          /* already closed */
        }
        upstreamMap.delete(ws);
      }
    },
  },
});

console.log(`[cdp-proxy] listening on :${PORT} -> ${UPSTREAM}`);
