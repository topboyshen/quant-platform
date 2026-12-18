# Telegram 出口监控与切换

Bot API 和普通代理业务默认使用同一个 [Mihomo 香港与京东云主备组](MIHOMO-FAILOVER.md)。
香港中继故障及恢复时，Mihomo 直接决定新连接的线路。只有 Telegram 专项故障需要应用介入。

服务只检查 `https://api.telegram.org/` 的 HTTPS 首跳，不读取机器人密钥或发送测试消息。
当前主线路为原有香港中继，第一备线为京东云独立 SSH 隧道。日本、新加坡出口仍经香港中继。
香港隧道故障时，京东云可单独承载 Telegram Bot API 流量。两条接入仍共用腾讯云本机的
Mihomo 进程和同一节点商。整机断网、进程故障或节点商全局故障仍可能导致全部出口不可用。

## 现用订阅的直连限制与恢复条件

2026 年 12 月 12 日，用户反馈已向节点商确认，现用 Shadowsocks 订阅限制腾讯云来源 IP，
上海生产实例受影响。相同入口的三个节点在京东云直连和腾讯云经香港中继时均通过 HTTPS
验证，腾讯云直连均超时。该限制解释了直连失败。中继运行期间的短时告警仍需单独追踪。

先向节点商申请放行，或取得明确支持该云主机的接入方式。获准后按下文隔离验证，
确认实际拨号未经过中继并重复通过 Telegram HTTPS 检查，再考虑切换。香港、日本和新加坡
共用一条 SSH 隧道，京东云使用另一条隧道。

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

12 月 12 日北京时间 08:27:25，手动开启下载授权后刷新成功。缓存与旧节点、别名一致。
08:28–08:30 期间在隔离实例中，按订阅别名的当前 IPv4 逐一验证，82 个节点直连均超时。
另选 5 个节点做同 IP、端口和参数的对照，授权开启前 21 组经香港成功 17 组，
开启后 11 次经香港成功 9 次，直连均失败。经香港失败的样本都是在已有香港家宽 04
上再次连接同一节点，不能据此判断香港单跳不可用。

原香港 01 故障端口是 TCP 12022。该端口和日本 01 的 TCP 12011 路由跟踪均收到
云外路由器的 TTL 超时回报。另取 8 条普通 TCP 连接，每条在 12 秒内发出 8 个 SYN，
均未收到 SYN-ACK 或 RST。排查时记录北京时间、源公网 IP、主机网卡的源端口和目标地址，
由节点商核对入口收包、来源策略和回复，再由云厂商比对公网边界、地址转换和回程。
末尾无回报的跳点无法单独定位丢包。无需增加源主机入站规则。

### 按需刷新订阅

供应方要求在后台手动开启订阅下载，每次授权 15 分钟。开启后立即在生产机执行一次
下方的刷新命令，通过现有代理下载。窗口关闭后如收到 HTTP 401，先核对授权窗口。
下载权限和已缓存节点的可用性需要分别检查。刷新不会重载 Mihomo 或切换生产线路。

```bash
sudo systemctl start qp-telegram-subscription-refresh.service
journalctl -u qp-telegram-subscription-refresh.service -n 10 --no-pager
sudo -u mihomo /usr/bin/python3 -IB /usr/local/libexec/qp-telegram-subscription-refresh --check-age
```

核对本次日志时间、`http_status=200`、节点数量和缓存年龄。`--check-age` 离线检查
距离上次成功是否在 2 小时 15 分钟内，仅用于近期刷新验收。日常连通性由每分钟的
`qp-telegram-egress.timer` 检查。不要把缓存年龄作为订阅失效或 Telegram 断线的依据。

凭据文件为 `/etc/mihomo/telegram-subscription.url`，权限 `root:mihomo 0640`。
服务验证 HTTPS、节点和相关域名映射后，原子更新私有候选文件
`/var/lib/qp-telegram-subscription/candidate.yaml`。获取或校验失败会保留上次成功的文件。
候选包含节点及其关联的 hosts 别名。供应商 DNS 属于其完整客户端配置，若单独验证，
应在隔离端口复现。候选通过生产机到 Telegram 的 HTTPS 测试后再接入正式路由。

程序安装在 `/usr/local/libexec/qp-telegram-subscription-refresh`，只需将对应的
一次性 service 安装到 `/etc/systemd/system`。从旧版升级且已安装每小时下载定时器时，
执行以下命令停用旧定时器并核对分钟探针仍在运行。

```bash
sudo systemctl disable --now qp-telegram-subscription-refresh.timer
systemctl show qp-telegram-subscription-refresh.timer -p UnitFileState -p ActiveState
systemctl is-active qp-telegram-egress.timer
```

## Mihomo 内部的 Telegram 健康检查

2026 年 12 月 12 日，控制器的历史记录显示共享 provider 对 Telegram 的检查间隔为
300 秒。代理组通过 `use` 引入节点时，单独设置组的 `interval: 60` 未达到预期。
为 Telegram 单独创建 file provider，在 provider 上直接设置 API 根地址、60 秒间隔、
10 秒超时、`lazy: false` 和成功状态码 200–399。普通业务的香港和京东云 provider
分别每 30 秒检查 Google 204。应用的分钟探针继续验证 Bot API 入口和四条固定线路。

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

## 京东云备线

2026 年 12 月 12 日接入。选择器 `QP-Telegram` 的首项为 `🦄 独角兽`，
其后依次是固定香港、京东云、日本、新加坡。首项复用现有线路，不计入四条独立探测路径。
只有 `api.telegram.org` 使用这个选择器。腾讯云本机 `127.0.0.1:38188` 通过 SSH 连接到京东云
本机的 `127.0.0.1:7890`，使用京东云已有的 Mihomo HTTP 代理和本机选路。
独立探测从 `127.0.0.1:17894` 进入腾讯云 Mihomo。两个端口仅监听回环地址，
无需增加公网入站规则。不要将隧道端口对外发布。

### 备线身份和自恢复

1. 京东云专用系统用户 `qp-tg-jd` 使用 nologin。将 `ssh/qp-telegram-jd.conf` 放到
   `/etc/ssh/sshd_config.d/90-qp-telegram-jd.conf`，只授权转发到本机代理，不提供会话。
   公钥保存在 `/etc/ssh/authorized_keys.d/qp-tg-jd`，以 `from` 限制腾讯云公网地址，
   使用 `restrict,port-forwarding` 和仅允许 `127.0.0.1:7890` 的 `permitopen`。
   在热加载前执行 `sshd -t`，并用 `sshd -T -C` 比对专用账号和现有管理员设置。
2. 腾讯云安装 `systemd/qp-telegram-jd.service`。专用目录 `/etc/qp-telegram-jd` 为 root 所有、
   权限 0700。目录内 `identity` 为新建的专用 Ed25519 私钥，`known_hosts` 以
   `qp-telegram-jd` 为主机别名固定京东云公钥，`remote.env` 设置
   `JD_REMOTE=qp-tg-jd@<京东云地址>`。这三个文件均为 0600。服务以动态用户运行，
   通过 systemd 凭据读取密钥，管理员的登录密钥不参与运行。
3. 使用 `sudo systemctl enable --now qp-telegram-jd.service` 启用开机启动和重连。
   SSH 每 15 秒检查空闲连接，连续两次未响应时断开。进程退出 5 秒后自动重启。
   核对 `systemctl show qp-telegram-jd.service -p ActiveState -p NRestarts` 和端到端探测。
   2026 年 12 月 12 日仅对闲置备线做了一次断开演练，6.57 秒后 HTTPS 验证通过，主线保持香港。

### 路由接入与版本管理

1. 将单节点 Mihomo 文件放在 `/etc/mihomo/telegram-independent.yaml`，权限建议为
   `root:mihomo 0640`。本次 HTTP 节点示例见 `telegram-independent.yaml.example`。
   渲染器将其命名为 `QP-TG-Independent`，专用探测端口为 `127.0.0.1:17894`。
2. 先准备包含四条线路探测逻辑的应用版本。在隔离的 Mihomo 实例中验证新配置，
   使香港与其两个二跳出口都不可用，核对实际代理入口通过独立中继完成 Telegram HTTPS 首跳。
   恢复香港后，验证新连接与普通代理同时回切。另行模拟 Telegram 专项失败并验证防抖。
   保存生产配置备份后再热加载。首次迁移确认选择器没有沿用旧缓存里的固定香港选择。
3. 为探针设置 `QP_TELEGRAM_INDEPENDENT_ENABLED=1`，运行独立探针，
   核对 `telegram.egress` 的四条线路及 `independent_ok=true`。独立线路失联时，
   即使另外三条均可用，运维页的 `telegram.egress.routes` 也会标红。
   需要回退时恢复三条线路的配置及对应开关，再核对一次生产采样。

当前生产应用为 `0.3.155-research-r10-0a519fff`，尚未包含本分支的原生四路校验器。`qp-job@ops.telegram_egress.service`
通过 `20-jd-independent.conf` 只读挂载 `/usr/local/lib/qp-telegram-jd-0.3.150` 中的四路模块；
`qp-telegram-routes.service` 的 `20-jd-independent.conf` 覆盖 `ExecStart`，直接执行
`/usr/local/lib/qp-telegram-jd-0.3.150/qp-telegram-routes`，不绑定具体 release 路径，
避免 `/opt/qp/current` 升级后回落执行旧版三路校验器（2026-12-17 故障：0.3.155 激活后
drop-in 仍绑定旧 `0.3.150` release 路径，校验器与四路配置不一致）。独立开关位于探针的
同名配置中。`qp-telegram-routes.path` 的同名配置监控新增节点文件。未替换共享虚拟环境或
重启应用 API。

升级到原生四路版本后，先确认新发布包含四路模块、校验器和路径监控，保留探针环境开关，
再移除旧版只读挂载及冗余的路径配置，重新加载 systemd 并核对自然分钟样本。清理旧发布前完成迁移。
移除京东云备线前，先按 [Mihomo 主备回退步骤](MIHOMO-FAILOVER.md) 解除普通业务对京东云的引用。
再确认主线可用，暂停该探针定时器与路径监控，移开独立节点文件，
移除对应的三个服务及路径配置片段，重新加载 systemd。对照配置后恢复三路，保留后续无关修改。
本次备份为 `/etc/mihomo/config.yaml.bak.20261212-jd`。校验并热加载后恢复原探针和路径监控，
确认三路采样成功，再停用专用隧道并撤销京东云专用授权。

## 共享主备组与专项接管

生产于 2026 年 12 月 12 日 10:20 热加载共享组。探针与校验器使用上述只读挂载。
迁移时，先完成普通主备组和四条固定路径的配置，再运行新版 `qp-telegram-routes` 生成最终配置。
检查 `QP-Telegram.now` 为 `🦄 独角兽`，并核对后者的 `fixed` 为空。
数据库 `telegram.egress` 的 `selected` 表示所选组，`shared_route` 表示共享组指向的物理路径，
`effective_route` 表示 Bot 当前实际出口。`switched` 只记录应用对 Bot 选择器的修改。

验证时检查生产新连接的实际链路，并核对分钟采样。10:22:13 香港入口断开后，
共享组在 0.12 秒时已选中京东云。10:22:28.975 解除断路，25.54 秒后共享组回香港。
Bot 全程跟随共享组，四个专用监听端口仍测各自固定线路。详见[生产验收报告](TELEGRAM-SHARED-FAILOVER-2026-12-12.md)。

只回退本次改造时，使用 `/etc/mihomo/config.yaml.bak.20261212-bot-shared` 和
`/usr/local/lib/qp-telegram-jd-0.3.150/` 下 `collect.py`、`qp-telegram-routes` 的同后缀备份。
核对后续变更，避开运行中的作业，恢复配套脚本，校验配置再热加载。将旧版 Bot 选择器恢复到
可用的固定入口，复查分钟样本。普通代理仍保留香港和京东云主备。

2026 年 12 月 18 日起共享主备组可包含前置的静态 DMIT 中继（`/etc/mihomo/dmit-relay.yaml`，
见 [DMIT-RELAY-2026-12-18.md](DMIT-RELAY-2026-12-18.md)）。采样把实际节点名记入
`shared_route`/`effective_route`；共享组处于首选成员时 `degraded=false`，回落到后续成员时为
`true`。Bot 被专项固定到其他线路时，用控制器对共享静态节点的 Telegram 延迟测试确认恢复，
连续健康满 300 秒才回切。四条固定探测路径保持不变。

## 故障判定

每分钟第 15 秒检查实际入口和已配置的候选线路，失败间隔一秒再试一次，证书校验失败不重试。
共享组下入口失败时，复查普通代理的 Google 204、实际 Bot 入口和当前出口。普通网络也失效时
交给 Mihomo 原生切换。若普通代理健康且出口稳定，Bot 仍失败，才尝试本轮健康的其他固定线路。
从 7890 访问成功才认定切换成功。验证失败尝试下一条，仍失败则回退。
专项接管后，恢复共享模式需要同一共享出口的 Telegram 探测连续健康满 300 秒，漏采重新计时。
若当前专项备线也失效，优先尝试可用的共享组或其他健康线路。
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
