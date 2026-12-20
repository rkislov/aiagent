import {infer} from './privacy-ner-features.mjs';
import weights from './privacy-ner-weights.mjs';

export function detectPrivateEntities(text, model=weights) {
  const values = new Map();
  for (const {kind,value} of infer(text, model)) values.set(value, {kind,value});
  return [...values.values()];
}
