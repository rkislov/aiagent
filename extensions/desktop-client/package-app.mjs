import {copyFile} from 'node:fs/promises';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {packager} from '@electron/packager';

const root = fileURLToPath(new URL('.', import.meta.url));
const [platform, arch = 'x64'] = process.argv.slice(2);
if (!['win32', 'linux'].includes(platform) || !['x64', 'arm64'].includes(arch)) {
  throw new Error('Использование: npm run package -- <win32|linux> [x64|arm64]');
}
const paths = await packager({
  dir: root,
  name: 'aiagent',
  executableName: 'aiagent',
  out: join(root, 'dist'),
  platform,
  arch,
  overwrite: true,
  prune: true,
  electronZipDir: process.env.AIAGENT_ELECTRON_ZIP_DIR,
  // The document worker and its bundled WASM are loaded from ordinary files.
  asar: false,
  ignore: [/^\/dist(?:\/|$)/, /^\/test(?:\/|$)/, /^\/package-app\.mjs$/],
});
for (const path of paths) {
  await copyFile(join(root, '../../LICENSE'), join(path, 'LICENSE.aiagent'));
  await copyFile(join(root, '../../NOTICE'), join(path, 'NOTICE.aiagent'));
  await copyFile(join(root, 'README.md'), join(path, 'README.aiagent.md'));
  console.log(path);
}
