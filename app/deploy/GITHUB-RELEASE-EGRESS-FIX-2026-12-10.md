# github_release 探测故障与 mihomo GitHub 直连规则（2026-12-10）

> 状态：**已生效，未触发回滚**。本次只改生产 mihomo 规则
> `/etc/mihomo/config.yaml` 一行并热加载；未改 qp 代码、数据库、release、
> systemd timer 或通知内容。手动 `market.sources` 探测 run 32173 已闭环。

## 1. 结论

- 根因：mihomo 关键字规则 `DOMAIN-KEYWORD,github` 指向兜底组
  `🐟 漏网之鱼`，该组当时选中的节点 `🇭🇰 香港家宽 04丨1x HK` 到 GitHub 的
  TLS 连接被重置（`SSLEOFError`）；同一代理到其它目的地正常，生产直连
  GitHub 正常。
- 修复：在 keyword 规则前插入 `DOMAIN-SUFFIX,github.com,DIRECT`
  （2026-12-10 07:26:53 CST 热加载，HTTP 204，服务未重启）。
- 验证：经代理 3/3 次 200；qp 自身 `github_release_tag()` 返回
  `2026-12-09`；手动探测 run **32173** succeeded，8/8 源全通、`failed=[]`。
- 备份：`/etc/mihomo/config.yaml.bak.20261210-github-direct`
  （sha256 `8380e1df292c3c0c6ebc2428d44ee3218b7438c99b136406a6dc36d5d8f05a7d`）。

## 2. 症状与时间线

2026-12-10 02:02–07:02，告警每小时入队一条
`market_source_failure`，正文 `market.sources failed: github_release`
（规则见 `app/backend/qp/jobs/alert_rules.py:86-96`：eastmoney 豁免，
其余失败源每小时一条）。

探测记录（生产 `market.source_status`，source=`github_release`）：

| 时间（CST） | 结果 | 耗时 | detail |
|---|---|---|---|
| 2026-12-09 09:05 | ok | 1272.3 ms | tag `2026-12-08` |
| 2026-12-09 13:05 | ok | 1402.1 ms | tag `2026-12-08` |
| 2026-12-09 19:05 | **fail** | 593.0 ms | `{"error":"SSLEOFError"}` |
| 2026-12-10 06:55 | **fail** | 591.9 ms | `{"error":"SSLEOFError"}` |

同一次 06:55 探测中 dolt/tencent/sina/akshare_sina_calendar/cninfo/baostock/
eastmoney 均 ok，只有 `github_release` 失败；`via_proxy=true`。

另：02:52 有一条 `egress:telegram_api unreachable via proxy` 单次告警，
之后未复现，未纳入本次变更。

## 3. 诊断（2026-12-10 07:14–07:24 CST，只读）

生产机（`VM-0-3-ubuntu`）实测：

| 路径 | 目标 | 结果 |
|---|---|---|
| 经 `127.0.0.1:7890` | `api.github.com` / `github.com` | 3/3 次 TLS 握手被重置，`SSL_ERROR_SYSCALL`，约 0.5 s |
| 经 `127.0.0.1:7890` | `www.google.com` | 200（代理出口本身正常） |
| 直连 | `api.github.com` | 200，0.246 s |
| 直连 | `github.com` | 200，0.803 s |

mihomo（v1.19.33）日志：

```text
[TCP] 127.0.0.1:... --> api.github.com:443 match DomainKeyword(github) using 🐟 漏网之鱼[🇭🇰 香港家宽 04丨1x HK]
```

- 组 `🐟 漏网之鱼`（`type: select`，成员 `🦄 独角兽`、`DIRECT` +
  `subscription-1x` 全部节点）当时选中香港节点；该节点到 api.github.com
  的延迟测试失败，`DIRECT` 为 85 ms 正常。
- 结论：不是 GitHub 限流（无 403），不是 qp 代码问题；是 mihomo 该节点
  到 GitHub 的链路故障。qp 的 `fetch` 对该探测固定走代理
  （`app/backend/qp/market/http.py:16,42`），因此探测失败。
- 影响：主链路 Dolt 正常，当日数据不受影响；`latest_eod` 的
  GitHub 兜底来源（`app/backend/qp/jobs/market_fetch.py:285-293`、
  `app/backend/qp/jobs/market_health.py:208-209`）在故障期间不可用。

## 4. 变更

`/etc/mihomo/config.yaml`（订阅生成，0600 `mihomo:mihomo`）：

```diff
@@ -13072,6 +13072,7 @@
     - 'DOMAIN-SUFFIX,zb.com,🐟 漏网之鱼'
     - 'DOMAIN-SUFFIX,zello.com,🐟 漏网之鱼'
     - 'DOMAIN-SUFFIX,zeronet.io,🐟 漏网之鱼'
+    - 'DOMAIN-SUFFIX,github.com,DIRECT'
     - 'DOMAIN-KEYWORD,github,🐟 漏网之鱼'
     - 'DOMAIN-KEYWORD,jav,🐟 漏网之鱼'
     - 'DOMAIN-KEYWORD,pinterest,🐟 漏网之鱼'
```

- 规则自上而下匹配，新行位于 keyword 规则之前；只影响 `github.com` 后缀
  （含 `api.github.com`），`github.io`、`githubusercontent.com` 等保持原样。
- 兜底组的选择未改，其它兜底流量不受影响。
- 变更前 sha256 `8380e1df…f05a7d` → 变更后
  `1552bee96a93fa0bf43490304d7cad87866a39df2a2dca32f772b2dd399083be`
  （651,261 B）。
- 应用步骤：备份 → 唯一锚点插入 → `mihomo -t -d /etc/mihomo` 通过 →
  `PUT /configs?force=true` 热加载（204）。mihomo 服务未重启
  （`ActiveEnterTimestamp=2026-11-15 08:04:57 CST`）。

## 5. 验证与告警闭环

- 代理实测：`api.github.com/repos/chenditc/investment_data/releases/latest`
  3/3 次 200（0.526 / 0.260 / 0.256 s）。
- 规则命中：`match DomainSuffix(github.com) using DIRECT`。
- qp 自身代码路径：`github_release_tag()` → `tag=2026-12-09`，294.6 ms。
- 手动探测：`systemctl start qp-job@market.sources.service`
  - run **32173** succeeded，2.557 s，
    `{"ok_count": 8, "total": 8, "failed": []}`
  - `source_status`：`2026-12-10T07:27:32.831+08:00`，ok=true，
    via_proxy=true，282.5 ms，`detail={"tag":"2026-12-09"}`
- 告警规则每小时读取最新一次运行结果，最新已成功且 `failed=[]`，
  后续不再入队 `market_source_failure`。

## 6. 回滚

未触发。若需回滚：

```bash
sudo cp -p /etc/mihomo/config.yaml.bak.20261210-github-direct /etc/mihomo/config.yaml
sudo /usr/local/bin/mihomo -t -d /etc/mihomo
curl -sS -X PUT 'http://127.0.0.1:9090/configs?force=true' \
  -H 'Content-Type: application/json' -d '{"path":"/etc/mihomo/config.yaml"}'
sudo sha256sum /etc/mihomo/config.yaml   # 应回到 8380e1df…f05a7d
```

热加载接口异常时用 `systemctl restart mihomo` 兜底（约 1–2 秒代理中断）。
回滚后 github 流量恢复走 `🐟 漏网之鱼`，即故障前状态（会再次失败）。

## 7. 后续注意

- config.yaml 由订阅生成；已确认无 cron/systemd timer 或脚本会自动重写它
  （unit 仅有 `ExecStart=mihomo -d /etc/mihomo`），但**重新拉取订阅并替换
  配置后本规则会丢失**，需按 §4 重新加入。备份文件保留即可恢复。
- 该规则依赖生产直连 GitHub 可用（本次实测正常）。若直连后续被重置，
  需重新评估：可改指向其它可用节点/组，或扩展规则范围。
- 当前只覆盖 `github.com` 后缀；若后续需要 `githubusercontent.com`
  （release 资产下载等）或 `github.io`，另行评估后再加。

## 8. 参考

- 规则与告警：`app/backend/qp/jobs/alert_rules.py:86-96`
- 探测与兜底：`app/backend/qp/market/sources.py:32,229-231,340`、
  `app/backend/qp/jobs/market_fetch.py:285-293`、
  `app/backend/qp/jobs/market_health.py:208-209`
- 代理客户端：`app/backend/qp/market/http.py:16,42`
- 定时器：`app/deploy/systemd/qp-market-sources.timer`
  （06:55 / 09:05 / 13:05 / 19:05 CST）
- 生产路径：`/etc/mihomo/config.yaml`、`/etc/mihomo/config.yaml.bak.20261210-github-direct`
