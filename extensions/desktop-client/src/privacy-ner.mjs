import {infer} from './privacy-ner-features.mjs';
import weights from './privacy-ner-weights.mjs';

export function detectPrivateEntities(text) {
  const values = new Map();
  for (const {kind,value} of infer(text, weights)) values.set(value, {kind,value});
  return [...values.values()];
}
