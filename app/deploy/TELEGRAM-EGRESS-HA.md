# Telegram 出口监控与切换

服务只检查 `https://api.telegram.org/` 的 HTTPS 首跳，不读取机器人密钥或发送测试消息。
当前主线路为原有香港中继，日本、新加坡出口也经该中继连接。三条出口可隔离不同目的地链路问题。
SSH 隧道、香港中继或本机 Mihomo 整体故障仍会影响全部出口。第二条独立接入需要另行验证。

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

## 故障判定

每分钟第 15 秒检查实际入口和三条候选线路，失败间隔一秒再试一次，证书校验失败不重试。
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
