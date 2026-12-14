'use strict';

// The desktop app shows the name Istaryo, while Electron keeps naming the app,
// and so its profile folder, after the shipped package.json (ADRs 0074, 0434).
const { test } = require('node:test');
const assert = require('node:assert/strict');
const pkg = require('./package.json');

// app.asar's package.json as electron-builder writes it: this file with
// build.extraMetadata merged in. Electron does not read the build config.
function shipped() {
  const { build, ...metadata } = pkg;
  return { ...metadata, ...build.extraMetadata };
}

test('the desktop app is named Istaryo where people see it', () => {
  // electron-builder names the macOS bundle, its menu bar title, the Windows
  // executable and its version information after build.productName.
  assert.equal(pkg.build.productName, 'Istaryo');
  for (const key of ['NSMicrophoneUsageDescription', 'NSAudioCaptureUsageDescription']) {
    assert.match(pkg.build.mac.extendInfo[key], /^Istaryo /, key);
  }
});

test('the app keeps its id and its name imprint-ui, which names its profile folder', () => {
  const metadata = shipped();
  // Electron's rule: productName, else name. userData is <appData>/<name>,
  // where wake.json, window positions and the dashboard's storage live.
  assert.equal(metadata.productName ?? metadata.name, 'imprint-ui');
  assert.equal(pkg.build.appId, 'com.alexandruleca.imprint.desktop');
});
