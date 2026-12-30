# 独立的收盘研究记录

这里维护已有的 C13 观察窗口。定时器仍按原登记的上海时间工作日 18:05 运行。
它读取 ETF 模型归档、导入回执、当日研究账本及封存决策，保留原有模拟测算和复算口径。
没有信号盈利评估、下单、推送或数据库写入。17:50 的数据验收和信号展示各自独立。

## 迁移一次已有窗口

保留原登记、原始源码、启动文件、锁和所有记录。原始文件用于复核历史来源。
新执行目录与应用发布目录分开，登记里的旧解释器路径只留在原件中。
所有路径和摘要均为本机私有配置，运行目录由观察器用户维护，数据库账号只需遍历和读取权限。

1. 先清点现有服务的入口、定时器、登记摘要、已写记录和在用版本。用
   `qp-release-prune --dry-run` 检查留存范围，不执行清理。不要在任务正在运行时迁移。
2. 从已有服务读取 `QP_STUDY_SHA256`，用登记的源码和受信任的 Python 3.12 安装包准备一个新目录。
   `SITE` 是与受审运行锁匹配的 site-packages 目录，只在制作副本时读取。
   `prepare.py` 校验原始文件、已有记录链、依赖版本和安装文件摘要。
   它只复制所需模块及依赖，在新清单里固定历史末条记录、原始登记和执行文件摘要。
   已有目标不会被覆盖。
3. 另外准备登记当天的协议原件。2026 年 12 月 25 日登记的窗口可用下列 Git 版本。
   新窗口应按对应的登记选择原件。准备工具会逐字节核对 `protocol_sha256`，
   任何文字变化都会导致准备失败。不要修改登记或重签原件。

```sh
export QP_STUDY_SHA256
PROTOCOL=$(mktemp) || exit 1
git show 91928f4cc5569b4bde3f9a2f5ed5607f559013af:research/ATTRIBUTION.md > "$PROTOCOL" || exit 1
QP_OBSERVER_SHA256=$(/usr/bin/python3 -ISB app/deploy/attribution/prepare.py \
  "$STUDY" "$SOURCES" "$SITE" app/backend/requirements-runtime.lock "$RUNTIME" \
  --registration "$QP_STUDY_SHA256" --protocol "$PROTOCOL") || exit 1
export QP_OBSERVER_SHA256
```

4. 确保运行目录位于发布清理范围之外。按最小权限赋予观察器用户和 qp 读取权限，
   确保 qp 能遍历父目录。记录清单摘要并核对后，用原观察器用户执行以下检查。

```sh
/usr/bin/python3 -ISB "$RUNTIME/watch.py" "$STUDY" --check
```

检查会重新核实文件清单、历史连接点、运行用户和数据库只读事务，不采集当天数据。
检查失败时保留原服务绑定，查看进程退出码与错误日志。不得改指当前应用版本或补造样本。

5. 检查通过后，为原有用户服务保存一份独立的覆盖配置。以下占位符应替换为核实过的实际值。
   保留原 `QP_STUDY_SHA256`、服务时限和定时器。不要创建新定时器。

```ini
[Service]
Environment=QP_OBSERVER_SHA256=<runtime.json 的 SHA-256>
ExecStart=
ExecStart=/usr/bin/python3 -ISB <运行目录>/watch.py <原登记目录>
```

6. 使用 `systemd-analyze --user verify` 校验配置，原子安装覆盖文件，执行
   `systemctl --user daemon-reload`，检查有效入口和下次触发时间。等待原定时器自然触发。
   新记录沿用原研究登记和上条摘要，另存 `runtime_sha256`。同一天只允许写一次。
   技术异常以非零退出码和服务日志报告，已有错误记录不得覆盖。不要手动启动或补跑。
7. 如果绑定检查失败，恢复之前的覆盖配置并重新加载用户服务管理器。
   已有的观察记录、原始登记和运行包全部保留。若上一个版本含旧评估，避免重新执行该程序。
   可从已核实的观察器源码重新制作独立运行包，检查通过并接续已写记录后再恢复自然观察。

## 独立复算

将 `OBSERVER_PROTOCOL` 设为已核验的 `$RUNTIME/ATTRIBUTION.md` 绝对路径，
`OBSERVER_SOURCE` 仍指向最初登记的完整源码归档。参考
[收益来源](../../../research/RETURN-SOURCES-GUIDE.md)和[全成本](../../../research/FULL-COST-GUIDE.md)。
两条命令均使用原登记与完整记录链，当前说明页的改版不影响原观察窗口。

## 测试

在安装好后端测试依赖的 `app/backend` 下运行以下命令。测试使用临时目录和合成记录。

```sh
python -m unittest discover -s ../deploy/tests -p 'test_research*.py' -v
```
