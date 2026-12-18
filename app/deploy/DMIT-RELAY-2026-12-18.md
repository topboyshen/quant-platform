# DMIT 优先中继接入 · 2026-12-18

本文记录在保留香港、京东云主备和 Telegram 四路固定探测的前提下，接入两条 DMIT 静态中继的配置契约、代码改动与上线/回退步骤。节点文件和生产配置包含私密信息，不提交仓库。

## 1. 线路与配置结构

| 项 | 值 |
| --- | --- |
| 私密节点文件 | `/etc/mihomo/dmit-relay.yaml`（`root:mihomo 0640`） |
| 节点顺序 | `DMIT-LAX-REALITY`（VLESS/REALITY）、`DMIT-LAX-Hy2`（Hysteria2） |
| 普通/兜底代理组 | `🦄 独角兽`：`use: [subscription-1x, qp-global-jd]`，`proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]` |
| 实际运行顺序 | DMIT 两节点（`generate_204`，30 秒/6 秒健康检查）、香港、京东云 |
| 订阅更新出口 | 维持 `use: [subscription-1x, qp-global-jd]`，不使用 DMIT |
| OpenAI 选择器 | `🔎 OpenAI` 的 `proxies` 为 DMIT 两节点、`DIRECT`、`🦄 独角兽`，默认选择 `DMIT-LAX-REALITY` |
| 固定探测 | `17891` 香港、`17892` 日本、`17893` 新加坡、`17894` 京东云，端口与规则不变 |

`dmit-relay.yaml` 只含顶层 `proxies:` 列表。`qp-telegram-routes` 默认读取 `--config` 同目录下的该文件（可用 `--dmit`/`--extra-relays` 指到其他私有文件），验证文件非符号链接、非组/其他用户可写、非空列表；节点必须有远端 `server:port`、唯一且非保留的 `name`、`type`，且禁止 `dialer-proxy`。验证通过后节点按文件顺序追加到 overlay 生成的顶层 `proxies:`（位于三个 Telegram 节点之后），不加入 `QP-Telegram` 选择器，不改变监听器和规则。

共享组 `🦄 独角兽` 的 `proxies` 必须与 `dmit-relay.yaml` 中的节点名顺序完全一致；若文件存在而共享组未声明对应节点，或顺序/节点缺失，校验失败关闭。

## 2. 校验器与运行时检查

- `app/deploy/bin/qp-telegram-routes`
  - 新增 `extra_nodes()` 读取并校验私密文件，`render()` 接收额外节点并写入顶层 `proxies`。
  - `validate_shared()` 允许共享组 `proxies` 与额外节点顺序完全一致，同时继续禁止 `filter`、`include-all*` 等未托管成员。
  - 更新 `app/deploy/systemd/qp-telegram-routes.path`，监控 `/etc/mihomo/dmit-relay.yaml`。
- `app/deploy/bin/qp-mihomo-failover`
  - 从顶层 `proxies` 中排除三个 Telegram 节点后得到额外中继节点；仅允许它们出现在共享主备组 `🦄 独角兽` 的 `proxies` 以及业务选择器中，`订阅更新出口` 不得使用。
  - 运行时检查共享组 `all` 为“额外节点、香港、京东云”顺序，`订阅更新出口` 仍为“香港、京东云”；`now` 必须是按顺序第一个存活节点，`fixed` 必须为空；额外节点在控制器中需有布尔 `alive`。
- `app/backend/qp/collect/telegram_egress.py`
  - `_shared_route()` 返回 `(carrier, preferred)`：共享组允许在“香港、京东云”之前出现顶层静态节点（需有布尔 `alive`，拒绝组对象、`QP-` 节点和特殊名）；`carrier` 对 DMIT 节点使用实际节点名，`preferred` 表示 `now` 是否为组内首个成员。
  - 采样在 `default == SHARED` 且 `preferred` 为真时不标 `degraded`；回落到第二个 DMIT、香港或京东云时标 `degraded=true`。固定探测仍只统计四条。
  - 当 Bot 被专项固定到其他线路、共享组选中静态中继时，通过本机控制器
    `GET /proxies/<节点>/delay?timeout=6000&url=https://api.telegram.org/` 检查该节点的 Telegram 可达性；只有连续健康满 300 秒才回切共享组，延迟测试失败或返回非 200 继续保留固定选择。

## 3. 测试

- `app/backend/tests/test_telegram_route_renderer.py`：额外节点追加顺序、默认/显式路径、私密权限、非法节点、共享组顺序不一致和缺少共享组声明的拒绝。
- `app/deploy/tests/test_mihomo_failover.py`：DMIT 配置联合渲染与幂等、额外节点与业务选择器校验、运行时健康与首选回退顺序。
- `app/backend/tests/test_telegram_routes.py`：静态中继共享组解析与漂移拒绝、控制器延迟接口解析、首选/回落 `degraded`、Telegram 专项失败固定香港与 300 秒健康回切。
- 定向运行结果（2026-12-18）：后端 Telegram 路由与渲染测试 `92 passed`（含 `--run-assets`）；`app/deploy/tests` `18 passed, 44 subtests passed`。

## 4. 上线步骤

1. 备份 `/etc/mihomo/config.yaml`、`/etc/mihomo/cache.db`；从 DMIT 节点的私有配置生成 `/etc/mihomo/dmit-relay.yaml`（`root:mihomo 0640`）。
2. 在配置的共享组 `🦄 独角兽` 增加 `proxies: [DMIT-LAX-REALITY, DMIT-LAX-Hy2]`，在 `🔎 OpenAI` 的 `proxies` 前置两节点；`订阅更新出口` 不动。
3. 用新版 `qp-telegram-routes --out <私有候选文件>` 渲染候选，检查候选的所有节点顺序和规则；对候选运行 `qp-telegram-provider`、`qp-telegram-routes`、`qp-mihomo-failover` 三个校验器及 `mihomo -d /etc/mihomo -t -f <候选>`（候选不在 `/etc/mihomo` 时用 `--dmit`/`--independent` 指向私密文件）。
4. 原子替换 `/etc/mihomo/config.yaml`（保留 `mihomo:mihomo 0600`），通过控制器 `PUT /configs?force=true` 热加载；随后执行 `qp-mihomo-failover --runtime`，核对 `🦄 独角兽.now`、`🔎 OpenAI.now`、`fixed` 为空及 `QP-Telegram.now` 为共享组。
5. 等待 `ops.telegram_egress` 自然分钟采样：`degraded=false`、`shared_route=effective_route=DMIT-LAX-REALITY`、`telegram.egress.routes` 正常；确认 `qp-telegram-routes.service` 成功且总览告警恢复。`qp-telegram-routes.path` 需重载以监控 `dmit-relay.yaml`。

## 5. 回退

保留 2026-12-18 接入前备份（`/etc/mihomo/config.yaml.bak.20261218-174028-dmit`，以及本次上线前的配置副本）。回退时：

1. 移开 `dmit-relay.yaml` 或恢复不含 DMIT 的配置及对应共享组/`🔎 OpenAI` 成员。
2. 使用对应版本的 `qp-telegram-routes` 校验并热加载，核对 `🦄 独角兽.now` 回到香港或京东云、`🔎 OpenAI` 恢复原选项。
3. 运行三个校验器与 `qp-mihomo-failover --runtime`，等待自然分钟采样；`telegram.egress` 的 `shared_route` 回到固定线路标识，`degraded=false`。
