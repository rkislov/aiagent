// Standalone renderer. No remote resources or network access.
import {exportDeck} from './private-pptx.js';

self.onmessage = async ({data}) => {
  try {
    const bytes = await exportDeck(data);
    self.postMessage(bytes, [bytes.buffer]);
  } catch {
    self.postMessage(null);
  }
};
