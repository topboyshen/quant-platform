# 双引擎即时对账

2026-12-31 起取消自然观察日、累计天数、按日登记及发布等待。开发版只保留主动发起的
Python 与 DuckDB 对账。原窗口专属版本已移除，无法匹配的旧引擎证据会明确报错。

在 `app/backend` 下使用独立的本地输出目录。输入应为已有研究数据集。

```sh
python -m qp.research.dualengine reconcile --dataset "$FROZEN" --root "$OUTPUT" --trigger manual
python -m qp.research.dualengine verify --root "$OUTPUT"
```

每份报告独立检查数据来源、源码与外部脚本的摘要、两侧事件覆盖和未解释差异。
即时对账不依赖在线站点，也不影响信号展示、发布或账户。研究快照继续由独立任务维护。
