import {parentPort, workerData} from 'node:worker_threads';
import {readDocument} from './documents.mjs';

try {
  const documents = [];
  for (const path of workerData) documents.push(await readDocument(path));
  parentPort.postMessage({documents});
} catch (error) {
  parentPort.postMessage({error: error.message});
}
