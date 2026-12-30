import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { REVIEWED_PDF_LIBRARY_VERSIONS } from "../src/document-evidence.mjs";
import {
  checkInstalledDataPackages,
  compareDataPackages,
  dataPackagePins
} from "../src/data-dependencies.mjs";

const manifest = await readFile(new URL("../requirements.txt", import.meta.url), "utf8");

test("the pinned PDF worker produces a reviewed evidence version", () => {
  const version = dataPackagePins(manifest).get("pypdf");
  assert.ok(REVIEWED_PDF_LIBRARY_VERSIONS.includes(version),
    `Review evidence from pypdf ${version} before changing the worker pin`);
});

test("the data bridge checks every direct distribution in the project manifest", () => {
  const pins = dataPackagePins(manifest);
  for (const name of ["akshare", "curl-cffi", "mcp", "pandas", "pypdf"]) {
    assert.ok(pins.has(name), name);
  }
  assert.deepEqual(compareDataPackages(pins, Object.fromEntries(pins)), []);
});

test("the manifest rejects missing, ambiguous and unpinned distributions", () => {
  assert.throws(() => dataPackagePins(manifest.replace(/^pypdf==.*$/m, "")), /缺少 pypdf/);
  assert.throws(() => dataPackagePins(manifest + "\nCurl.CFFI==1.0.0"), /重复声明 curl-cffi/);
  for (const entry of ["pypdf>=7", "pypdf==7.*", "pypdf==7.4.2,<8", "pypdf=="]) {
    assert.throws(() => dataPackagePins(manifest.replace(/^pypdf==.*$/m, entry)), /锁定唯一版本/);
  }
});

test("a new manifest version is used immediately and all mismatches are reported", () => {
  const pins = dataPackagePins(manifest.replace(/^mcp==.*$/m, "mcp==99.0.1 # fixture"));
  const installed = Object.fromEntries(pins);
  assert.deepEqual(compareDataPackages(pins, installed), []);
  installed.mcp = "2.0.0";
  installed.pypdf = "6.21.4";
  delete installed.pandas;
  const differences = compareDataPackages(pins, installed);
  assert.equal(differences.length, 3);
  assert.match(differences.join("\n"), /mcp 需要 99\.0\.1，当前为 2\.0\.0/);
  assert.match(differences.join("\n"), /pypdf 需要 .*当前为 6\.21\.4/);
  assert.match(differences.join("\n"), /pandas 需要 .*当前未安装/);
});

test("the isolated metadata probe identifies a missing package without importing providers", async () => {
  const pins = new Map([["qp-astock-missing-fixture", "1.0.0"]]);
  const differences = await checkInstalledDataPackages(process.platform === "win32" ? "python" : "python3", pins);
  assert.deepEqual(differences, ["qp-astock-missing-fixture 需要 1.0.0，当前未安装"]);
});
