import { execSync } from 'node:child_process';
import http from 'node:http';

/** PIDs de un ejecutable (tasklist). Sirve para comprobar que no quedan motores huérfanos.
 *  Cada línea CSV es "imagen","PID","sesión","nº sesión","memoria": solo la 2.ª columna. */
export function pidsOf(image: string): number[] {
  const out = execSync(`tasklist /FI "IMAGENAME eq ${image}" /FO CSV /NH`, { encoding: 'utf8' });
  return out.split(/\r?\n/)
    .map((line) => /^"([^"]+)","(\d+)"/.exec(line.trim()))
    .filter((m): m is RegExpExecArray => m !== null && m[1]!.toLowerCase() === image.toLowerCase())
    .map((m) => Number(m[2]));
}

/** Pulsa la X de la ventana principal como lo haría el usuario (WM_CLOSE a la ventana).
 *  No se usa browser.closeWindow(): msedgedriver da entonces la sesión por terminada. */
export function closeMainWindow(pid: number): void {
  const script = [
    'Add-Type -Namespace W -Name U -MemberDefinition \'[DllImport("user32.dll")] public static extern bool PostMessage(System.IntPtr h, uint m, System.IntPtr w, System.IntPtr l);\'',
    `$h = (Get-Process -Id ${pid}).MainWindowHandle`,
    'if ($h -eq 0) { throw "sin ventana visible" }',
    '[void][W.U]::PostMessage($h, 0x10, [IntPtr]::Zero, [IntPtr]::Zero)',
  ].join('\n');
  // -EncodedCommand (UTF-16LE en base64): sin problemas de comillas.
  const encoded = Buffer.from(script, 'utf16le').toString('base64');
  execSync(`powershell -NoProfile -NonInteractive -EncodedCommand ${encoded}`, { stdio: 'inherit' });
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
