// Fault injection for the notification chain: a sender timeout, a nonzero
// exit, a receipt without a platform message id, a sender that throws, and a
// busy SQLite drain lock.  No process, socket or network implementation may
// reach the host: every sender is an explicit fake and the lock is local.
import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { mkdtemp, rm, stat, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import {
  classifyHermesAck,
  confirmsHermesDelivery,
  sendViaHermes,
  transportDiagnostic
} from "../src/notification-transport.mjs";
import { settleSenderCall } from "../src/notification-attempt.mjs";
import { acquireDrainLock, ensureLayout, layout } from "../src/notification-store.mjs";

const EVENT_ID = "astock-2026-11-10-success-telegram-v1";
const ACK_JSON = JSON.stringify({
  success: true,
  platform: "telegram",
  chat_id: "synthetic-chat",
  message_id: "42"
});

function fakeChild({ exitCode = 0, stdout = "", stderr = "", hang = false, spawnError = null } = {}) {
  const child = new EventEmitter();
  child.stdout = new PassThrough();
  child.stderr = new PassThrough();
  child.stdin = new PassThrough();
  child.kill = () => {
    queueMicrotask(() => child.emit("close", null));
    return true;
  };
  queueMicrotask(() => {
    if (spawnError) {
      child.emit("error", spawnError);
      return;
    }
    child.emit("spawn");
    if (stderr) child.stderr.write(stderr);
    if (stdout) child.stdout.write(stdout);
    if (!hang) child.emit("close", exitCode);
  });
  return child;
}

function spawnReturning(child) {
  return () => child;
}

test("发送超时：进程已启动但未回执一律记为 ambiguous，且诊断不含原始输出", async () => {
  const child = fakeChild({ hang: true });
  const result = await sendViaHermes(
    { message: "SENSITIVE_SYNTHETIC_BODY" },
    { timeoutMs: 20, spawnImpl: spawnReturning(child) }
  );
  assert.equal(result.ok, false);
  assert.equal(result.started, true);
  assert.equal(result.timedOut, true);
  assert.equal(result.receiptRejectReason, "timed_out");
  assert.equal(confirmsHermesDelivery("", 0), false);

  const settlement = settleSenderCall({ entered: true, thrown: false, result });
  assert.deepEqual(settlement, { disposition: "ambiguous", reason: "timed_out" });

  const diagnostic = transportDiagnostic(EVENT_ID, {
    started: result.started,
    exitCode: result.exitCode,
    timedOut: result.timedOut,
    stdoutBytes: result.stdoutBytes,
    stderrBytes: result.stderrBytes,
    receiptRejectReason: result.receiptRejectReason
  });
  assert.equal(diagnostic.schemaVersion, "1.0");
  assert.equal(diagnostic.timedOut, true);
  assert.equal(diagnostic.receiptRejectReason, "timed_out");
  assert.equal(diagnostic.message, undefined);
  assert.ok(!JSON.stringify(diagnostic).includes("SENSITIVE"));
});

test("非零退出：即使 stdout 是完整回执，也不确认送达", async () => {
  const result = await sendViaHermes(
    { message: "x" },
    { spawnImpl: spawnReturning(fakeChild({ exitCode: 2, stdout: ACK_JSON })) }
  );
  assert.equal(result.ok, false);
  assert.equal(result.started, true);
  assert.equal(result.ack, null);
  assert.equal(result.receiptRejectReason, "exit_not_zero");
  assert.equal(confirmsHermesDelivery(ACK_JSON, 2), false);
  assert.deepEqual(
    settleSenderCall({ entered: true, thrown: false, result }),
    { disposition: "ambiguous", reason: "exit_not_zero" }
  );
});

test("回执缺 message_id：退出码为 0 也拒绝确认", async () => {
  const stdout = JSON.stringify({ success: true, platform: "telegram", chat_id: "synthetic-chat" });
  assert.deepEqual(classifyHermesAck(stdout, 0), {
    ack: null, receiptRejectReason: "message_id_not_string"
  });
  const result = await sendViaHermes(
    { message: "x" },
    { spawnImpl: spawnReturning(fakeChild({ exitCode: 0, stdout })) }
  );
  assert.equal(result.ok, false);
  assert.equal(result.started, true);
  assert.equal(result.receiptRejectReason, "message_id_not_string");
  assert.deepEqual(
    settleSenderCall({ entered: true, thrown: false, result }),
    { disposition: "ambiguous", reason: "message_id_not_string" }
  );

  const numeric = JSON.stringify({ success: true, platform: "telegram", message_id: 42 });
  assert.deepEqual(classifyHermesAck(numeric, 0), {
    ack: null, receiptRejectReason: "message_id_not_string"
  });
});

test("发送器抛出：未取得任何启动证明时仍记为 ambiguous，不重发", () => {
  assert.deepEqual(
    settleSenderCall({ entered: true, thrown: true, result: undefined }),
    { disposition: "ambiguous", reason: "sender_threw_unproven" }
  );
});

test("已证明未启动的失败保持 pending，可安全重试", () => {
  const result = {
    ok: false,
    started: false,
    timedOut: false,
    receiptRejectReason: "spawn_failed"
  };
  assert.deepEqual(
    settleSenderCall({ entered: true, thrown: false, result }),
    { disposition: "pending", reason: "spawn_failed" }
  );
});

test("SQLite 锁冲突：第二个持有者拿不到锁，且锁文件不被删除或改写", async (t) => {
  const root = await mkdtemp(path.join(os.tmpdir(), "astock-notify-lock-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const paths = await ensureLayout(root);

  const first = await acquireDrainLock(paths);
  assert.equal(typeof first, "function");

  const second = await acquireDrainLock(paths);
  assert.equal(second, null);

  const held = await stat(paths.lock);
  assert.equal(held.isFile(), true);
  assert.ok(held.size > 0);

  await first();

  const third = await acquireDrainLock(paths);
  assert.equal(typeof third, "function");
  await third();
  assert.equal(layout(root).lock, paths.lock);
});

test("预置的空锁文件失败关闭，不初始化数据库", async (t) => {
  const root = await mkdtemp(path.join(os.tmpdir(), "astock-notify-lock-empty-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const paths = await ensureLayout(root);
  await writeFile(paths.lock, "");

  assert.equal(await acquireDrainLock(paths), null);
  const after = await stat(paths.lock);
  assert.equal(after.isFile(), true);
  assert.equal(after.size, 0);
});
