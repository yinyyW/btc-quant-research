# BTC Quant Research

BTC Quant Research 是一个基于 Python 的 BTC 量化研究平台，主要面向 BTCUSDT USDT-M 永续合约市场。

构建一个可扩展、可复现的量化研究环境，支持从市场数据获取、特征与因子研究，到交易策略回测、组合分析和机器学习研究的完整流程。

## 项目目标

平台主要围绕以下方向开展研究：

- **数据研究**：获取和管理历史行情、资金费率、持仓量等市场数据。
- **因子研究**：研究趋势、动量、波动率、成交量及衍生品相关因子。
- **市场状态研究**：识别不同市场环境，分析因子和策略在不同市场状态下的表现。
- **策略研究**：开发和评估趋势、动量、均值回归及多因子策略。
- **组合研究**：支持多策略组合、资金分配和风险分析。
- **机器学习研究**：探索机器学习在因子分析、市场预测和策略优化中的应用。

项目当前以量化研究和历史回测为核心，不涉及实盘自动交易。

## 技术栈

| 类型     | 技术          |
| -------- | ------------- |
| 开发语言 | Python 3.12+  |
| 依赖管理 | uv            |
| 数据处理 | Pandas、NumPy |
| 数据存储 | Parquet       |
| 数据查询 | DuckDB        |
| 命令行   | Typer         |
| 数据校验 | Pydantic      |
| 测试     | Pytest        |
| 代码规范 | Ruff          |
| 可视化   | Plotly        |

## 环境要求

- Python 3.12+
- uv
- Git

## 安装

克隆项目：

```bash
git clone <repository-url>
cd btc-quant-research
```

安装依赖：

```bash
uv sync --extra dev
```

安装可选研究依赖：

```bash
uv sync --extra dev --extra research
```

## 使用方法

### 1. 查看命令帮助

```bash
uv run btc-quant --help
```

### 2. 查看数据相关命令

```bash
uv run btc-quant data --help
```

### 3. 下载历史行情

下载 BTCUSDT 1h OHLCV（`dataset` 默认为 `bars`）。时间范围为 UTC 半开区间 `[start, end)`，`start` / `end` 必须带时区（`Z` 或 `±HH:MM`）：

```bash
uv run btc-quant data download \
    --symbol BTCUSDT \
    --interval 1h \
    --start 2024-01-01T00:00:00Z \
    --end 2025-01-01T00:00:00Z
```

支持的数据集：

| `--dataset`   | 内容              | 说明              |
| ------------- | ----------------- | ----------------- |
| `bars`        | OHLCV K线         | 默认数据集        |
| `mark_price`  | Mark Price K线    | 需要 `--interval` |
| `index_price` | Index Price K线   | 需要 `--interval` |
| `funding`     | Funding Rate 事件 | 不传 `--interval` |

Mark Price 示例：

```bash
uv run btc-quant data download \
    --symbol BTCUSDT \
    --dataset mark_price \
    --interval 1h \
    --start 2024-01-01T00:00:00Z \
    --end 2025-01-01T00:00:00Z
```

下载 Funding Rate（保留真实结算时间，不假设固定 8 小时间隔）：

```bash
uv run btc-quant data download \
    --symbol BTCUSDT \
    --dataset funding \
    --start 2024-01-01T00:00:00Z \
    --end 2025-01-01T00:00:00Z
```

下载行为：

- 默认增量下载：只请求本地已覆盖时间范围之外的部分；重复执行同一命令不会产生重复的 Processed 记录。
- 中断续传：下载过程按分页写入 Raw chunk，并持续更新 checkpoint；重新执行同一命令会从上次进度继续。
- 重复与冲突：Processed 中同一个主键只保留首次写入的版本；冲突不会覆盖旧值，日志会给出警告，Raw 同时保留新旧原始快照。
- `--full`：忽略已覆盖范围，重新请求完整区间，用于补全内部缺口或重新检查数据；已有主键仍按上述规则去重。
- 每次下载还会生成校验报告，校验失败时命令返回非零退出码；日志写入数据目录下的 `logs/`。

### 4. 数据校验

```bash
uv run btc-quant data validate \
    --symbol BTCUSDT \
    --dataset bars \
    --interval 1h
```

检查其他数据集与当前数据集的时间对齐：

```bash
uv run btc-quant data validate \
    --symbol BTCUSDT \
    --dataset bars \
    --interval 1h \
    --align-with mark_price \
    --align-with funding
```

`--strict` 会把警告也视为失败。校验报告包含错误、警告与统计信息，并保存在 `metadata/validation/` 下。

### 5. 查看数据概况

```bash
uv run btc-quant data inspect \
    --symbol BTCUSDT \
    --dataset bars \
    --interval 1h
```

显示数据集 ID、来源、记录数量、当前覆盖时间范围、版本、校验状态与文件路径。

### 6. 查询数据

CLI 查询通过 DuckDB 读取 Processed Parquet，并按主时间戳过滤（`[start, end)`）：

```bash
uv run btc-quant data query \
    --symbol BTCUSDT \
    --dataset bars \
    --interval 1h \
    --start 2024-01-01T00:00:00Z \
    --end 2024-01-02T00:00:00Z \
    --limit 10
```

使用 `--as-of` 按决策时点过滤，只返回 `available_time <= as_of` 的记录，用于避免未来数据泄漏：

```bash
uv run btc-quant data query \
    --symbol BTCUSDT \
    --dataset bars \
    --interval 1h \
    --as-of 2024-01-02T00:00:00Z
```

研究代码中应使用 `btc_quant.data.DataQuery.query(...)` 获取 Pandas DataFrame，而不是直接依赖 Binance 原始响应。

注意：`--start` / `--end` 只限定主时间戳，不是决策截止时间。若 `--end` 代表决策时点，必须同时传入 `--as-of`；否则可能返回在 `--end` 时还未收盘、尚未 `available` 的 K线，造成未来数据泄漏。

### 7. 从 Raw 重建 Processed

当字段语义或规范化逻辑更新后，可离线从已保存的 Raw 重建 Processed：

```bash
uv run btc-quant data rebuild \
    --symbol BTCUSDT \
    --dataset bars \
    --interval 1h
```

该命令不会访问网络，也不会修改 Raw；重建后会重新计算 `data_version` / `checksum` 并执行校验。若数据集的 `schema_version` 与当前代码不匹配，`data download` 会要求先执行重建，避免新旧字段语义混合。

### 8. 计算与查询特征（Phase 2）

第一批特征从 Processed K 线计算，使用默认配置：

```bash
uv run btc-quant features calculate \
    --symbol BTCUSDT \
    --frequency 1h
```

默认配置为 `configs/features/default.json`，当前第一批包含 15 个技术特征：

```text
return_1, log_return_1, sma_20, ema_20, atr_14, atr_pct_14,
hv_24, momentum_20, roc_20, rsi_14, adx_14,
rolling_high_20, rolling_low_20, volume_change_20, volume_ma_20
```

计算输出到：

```text
data/research/features/<symbol>/<frequency>/<feature_set_version>/
├── features.parquet
└── metadata.json
```

查看已注册算法、特征元信息和查询特征：

```bash
uv run btc-quant features list
uv run btc-quant features inspect --symbol BTCUSDT --frequency 1h
uv run btc-quant features query \
    --symbol BTCUSDT \
    --frequency 1h \
    --feature return_1 \
    --feature sma_20 \
    --limit 20
```

使用 `--as-of` 时只允许 `available_time <= as_of` 的输入 bar 参与计算；`--start` / `--end` 只过滤输出特征的 `event_time`，计算仍使用更早的已存历史完成 warm-up。特征行同时保存完整参数 JSON、算法版本 `feature_version`、输入数据集版本与可用时间。Funding、Basis、OI 等衍生特征依赖额外输入数据集，尚未包含在这一批中。

更完整的公式、warm-up、版本与存储约定见 [DATA_DICTIONARY.md](docs/DATA_DICTIONARY.md) 的 5.4 节。

### 数据目录与时间语义

默认数据目录为 `./data`，可通过 `--data-dir` 或环境变量 `BTC_QUANT_DATA_DIR` 修改：

```text
data/
├── raw/binance/usdm_perpetual/<dataset_type>/<symbol>/<frequency>/<session_id>/part-*.parquet
├── processed/binance/usdm_perpetual/<dataset_type>/<symbol>/<frequency>/data.parquet
├── metadata/
│   ├── <dataset_id>.json
│   └── validation/<dataset_id>.json
└── research/features/<symbol>/<frequency>/<feature_set_version>/
    ├── features.parquet
    └── metadata.json
```

关键约定：

- 所有时间均为带时区的 UTC；裸时间（无时区）会被拒绝。
- 主键时间分别为 `open_time`（K线）或 `funding_time`（Funding）。查询的 `start` 包含、`end` 不包含。
- K线的 `close_time` 是排他结束时间；`event_time = open_time` 表示该 K 线区间的规范事件时间，`available_time = close_time` 表示完整 OHLCV 最终可用的时间。尚未收盘的 K 线不会进入 Processed。
- Funding 的 `event_time = available_time = funding_time`：结算事件在结算时点可用；`recorded_time` 可能晚于二者。
- `recorded_time` 是本系统抓取该页数据的时间。回测与特征计算必须遵守 `available_time <= decision_time`。
- 缺失 K 线只报告，不自动生成行情填补。
- 当前 Schema 版本为 `1.1`。`schema_version = 1.0` 的旧数据中 K 线 `event_time` 曾错误地等于 `close_time`，请用 `data rebuild` 从 Raw 重建后再继续下载。

完整字段、单位、原始层结构、元信息、校验规则与版本规则见 [DATA_DICTIONARY.md](docs/DATA_DICTIONARY.md)。

## 开发与测试

运行测试：

```bash
uv run pytest
```

测试使用 `httpx.MockTransport` 模拟 Binance API，并在临时目录中创建独立的数据根，不访问真实网络，也不会修改 `data/` 下已有的用户数据。

Phase 2 特征集成测试使用固定合成 Processed 数据与临时目录，验证第一批特征计算、参数/版本、warm-up、可用时间、截断重算、Parquet 读写、DuckDB 查询、结果复现和 CLI 完整流程：

```bash
uv run pytest tests/features
```

### 端到端特征冒烟验证

Phase 2 开发前可用以下脚本从已有 Processed 数据验证 `return_1`、`log_return_1`、`sma_20`、`atr_14` 的计算、warm-up、可用时间、抗未来数据泄漏能力以及特征持久化：

```bash
uv run python scripts/phase1_feature_smoke.py
```

默认输出：

- Feature Parquet：`data/research/features/phase1_smoke/BTCUSDT_1h_features.parquet`
- 验证报告：`reports/phase1_feature_smoke.json`

脚本只读取 Processed 数据，不访问网络，也不修改 Raw/Processed。可用 `--data-dir`、`--symbol`、`--frequency`、`--sma-window`、`--atr-window` 调整输入和窗口。计算基线见 `docs/DATA_DICTIONARY.md` 的 5.3 节。

检查代码规范：

```bash
uv run ruff check .
```

检查代码格式：

```bash
uv run ruff format --check .
```

自动格式化：

```bash
uv run ruff format .
```
