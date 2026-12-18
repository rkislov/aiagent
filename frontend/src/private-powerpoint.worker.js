// Standalone renderer. No remote resources or network access.
import {exportDeck,patchDeck} from './private-pptx.js';

self.onmessage = async ({data}) => {
  try {
    const bytes = await (Array.isArray(data) ? exportDeck(data) : patchDeck(data));
    self.postMessage(bytes, [bytes.buffer]);
  } catch {
    self.postMessage(null);
  }
};
