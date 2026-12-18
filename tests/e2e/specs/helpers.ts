import { execSync } from 'node:child_process';
import http from 'node:http';

/** PIDs de un ejecutable (tasklist). Sirve para comprobar que no quedan motores huérfanos. */
export function pidsOf(image: string): number[] {
  const out = execSync(`tasklist /FI "IMAGENAME eq ${image}" /FO CSV /NH`, { encoding: 'utf8' });
  return [...out.matchAll(/"[^"]+","(\d+)"/g)].map((m) => Number(m[1]));
}

/** Servidor HTTP local que recoge lo que le envía la regla. */
export function collector(): Promise<{ url: string; hits: Array<{ path: string; body: string; auth?: string }>; close(): void }> {
  const hits: Array<{ path: string; body: string; auth?: string }> = [];
  const srv = http.createServer((req, res) => {
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', () => {
      hits.push({ path: req.url ?? '', body, auth: req.headers.authorization });
      res.writeHead(200, { 'content-type': 'application/json' }).end('{"ok":true}');
    });
  });
  return new Promise((ok) => srv.listen(0, '127.0.0.1', () => {
    const { port } = srv.address() as { port: number };
    ok({ url: `http://127.0.0.1:${port}`, hits, close: () => srv.close() });
  }));
}

export async function waitUntil<T>(fn: () => T | Promise<T>, ms = 20_000): Promise<T> {
  const end = Date.now() + ms;
  for (;;) {
    const v = await fn();
    if (v) return v;
    if (Date.now() > end) throw new Error('timeout esperando condición');
    await new Promise((r) => setTimeout(r, 250));
  }
}
