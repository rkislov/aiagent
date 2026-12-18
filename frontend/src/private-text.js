// Device files and authenticated library blobs use the same incremental decoder.
// Keep the decoder across reads: a byte slice may stop inside a Unicode character.
const BLOCK = 256 * 1024;
const invalidEncoding = () => Error('Не удалось определить кодировку. Сохраните файл в UTF-8.');

export async function readPrivateText(file, {signal, stage, segmented}) {
  const blob = file.getBlob ? await file.getBlob(signal) : file;
  signal?.throwIfAborted();
  const slice = typeof blob.slice === 'function' && Number.isSafeInteger(blob.size);
  const bytes = async start => new Uint8Array(await (slice ? blob.slice(start,start+BLOCK) : blob).arrayBuffer());
  const first = await bytes(0);
  const initial = first[0]===0xff && first[1]===0xfe ? 'utf-16le'
    : first[0]===0xfe && first[1]===0xff ? 'utf-16be' : 'utf-8';
  async function decode(encoding) {
    const decoder = new TextDecoder(encoding, {fatal:true});
    const blocks = [];
    let size = 0;
    for (let start=0;;start+=BLOCK) {
      signal?.throwIfAborted();
      const chunk = start ? await bytes(start) : first;
      signal?.throwIfAborted();
      if (encoding==='windows-1251' && chunk.includes(0x98)) throw invalidEncoding();
      const more = slice && start + BLOCK < blob.size;
      let text;
      try { text = decoder.decode(chunk, {stream:more}); }
      catch {
        if (encoding!=='utf-8') throw invalidEncoding();
        // Retry the entire source, never mix differently decoded fragments.
        blocks.length=0;
        return decode('windows-1251');
      }
      if (/[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(text)) throw Error('Файл содержит двоичные данные вместо текста.');
      size+=text.length;
      blocks.push(text);
      if (slice && blob.size>BLOCK) stage?.('Читаю текст · '+Math.floor(100*(start+chunk.length)/blob.size)+'%');
      if (!more) break;
    }
    // Link detection for segmented data runs with lookahead across byte boundaries.
    if (segmented && blocks.length>1) return {blocks, size, links:[]};
    return {text:blocks.join(''),links:[]};
  }
  return decode(initial);
}
