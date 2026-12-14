'use strict';

// Checks a packaged desktop app's app.asar: Electron must keep naming the app,
// and so its profile folder, imprint-ui after the rename to Istaryo, so the
// profile's wake.json, window positions and dashboard storage carry over
// (ADRs 0074, 0434). Run by the release workflow on each platform's build:
//   node ui-electron/verify-package.js <app.asar>
const asar = require('@electron/asar');

const archive = process.argv[2];
if (!archive) {
  console.error('usage: node ui-electron/verify-package.js <app.asar>');
  process.exit(2);
}
const shipped = JSON.parse(asar.extractFile(archive, 'package.json').toString('utf8'));
// Electron's rule (lib/browser/init.ts): productName, else name.
const name = shipped.productName ?? shipped.name;
if (name !== 'imprint-ui') {
  console.error(`${archive}: Electron would name the app and its profile folder ${JSON.stringify(name)}, not "imprint-ui"`);
  process.exit(1);
}
console.log(`${archive}: profile folder imprint-ui`);
