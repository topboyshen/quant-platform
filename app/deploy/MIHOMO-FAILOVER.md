# Mihomo 香港与京东云主备线路

上海实例在 2026 年 12 月 12 日 09:47:22（北京时间）热加载了主备配置。
Mihomo 保持 Rule 模式，主机 HTTP、SOCKS5 和 Docker 网关 HTTP 共用相同的路由规则。

| 流量 | 策略 |
| --- | --- |
| 普通代理和兜底代理 | `🦄 独角兽` 按香港、京东云顺序自动选择健康线路；配置 `dmit-relay.yaml` 时 DMIT 两节点优先，随后香港、京东云 |
| 订阅更新出口 | 使用相同的主备顺序。下载仍需手动授权和按需触发 |
| Telegram 网页和其他非 Bot 规则 | 13 条原来固定经过香港的规则改用普通代理组 |
| `api.telegram.org` | 默认跟随普通主备组，保留 [Bot API 四路探针](TELEGRAM-EGRESS-HA.md)，仅专项接管后执行 5 分钟防抖 |
| 直连和拦截 | 保留原规则及业务选择。两条代理均失败时不会自动切到腾讯云直连 |

## 运行方式

普通业务的 12 个选择器保留原有直连、拦截选项，代理选项统一引用主备组。
原来单独指定香港节点的兜底组也选中主备组。一般业务无需额外的切换守护进程。

| Provider | 文件 | 本地端口 |
| --- | --- | --- |
| `subscription-1x` | `/etc/mihomo/home04-relay.yaml` | `127.0.0.1:38187` |
| `qp-global-jd` | `/etc/mihomo/telegram-independent.yaml` | `127.0.0.1:38188` |

两条普通线路各自每 30 秒检查一次 `https://www.google.com/generate_204`，超时 6 秒，
要求返回 204，空闲时也检查。实测该地址在两端都经过代理。原 Gstatic 地址在京东云会匹配直连。
香港恢复健康后优先使用香港。检测有时间差，已建立的 TCP 连接需要客户端重连。
单个目标站点的异常未必影响健康检查。现有两条线路只承载 TCP。

京东云节点名沿用 `jd-telegram`。专用服务 `qp-telegram-jd.service` 经 SSH 将本机端口
转到京东云的 Mihomo HTTP 代理，最终出口由京东云的规则决定。两条中继仍共用腾讯云本机
Mihomo 和一家上游节点商。停用京东云隧道会同时影响普通业务和 Bot API 备线。

### 额外优先线路（DMIT）

2026 年 12 月 18 日接入可选的两条 DMIT 私有节点，配置细节与验证见
[DMIT-RELAY-2026-12-18.md](DMIT-RELAY-2026-12-18.md)。

- 私密节点文件 `/etc/mihomo/dmit-relay.yaml`（`root:mihomo 0640`，不入库）只含
  `proxies:` 列表。`qp-telegram-routes` 默认读取它（或用 `--dmit` 指定），验证后追加到
  生成的顶层 `proxies:`，不加入 `QP-Telegram` 选择器，四路固定探测端口和规则不变。
- `🦄 独角兽` 保留两个 provider，并以 `proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]` 声明前置
  成员；运行顺序是 DMIT 两节点、香港、京东云。`订阅更新出口` 仍只用香港和京东云。
  `🔎 OpenAI` 选择器可引用额外中继节点，默认首选 DMIT。
- `qp-telegram-routes`、`qp-mihomo-failover` 校验成员顺序与运行时健康；`qp-telegram-routes.path`
  监控 `dmit-relay.yaml`。修改该文件或共享组成员后，先运行校验器，再按“重建与回退”热加载。

## 验收与复查

隔离副本使用相同的策略和真实中继，仅在副本的香港连接前增加可关闭的本地转发。
断开后 24.8 秒两个主备组都选中京东云，恢复后 29.7 秒回到香港，期间没有手动触发检查。
三个阶段的 Google、YouTube、DoltHub 兜底和 Telegram 网页 HTTPS 验证均成功。
另一次隔离演练将两条线路同时指向不可用端口，两条健康记录都失败，四项代理请求全部失败。
两条都不健康时控制器仍可能显示首个节点，请同时查看各 provider 的健康历史。

上线时核对全部 13,122 条规则。生产 HTTP、SOCKS5 和 Docker 网关 HTTP 的 HTTPS 验证通过，
Bot API 四个受限探测入口均返回 302。后续生产验收仅断开 Mihomo 到香港转发端口的 TCP 连接，
保留管理 SSH 和京东云线路。

在仓库根目录执行以下只读检查。控制器只在本机访问。

```bash
sudo -u mihomo /usr/bin/python3 -IB - < app/deploy/bin/qp-mihomo-failover
sudo -u mihomo /usr/bin/python3 -IB - --runtime < app/deploy/bin/qp-mihomo-failover
sudo -u mihomo /usr/bin/python3 -IB - < app/deploy/bin/qp-telegram-provider
sudo -u mihomo /usr/bin/python3 -IB - < app/deploy/bin/qp-telegram-routes
systemctl is-active mihomo qp-telegram-jd.service qp-telegram-egress.timer qp-telegram-routes.path
curl -fsS --noproxy '*' http://127.0.0.1:9090/proxies |
  jq '.proxies | {main: .["🦄 独角兽"].now, update: .["订阅更新出口"].now, bot: .["QP-Telegram"].now}'
curl -fsS --noproxy '*' http://127.0.0.1:9090/providers/proxies |
  jq '.providers | .["subscription-1x"], .["qp-global-jd"] | .proxies[] | {name,alive,history: .history[-3:]}'
```

### 排查缓存中的固定选择

2026 年 12 月 12 日首次生产断路时，香港入口全部 14 条连接被关闭。Bot API
和订阅更新出口自动转到京东云，普通代理仍选中已失联的香港入口。控制器返回的
`🦄 独角兽.fixed` 是早已移除的香港 02。该组从手动选择改成自动回退后，
`profile.store-selected` 保留了旧选择。仅校验 YAML 或使用空缓存演练会漏掉这种故障。

保留生产选择缓存的内存副本复现了问题。只清除该组的旧固定选择后，香港断路状态下
四项请求立即经京东云恢复，重启副本也通过。生产只清除了该组的旧选择，原有 13 个选择器不变。
后续演练应使用私有目录中的缓存副本，保留 `store-selected`，避免两个进程共用同一个缓存文件。

上线后运行上方 `--runtime` 校验，核对普通主备组和订阅更新出口的成员顺序、`fixed` 和
`now`。若检查报告固定选择，确认该组应自动回退后，可在本机控制器对这一个组的
`/proxies/<URL 编码后的组名>` 发出 DELETE，清除手动选择。再次检查 `fixed` 为空且当前线路
符合健康状态。不要清空整个缓存或改动 Bot API 的选择器。

清除固定选择后、Bot 接入共享组前，10:05:13 再次断开生产香港入口。普通代理组和订阅更新出口在 0.26 秒时已选中京东云，
Bot API 在 11.50 秒时切换。断路期间十项 HTTPS 验证均命中京东云并通过。
10:05:26 恢复香港，普通业务 27.46 秒后回切，Bot API 在 10:12:19 自动回切。
复查十项新连接均经香港，已有长连接仍可能留在京东云。以上是本次观测值。
Bot 切换前一次测试请求失败，客户端仍需处理短时中断。

10:20 将 Bot 默认出口改为同一个主备组。10:22:13 断开生产香港入口，0.12 秒时共享组已选中京东云，
香港恢复后 25.54 秒选回香港。断路前、断路中、回切后三轮各十项 HTTPS 验证均通过。
详见[生产验收报告](TELEGRAM-SHARED-FAILOVER-2026-12-12.md)和 `qp-bot-shared-live-20261212.service` 日志。
检查 `QP-Telegram.now` 为共享组后，
继续查看共享组的 `now` 和实际连接链，以确定最终出口。

## 重建与回退

1. 节点文件和生产配置含私密信息，不提交仓库。保留四路 Telegram 配置及专用 provider。
   需要重建主备时，给上方第一条命令的 Python 参数加上
   `--config <原文件> --out <新候选文件>`，在同一个私有目录生成 0600 文件。
   工具不覆盖已有文件。用 `qp-telegram-routes` 对候选文件再次渲染到另一私有文件，接入共享组。
   对最终文件执行三个校验器和 `mihomo -d /etc/mihomo -t -f <候选文件>`。
2. 热加载前记录运行时选择和配置指纹，在隔离副本复核。私有备份校验后同目录原子替换配置，
   用本机控制器的 `PUT /configs?force=true` 热加载。保留原有业务选择，将单独指定香港的
   业务选择改为主备组。复查入口、健康历史和 Bot API 分钟采样。
3. 先按 [Bot 共享组回退步骤](TELEGRAM-EGRESS-HA.md) 移除 Bot 对共享组的依赖。
   普通主备变更前的备份是 `/etc/mihomo/config.yaml.bak.20261212-global-ha`，已含 Bot API 四路配置。
   如需回退，先合并后续无关改动，验证备份，按相同步骤替换并热加载。核对各业务选择及 Bot API。
   保留两条 SSH 隧道、Bot API 探针和独立节点文件。
