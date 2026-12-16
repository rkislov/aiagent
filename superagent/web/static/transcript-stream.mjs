// Feed the same overlapping token windows to Whisper's decoder as the final pipeline.
// The preview is replaceable: the next window can correct the previous ending.
export function transcriptStream(tokenizer, publish, onWindow, clock = () => performance.now()) {
  const windows = [];
  let tokens = [];
  let lastUpdate = -Infinity;
  let previous = '';

  function update(complete) {
    if (!tokens.length || (!complete && clock() - lastUpdate < 180)) return;
    lastUpdate = clock();
    const [decoded] = tokenizer._decode_asr([...windows, {tokens}], {
      time_precision: 0.02, force_full_sequences: false,
    });
    const text = (complete ? decoded : decoded.replace(/\S+$/u, '')).trim();
    if (!text || text === previous || (!complete && text.length < previous.length)) return;
    previous = text;
    publish(text);
  }

  return {
    put([ids]) {
      tokens.push(...ids);
      update(false);
    },
    end() {
      update(true);
      windows.push({tokens});
      tokens = [];
      onWindow();
    },
  };
}
