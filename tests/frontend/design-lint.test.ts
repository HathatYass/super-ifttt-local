// Hace CUMPLIR las reglas de diseño del encargo sobre el código real.
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const ROOT = join(__dirname, '../../src');
const tokens = readFileSync(join(ROOT, 'themes/tokens.css'), 'utf8');

function files(dir: string, ext: RegExp): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? files(p, ext) : ext.test(f) ? [p] : [];
  });
}
/** CSS de todo el frontend: .css + bloques <style> de .svelte */
const allCss = files(ROOT, /\.(css|svelte)$/).map((p) => {
  const src = readFileSync(p, 'utf8');
  const css = p.endsWith('.svelte') ? [...src.matchAll(/<style>([\s\S]*?)<\/style>/g)].map((m) => m[1]).join('\n') : src;
  return { path: p.replace(ROOT, 'src'), css: css.replace(/\/\*[\s\S]*?\*\//g, '') };
});

function block(selector: string): Record<string, string> {
  const re = new RegExp(`${selector.replace('.', '\\.')}\\s*\\{([\\s\\S]*?)\\n\\}`);
  const body = tokens.match(re)?.[1] ?? '';
  return Object.fromEntries(
    [...body.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)].map((m) => [m[1]!, m[2]!.trim()]),
  );
}
const office = block(':root');
const hacker = { ...office, ...block('html.hacker') };

// ── contraste WCAG ──
function rgb(hex: string): [number, number, number] {
  const h = hex.replace('#', '');
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255) as [number, number, number];
}
function lum(hex: string) {
  const [r, g, b] = rgb(hex).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
const contrast = (a: string, b: string) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p) as [number, number];
  return (x + 0.05) / (y + 0.05);
};

describe('tokens explícitos del encargo', () => {
  it.each([
    ['--bg-primary', '#F5F0E8', '#0D0D0D'], ['--bg-secondary', '#EDE6D9', '#1A1A1A'], ['--bg-elevated', '#FAF7F2', '#252525'],
    ['--accent-primary', '#A8C686', '#39FF14'], ['--accent-secondary', '#8BAF6B', '#2ECC10'], ['--accent-warm', '#C4A882', '#FF6B35'],
    ['--text-primary', '#1A1A1A', '#E0E0E0'], ['--text-secondary', '#5C5C5C', '#888888'],
    ['--border', '#D4C9B8', 'rgba(57, 255, 20, 0.3)'], ['--radius', '8px', '0px'],
    ['--shadow', '0 1px 3px rgba(0, 0, 0, 0.08)', '4px 4px 0px #39FF14'],
  ])('%s', (tok, o, h) => {
    expect(office[tok]).toBe(o);
    expect(hacker[tok]).toBe(h);
  });
  it('Hacker usa pixel font en títulos', () => expect(hacker['--font-title']).toMatch(/^'Silkscreen'/));
  it('Hacker: los botones bajan al pulsar (offset positivo = translateY hacia abajo)', () => {
    expect(hacker['--press-offset']).toBe('4px');
    const app = allCss.find((f) => f.path.endsWith('app.css'))!.css;
    expect(app).toMatch(/\.btn:active[^{]*\{[^}]*transform:\s*translateY\(var\(--press-offset\)\)/);
    expect(app).not.toMatch(/translateY\(-/); // nunca se elevan
  });
});

describe('prohibiciones', () => {
  it('sin degradados en ningún tema', () => {
    for (const f of allCss) expect(f.css, f.path).not.toMatch(/gradient\(/i);
  });
  it('sin blanco puro (#FFF) en ningún sitio', () => {
    for (const f of allCss) expect(f.css, f.path).not.toMatch(/#fff(fff)?\b|(?<![\w-])white(?![\w-])/i);
  });
  it('componentes: border-radius solo con tokens (o 0)', () => {
    for (const f of allCss.filter((x) => !x.path.endsWith('tokens.css'))) {
      for (const m of f.css.matchAll(/border-radius\s*:\s*([^;]+);/g)) {
        expect(m[1]!.trim(), f.path).toMatch(/^(0|var\(--radius(-sm)?\))$/);
      }
    }
  });
  it('componentes: box-shadow solo con tokens, none o inset sin blur', () => {
    for (const f of allCss.filter((x) => !x.path.endsWith('tokens.css'))) {
      for (const m of f.css.matchAll(/box-shadow\s*:\s*([^;]+);/g)) {
        const v = m[1]!.trim();
        if (v === 'none' || /^var\(--[\w-]+\)$/.test(v)) continue;
        // inset X Y 0 color → blur 0 obligatorio
        expect(v, f.path).toMatch(/^inset\s+-?\d+(px)?\s+-?\d+(px)?\s+0(px)?\s/);
      }
    }
  });
  it('Oficina: radio ≤ 8px y sombra pequeña (blur ≤ 3px)', () => {
    for (const k of ['--radius', '--radius-sm']) expect(parseInt(office[k]!)).toBeLessThanOrEqual(8);
    expect(office['--shadow']).toMatch(/^0 1px 3px /);
  });
  it('Hacker: todos los radios 0 y todas las sombras sin blur', () => {
    expect(hacker['--radius']).toBe('0px');
    expect(hacker['--radius-sm']).toBe('0px');
    for (const k of ['--shadow', '--shadow-hover', '--shadow-pressed', '--focus-ring']) {
      for (const part of hacker[k]!.split(/,(?![^(]*\))/)) {
        const lens = part.trim().split(/\s+/).filter((x) => /^-?\d+(px)?$/.test(x));
        expect(lens[2], `${k}: ${part}`).toMatch(/^0(px)?$/); // tercer valor = blur
      }
    }
  });
});

describe('contraste (WCAG AA ≥ 4.5 para texto normal)', () => {
  const pairs: [string, string][] = [
    ['--text-primary', '--bg-primary'], ['--text-primary', '--bg-secondary'], ['--text-primary', '--bg-elevated'],
    ['--text-secondary', '--bg-primary'], ['--text-secondary', '--bg-secondary'],
    ['--text-secondary-elevated', '--bg-elevated'],
    ['--text-on-accent', '--accent-primary'], ['--text-on-accent', '--accent-secondary'], ['--danger', '--bg-primary'],
  ];
  for (const [name, t] of [['Oficina', office], ['Hacker', hacker]] as const) {
    it.each(pairs)(`${name}: %s sobre %s`, (fg, bg) => {
      expect(contrast(t[fg]!, t[bg]!)).toBeGreaterThanOrEqual(4.5);
    });
  }
  it('Hacker #888 sobre #252525 no llega a AA: por eso .panel redefine --text-secondary', () => {
    expect(contrast(hacker['--text-secondary']!, hacker['--bg-elevated']!)).toBeLessThan(4.5);
    const css = readFileSync(join(ROOT, 'app.css'), 'utf8');
    expect(css).toMatch(/\.panel \{[^}]*--text-secondary:\s*var\(--text-secondary-elevated\)/);
  });
});
