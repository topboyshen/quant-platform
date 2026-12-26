import { execFile } from "node:child_process";
import { promisify } from "node:util";

const run = promisify(execFile);
const required = ["akshare", "curl-cffi", "mcp", "pandas", "pypdf"];

// This project's manifest contains one exact distribution pin per line.
export function dataPackagePins(text) {
  const pins = new Map();
  for (const [index, raw] of text.split(/\r?\n/).entries()) {
    const line = raw.split("#", 1)[0].trim();
    if (!line) continue;
    const match = /^([a-z0-9][a-z0-9_.-]*)\s*==\s*([0-9][a-z0-9.!+_-]*)$/i.exec(line);
    if (!match) throw new Error(`requirements.txt 第 ${index + 1} 行必须锁定唯一版本`);
    const name = match[1].toLowerCase().replace(/[-_.]+/g, "-");
    if (pins.has(name)) throw new Error(`requirements.txt 重复声明 ${name}`);
    pins.set(name, match[2]);
  }
  for (const name of required) {
    if (!pins.has(name)) throw new Error(`requirements.txt 缺少 ${name}`);
  }
  return pins;
}

export function compareDataPackages(pins, installed) {
  const differences = [];
  for (const [name, version] of pins) {
    const actual = installed[name];
    if (actual !== version) {
      differences.push(`${name} 需要 ${version}，当前${actual ? "为 " + actual : "未安装"}`);
    }
  }
  return differences;
}

// Read distribution metadata only. Never import the data providers or query them.
const versionCode = `
import json, sys
from importlib.metadata import PackageNotFoundError, version
installed = {}
for name in sys.argv[1:]:
    try:
        installed[name] = version(name)
    except PackageNotFoundError:
        installed[name] = None
print(json.dumps(installed))
`;

export async function checkInstalledDataPackages(python, pins) {
  const { stdout } = await run(python, ["-I", "-B", "-c", versionCode, ...pins.keys()], {
    windowsHide: true,
    timeout: 30000,
    maxBuffer: 64 * 1024,
    encoding: "utf8"
  });
  return compareDataPackages(pins, JSON.parse(stdout));
}
