// Writes .br and .gz copies of the built text assets so the server can send them
// compressed without spending CPU per request (FE-01). Uses Node's built-in zlib.
// The files are compressed side by side on zlib's own threads, one per processor: brotli at its
// strongest setting takes over 30 s of processor time, which one thread made the longest part of
// every build. The bytes written are the same as one at a time.
import { availableParallelism } from 'node:os';
import { readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join, extname } from 'node:path';

const THREADS = Math.max(1, availableParallelism());
// read once, when the first zlib call starts the threads: set before zlib is loaded
process.env.UV_THREADPOOL_SIZE ||= String(THREADS);
const { brotliCompress, constants, gzip } = await import('node:zlib');
const { promisify } = await import('node:util');
const toBrotli = promisify(brotliCompress);
const toGzip = promisify(gzip);

const ROOT = process.argv[2] || 'static';
const TYPES = new Set(['.js', '.css', '.html', '.svg', '.json', '.map', '.txt', '.webmanifest', '.wasm']);
const MIN_BYTES = 256;

function* walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) yield* walk(p);
    else yield p;
  }
}

const wanted = [];
for (const file of walk(ROOT)) {
  if (!TYPES.has(extname(file)) || file.endsWith('.br') || file.endsWith('.gz')) continue;
  const size = statSync(file).size;
  if (size >= MIN_BYTES) wanted.push({ file, size });
}
// the biggest first, so no large file is left to run alone at the end
wanted.sort((a, b) => b.size - a.size);

let raw = 0;
let br = 0;
let next = 0;
async function worker() {
  while (next < wanted.length) {
    const { file } = wanted[next++];
    const data = readFileSync(file);
    const b = await toBrotli(data, {
      params: { [constants.BROTLI_PARAM_QUALITY]: 11, [constants.BROTLI_PARAM_SIZE_HINT]: data.length },
    });
    writeFileSync(`${file}.br`, b);
    writeFileSync(`${file}.gz`, await toGzip(data, { level: 9 }));
    raw += data.length;
    br += b.length;
  }
}
await Promise.all(Array.from({ length: THREADS }, worker));
console.log(`compressed ${wanted.length} files: ${(raw / 1e6).toFixed(2)} MB -> ${(br / 1e6).toFixed(2)} MB brotli`);
