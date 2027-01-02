# DATA DICTIONARY

本文档定义 BTC Quant Research 平台的数据规范，包括数据集定义、字段类型、单位、时间语义、数据约束和版本管理规则。

目标是建立统一的数据标准，为后续特征工程、因子研究、市场状态识别、策略回测和机器学习研究提供可靠的数据基础。

> 当前 Schema 版本：`1.1`
>
> 版本记录：
>
> - `1.1`：修正时间语义：K线 `event_time = open_time`，`available_time = close_time`；Funding 保持 `event_time = available_time = funding_time`。
> - `1.0`：初始版本（K线 `event_time` 曾等于 `close_time`）。

## 1. General Conventions

### 1.1 Market Scope

| 属性              | 默认值                   |
| ----------------- | ------------------------ |
| Exchange          | Binance                  |
| Market Type       | USDT-M Perpetual Futures |
| Symbol            | BTCUSDT                  |
| Base Asset        | BTC                      |
| Quote Asset       | USDT                     |
| Primary Frequency | 1h                       |
| Timezone          | UTC                      |

后续可以扩展其他交易所、交易对和数据频率，但必须遵循统一的数据规范。

### 1.2 Naming Conventions

- 数据集和字段统一使用 `snake_case`。
- 时间字段使用明确的时间语义命名。
- 价格、数量、成交额和费率必须明确单位。
- 不同数据集的字段定义保持一致。
- 不允许在没有明确版本记录的情况下修改已有字段语义。

### 1.3 Data Types

| 类型                | 说明                  |
| ------------------- | --------------------- |
| string              | 字符串                |
| int64               | 64 位整数             |
| float64             | 64 位浮点数           |
| boolean             | 布尔值                |
| datetime64[us, UTC] | UTC 时区时间（微秒精度） |
| date                | 日期                  |
| json                | JSON 对象或结构化配置 |

Parquet 是主要存储格式。当前实现中时间列在 Parquet 使用 `timestamp[us, UTC]`，通过 Pandas 读取时为 `datetime64[us, UTC]`。

价格和数量在原始数据层应尽可能保留供应商原始精度；进入标准化研究数据层时，统一采用明确的数值类型和精度规则。

---

## 2. Timestamp Semantics

时间语义是整个量化研究平台最重要的数据规范之一。

### 2.1 Standard Timestamp Fields

| 字段           | 类型                | 含义                               |
| -------------- | ------------------- | ---------------------------------- |
| event_time     | datetime64[us, UTC] | 市场事件发生或观测对应的时间       |
| available_time | datetime64[us, UTC] | 数据实际可供研究或策略使用的时间   |
| recorded_time  | datetime64[us, UTC] | 系统采集或记录数据的时间           |
| published_time | datetime64[us, UTC] | 数据供应商公布数据的时间，如可获得 |

Phase 1 当前的 Binance 市场数据集不包含 `published_time` 字段；`available_time` 按数据最早可用时点写入。后续数据源如果提供明确的发布时间，可新增 `published_time`，并保证 `available_time >= published_time`。

### 2.2 Timestamp Rules

**event_time**

表示数据所描述的规范市场事件时间。当前数据层约定：

- K线（`bars`、`mark_price`、`index_price`）：`event_time = open_time`，即 K线区间的开始时刻，也是该 K线的规范事件时间；它不是结束时间。
- Funding：`event_time = funding_time`，即实际结算时间。
- 其他事件型数据集：取该事件实际发生或观测的时间。

**available_time**

表示该数据最早能够被策略或研究流程使用的时间。对 K线，完整的 OHLCV 只有区间结束后才可知，因此 `available_time >= close_time`；当前 Processed 写入 `available_time = close_time`。

例如，一根 1h K线：

```text
open_time      = 10:00 UTC
event_time     = 10:00 UTC
close_time     = 11:00 UTC
available_time = 11:00 UTC
recorded_time  = 11:00:03 UTC
```

在这个例子中，`event_time`（区间开始）与 `available_time`（区间结束、数据完整可用）明确不同。如果实际采集延迟已知，可以使用实际可用时间；如果未知，应采用保守且明确记录的可用时间假设。

Funding 是原子结算事件：当前实现中 `event_time = available_time = funding_time`。两者概念不同，字段仍分别保留——`recorded_time` 通常晚于二者，未来数据源若有额外发布延迟，`available_time` 可以晚于 `event_time`。

**recorded_time**

表示平台实际采集或持久化该记录的时间。

它不能代替 available_time。

### 2.3 Point-in-Time Rule

所有研究和回测必须遵循：

```python
available_time <= decision_time
```

即在决策时点，只能使用已经可用的数据。

禁止使用：

- 尚未收盘的 K 线最终值。
- 尚未公布的 Funding Rate。
- 未来时间的 Open Interest 数据。
- 未来训练得到的模型预测。
- 任何通过时间对齐引入的未来信息。

补充约束：

- K线的 `event_time = open_time` 只是区间/事件标注，不是可用时间。决策、特征计算、标签生成和数据 join 的截止条件必须使用 `available_time`，不能使用 `event_time` 代替。
- 查询接口的 `start` / `end` 过滤的是主时间戳（K线为 `open_time`，Funding 为 `funding_time`）；需要 Point-in-Time 结果时必须使用 `as_of`（`available_time <= as_of`）。只传 `start` / `end` 可能返回 `available_time` 晚于 `end` 的 K线。
- 数据质量校验可以对全区间计算统计量，但校验结果（如异常标记）不能被当作特征/因子输入，除非按该结果自身生成时的可用时间重新索引。

### 2.4 Candle Time Convention

K线使用开始时间和结束时间明确描述区间。

建议统一理解为：

```text
[open_time, close_time)
```

例如：

```text
10:00 - 11:00
```

表示覆盖 10:00 开始至 11:00 结束的 1h 时间区间。

注意：必须核验 Binance 原始接口的时间戳定义，不能直接假设供应商时间戳与内部语义完全相同。

---

## 3. Market Data Datasets

### 3.1 OHLCV Bars

数据集名称：`bars`

数据来源：Binance Futures Kline API

接口：

`GET /fapi/v1/klines`

用途：

- 历史行情分析。
- 收益率计算。
- 技术指标计算。
- 因子研究。
- 策略信号生成。
- 历史回测。

#### Schema

| 字段                   | 类型                | 单位  | 说明                   |
| ---------------------- | ------------------- | ----- | ---------------------- |
| venue                  | string              | -     | 交易所                 |
| market_type            | string              | -     | 市场类型               |
| symbol                 | string              | -     | 交易对                 |
| frequency              | string              | -     | K线周期                |
| open_time              | datetime64[us, UTC] | UTC   | K线开始时间            |
| close_time             | datetime64[us, UTC] | UTC   | K线结束时间            |
| open                   | float64             | USDT  | 开盘价                 |
| high                   | float64             | USDT  | 最高价                 |
| low                    | float64             | USDT  | 最低价                 |
| close                  | float64             | USDT  | 收盘价                 |
| volume                 | float64             | BTC   | 基础资产成交量         |
| quote_volume           | float64             | USDT  | 计价资产成交额         |
| trade_count            | int64               | count | 成交笔数               |
| taker_buy_base_volume  | float64             | BTC   | 主动买入基础资产成交量 |
| taker_buy_quote_volume | float64             | USDT  | 主动买入计价资产成交额 |
| event_time             | datetime64[us, UTC] | UTC   | K线事件时间（= open_time） |
| available_time         | datetime64[us, UTC] | UTC   | 数据可用时间（= close_time） |
| recorded_time          | datetime64[us, UTC] | UTC   | 数据记录时间           |

#### Primary Key

```text
venue + market_type + symbol + frequency + open_time
```

#### Data Constraints

```text
high >= max(open, close)
low <= min(open, close)
high >= low
volume >= 0
quote_volume >= 0
trade_count >= 0
```

不允许重复的 K线主键。

缺失 K线应记录在数据质量报告中，不应自动生成虚假 K线。

---

### 3.2 Mark Price Bars

数据集名称：`mark_price`

数据来源：Binance Futures Mark Price Kline API

接口：

`GET /fapi/v1/markPriceKlines`

用途：

- 合约估值。
- 未实现盈亏计算。
- Funding 结算参考。
- 标记价格与最新成交价格偏离分析。

#### Schema

| 字段           | 类型                | 单位 | 说明           |
| -------------- | ------------------- | ---- | -------------- |
| venue          | string              | -    | 交易所         |
| market_type    | string              | -    | 市场类型       |
| symbol         | string              | -    | 交易对         |
| frequency      | string              | -    | K线周期        |
| open_time      | datetime64[us, UTC] | UTC  | K线开始时间    |
| close_time     | datetime64[us, UTC] | UTC  | K线结束时间    |
| open           | float64             | USDT | 标记价格开盘价 |
| high           | float64             | USDT | 标记价格最高价 |
| low            | float64             | USDT | 标记价格最低价 |
| close          | float64             | USDT | 标记价格收盘价 |
| event_time     | datetime64[us, UTC] | UTC  | 事件时间（= open_time） |
| available_time | datetime64[us, UTC] | UTC  | 数据可用时间（= close_time） |
| recorded_time  | datetime64[us, UTC] | UTC  | 数据记录时间   |

#### Primary Key

```text
venue + market_type + symbol + frequency + open_time
```

#### Data Constraints

- 价格必须大于 0。
- OHLC 关系必须合法。
- 时间戳必须有效。
- 不允许重复主键。

---

### 3.3 Index Price Bars

数据集名称：`index_price`

数据来源：Binance Futures Index Price Kline API

接口：

`GET /fapi/v1/indexPriceKlines`

用途：

- 指数价格研究。
- 合约价格偏离分析。
- Basis 相关因子计算。
- 市场定价结构研究。

#### Schema

| 字段           | 类型                | 单位 | 说明         |
| -------------- | ------------------- | ---- | ------------ |
| venue          | string              | -    | 交易所       |
| market_type    | string              | -    | 市场类型     |
| symbol         | string              | -    | 交易对       |
| frequency      | string              | -    | K线周期      |
| open_time      | datetime64[us, UTC] | UTC  | K线开始时间  |
| close_time     | datetime64[us, UTC] | UTC  | K线结束时间  |
| open           | float64             | USDT | 指数开盘价   |
| high           | float64             | USDT | 指数最高价   |
| low            | float64             | USDT | 指数最低价   |
| close          | float64             | USDT | 指数收盘价   |
| event_time     | datetime64[us, UTC] | UTC  | 事件时间（= open_time） |
| available_time | datetime64[us, UTC] | UTC  | 数据可用时间（= close_time） |
| recorded_time  | datetime64[us, UTC] | UTC  | 数据记录时间 |

#### Primary Key

```text
venue + market_type + symbol + frequency + open_time
```

#### Data Constraints

- 价格必须大于 0。
- OHLC 关系必须合法。
- 不允许重复主键。

---

### 3.4 Funding Events

数据集名称：`funding`

数据来源：Binance Futures Funding Rate API

接口：

`GET /fapi/v1/fundingRate`

用途：

- Funding 收益分析。
- Funding 因子研究。
- 永续合约资金费率成本计算。
- 策略现金流模拟。

#### Schema

| 字段           | 类型                | 单位  | 说明             |
| -------------- | ------------------- | ----- | ---------------- |
| venue          | string              | -     | 交易所           |
| market_type    | string              | -     | 市场类型         |
| symbol         | string              | -     | 交易对           |
| funding_time   | datetime64[us, UTC] | UTC   | 实际结算时间     |
| funding_rate   | float64             | ratio | 资金费率         |
| mark_price     | float64             | USDT  | 结算参考标记价格 |
| event_time     | datetime64[us, UTC] | UTC   | 事件时间（= funding_time） |
| available_time | datetime64[us, UTC] | UTC   | 数据可用时间（= funding_time） |
| recorded_time  | datetime64[us, UTC] | UTC   | 数据记录时间     |

#### Primary Key

```text
venue + market_type + symbol + funding_time
```

#### Important Rules

- Funding Rate 是事件数据，不是 K线数据。
- 必须保留实际 funding_time。
- 不得假设所有 Funding 结算间隔固定为 8 小时。
- 正 Funding 表示多头支付、空头收取。
- Funding Rate 必须保留原始比例值，不要直接转换成百分数字符串。

例如：

```text
funding_rate = 0.0001
```

表示 0.01%。

Funding 现金流在回测模块中按以下规则计算：

```python
cashflow_amount = -quantity_at_settlement * mark_price * funding_rate
```

其中：

- 多头数量为正。
- 空头数量为负。
- 正 Funding 下，多头支付，空头收取。

---

## 4. Extended Market Data

以下数据集属于后续扩展方向，不要求 Phase 1 全部实现。

### 4.1 Open Interest

数据集名称：`open_interest`

用途：

- 杠杆资金变化研究。
- 价格与持仓量关系研究。
- OI 因子构建。
- 市场状态识别。

建议 Schema：

| 字段                | 类型                | 单位 | 说明         |
| ------------------- | ------------------- | ---- | ------------ |
| venue               | string              | -    | 交易所       |
| market_type         | string              | -    | 市场类型     |
| symbol              | string              | -    | 交易对       |
| observation_time    | datetime64[us, UTC] | UTC  | 观测时间     |
| open_interest       | float64             | BTC  | 合约持仓数量 |
| open_interest_value | float64             | USDT | 持仓名义价值 |
| source_interval     | string              | -    | 数据采样周期 |
| event_time          | datetime64[us, UTC] | UTC  | 观测事件时间 |
| available_time      | datetime64[us, UTC] | UTC  | 数据可用时间 |
| recorded_time       | datetime64[us, UTC] | UTC  | 数据记录时间 |

注意：

不同供应商的 Open Interest 单位和计算口径可能不同，必须在数据源元信息中明确记录。

不能在没有单位转换和语义核验的情况下直接拼接不同来源的数据。

### 4.2 Basis

数据集名称：`basis`

用途：

- 永续合约价格偏离研究。
- 基差因子构建。

建议 Schema：

| 字段             | 类型                | 单位  | 说明         |
| ---------------- | ------------------- | ----- | ------------ |
| symbol           | string              | -     | 交易对       |
| observation_time | datetime64[us, UTC] | UTC   | 观测时间     |
| last_price       | float64             | USDT  | 最新成交价格 |
| mark_price       | float64             | USDT  | 标记价格     |
| index_price      | float64             | USDT  | 指数价格     |
| basis            | float64             | USDT  | 价格差       |
| basis_pct        | float64             | ratio | 相对基差     |
| available_time   | datetime64[us, UTC] | UTC   | 数据可用时间 |

计算口径必须明确，例如：

```python
basis = last_price - index_price

basis_pct = (last_price - index_price) / index_price
```

### 4.3 Long Short Ratio

数据集名称：`long_short_ratio`

建议字段：

- symbol
- observation_time
- long_short_ratio
- long_account_ratio
- short_account_ratio
- source_interval
- available_time

不同供应商提供的账户多空比、持仓多空比和主动交易者多空比不是同一个指标，必须区分。

### 4.4 Liquidations

数据集名称：`liquidations`

建议字段：

- venue
- symbol
- event_time
- side
- price
- quantity
- notional
- available_time
- recorded_time

需要明确数据源的覆盖范围、聚合方式和采样精度。

---

## 5. Feature Data

数据集名称：`features`

Feature 是从原始行情或其他基础数据计算得到的研究特征。

Feature 不直接等同于交易信号。

### 5.1 Common Schema

| 字段            | 类型                | 说明         |
| --------------- | ------------------- | ------------ |
| symbol          | string              | 交易对       |
| frequency       | string              | 数据频率     |
| feature_name    | string              | 特征名称     |
| feature_value   | float64             | 特征值       |
| parameters      | json                | 计算参数     |
| input_datasets  | json                | 输入数据集   |
| feature_version | string              | 特征版本     |
| event_time      | datetime64[us, UTC] | 特征对应时间 |
| available_time  | datetime64[us, UTC] | 特征可用时间 |
| recorded_time   | datetime64[us, UTC] | 记录时间     |

### 5.2 Initial Feature Catalog

| Feature          | 说明                 |
| ---------------- | -------------------- |
| return_1         | 单周期简单收益率     |
| log_return_1     | 单周期对数收益率     |
| sma_n            | N周期简单移动平均    |
| ema_n            | N周期指数移动平均    |
| atr_n            | N周期 ATR            |
| atr_pct_n        | ATR 相对价格比例     |
| hv_n             | N周期历史波动率      |
| momentum_n       | N周期动量            |
| roc_n            | N周期变化率          |
| rsi_n            | RSI                  |
| adx_n            | ADX                  |
| volume_change_n  | 成交量变化           |
| volume_ma_n      | N周期成交量均值      |
| oi_change_n      | 持仓量变化           |
| funding_zscore_n | Funding 滚动 Z-score |
| rolling_high_n   | N周期滚动最高价      |
| rolling_low_n    | N周期滚动最低价      |

其中 n 代表具体计算窗口。

Feature 必须记录计算参数、输入数据版本和可用时间。

不能在使用滚动窗口计算时引入未来数据。

### 5.3 Initial Feature Calculation Baseline

Phase 2 开发前的端到端冒烟验证（`scripts/phase1_feature_smoke.py`）使用以下基线定义。Phase 2 第一批 Feature Engine（§5.4）沿用这些定义，并在 `feature_version` 中记录算法版本。

设 bar 按时间递增编号为 0, 1, 2, ...；`close_t` 为第 t 根 bar 的收盘价。

| Feature | 计算定义 | 首个有效 bar | warm-up 行数 |
| --- | --- | --- | --- |
| `return_1` | `close_t / close_{t-1} - 1` | `t = 1` | 1 |
| `log_return_1` | `ln(close_t / close_{t-1})` | `t = 1` | 1 |
| `sma_n` | 最近 n 根 bar 收盘价的简单平均 | `t = n - 1` | n - 1 |
| `atr_n` | Wilder ATR，见下 | `t = n` | n |

ATR 采用 TA-Lib/Wilder 约定：

```text
TR_t = max(high_t - low_t,
           abs(high_t - close_{t-1}),
           abs(low_t - close_{t-1}))     for t >= 1
TR_0 = 未定义（缺少前一根 bar 的 close）
ATR_n = mean(TR_1 ... TR_n)
ATR_t = ((n - 1) * ATR_{t-1} + TR_t) / n  for t > n
```

特征时间语义：

- `event_time`：当前输入 bar 的 `event_time`（K线为 `open_time`）。
- `available_time`：所有被使用输入 bar 的最大 `available_time`；当前实现中等于当前输入 bar 的 `available_time`。
- `recorded_time`：特征计算/记录时间。
- warm-up 行在本冒烟输出中保留为 NaN，不做前向填充，统一保存为 long-format 行；不伪造特征值。
- `parameters` 与 `input_datasets` 在本冒烟输出中以 JSON 字符串存储；`input_datasets` 至少包含 `dataset_id`、`data_version` 和 `schema_version`。

### 5.4 Phase 2 First-Batch Feature Engine

Phase 2 第一批实现的是基于 Processed K 线的技术特征，`feature_set_version = 1.0.0`，每个算法的初始版本为 `1.0.0`。这 15 个特征由 `configs/features/default.json` 配置，参数 `window` 可配置。

| Feature | 计算定义 | 首个有效 bar | 关键约定 |
| --- | --- | --- | --- |
| `return_n` | `close_t / close_{t-n} - 1` | `t = n` | 简单收益率 |
| `log_return_n` | `ln(close_t / close_{t-n})` | `t = n` | 对数收益率 |
| `sma_n` | 最近 n 根 bar 收盘价均值 | `t = n - 1` | `min_periods = n` |
| `ema_n` | SMA 种子后按 `alpha = 2/(n+1)` 递归 | `t = n - 1` | 与 TA-Lib 默认 SMA 种子一致 |
| `atr_n` | Wilder ATR，见 §5.3 | `t = n` | `TR_0` 未定义 |
| `atr_pct_n` | `atr_n / close_t` | `t = n` | 小数比例，不是百分数 |
| `hv_n` | `std(log returns over n, ddof=1) * sqrt(annualization)` | `t = n` | 年化因子 `365*24*60*60 / frequency_seconds`；`1M` 为 12 |
| `momentum_n` | `close_t - close_{t-n}` | `t = n` | 价格差 |
| `roc_n` | `(close_t / close_{t-n} - 1) * 100` | `t = n` | 百分数 |
| `rsi_n` | Wilder RSI，首均值使用前 n 个涨跌幅 | `t = n` | 分母为 0 时取 50 |
| `adx_n` | Wilder ADX，TR/DM 平滑后对 DX 再平滑 | `t = 2n - 1` | 与 TA-Lib 的 `2*period - 1` lookback 一致 |
| `rolling_high_n` | `max(high over n bars)` | `t = n - 1` | `min_periods = n` |
| `rolling_low_n` | `min(low over n bars)` | `t = n - 1` | `min_periods = n` |
| `volume_change_n` | `volume_t / volume_{t-n} - 1` | `t = n` | 前值为 0 时结果为 NaN |
| `volume_ma_n` | `mean(volume over n bars)` | `t = n - 1` | `min_periods = n` |

默认配置使用 `window`：收益率 1、SMA/EMA 20、ATR/ATR% 14、HV 24、momentum/ROC 20、RSI/ADX 14、rolling high/low 20、volume change/MA 20。

存储与版本：

- Feature Parquet：`data/research/features/<symbol>/<frequency>/<feature_set_version>/features.parquet`，Schema 见 §5.1。
- 元信息：同目录 `metadata.json`，记录 `feature_set_version`、`feature_names`、`feature_versions`、每个特征的 `parameters`、输入数据集版本、记录数、时间范围、`checksum`、创建/更新时间与文件路径。
- Feature 行的 `feature_version` 是算法版本；`parameters` 是完整 JSON 参数；`input_datasets` 包含输入 `dataset_id`、`data_version`、`schema_version`。
- warm-up 行保留为 NaN，不做前向填充。长表行数为 bar 数 × 特征数。
- `event_time` 等于输入 bar 的 `event_time`；`available_time` 等于所有已使用输入 bar 的最大 `available_time`。使用 `as_of` 时，输入查询只读取 `available_time <= as_of` 的 bar。
- Feature 查询的 `start` / `end` 按 `event_time` 过滤；`as_of` 强制 `available_time <= as_of`。与数据层相同，`start` / `end` 不是决策时点。
- 当前 `Feature Schema Version = 1.0`。`feature_set_version` 与实际计算参数用于确定派生结果版本。

Phase 2 第一批尚未包含 Funding、Basis 与 OI 衍生特征；它们需要对应的额外输入数据集，应在后续批次中接入，不能在没有输入数据时伪造结果。

---

## 6. Factor Data

数据集名称：`factors`

Factor 用于描述市场某种可研究的特征或规律。

Feature 是基础计算结果，Factor 是具有明确研究含义的因子定义。

### 6.1 Factor Schema

| 字段             | 类型                | 说明     |
| ---------------- | ------------------- | -------- |
| symbol           | string              | 交易对   |
| frequency        | string              | 数据频率 |
| factor_name      | string              | 因子名称 |
| factor_value     | float64             | 因子值   |
| factor_direction | string              | 因子方向 |
| parameters       | json                | 因子参数 |
| input_features   | json                | 输入特征 |
| factor_version   | string              | 因子版本 |
| event_time       | datetime64[us, UTC] | 事件时间 |
| available_time   | datetime64[us, UTC] | 可用时间 |

### 6.2 Factor Categories

| 类别        | 示例                           |
| ----------- | ------------------------------ |
| Trend       | 趋势强度、趋势持续性           |
| Momentum    | 价格动量、收益率动量           |
| Volatility  | 历史波动率、波动率变化         |
| Funding     | Funding 水平、Funding 极端程度 |
| Volume      | 成交量变化、成交活跃度         |
| Derivatives | OI 变化、价格与 OI 背离        |

### 6.3 Factor Research Metrics

| 指标              | 说明         |
| ----------------- | ------------ |
| ic_mean           | 平均 IC      |
| ic_std            | IC 标准差    |
| icir              | ICIR         |
| rank_ic_mean      | 平均 Rank IC |
| quantile_returns  | 分组收益     |
| long_short_return | 多空组合收益 |
| sample_count      | 样本数量     |

BTC 单标的时间序列因子研究必须明确 IC 的定义。

不能直接将股票横截面 IC 的含义套用到单标的时间序列研究中。

需要考虑：

- 重叠未来收益。
- 时间序列自相关。
- 非独立样本。
- 多重检验。
- 样本外稳定性。

必要时采用非重叠采样、Newey-West/HAC 或 Block Bootstrap。

---

## 7. Market Regime Data

数据集名称：`market_regimes`

Market Regime 用于描述市场所处的状态。

### 7.1 Schema

| 字段             | 类型                | 说明             |
| ---------------- | ------------------- | ---------------- |
| symbol           | string              | 交易对           |
| frequency        | string              | 数据频率         |
| trend_state      | string              | 趋势状态         |
| volatility_state | string              | 波动状态         |
| liquidity_state  | string              | 流动性状态，可选 |
| regime_label     | string              | 综合状态标签     |
| confidence       | float64             | 分类置信度       |
| regime_method    | string              | 分类方法         |
| regime_version   | string              | 分类版本         |
| event_time       | datetime64[us, UTC] | 状态对应时间     |
| available_time   | datetime64[us, UTC] | 状态可用时间     |

### 7.2 State Definitions

Trend State：

- uptrend
- downtrend
- range
- unknown

Volatility State：

- low
- normal
- high
- extreme

Liquidity State：

- low
- normal
- high
- unknown

趋势和波动状态应该独立分类，不应简单合并成互斥类别。

例如：

```text
trend_state = uptrend
volatility_state = high
```

后续可以采用规则分类、聚类、HMM 或机器学习方法。

所有 Regime 分类都必须遵守 Point-in-Time 规则。

---

## 8. Strategy and Signal Data

### 8.1 Strategy Metadata

数据集名称：`strategy_metadata`

| 字段                 | 类型   | 说明         |
| -------------------- | ------ | ------------ |
| strategy_id          | string | 策略唯一标识 |
| strategy_name        | string | 策略名称     |
| strategy_type        | string | 策略类型     |
| strategy_version     | string | 策略版本     |
| required_features    | json   | 依赖特征     |
| required_factors     | json   | 依赖因子     |
| required_regimes     | json   | 依赖市场状态 |
| required_predictions | json   | 依赖模型预测 |
| default_parameters   | json   | 默认参数     |

### 8.2 Strategy Decisions

数据集名称：`strategy_decisions`

| 字段              | 类型                | 说明             |
| ----------------- | ------------------- | ---------------- |
| decision_id       | string              | 决策唯一标识     |
| run_id            | string              | 运行标识         |
| strategy_id       | string              | 策略标识         |
| symbol            | string              | 交易对           |
| decision_time     | datetime64[us, UTC] | 决策时间         |
| available_time    | datetime64[us, UTC] | 输入数据可用时间 |
| signal            | string              | 信号             |
| target_exposure   | float64             | 目标敞口         |
| reason_codes      | json                | 决策原因         |
| input_snapshot_id | string              | 输入数据快照     |
| parameters        | json                | 本次决策参数     |

### 8.3 Strategy Responsibilities

Strategy 负责：

- 读取 Feature、Factor、Regime 和 Prediction。
- 产生交易信号。
- 生成目标仓位或目标敞口。
- 记录决策依据。

Strategy 不直接负责：

- 订单撮合。
- 手续费扣除。
- Funding 现金流记账。
- 最终账户权益计算。

这些工作由 Backtesting Engine 负责。

---

## 9. Machine Learning Data

机器学习相关数据属于后续阶段，本节提前定义基本规范。

### 9.1 ML Dataset

数据集名称：`ml_datasets`

| 字段                | 类型                | 说明         |
| ------------------- | ------------------- | ------------ |
| dataset_id          | string              | 数据集标识   |
| feature_set_version | string              | 特征集合版本 |
| label_name          | string              | 标签名称     |
| label_version       | string              | 标签版本     |
| split_method        | string              | 数据切分方法 |
| train_start         | datetime64[us, UTC] | 训练集开始   |
| train_end           | datetime64[us, UTC] | 训练集结束   |
| validation_start    | datetime64[us, UTC] | 验证集开始   |
| validation_end      | datetime64[us, UTC] | 验证集结束   |
| test_start          | datetime64[us, UTC] | 测试集开始   |
| test_end            | datetime64[us, UTC] | 测试集结束   |
| data_version        | string              | 数据版本     |
| created_at          | datetime64[us, UTC] | 创建时间     |

### 9.2 Labels

数据集名称：`labels`

| 字段             | 类型                | 说明             |
| ---------------- | ------------------- | ---------------- |
| symbol           | string              | 交易对           |
| event_time       | datetime64[us, UTC] | 标签起始对应时间 |
| label_start_time | datetime64[us, UTC] | 标签观察起始时间 |
| label_end_time   | datetime64[us, UTC] | 标签观察结束时间 |
| label_name       | string              | 标签名称         |
| label_value      | float64             | 标签值           |
| label_version    | string              | 标签版本         |
| available_time   | datetime64[us, UTC] | 标签可用时间     |

例如未来 24h 收益：

```python
future_return_24h = close[t + 24h] / close[t] - 1
```

标签的：

```text
label_start_time = t
label_end_time = t + 24h
available_time >= label_end_time
```

标签生成不能改变历史特征的可用时间。

上述示例中的 `t` 表示观察/决策时点（通常是某根 K线的 `available_time`，即 `close_time`），而不是该 K线的 `open_time`。如果以 K线 `open_time` 作为 `t`，那么 `close[t]` 实际对应 K线的 `available_time = t + frequency`；未来 24h 收益的最后一根 K线的可用时间为 `t + 24h + frequency`，标签的 `available_time` 必须不早于该时间，不能只取 `label_end_time = t + 24h`。否则标签会提前使用最后一根尚未收盘的 K线，造成未来数据泄漏。

### 9.3 Model Registry

数据集名称：`model_registry`

| 字段                | 类型                | 说明         |
| ------------------- | ------------------- | ------------ |
| model_id            | string              | 模型标识     |
| model_name          | string              | 模型名称     |
| model_type          | string              | 模型类型     |
| model_version       | string              | 模型版本     |
| task_type           | string              | 任务类型     |
| dataset_id          | string              | 训练数据集   |
| feature_set_version | string              | 特征版本     |
| label_version       | string              | 标签版本     |
| training_start      | datetime64[us, UTC] | 训练区间开始 |
| training_end        | datetime64[us, UTC] | 训练区间结束 |
| metrics             | json                | 评估指标     |
| artifact_path       | string              | 模型产物路径 |
| git_commit          | string              | 代码版本     |

### 9.4 Predictions

数据集名称：`predictions`

| 字段                | 类型                | 说明         |
| ------------------- | ------------------- | ------------ |
| model_id            | string              | 模型标识     |
| model_version       | string              | 模型版本     |
| symbol              | string              | 交易对       |
| prediction_time     | datetime64[us, UTC] | 预测时间     |
| available_time      | datetime64[us, UTC] | 预测可用时间 |
| prediction_name     | string              | 预测名称     |
| prediction_value    | float64             | 预测值       |
| probability         | float64             | 预测概率     |
| confidence          | float64             | 置信度       |
| feature_set_version | string              | 特征版本     |
| input_snapshot_id   | string              | 输入快照     |

模型预测必须能够追溯到模型版本、特征版本和输入数据快照。

不能将未来训练得到的模型预测回填到历史时间段，造成数据泄漏。

---

## 10. Backtesting and Accounting Data

### 10.1 Orders

数据集名称：`orders`

| 字段         | 类型                | 说明         |
| ------------ | ------------------- | ------------ |
| order_id     | string              | 订单标识     |
| run_id       | string              | 回测运行标识 |
| strategy_id  | string              | 策略标识     |
| symbol       | string              | 交易对       |
| created_time | datetime64[us, UTC] | 创建时间     |
| submit_time  | datetime64[us, UTC] | 提交时间     |
| side         | string              | BUY / SELL   |
| order_type   | string              | 订单类型     |
| quantity     | float64             | 订单数量     |
| limit_price  | float64             | 限价         |
| status       | string              | 订单状态     |
| reduce_only  | boolean             | 是否只减仓   |

### 10.2 Fills

数据集名称：`fills`

| 字段                    | 类型                | 说明         |
| ----------------------- | ------------------- | ------------ |
| fill_id                 | string              | 成交标识     |
| order_id                | string              | 对应订单     |
| fill_time               | datetime64[us, UTC] | 成交时间     |
| side                    | string              | BUY / SELL   |
| quantity                | float64             | 成交数量     |
| reference_price         | float64             | 参考价格     |
| fill_price              | float64             | 实际成交价格 |
| notional                | float64             | 成交名义价值 |
| fee_rate                | float64             | 手续费率     |
| fee_amount              | float64             | 手续费金额   |
| slippage_bps            | float64             | 滑点，基点   |
| execution_model_version | string              | 执行模型版本 |

注意：

如果滑点已经通过 fill_price 体现，则不能再次将相同滑点作为费用重复扣除。

### 10.3 Positions

数据集名称：`positions`

| 字段            | 类型                | 说明           |
| --------------- | ------------------- | -------------- |
| timestamp       | datetime64[us, UTC] | 记录时间       |
| symbol          | string              | 交易对         |
| signed_quantity | float64             | 带方向持仓数量 |
| entry_price     | float64             | 持仓成本价     |
| mark_price      | float64             | 标记价格       |
| notional        | float64             | 持仓名义价值   |
| unrealized_pnl  | float64             | 未实现盈亏     |
| realized_pnl    | float64             | 已实现盈亏     |
| portfolio_id    | string              | 组合标识       |
| strategy_id     | string              | 策略标识       |

### 10.4 Funding Cashflows

数据集名称：`funding_cashflows`

| 字段                   | 类型                | 说明           |
| ---------------------- | ------------------- | -------------- |
| funding_time           | datetime64[us, UTC] | 结算时间       |
| portfolio_id           | string              | 组合标识       |
| symbol                 | string              | 交易对         |
| quantity_at_settlement | float64             | 结算时持仓数量 |
| mark_price             | float64             | 结算标记价格   |
| funding_rate           | float64             | 资金费率       |
| cashflow_amount        | float64             | 资金费现金流   |

计算公式：

```python
cashflow_amount = -quantity_at_settlement * mark_price * funding_rate
```

### 10.5 Equity Curve

数据集名称：`equity_curve`

| 字段              | 类型                | 说明             |
| ----------------- | ------------------- | ---------------- |
| timestamp         | datetime64[us, UTC] | 记录时间         |
| portfolio_id      | string              | 组合标识         |
| cash              | float64             | 现金余额         |
| position_notional | float64             | 持仓名义价值     |
| unrealized_pnl    | float64             | 未实现盈亏       |
| realized_pnl      | float64             | 已实现盈亏       |
| fees_paid         | float64             | 已支付手续费     |
| funding_pnl       | float64             | Funding 累计盈亏 |
| equity            | float64             | 账户权益         |
| gross_exposure    | float64             | 总敞口           |
| net_exposure      | float64             | 净敞口           |
| leverage          | float64             | 杠杆             |

账户会计需要明确现金、持仓、已实现盈亏、未实现盈亏、手续费和 Funding 的关系，避免重复计入盈亏或费用。

---

## 11. Portfolio Data

### 11.1 Strategy Allocations

数据集名称：`strategy_allocations`

| 字段               | 类型                | 说明     |
| ------------------ | ------------------- | -------- |
| timestamp          | datetime64[us, UTC] | 分配时间 |
| portfolio_id       | string              | 组合标识 |
| strategy_id        | string              | 策略标识 |
| capital_weight     | float64             | 资金权重 |
| risk_budget        | float64             | 风险预算 |
| max_exposure       | float64             | 最大敞口 |
| allocation_method  | string              | 分配方法 |
| allocation_version | string              | 分配版本 |

### 11.2 Portfolio Design

多策略组合需要区分：

- Strategy Portfolio：策略虚拟账户，用于分析单个策略的表现。
- Master Portfolio：实际共享资金的主组合。

同一 BTCUSDT 账户下，不同策略的目标订单必须先进行净额汇总，再进入统一执行流程。

不能让多个策略分别使用完整账户资金，也不能重复扣除同一笔成交的手续费。

---

## 12. Experiment Data

### 12.1 Experiments

数据集名称：`experiments`

| 字段            | 类型                | 说明         |
| --------------- | ------------------- | ------------ |
| experiment_id   | string              | 实验标识     |
| experiment_name | string              | 实验名称     |
| experiment_type | string              | 实验类型     |
| created_at      | datetime64[us, UTC] | 创建时间     |
| git_commit      | string              | Git 代码版本 |
| data_version    | string              | 数据版本     |
| config_snapshot | json                | 配置快照     |
| start_time      | datetime64[us, UTC] | 实验开始     |
| end_time        | datetime64[us, UTC] | 实验结束     |
| status          | string              | 实验状态     |
| metrics         | json                | 实验指标     |
| artifact_paths  | json                | 实验产物     |
| notes           | string              | 备注         |

### 12.2 Backtest Runs

数据集名称：`backtest_runs`

| 字段             | 类型                | 说明         |
| ---------------- | ------------------- | ------------ |
| run_id           | string              | 回测运行标识 |
| experiment_id    | string              | 所属实验     |
| strategy_id      | string              | 策略标识     |
| strategy_version | string              | 策略版本     |
| backtest_config  | json                | 回测配置     |
| data_version     | string              | 数据版本     |
| start_time       | datetime64[us, UTC] | 回测开始     |
| end_time         | datetime64[us, UTC] | 回测结束     |
| initial_capital  | float64             | 初始资金     |
| status           | string              | 运行状态     |
| metrics          | json                | 回测指标     |
| report_path      | string              | 报告路径     |

每次研究实验至少需要记录：

- 数据版本。
- Git Commit。
- 配置快照。
- 数据时间范围。
- Feature / Factor / Regime / Strategy / Model 版本。
- 交易手续费。
- 滑点假设。
- Funding 处理规则。
- 评估指标。
- 报告产物。

---

## 13. Data Quality Rules

### 13.1 Bars

- 主键唯一。
- 时间戳按顺序排列。
- K线周期连续性检查。
- OHLC 关系合法。
- 成交量非负。
- 不允许 NaN 和 Inf。
- 异常价格变化需要产生警告。

### 13.2 Mark Price and Index Price

- 价格必须大于零。
- 时间戳唯一。
- 时间序列完整性检查。
- 与普通 K线的时间对齐情况需要记录。

### 13.3 Funding

- 结算时间唯一。
- Funding Rate 必须是有效数值。
- Mark Price 必须大于零。
- 不规则结算间隔需要产生警告。

### 13.4 Features

- 必须记录计算参数。
- 必须记录输入数据版本。
- 必须处理滚动窗口预热期。
- 禁止未来数据参与计算。
- 不允许无说明地填充 NaN。

### 13.5 Factors

- 必须记录输入 Feature。
- 必须记录因子版本。
- 必须记录因子方向。
- 必须明确标准化和计算区间。
- 必须遵守可用时间约束。

### 13.6 Regimes

- 必须记录分类方法和版本。
- 必须记录分类时间。
- 禁止使用未来数据识别历史市场状态。

### 13.7 Labels and Predictions

- 标签必须记录观察区间。
- 标签可用时间不能早于标签所需未来数据的实际可用时间。
- 预测必须关联模型版本和特征版本。
- 必须检查预测是否过期。

### 13.8 Backtesting

- 成交必须关联有效订单。
- 成交价格和数量必须有效。
- 手续费必须正确记录。
- Funding 必须按真实结算事件计算。
- 账户权益必须可以对账。
- 不得重复计算费用和盈亏。

### 13.9 Validation Report

当前实现将校验报告保存到 `metadata/validation/{dataset_id}.json`，并同步更新 Dataset Metadata 的 `validation_status`、`validation_errors` 和 `validation_warnings`。

| 字段           | 类型                | 说明                                         |
| -------------- | ------------------- | -------------------------------------------- |
| dataset_id     | string              | 数据集标识                                   |
| dataset_type   | string              | 数据集类型                                   |
| schema_version | string              | 校验时的 Schema 版本                         |
| checked_at     | datetime64[us, UTC] | 校验时间                                     |
| record_count   | int64               | 记录数                                       |
| start_time     | datetime64[us, UTC] \| null | 最早主时间戳                         |
| end_time       | datetime64[us, UTC] \| null | 最晚主时间戳                         |
| status         | string              | `passed` / `warnings` / `failed`             |
| errors         | array<object>       | 错误 issue 列表                              |
| warnings       | array<object>       | 警告 issue 列表                              |
| stats          | object              | 缺失、异常、费率和时间对齐等统计信息           |

每条 issue 包含 `code`、`severity`（`error` / `warning`）、`message`、`count`、`examples` 和 `details`。

默认异常阈值：

| 参数                  | 默认值 | 含义                                               |
| --------------------- | ------ | -------------------------------------------------- |
| max_abs_return        | 0.5    | 相邻收盘价绝对涨跌幅超过 50% 时警告                 |
| volume_spike_factor   | 100    | 成交量超过中位数 100 倍时警告                       |
| funding_rate_warning  | 0.01   | 单次 Funding 费率绝对值达到 1% 时警告               |
| funding_rate_error    | 0.05   | 单次 Funding 费率绝对值达到 5% 时错误               |
| funding_gap_factor    | 2.0    | Funding 间隔超过中位数或相邻两间隔较大者的该倍数时警告 |

当前 issue codes：

| code                             | severity | 适用范围                     | 含义                                             |
| -------------------------------- | -------- | ---------------------------- | ------------------------------------------------ |
| empty_dataset                    | error    | 全部                         | 没有记录                                         |
| schema_missing_columns           | error    | 全部                         | 缺少 canonical 字段                              |
| schema_time_types                | error    | 全部                         | 时间列不是 UTC aware datetime                    |
| missing_values                   | error    | 全部                         | 必需字段存在 NaN / NaT                           |
| duplicate_keys                   | error    | 全部                         | 主键重复                                         |
| unsorted_timestamps              | error    | 全部                         | 主时间戳未按时间递增                             |
| event_time_mismatch              | error    | 全部                         | K线 `event_time != open_time` 或 Funding `event_time != funding_time` |
| invalid_time_semantics           | error    | 全部                         | `available_time` 早于 K线 `close_time`/Funding `funding_time`、`available_time > recorded_time` 等 |
| invalid_frequency                | error    | K线                          | 不支持的 K线周期                                 |
| close_time_mismatch              | error    | K线                          | `close_time != open_time + frequency`            |
| missing_bars                     | error    | K线                          | 首尾时间之间缺少预期网格上的 K线                 |
| invalid_ohlc                     | error    | K线                          | OHLC 关系非法                                    |
| invalid_price                    | error    | K线                          | 价格为非有限值或非正数                           |
| invalid_volume                   | error    | `bars`                       | `volume`、`quote_volume`、`taker_buy_*` 存在非有限或负值 |
| invalid_trade_count              | error    | `bars`                       | `trade_count` 非有限或为负                       |
| taker_buy_exceeds_total          | warning  | `bars`                       | 主动买入量超过总量                               |
| zero_volume                      | warning  | `bars`                       | 存在零成交量 K线                                 |
| volume_spike                     | warning  | `bars`                       | 成交量异常放大                                   |
| price_jump                       | warning  | K线                          | 相邻收盘价涨跌幅异常                             |
| invalid_funding_rate             | error    | `funding`                    | Funding 费率绝对值达到错误阈值                   |
| funding_rate_extreme             | warning  | `funding`                    | Funding 费率绝对值达到警告阈值                   |
| invalid_mark_price               | error    | `funding`                    | Funding 的 `mark_price` 非有限或非正             |
| funding_gap                      | warning  | `funding`                    | Funding 结算间隔异常                             |
| alignment_frequency_mismatch     | warning  | K线对齐                      | 两个 K线数据集周期不同，跳过对齐                 |
| alignment_empty                  | warning  | 对齐                         | 至少一方缺少时间戳                               |
| alignment_no_overlap             | warning  | 对齐                         | 两数据集无重叠区间或 Funding 不在 K线覆盖范围内   |
| alignment_mismatch               | warning  | K线对齐                      | 重叠区间内时间戳集合不一致                       |
| alignment_out_of_range           | warning  | K线与 Funding 对齐           | Funding 事件落在 K线覆盖范围之外                 |

当前实现中，对齐检查通过 `data validate --align-with <dataset>` 或 `DataValidator.validate_dataset(align_with=[...])` 显式触发；未指定 companion 时不会自动对齐。

---

## 14. Data Storage and Versioning

### 14.1 Data Layers

平台采用三层数据组织方式：

| Layer     | Purpose                    |
| --------- | -------------------------- |
| Raw       | 原始供应商数据             |
| Processed | 标准化、清洗后的数据       |
| Research  | 特征、因子、标签及研究结果 |

Phase 1 当前实现 Raw 与 Processed 两层；Research 层为后续 Feature/Factor/ML 阶段预留。

### 14.2 File Format

主要使用 Parquet。当前 Phase 1 实现的数据布局如下（`venue=binance`，`market_type=usdm_perpetual`）：

```text
{data_root}/
├── raw/{venue}/{market_type}/{dataset_type}/{symbol}/{frequency}/{session_id}/
│   ├── checkpoint.json
│   └── part-0000.parquet
├── processed/{venue}/{market_type}/{dataset_type}/{symbol}/{frequency}/data.parquet
├── metadata/{dataset_id}.json
├── metadata/validation/{dataset_id}.json
└── logs/
```

- `dataset_type` 取值：`bars`、`mark_price`、`index_price`、`funding`。
- Funding 是事件数据，目录和元信息中的 `frequency` 记为 `event`。
- `dataset_id` 格式：`{venue}.{market_type}.{dataset_type}.{symbol}.{frequency}`，例如 `binance.usdm_perpetual.bars.BTCUSDT.1h`。
- 当前每个数据集分区使用单个 `data.parquet`；按年份/月份分区可作为后续数据量增大后的优化。

### 14.3 Versioning

数据版本应能够追踪：

- 数据来源。
- 原始文件。
- Schema 版本。
- 下载时间。
- 数据范围。
- 数据校验结果。
- 文件校验和。

Raw 数据不应静默覆盖。

Processed 和 Research 数据允许根据明确的数据版本和处理规则重新生成。

### 14.4 Raw Layer Schema

Raw 层每个 session 目录保存不可变的 Parquet chunk，每个 chunk 的每一行对应供应商返回的一条原始记录。`raw_record` 与 `request_params` 均为 JSON 字符串，完整保留原始字段与请求信息。

| 字段             | 类型                | 说明                                 |
| ---------------- | ------------------- | ------------------------------------ |
| venue            | string              | 交易所                               |
| market_type      | string              | 市场类型                             |
| dataset_type     | string              | `bars` / `mark_price` / `index_price` / `funding` |
| symbol           | string              | 交易对                               |
| frequency        | string              | K线周期；Funding 为 `event`          |
| source           | string              | 适配器来源标识                       |
| endpoint         | string              | API 端点路径                         |
| request_params   | string              | 该页请求参数的 JSON 字符串           |
| page_index       | int64               | session 内的页序号                   |
| fetched_at       | datetime64[us, UTC] | 该页抓取时间                         |
| raw_record       | string              | 单条原始记录的 JSON                  |

- Raw 保留重复记录和尚未完成的 K线；Processed 才进行去重、时间语义校验和未完成 K线过滤。
- Raw 只作为审计、迁移和重建 Processed 的来源，研究和回测不应直接读取 Raw。
- Raw chunk 不可覆盖，写入前会检查目标文件是否已存在。
- 每个 session 的 `checkpoint.json` 记录 `status`（`in_progress` / `completed`）、`pending_ranges`、`raw_files`、`pages_fetched`、`records_fetched` 等续传状态。

### 14.5 Dataset Metadata

每个数据集分区对应 `metadata/{dataset_id}.json`。当前实现字段如下：

| 字段                    | 类型                | 说明                                                   |
| ----------------------- | ------------------- | ------------------------------------------------------ |
| dataset_id              | string              | 数据集标识                                             |
| dataset_type            | string              | 数据集类型                                             |
| venue                   | string              | 交易所                                                 |
| market_type             | string              | 市场类型                                               |
| symbol                  | string              | 交易对                                                 |
| frequency               | string              | K线周期；Funding 为 `event`                            |
| source                  | string              | 数据来源标识                                           |
| start_time              | datetime64[us, UTC] | 最早的主时间戳（`open_time` / `funding_time`）         |
| end_time                | datetime64[us, UTC] | 最晚的主时间戳（`open_time` / `funding_time`）         |
| record_count            | int64               | Processed 记录数                                       |
| data_version            | string              | 数据版本，当前实现为 `checksum` 前 16 位               |
| schema_version          | string              | Schema 版本，当前为 `1.1`                              |
| checksum                | string              | 规范化 Processed 数据的 SHA-256                        |
| created_at              | datetime64[us, UTC] | 首次创建元信息的时间                                   |
| updated_at              | datetime64[us, UTC] | 最近更新时间                                           |
| validation_status       | string              | `not_validated` / `passed` / `warnings` / `failed`     |
| file_paths              | array<string>       | Processed Parquet 路径（相对 `data_root`）             |
| raw_file_paths          | array<string>       | Raw chunk 路径（相对 `data_root`）                     |
| source_endpoints        | array<string>       | 已使用的 API 端点                                      |
| session_ids             | array<string>       | 已完成的下载 session                                   |
| validation_errors       | int64               | 最近一次校验中错误影响的记录数                         |
| validation_warnings     | int64               | 最近一次校验中警告影响的记录数                         |
| validation_report_path  | string \| null      | 最近一次校验报告路径（相对 `data_root`）               |

- `start_time` / `end_time` 是 Processed 中观察到的最早/最晚主时间戳，不包含最后一根 K线的 `close_time`。
- `checksum` 的计算：按主键排序后，将 Processed 全部列（含 `recorded_time`）序列化为 CSV，再计算 SHA-256。
- 重复下载不会改写已存在的 Processed 记录；同一内容重新抓取时 `data_version` 保持稳定。
- `data download` 遇到 `schema_version` 不匹配的数据集时会拒绝继续下载；可使用 `data rebuild` 从 Raw 重新生成 Processed。

---

## 15. Annualization Conventions

用于波动率和 Sharpe 等指标的年化周期，必须根据实际数据频率确定。

加密货币市场按全年连续交易计算，常用近似值如下：

| Frequency | Bars Per Year |
| --------- | ------------: |
| 1m        |        525600 |
| 5m        |        105120 |
| 15m       |         35040 |
| 1h        |          8760 |
| 4h        |          2190 |
| 1d        |           365 |

如果数据频率或交易时间规则发生变化，应重新确认年化参数。

---

## 16. Scope and Evolution

本文档包含当前阶段需要实现的数据规范，以及为后续研究模块预留的数据定义。

### Phase 1

优先实现：

- bars
- mark_price
- index_price
- funding
- dataset metadata

### Phase 2

逐步引入：

- features

### Phase 3–5

逐步引入：

- factors
- market_regimes
- strategy_metadata
- strategy_decisions

### Phase 6

逐步引入：

- orders
- fills
- positions
- funding_cashflows
- equity_curve
- strategy_allocations

### Phase 7

逐步引入：

- ml_datasets
- labels
- model_registry
- predictions

### Phase 8

完善：

- experiments
- backtest_runs
- 数据版本追踪
- 研究结果复现

注意：本文档提前定义后续模块的数据规范，不代表这些模块已经实现。

---

## 17. Change Management

数据 Schema 的修改必须考虑历史兼容性。

修改字段或字段语义时，需要：

1. 说明修改原因。
2. 更新 Schema 版本。
3. 更新本文档。
4. 更新相关数据模型和测试。
5. 评估历史数据是否需要迁移。
6. 确保下游模块不会静默产生错误结果。

任何可能影响历史研究结果的修改，都必须保留版本记录。
