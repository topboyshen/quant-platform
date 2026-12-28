# 站点研究报告

登录后从「研究」进入成果总览。也可直接访问 `/next/research/results` 和
`/next/research/combined`。原回测页面仍在 `/next/research`。十三个阶段沿用
原有路由，每页的「读本机文件」保留浏览器内核验流程，支持 `?local=1`。
本机文件不会提交到服务器。

## 生成只读目录

发布工具只读已封存的研究成果，不执行研究、交易、观察或数据库任务。
用普通用户运行 Python 3.12，输出应为新建的非公开目录。

```sh
app/deploy/bin/qp-research-library "$PRIVATE_CONFIG" "$NEW_RELEASE/reports"
```

私有 UTF-8 JSON 配置、输入和输出均留在版本库及公开静态目录之外。

- `stages` 按脚本中的 `STAGES` 排列。每项包含 `slug`、`folder`（绝对目录）、
  `sha256`（压缩报告摘要）、`manifest`（所在目录 SHA256SUMS 文件的 SHA-256）、
  `title`、`value`、`metric`、`finding`。后四项是针对该版材料复核过的展示文字。
- `combined` 是组合目录的绝对路径，`combinedSha256` 是该目录 SHA256SUMS 的
  SHA-256。`conclusion`、`assumptions`、`mechanics` 分别提供结论、成本假设和规则。
  发布前独立核对来源、完整月、费用及滚动提款口径，更新材料时重新审阅展示文字。
- 每个输入目录根部只有一份 PDF 和一份 XLSX。工具核对清单与原件摘要，逐日复核
  两种回撤、经济盈亏和费用，校验两期交易日、情景和年度窗口。摘要保证与选定
  文件一致，不能独立证明研究数据的来源。
- 输出仅有 13 个压缩报告、14 份 PDF、14 份工作簿以及 catalog.json 和 combined.json。
  最小权限为发布者可写、Nginx 工作进程可读。禁止外部链接、符号链接及目录列表。
  按同一发布版本切换整个目录。保留上一版，以便数据和网页同时回滚。

## 访问与验收

此模板仅用于单人私有安装。启用前核对站点账号范围，所有有效的交互登录会话都能
读取同一批资料。多用户部署前要增加按所有者授权。Nginx 需要 auth_request 模块。
将 `nginx/qp-research-library.conf` 放入与 `qp-next-locations.conf` 匹配的可选
include 位置，或在站点专用配置里包含其内容，二者只用一种。将
`/opt/qp-research-web/published` 指向包含 `reports/` 的已验收发布目录。
保留旧的配置副本。通过 `nginx -t` 后平滑重载。独立的网页发布应在整体版本升级时
检查入口与新旧静态资源的指向，避免旧入口覆盖新版。

- 使用原站会话验证。匿名、过期会话或只有服务令牌时，报告及附件均应拒绝。
  请求浏览器路径会先加载应用并转到登录，登录后返回原来的深层链接。
- 检查 15 个页面、近期和早期切换、工作簿、原始文件与 PDF。压缩报告按原始字节传输，
  不加 Content-Encoding。报告响应使用 private, no-store。
- 核实原 API 健康、回测和旧资源。若检查失败，恢复上一版入口及报告目录，
  校验配置并平滑重载。整个过程不需要更改后端、任务时钟或数据库。

## 下一交易日

研究导航默认进入 `/next/research/next`。部署 `reader/qp_research_read.py` 到发布版的
`reader/`，使用 `systemd/qp-research-read.service` 监听本机 Unix 套接字。
仅在配置好原有登录校验的站点加载 `nginx/qp-research-read.conf`。使用原会话和本机
PostgreSQL 的 qp 角色，独立只读事务。服务不加载业务密钥，不开 TCP 端口，无定时作业。
模板假设平台使用默认的会话 Cookie 名、数据库和时区，运行时依赖与原后端保持同版。

页面读取生产版收盘记录和原有的策略准入检查。同一标的、信号类型和数据日只算一次。
收盘后不可沿用上次信号。交易日历、数据完整性或定时验收无法确认时不列候选。
波段信号与历史组合分别展示，通过检查也不自动交易。

私有配置的每一项阶段附上 `action` 简明结论。另附 `handouts` 字典，以
`guide.pdf` 及 `practice.xlsx` 为键，对应值含 `path` 和 `sha256` 两个字段。
输出增加 2 个文件，共 45 个静态私有文件。动态请求 `session.json` 只在登录后按需计算，
不放入发布目录。更新时用隔离测试库检查登录、退出、空数据和日期切换。

页面下方单笔试算在浏览器本地进行，输入不提交。示例使用 10 万元和 1 元假设价，
按 `qp.signals.return_convention.compute_ledger` 的 ETF 默认费用进行整手测算。个人开支只在
结果里额外扣一次。保本涨幅按两档佣金分别反推，取较高一档向上舍入到 0.0001 个百分点。
价格不动和上下各波动 1% 只是成本演示。试算不产生观察记录，不提供报价，不调整准入。
