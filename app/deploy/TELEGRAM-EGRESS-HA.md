# Telegram 出口监控与切换

服务只检查 `https://api.telegram.org/` 的 HTTPS 首跳，不读取机器人密钥或发送测试消息。
当前主线路为原有香港中继，日本、新加坡出口也经该中继连接。三条出口可隔离不同目的地链路问题。
SSH 隧道、香港中继或本机 Mihomo 整体故障仍会影响全部出口。第二条独立接入需要另行验证。

## 优先恢复现有订阅的直连

Mihomo 可以直接连接订阅节点。`dialer-proxy` 指定连接该节点时使用的上游。
当前生产的 `subscription-1x` 是 file 类型，实际读取 `home04-relay.yaml`。
2026 年 12 月 12 日起，Telegram 单独使用 `qp-telegram-home04` 来检查同一份节点文件。
11 月 27 日备份中的同名 HTTP provider 则每小时刷新一次。排查时应从配置里的
provider 路径或 URL 确认来源，文件名相似的订阅可能属于不同服务。

取回供应方授权的当前节点清单后，在私有的隔离实例中保留节点的地址、端口、密码、
加密和混淆参数，并分别测试直接连接与经过现有上游连接。
先核对生产机到节点端口的 TCP 结果，再用该节点检查 Telegram 的 HTTPS 首跳。
重复验证成功后，可按下文步骤将该节点接入独立线路。若订阅请求返回 HTTP 401，
应先核对供应方的订阅授权，继续用当前正常的生产路径承载流量。

2026 年 12 月 12 日早晨，从生产机验证原香港家宽 04、日本 01 和新加坡 01 时，
三者各自解析到的 IPv4 地址均在订阅端口连接超时。隔离实例保留原 Shadowsocks
和混淆参数，连续两轮直连均失败，同期生产路径的三个出口均返回 HTTP 302。
11 月 27 日备份中的生产订阅地址经香港返回 HTTP 401，直连返回 HTTP 403。
这些响应未给出账号到期或欠费的证据。

同日上午，更新后的授权地址经生产代理返回 HTTP 200。供应方报告账户有效且有流量余额，
返回的配置与 12 月 7 日缓存逐字节相同，共 82 个 Shadowsocks 节点和三个入口域名。
按生产解析方式，以及在隔离端口复现订阅的节点别名和 DNS 后，两轮均为 0/82 直连可用。
代表节点的实际拨号使用了别名对应的公网地址。日本节点的一次连接在生产网卡上发出
6 个 TCP SYN，等待 6 秒均未收到 SYN-ACK 或 RST。现场能定位到 TCP 握手阶段，
仅凭这些观测无法判定连接在哪一侧被丢弃。

### 订阅刷新

`qp-telegram-subscription-refresh.timer` 每小时通过生产代理获取候选清单。
凭据文件为 `/etc/mihomo/telegram-subscription.url`，权限 `root:mihomo 0640`。
服务验证 HTTPS、节点和相关域名映射后，原子更新私有候选文件
`/var/lib/qp-telegram-subscription/candidate.yaml`。获取或校验失败会保留上次成功的文件。
候选包含节点及其关联的 hosts 别名。供应商 DNS 属于其完整客户端配置，若单独验证，
应在隔离端口复现。候选通过生产机到 Telegram 的 HTTPS 测试后再接入正式路由。

程序安装在 `/usr/local/libexec/qp-telegram-subscription-refresh`，对应 service 和 timer
安装在 `/etc/systemd/system`。以下命令可核对最近一次下载时间和结果。

```bash
systemctl list-timers qp-telegram-subscription-refresh.timer
journalctl -u qp-telegram-subscription-refresh.service -n 10
sudo -u mihomo /usr/bin/python3 -IB /usr/local/libexec/qp-telegram-subscription-refresh --check-age
```

## Mihomo 内部的 Telegram 健康检查

2026 年 12 月 12 日，控制器的历史记录显示共享 provider 对 Telegram 的检查间隔为
300 秒。代理组通过 `use` 引入节点时，单独设置组的 `interval: 60` 未达到预期。
为 Telegram 单独创建 file provider，在 provider 上直接设置 API 根地址、60 秒间隔、
10 秒超时、`lazy: false` 和成功状态码 200–399。原有共享 provider 继续检查 gstatic。
两个 provider 使用同一条 SSH 转发。应用的分钟探针负责验证实际入口及主备切换。

用系统 Python 运行 `deploy/bin/qp-telegram-provider` 可校验生产配置。
需要重建时用 `--config <原文件> --out <新的私有文件>`。工具仅修改 Telegram 引用和
专用 provider，校验整份配置的语义差异。依次运行 Mihomo 原生配置检查、现有
`qp-telegram-routes` 校验和隔离实例实测。热加载后检查控制器
`/providers/proxies` 的 `qp-telegram-home04` 健康历史，核实相邻两次自然采样相距约一分钟。
本次变更的原始配置备份为 `/etc/mihomo/config.yaml.bak.20261212-telegram-provider`。
如需单独回退此项，先核实备份之后的其他修改，恢复对应的 provider 和组引用并重新校验、热加载。

## 上线顺序

1. 在生产主机用系统 Python 和 PyYAML 运行 `deploy/bin/qp-telegram-routes --out <新的私有候选文件>`。
   该工具只从本地订阅按精确节点名取值，输出含密钥，权限 0600。不得上传配置文件。
   对候选运行 Mihomo 配置校验和隔离实测，备份原配置后再原子替换与热加载。原有
   `📲 Telegram` 组保留。新选择器 `QP-Telegram` 仅匹配 `api.telegram.org`。
   127.0.0.1 的 17891、17892、17893 只允许探测该域名，分别固定到原出口、日本、新加坡。
2. 发布包含探针的 qp 包，核对数据库版本、API 健康、`qp job list` 和已安装模块。
   将 `qp-telegram-egress.timer`、`qp-job@ops.telegram_egress.service.d/10-timeout.conf`、
   `qp-telegram-routes.path` 和同名服务安装到系统单元目录，重载 systemd。
   运行一次 `qp-telegram-routes.service`，启用路径监控。它在本地文件变化后校验配置，
   不自动替换节点或重载生产。以每分钟实际健康采样核对可用线路数。
3. 确认通知端点为标准 Telegram API、代理为 `http://127.0.0.1:7890`，本机控制器为
   `127.0.0.1:9090`。在 `/etc/qp/qp.env` 设置 `QP_TELEGRAM_EGRESS_ENABLED=1`，
   启动一次 `qp-job@ops.telegram_egress.service`，确认新样本后启用定时器。
   原库存采集器继续记录时延，告警开闭只由独立探针负责，其他检查保持原样。
   使用已经包含首跳修复的版本后可以停用旧版 40、41 两个采集覆盖文件。
4. 每次发布检查控制器的选择器、独立作业注册、定时器和最近样本。若代理订阅变化导致校验失败，
   保留原有线路，按步骤 1 重新生成并测试。确认更新后的文件和运行配置均有效，再重跑校验服务。

## 接入第二条独立中继

准备一台生产机能直接访问的代理，或一条通往独立主机的 SSH 隧道。使用 SSH 时，
使用该主机的已验证公钥指纹，在独立的回环端口提供 SOCKS5。核对远端主机与出站路径，
香港现有隧道断开时备线应能独立工作。

1. 将单节点 Mihomo 文件放在 `/etc/mihomo/telegram-independent.yaml`，权限建议为
   `root:mihomo 0640`。文件包含 `proxies` 列表，列出一个 SS、SOCKS5 或 HTTP 代理。
   渲染器将其命名为 `QP-TG-Independent`，专用探测端口为 `127.0.0.1:17894`。
2. 先准备包含四条线路探测逻辑的应用版本。在隔离的 Mihomo 实例中验证新配置，
   使香港与其两个二跳出口都不可用，核对实际代理入口通过独立中继完成 Telegram HTTPS 首跳。
   恢复香港后，验证连续健康五分钟再回切。保存生产配置备份后再热加载。
3. 在 `/etc/qp/qp.env` 设置 `QP_TELEGRAM_INDEPENDENT_ENABLED=1`，运行独立探针，
   核对 `telegram.egress` 的四条线路及 `independent_ok=true`。独立线路失联时，
   即使另外三条均可用，运维页的 `telegram.egress.routes` 也会标红。
   需要回退时恢复三条线路的配置及对应开关，再核对一次生产采样。

## 故障判定

每分钟第 15 秒检查实际入口和已配置的候选线路，失败间隔一秒再试一次，证书校验失败不重试。
入口失败后只选择本轮可用的备线，重新从 7890 访问成功才认定切换成功。验证失败尝试下一条，
仍失败则回退。正常回切需要连续健康满 300 秒，漏采重新计时。若当前备线也故障，立即选可用线路。
操作仅限该选择器，不主动断开已有连接。无机器人 POST 重放。

连续两分钟采样失败创建一次 warning，持续满 5 分钟升级一次 critical。
连续两次成功后关闭事件，并通过原有发件箱发送一次恢复摘要。重复分钟和缺失采样不累计。
健康检查每 5 分钟核验最近样本，探针停更约 5–10 分钟可发现。
运维页的 `telegram.egress` 为实际入口，`telegram.egress.routes` 为健康出口数量，
低于两条或控制异常时标红。明细保留首错、时延、选择器、切换前结果及告警变化。
`telegram.egress.watchdog` 为采样存活状态。旧的直连探测失败不影响告警。

故障、升级、恢复和实际投递终态失败在本地记录。可通过以下一个环境变量启用外部备用通知。
凭据存放在 root:qp 0640 的独立文件中，生产静默开关仍优先。备用通道只发送事件编号和固定摘要。
回执丢失标记 unknown，禁止重发业务消息。

- `QP_EGRESS_BACKUP_WECOM_FILE` 指向企业微信群机器人 HTTPS Webhook 地址文件。
- `QP_EGRESS_BACKUP_SMTP_FILE` 指向含 host、username、password、sender、recipient、可选 port
  的 JSON 文件，使用隐式 TLS，默认端口 465。

不配置外部通道时结果为 `local_only`。检查近七天可用率、切换、告警和实际通知状态可执行

```bash
sudo -u qp psql -X -d qp -f /opt/qp/current/deploy/telegram-egress-week.sql
systemctl status qp-telegram-egress.timer qp-telegram-routes.path
journalctl -u qp-job@ops.telegram_egress.service --since today
```

## 回退

将 `QP_TELEGRAM_EGRESS_ENABLED` 设为 0，停止并禁用新增的定时器及路径监控。
确认当前探针作业已退出，恢复原 Mihomo 配置备份并校验后热加载。
核对 7890 首跳、原代理规则及库存告警恢复。若需要回退应用，恢复与原版本匹配的采集覆盖，
按发布脚本的数据库和健康检查切回 0.3.149。本改造没有数据库迁移，不要回退 0020。
