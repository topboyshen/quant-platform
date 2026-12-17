# Telegram 出口探测修复 · 2026-12-11

北京时间 15:18，生产机为 `0.3.148-integrity-f0bf0cff` 的 `qp-collect.service`
启用了单独的采集器修复。未修改发布包、代理线路、通知发送逻辑、数据库或定时计划。
15:19 查询时没有仍在触发的 `egress:telegram_api` 告警。

## 故障证据

- 14:40:02 代理连接 `api.telegram.org`，14:40:07 又连接 `core.telegram.org`，
  14:40:12 开始检查下一目标。API 根地址实测返回 HTTP 302，
  跳转到 `https://core.telegram.org/bots`。原采集器跟随跳转，文档站失败也会触发 API 告警。
  14:40:21 触发的告警于 14:50:14 随下一次健康快照自动恢复。
- 03:50、04:00 和 09:40 的失败时段只观察到 API 连接。旧健康记录没有保留具体异常，
  无法确认各次失败原因。排查时近 72 小时的 364 次代理 API 探测有 9 次失败，
  同期 31 条生产 Telegram 通知均记录为 `sent`。Mihomo 的 Telegram 组仅有一个在用节点。

## 修复与验证

[采集器](../backend/qp/collect/legacy.py) 对 Telegram 代理及直连检查只取首跳，
保留原有 TLS 验证和 HTTP 状态判定。仅在代理 API 的 GET 出现网络异常时，
等 1 秒经同一代理重试一次。快照保留 `attempts` 和 `first_error`，耗时包含两次尝试及等待。
证书校验失败、HTTP 5xx 和重试后仍失败都会报错。直连只供观察，不能替代代理探测。

- [新增回归测试](../backend/tests/test_telegram_egress.py) 在旧实现复现 4 个失败。
  修复后与 `test_m2.py`、`test_notify_telegram.py` 合计 37 项通过。
- 原代理连续 4 次返回 302。隔离 systemd 采集和读取实际加载命令后的临时快照复测
  分别用时 11.53 秒、13.47 秒，Telegram 首跳分别为 2173 毫秒、2119 毫秒，
  gstatic 和 DoltHub 也都正常。直连仍不可达。两次验证均未写生产收件箱或触发通知。
- `systemd-analyze verify` 通过。API 和 Mihomo 启动时间未变。下一次原定生产采集为 16:30，
  上述验证未覆盖该定时批次。

## 版本切换与回退

生产覆盖文件为 `/etc/systemd/system/qp-collect.service.d/40-telegram-first-hop.conf`。
仅当 `/opt/qp/current` 指向上述版本时才使用
`/usr/local/lib/qp-collect-0.3.148-telegram/legacy.py`，SHA-256 为
`83b0841ac3cd17827147b169eabec35a6f13b304309c6781a4922ef790e58609`。
已验证其他版本会走标准的 `python -m qp.collect.legacy`。下一版应包含仓库中的采集器修复。

如需回退，或已核对新版包含修复，可停用该覆盖文件。下次启动采集器时使用发布包内的模块。

```bash
conf=/etc/systemd/system/qp-collect.service.d/40-telegram-first-hop.conf
sudo mv -n "$conf" "$conf.disabled"
sudo systemctl daemon-reload
systemctl show qp-collect.service -p DropInPaths -p ExecStart
systemctl list-timers qp-collect.timer
```
