# BTC Quantitative Research Platform — Architecture

> 文档版本：1.0  
> 状态：Draft  
> 项目定位：面向 BTC 市场的量化研究、因子分析、策略回测、机器学习与组合研究平台  
> 当前实施原则：先定义稳定边界与数据契约，按阶段交付；不在早期实现尚未需要的复杂基础设施。

---

## 1. 文档目的

本文档定义 BTC Quantitative Research Platform 的总体架构、模块职责、依赖方向、核心数据流和关键设计约束，为后续开发提供统一依据。

本文档重点回答：

- 平台包含哪些核心模块，各自负责什么？
- Feature、Factor、Regime、Signal、Strategy、Model 之间如何区分？
- 因子研究、因子—策略—市场状态关系研究和机器学习如何复用同一套数据与实验基础设施？
- 回测引擎如何保证交易时序、资金费用和账户记账的一致性？
- 如何避免未来增加策略、因子和模型时出现重复实现或大规模重构？

本文档描述目标架构，不代表所有模块都需要在第一阶段实现。实现顺序以 `DEVELOPMENT_ROADMAP.md` 为准。

## 2. 项目目标与非目标

### 2.1 项目目标

平台围绕 BTC，优先支持 BTCUSDT USDT-M 永续合约研究，并允许后续扩展现货及其他交易所数据。

核心能力：

1. **数据基础设施**：采集、校验、标准化、存储和版本化市场数据。
2. **特征工程**：统一计算技术指标、波动率、资金费率、持仓量等特征。
3. **因子研究**：分析因子分布、预测能力、分组收益、相关性和组合效果。
4. **市场状态研究**：识别趋势、震荡和不同波动环境，并评估状态稳定性。
5. **策略研究**：注册、配置、运行和比较多种交易策略。
6. **关系研究**：研究因子、策略与市场状态之间的条件关系及归因。
7. **机器学习研究**：构建时间序列数据集、训练和评估模型，将预测结果提供给策略层。
8. **回测与组合研究**：统一处理信号、订单、成交、交易成本、Funding、账户和多策略组合。
9. **实验可复现**：记录数据版本、代码版本、参数、模型、指标和产物。

### 2.2 非目标

项目早期不以以下能力为目标：

- 直接建设生产级实盘交易执行系统。
- 早期引入 Kafka、Redis、Kubernetes 等分布式基础设施。
- 在数据质量和回测可信度尚未建立前，优先投入复杂深度学习或强化学习。
- 将 Notebook 作为唯一业务逻辑实现位置。
- 将单次历史回测的最高收益视为策略有效性的充分证据。

实盘交易、实时风控、交易所下单可靠性和密钥管理可以作为独立后续项目，不应与研究回测内核耦合。

## 3. 架构原则

### 3.1 研究对象分层

必须区分以下概念：

| 对象 | 定义 | 示例 |
|---|---|---|
| Raw Data | 外部来源的原始观测数据 | OHLCV、Mark Price、Funding、OI |
| Feature | 对原始数据进行确定性计算得到的描述变量 | EMA、ATR、HV、OI Change |
| Factor | 用于解释或预测未来收益、风险或市场行为的研究变量 | Momentum Factor、Funding Crowding Factor |
| Regime | 对市场环境的分类或状态估计 | Uptrend、Downtrend、Range、High Volatility |
| Signal | 策略在特定时点形成的交易意图或判断 | Long、Short、Exit |
| Strategy | 将特征、因子、状态和规则映射为目标仓位的决策逻辑 | MA Trend、Funding Reversal |
| Prediction | 模型对未来变量或状态给出的估计 | 未来收益概率、预测波动率 |
| Model | 从训练数据中拟合得到的预测或分类器 | Logistic Regression、LightGBM |
| Portfolio | 管理多个策略的资金、风险预算和净敞口的组合层 | Master Portfolio |

示例：

- EMA20 是 Feature。
- 由价格动量构造的标准化 Momentum Score 可以是 Factor。
- EMA20 上穿 EMA50 是 Signal。
- 根据该信号并结合风控生成目标仓位的逻辑属于 Strategy。
- “未来 24 小时上涨概率为 0.68”属于 Prediction，不是交易指令。

不得将 Feature、Factor、Signal 和 Strategy 混为一个计算模块。

### 3.2 单向依赖

总体依赖方向：

```text
Data
  ↓
Features
  ↓
Factors / Regimes
  ↓
Research / Strategy / ML
  ↓
Backtest / Portfolio
  ↓
Analytics / Experiments / Reports
```

允许研究模块读取多个上游模块，但底层模块不得反向依赖上层研究逻辑。

具体约束：

- `data` 不依赖 `features`、`strategies` 或 `backtest`。
- `features` 不依赖具体策略。
- `factors` 可以依赖 `data` 和 `features`，不能依赖具体策略。
- `regimes` 可以依赖 `data` 和 `features`，不能依赖具体策略。
- `strategies` 可以消费 Feature、Factor、Regime 和 Prediction，但不负责训练模型或撮合成交。
- `ml` 可以消费统一 Dataset 和特征数据，不得直接操作账户或订单。
- `backtest` 负责执行与记账，不负责定义因子是否有效。
- `research` 负责跨对象分析，不应成为底层计算逻辑的存放处。
- `experiments` 为各研究流程提供追踪能力，不应包含策略决策逻辑。

### 3.3 可复现、可验证、可比较

每项正式研究应能够回答：

- 使用了哪一份数据？
- 数据和特征在当时是否已经可用？
- 使用了哪个版本的因子、状态分类器、策略或模型？
- 参数和回测假设是什么？
- 代码对应哪个 Git commit？
- 结果是否来自样本外数据？
- 报告和模型产物存放在哪里？

### 3.4 先建立可信基线，再增加复杂度

优先完成数据正确性、时序正确性、会计正确性和基准策略。新模块先定义接口，只有在研究需求出现时再实现内部复杂功能。

## 4. 总体架构

```mermaid
flowchart TD
    A[External Market Data] --> B[Data Infrastructure]
    B --> C[Feature Engine]
    C --> D[Factor Library]
    C --> E[Market Regime Engine]
    D --> F[Research & Discovery]
    E --> F
    C --> G[Strategy Research]
    D --> G
    E --> G
    H[ML Research] <--> F
    C --> H
    D --> H
    E --> H
    H --> I[Prediction Interface]
    I --> G
    G --> J[Strategy Runner]
    J --> K[Backtesting Engine]
    K --> L[Portfolio & Risk]
    L --> M[Analytics & Reports]
    F --> N[Experiment Manager]
    H --> N
    K --> N
    M --> N
```

逻辑分层：

1. **数据层**：Data Infrastructure。
2. **计算层**：Feature Engine、Factor Library、Market Regime Engine。
3. **研究层**：Research & Discovery、Strategy Research、ML Research。
4. **执行模拟层**：Strategy Runner、Backtesting Engine、Portfolio。
5. **评估与治理层**：Analytics、Experiment Manager、Reports。

`Experiment Manager` 是横向能力，服务因子研究、关系研究、机器学习、回测和组合实验。

## 5. 核心模块职责

### 5.1 Data Infrastructure — `data/`

职责：

- 对接交易所或第三方数据源。
- 下载历史数据并支持分页、断点续传和重复下载检测。
- 统一交易对、时间戳、时区、字段名称和数据频率。
- 校验缺失、重复、乱序、异常价格和跨数据源对齐。
- 保存原始数据及其来源、下载时间、校验结果和版本信息。
- 将原始数据转换为适合研究查询的标准化数据。

主要子模块：

| 子模块 | 职责 |
|---|---|
| `adapters/` | 不同数据源的适配器 |
| `downloader.py` | 下载、分页和断点续传 |
| `validator.py` | 数据质量检查 |
| `normalizer.py` | 字段、时间和频率标准化 |
| `storage.py` | Parquet / DuckDB 存储访问 |
| `catalog.py` | 数据集元信息与版本索引 |

第一阶段建议以 Binance Public Data 和 Binance Futures API 为主要来源。长期 OI 等数据应明确供应商、历史覆盖范围、粒度、授权和成本，不假设交易所接口永久提供完整历史数据。

存储建议：

- Raw：尽可能保留原始字段和原始文件。
- Processed：统一字段、时间索引和质量状态后的标准数据。
- Research：特征、因子、标签、分析结果和实验数据集。

### 5.2 Feature Engine — `features/`

职责：

- 根据标准化行情计算可复用特征。
- 管理特征名称、参数、频率、单位和计算版本。
- 支持批量历史计算和增量计算。
- 处理 warm-up 区间、缺失值和计算边界。
- 确保相同输入和配置得到确定性结果。

初期特征类别：

- Technical：SMA、EMA、RSI、ADX、Rolling High/Low。
- Returns & Momentum：简单收益、对数收益、不同周期动量。
- Volatility：ATR、Historical Volatility、Realized Volatility、波动率分位数。
- Funding：Funding Rate、Rolling Mean/Std、Z-Score、累计 Funding。
- Derivatives：OI Change、OI Z-Score、基差等（取决于数据可用性）。
- Volume：成交量变化、成交量分位数等。

Feature 只描述数据，不自动代表交易观点。特征计算必须有明确的时间可用性约束。

### 5.3 Factor Research — `factors/`

职责：

- 定义和注册因子。
- 将一个或多个 Feature 转换为有明确方向、频率和解释的研究变量。
- 提供统一的因子计算接口。
- 提供因子描述性统计、预测能力、分组收益、相关性和组合分析。
- 管理因子定义、参数和版本。

因子类别：

- Trend
- Momentum
- Volatility
- Funding
- Volume
- Derivatives

研究能力：

- 描述性统计：均值、标准差、分位数、偏度、峰度等。
- 因子与未来收益：分位数组合、Long-Short Return、胜率和风险。
- 预测能力：IC、Rank IC、IC Mean、IC Std、ICIR。
- 相关性：Pearson、Spearman、滚动相关性和聚类。
- 因子组合：方向统一、标准化、等权或其他权重方案。

BTC 单标的是时间序列研究场景，不应机械套用股票横截面 IC。必须明确 IC 的滚动窗口、未来收益周期、采样频率和统计假设，并处理重叠收益导致的自相关。

### 5.4 Market Regime Engine — `regimes/`

职责：

- 计算或识别市场状态。
- 输出带时间戳和可用时间的状态结果。
- 支持规则法和后续统计/机器学习方法。
- 分析状态持续时间、切换频率、转移关系和状态下的收益风险表现。

第一阶段优先规则法：

- 趋势方向：EMA 结构、斜率或价格相对均线位置。
- 趋势强度：ADX 等。
- 波动状态：ATR / HV 的历史分位数。
- 趋势与波动两个维度独立建模，不强制压成单一互斥分类。

后续可扩展 HMM、GMM、聚类或其他状态识别模型。Regime 输出应有版本，模型状态标签需要有稳定的解释映射。

### 5.5 Research & Discovery — `research/`

职责：

- 组织跨 Feature、Factor、Regime、Strategy 和 Model 的研究。
- 复用统一 Dataset Builder 和分析工具。
- 研究因子、策略与市场状态之间的条件关系。
- 输出可复现的研究结果，不直接产生真实订单。

建议子模块：

| 子模块 | 研究内容 |
|---|---|
| `datasets/` | 统一研究数据集构建 |
| `factor_analysis/` | 因子统计和预测能力 |
| `regime_analysis/` | 市场状态特征及状态条件分析 |
| `strategy_analysis/` | 策略在不同市场状态下的绩效分析 |
| `factor_strategy/` | 因子到策略的映射、过滤和条件组合研究 |
| `attribution/` | 收益、风险、因子和状态归因 |

典型实验：

- 某因子在不同 Regime 下的 IC 是否有差异？
- 某策略在趋势、震荡和高波动环境下的表现是否显著不同？
- 增加某因子过滤后，策略的风险调整收益是否改善？
- 因子与 Regime 组合是否提供增量信息？
- 策略改善是否来自少数极端行情或参数过拟合？

关系分析首先说明条件关联和样本外预测能力，不得仅凭相关性宣称因果关系。

### 5.6 Strategy Research — `strategies/`

职责：

- 定义策略逻辑并提供统一接口。
- 消费 Feature、Factor、Regime 和 Prediction。
- 将研究输入转化为目标仓位。
- 不直接负责账户记账、成交撮合和交易成本计算。

策略分类：

- Trend Following
- Momentum
- Mean Reversion
- Funding
- Factor Based
- Regime Based
- ML Based（策略消费模型预测时可采用此分类，也可按策略本质分类）

建议第一版强制接口：

```python
class Strategy:
    def generate_target(self, context) -> float:
        """Return desired signed exposure, e.g. -1.0, 0.0, +1.0."""
        raise NotImplementedError
```

`context` 应提供策略在当前决策时点可合法访问的数据，包括已完成的 Bar、Feature、Factor、Regime、Prediction、当前持仓和策略配置。

策略输出目标敞口，而不是直接发单。第一版可约定 `-1.0 / 0.0 / +1.0` 分别表示 1 倍空头、空仓、1 倍多头；接口应允许后续扩展为连续敞口。

### 5.7 ML Research — `ml/`

职责：

- 使用统一的数据集构建训练、验证和测试数据。
- 管理标签定义、模型实现、训练配置和模型版本。
- 训练、评估和保存模型。
- 生成可供策略消费的 Prediction。
- 提供特征重要性、SHAP 和模型诊断等分析。

建议内部结构：

```text
ml/
├── datasets/
│   ├── builder.py
│   ├── labels.py
│   ├── split.py
│   └── validation.py
├── models/
│   ├── base.py
│   ├── registry.py
│   ├── linear.py
│   ├── tree.py
│   └── clustering.py
├── training/
│   ├── trainer.py
│   ├── evaluator.py
│   └── tuning.py
├── prediction/
│   ├── predictor.py
│   └── output.py
└── analysis/
    ├── feature_importance.py
    ├── shap_analysis.py
    └── diagnostics.py
```

初期候选方法：

- 线性模型：Linear Regression、Ridge、Logistic Regression。
- 树模型：Random Forest、XGBoost 或 LightGBM。
- 聚类与状态识别：K-Means、GMM；需要时再评估 HMM。
- 超参数优化：先做有限网格或随机搜索，之后按需引入 Optuna。

ML 模块只产生预测或状态估计，不负责下单、仓位记账或直接改变账户。

建议统一预测结果契约：

```python
@dataclass
class Prediction:
    timestamp: datetime
    available_time: datetime
    model_id: str
    prediction_name: str
    value: float
    confidence: float | None
    feature_version: str
```

具体项目可按任务扩展分类概率、预期收益、预测波动率等字段。模型输出必须带有生成时间、可用时间、模型版本和特征版本。

### 5.8 Strategy Runner — `backtest/runner.py` 或独立 `runner/`

职责：

- 按配置加载多个策略。
- 在统一时间轴上向各策略提供 Context。
- 收集各策略目标仓位和风险约束。
- 将策略级目标交给组合层汇总。
- 记录每个策略的决策和贡献。

Runner 不负责定义策略内部规则，也不替代回测引擎的成交和账户会计职责。

### 5.9 Backtesting Engine — `backtest/`

职责：

- 按时间顺序推进市场事件。
- 处理策略目标、订单、成交和持仓变化。
- 统一计算手续费、滑点、Funding 和盈亏。
- 记录权益曲线、交易记录和账户状态。
- 提供可重复、可测试的模拟执行环境。

建议模块：

| 模块 | 职责 |
|---|---|
| `engine.py` | 回测时钟和事件循环 |
| `runner.py` | 策略运行协调 |
| `order_manager.py` | 目标仓位到订单的转换与订单状态 |
| `execution.py` | 成交价格、滑点和成交规则 |
| `portfolio.py` | 现金、仓位、权益和盈亏 |
| `funding.py` | Funding 结算事件 |
| `costs.py` | 手续费及成本模型 |

关键执行约束：

1. K 线收盘后才能使用该根完整 K 线计算信号。
2. 若信号在某根 K 线收盘时确认，默认在下一可成交时点执行，不得用同一根收盘价同时生成信号和成交。
3. 高周期信号与低周期执行必须通过时间戳和可用时间对齐。
4. OHLC 无法确定同一根 K 线内止盈止损的先后顺序；初期采用保守假设，并记录假设。
5. 需要更精确的成交路径时，再使用更低周期或逐笔数据。

### 5.10 Portfolio — `portfolio/`

职责：

- 管理单策略虚拟账户和 Master Portfolio。
- 分配策略资金、风险预算和敞口限制。
- 汇总多策略目标仓位。
- 计算净敞口、毛敞口、杠杆和集中度。
- 处理共享账户下的订单净额汇总。

多策略共享同一 BTC 账户时，必须先汇总目标敞口或订单，再进行统一成交和成本记账。不能让每个策略各自假设拥有完整账户资金并重复计算成交、手续费和 Funding。

建议分层：

- Strategy Portfolio：记录各策略的虚拟资金、收益和风险贡献。
- Master Portfolio：管理模拟账户总资金、策略分配和整体风险约束。

### 5.11 Analytics — `analytics/`

职责：

- 计算策略、因子和组合层面的绩效与风险指标。
- 支持策略比较、参数敏感性、样本外评估和 Walk-forward。
- 支持按 Regime、时间区间、方向和交易类型拆分分析。
- 生成可追溯的报告和图表。

常见指标：

- Return、Annualized Return、Volatility。
- Sharpe、Sortino、Calmar。
- Maximum Drawdown、Drawdown Duration。
- Win Rate、Profit Factor、Average Win/Loss。
- Turnover、Exposure、交易次数。
- VaR / CVaR。
- 费用、滑点和 Funding 对收益的贡献。

绩效指标必须注明收益频率、年化约定、无风险利率假设和资金口径。

### 5.12 Experiment Manager — `experiments/`

职责：

- 统一登记所有研究和回测实验。
- 保存配置快照、数据版本、代码版本和结果。
- 管理图表、模型文件、报告和其他产物。
- 支持实验比较和结果复现。

建议记录字段：

```text
experiment_id
experiment_type
created_at
git_commit

data_version
feature_version
factor_version
regime_version
strategy_version
model_version
label_version

parameters
start_time
end_time
training_period
validation_period
test_period

backtest_config
metrics
risk_metrics
artifact_paths
report_path
```

第一阶段使用 DuckDB + Parquet 存储实验元数据和结果即可。实验规模扩大、需要模型生命周期管理或团队协作时，再引入 MLflow 等工具。

## 6. 关键数据契约与时间语义

### 6.1 时间字段

所有时间统一使用 UTC 存储和比较。展示时再转换为本地时区。

重要数据至少区分：

| 字段 | 含义 |
|---|---|
| `event_time` | 市场事件实际发生或观测对应的时间 |
| `available_time` | 数据在现实中可被策略或研究流程使用的时间 |
| `recorded_time` | 本系统采集或记录该数据的时间 |

`event_time` 与 `available_time` 是不同概念，不能互相替代；对原子结算事件二者可以相同（例如 Funding 在 `funding_time` 结算并可用）。对于 K线，事件时间取区间开始时刻 `open_time`，完整 K线只有在 `close_time` 之后才可用。回测、因子分析和 ML Dataset Builder 必须遵循当时可用的数据，不能使用后来才发布或修订的数据。

对于 K 线，应明确时间戳表示开盘时刻还是收盘时刻，并统一定义 Bar 的区间边界。

### 6.2 Point-in-Time / As-of 查询

所有用于历史决策的特征、因子、Regime 和预测结果，必须能够按决策时点进行 as-of 查询。

基本规则：

```text
某决策时点 t 可使用的数据：
available_time <= t
```

如果数据源提供修订数据，应保留版本或采集快照，避免历史回测直接读取最新修订值而产生前视偏差。

### 6.3 数据频率和索引

每份数据集必须声明：

- symbol / instrument。
- venue / source。
- market type（spot、linear perpetual 等）。
- frequency。
- timestamp convention。
- timezone。
- price type（Last、Mark、Index 等）。
- quote / base currency。
- 单位和字段定义。

不同价格类型不可不加区分地混用。策略信号价格、成交参考价格、账户估值价格和 Funding 结算价格应按用途明确指定。

### 6.4 标签与未来收益

ML 和因子研究中的标签必须声明：

- 标签定义和版本。
- 预测起点。
- 预测区间。
- 采样频率。
- 是否重叠。
- 标签可用时间。
- 缺失和异常处理规则。

例如，每小时生成一次未来 24 小时收益标签，会产生大量重叠样本。评估和数据切分必须考虑样本依赖，不能把随机打乱后的普通训练/测试划分直接用于时间序列。

### 6.5 防止数据泄漏

必须防范：

- 使用尚未收盘的 K 线。
- 使用未来才公布的 Funding、OI 或其他数据。
- 归一化、缺失值填充或特征筛选在全样本上拟合后再切分。
- 训练标签区间与验证/测试区间重叠。
- 参数优化反复查看测试集。
- 使用未来 Regime 标签解释历史决策。
- 模型训练或推理时使用了回测决策时点尚不可用的特征。

推荐使用时间顺序切分、Walk-forward；对于标签区间重叠的监督学习任务，采用 Purged Split 和 Embargo 等方法。

## 7. 回测会计与交易成本约定

### 7.1 目标仓位

策略输出有符号目标敞口：

- `+1.0`：目标为权益 1 倍的多头名义敞口。
- `-1.0`：目标为权益 1 倍的空头名义敞口。
- `0.0`：空仓。

实际仓位由 Portfolio 根据权益、风险限制和合约规则换算。后续可支持连续仓位、波动率目标和风险预算。

### 7.2 手续费和滑点

- 手续费按实际成交名义金额和费率计算。
- 第一阶段可以统一采用 Taker 费率，后续再区分 Maker / Taker。
- 滑点先采用可配置固定 bps，后续再考虑波动率、成交量、点差和市场冲击。
- 若滑点已经体现在成交价中，不得再次从权益中重复扣减。

### 7.3 Funding

USDT 线性永续合约的 Funding Cashflow 应基于结算时点的持仓、Mark Price 和 Funding Rate 计算。常用符号约定：

```text
funding_cashflow = - signed_position_qty * mark_price * funding_rate
```

其中多头数量为正、空头数量为负。正 Funding 时多头支付、空头收取；负 Funding 时相反。

必须：

- 按真实 `fundingTime` 触发结算，不用固定 K 线间隔替代。
- 区分已结算 Funding 与当时可获得的预测 Funding。
- 明确结算时点持仓和成交事件的先后顺序。
- 使用适当的 Mark Price，而不是无条件使用 K 线收盘价。

### 7.4 权益

权益计算必须统一口径，至少包含初始资金、已实现盈亏、未实现盈亏、Funding 现金流和手续费。资金流、成交价和滑点的处理不得重复计入或遗漏。

真实强平模拟需要维持保证金档位、Mark Price、强平费用等规则。没有实现这些规则时，报告必须明确回测不模拟真实交易所强平机制，不能用简单固定跌幅冒充真实强平。

## 8. 多因子与因子—策略—Regime 研究设计

研究层应支持以下分析矩阵：

1. Factor × Future Return：因子预测能力。
2. Factor × Regime：因子在不同市场状态下的有效性。
3. Strategy × Regime：策略在不同市场状态下的表现。
4. Factor × Strategy：因子过滤或增强策略的增量效果。
5. Factor × Strategy × Regime：不同市场状态下，因子对策略表现的条件贡献。
6. Model × Regime：模型预测能力是否随市场状态变化。

建议所有对照实验保留简单基线：

- Buy & Hold。
- 原始策略。
- 单因子增强策略。
- 多因子增强策略。
- Regime 过滤策略。
- 多因子 + Regime 策略。

评价重点不只是收益提升，还包括风险调整后收益、最大回撤、交易成本、换手、样本外稳定性和复杂度增加是否值得。

因子组合需要明确：

- 因子方向统一方法。
- 标准化方法及其拟合区间。
- 权重计算方法。
- 再平衡频率。
- 缺失值和异常值处理。
- 权重是否仅使用当时可用数据。

## 9. 机器学习与策略集成

### 9.1 训练与推理分离

训练流程：

```text
Point-in-Time Dataset
    ↓
Time-based Split
    ↓
Training / Validation
    ↓
Model Evaluation
    ↓
Model Artifact + Metadata
```

历史回测推理流程：

```text
At decision time t
    ↓
Load model version available at t
    ↓
Build features available at t
    ↓
Generate Prediction
    ↓
Strategy consumes Prediction
    ↓
Target Position
```

不能在整个历史区间上训练一个模型，再将其预测结果回填到训练区间并当作真实可交易预测。回测应模拟模型在历史时点的训练、更新和可用过程，或者明确将研究范围限制为严格样本外预测区间。

### 9.2 模型输出与策略决策分离

模型输出预测值、概率或状态估计。策略负责：

- 解释模型输出。
- 与规则、因子和 Regime 组合。
- 进行信号过滤。
- 生成目标仓位。
- 应用策略级风险约束。

Backtesting Engine 负责将目标仓位转换为成交和账户变化。

### 9.3 模型失效保护

策略消费模型预测时，至少要处理：

- 预测缺失或过期。
- 模型版本不可用。
- 特征版本不匹配。
- 输入数据质量异常。
- 预测值超出合理范围。
- 模型推理失败。

默认安全行为应由策略配置明确规定，例如保持空仓、保持上一有效目标仓位或退回规则基线；不得静默地产生未经定义的仓位。

## 10. 项目目录建议

```text
btc-quant-research/
├── configs/
│   ├── data/
│   ├── features/
│   ├── factors/
│   ├── regimes/
│   ├── strategies/
│   ├── ml/
│   ├── backtest/
│   └── portfolio/
├── data/
│   ├── raw/
│   ├── processed/
│   └── research/
├── src/
│   └── btc_quant/
│       ├── data/
│       │   ├── adapters/
│       │   ├── downloader.py
│       │   ├── validator.py
│       │   ├── normalizer.py
│       │   └── storage.py
│       ├── features/
│       ├── factors/
│       │   ├── base.py
│       │   ├── registry.py
│       │   ├── trend/
│       │   ├── momentum/
│       │   ├── volatility/
│       │   ├── funding/
│       │   ├── volume/
│       │   ├── derivatives/
│       │   ├── analysis/
│       │   └── combination/
│       ├── regimes/
│       ├── research/
│       │   ├── datasets/
│       │   ├── factor_analysis/
│       │   ├── regime_analysis/
│       │   ├── strategy_analysis/
│       │   ├── factor_strategy/
│       │   └── attribution/
│       ├── strategies/
│       │   ├── base.py
│       │   ├── registry.py
│       │   ├── trend/
│       │   ├── momentum/
│       │   ├── mean_reversion/
│       │   ├── funding/
│       │   └── factor_based/
│       ├── ml/
│       │   ├── datasets/
│       │   ├── models/
│       │   ├── training/
│       │   ├── prediction/
│       │   └── analysis/
│       ├── backtest/
│       ├── portfolio/
│       ├── analytics/
│       ├── experiments/
│       └── cli.py
├── notebooks/
│   ├── factors/
│   ├── regimes/
│   ├── strategies/
│   ├── factor_strategy/
│   └── ml/
├── tests/
│   ├── data/
│   ├── features/
│   ├── factors/
│   ├── regimes/
│   ├── research/
│   ├── strategies/
│   ├── ml/
│   ├── backtest/
│   └── portfolio/
├── reports/
├── scripts/
├── ARCHITECTURE.md
├── DATA_DICTIONARY.md
├── DEVELOPMENT_ROADMAP.md
├── pyproject.toml
├── Dockerfile
├── README.md
└── .gitignore
```

这是逻辑目录建议。初期可以只创建正在开发的目录，不必一次性生成所有空目录。

## 11. 技术选型

| 领域 | 建议技术 | 说明 |
|---|---|---|
| 语言 | Python | 研究与工程主语言 |
| 数据处理 | Pandas、NumPy | 第一阶段默认选择 |
| 存储 | Parquet、DuckDB | 适合本地研究，运维成本低 |
| 回测研究 | 自研轻量事件驱动引擎、VectorBT | 分别承担执行语义与向量化研究 |
| 性能优化 | Numba | 有明确瓶颈后再使用 |
| 统计与 ML | SciPy、Statsmodels、Scikit-learn | 统计检验和基础模型 |
| 梯度提升树 | LightGBM / XGBoost | ML 阶段按需选择 |
| 参数优化 | Optuna | 参数搜索规模扩大后引入 |
| 可视化 | Plotly | 交互式研究图表 |
| 绩效报告 | QuantStats（按适用性验证） | 辅助绩效报告，不替代自定义指标校验 |
| 测试 | Pytest | 单元、集成和回测约束测试 |
| 环境管理 | uv | 依赖和项目环境管理 |
| 自动化 | GitHub Actions | 测试与质量检查 |
| 实验管理 | DuckDB + Parquet；后续可评估 MLflow | 避免过早引入服务 |

原则：每个依赖都应有明确使用场景。不要仅因为未来可能需要就提前部署复杂基础设施。

## 12. 测试与质量保障

### 12.1 数据测试

- 时间戳单调性、重复和缺失检查。
- OHLC 合法性与成交量非负检查。
- 数据频率和时区一致性。
- 不同数据源的时间对齐。
- Funding 事件时间和结算数据完整性。
- 数据版本和校验摘要稳定性。

### 12.2 Feature / Factor 测试

- 与已知样例或独立实现进行数值核对。
- warm-up 和边界行为。
- 缺失值、异常值行为。
- 参数变化是否符合预期。
- 历史时点计算不得读取未来数据。

### 12.3 Backtest 测试

- 信号延迟和成交时点。
- 多空方向和反手逻辑。
- 手续费、滑点和 Funding 现金流符号。
- 持仓数量、名义价值和权益变化。
- 同一时间多个策略的订单净额处理。
- 相同数据和配置重复运行结果一致。
- 事件顺序和边界时点处理。

### 12.4 ML / Research 测试

- 时间序列切分顺序正确。
- 标签区间与训练、验证、测试区间无不允许的重叠。
- 预处理只在训练数据上拟合。
- 特征在预测时点真实可用。
- 模型产物与元数据可追溯。
- 样本外评估不被参数搜索过程污染。

## 13. CLI 与运行入口

建议统一通过 CLI 组织常见工作流。命令名称可在实现阶段调整，概念上包括：

```bash
# 数据
btc-quant data download
btc-quant data validate
btc-quant data prepare

# 特征与因子
btc-quant features calculate
btc-quant factors calculate
btc-quant research factor-analysis

# 市场状态与关系研究
btc-quant regimes classify
btc-quant research regime-analysis
btc-quant research factor-strategy

# 策略与回测
btc-quant backtest run
btc-quant backtest compare
btc-quant backtest walk-forward

# 机器学习
btc-quant ml dataset build
btc-quant ml train
btc-quant ml evaluate

# 实验和报告
btc-quant experiments list
btc-quant experiments compare
btc-quant report generate
```

CLI 应调用 `src/btc_quant` 中的业务模块，不应在命令入口重复实现研究逻辑。

## 14. 关键架构决策记录（ADR 摘要）

| 决策 | 当前选择 | 原因 / 后续条件 |
|---|---|---|
| 项目定位 | Quantitative Research Platform | 覆盖因子、策略、状态、ML 和组合研究 |
| 数据存储 | Parquet + DuckDB | 适合本地研究，运维成本低 |
| 回测方式 | 自研轻量事件驱动 + 向量化研究 | 兼顾 Funding、执行时序和参数研究 |
| 策略输出 | 目标敞口 | 解耦策略决策与成交执行 |
| 因子与策略 | 独立模块 | 复用因子，支持多策略 |
| Regime | 独立模块 | 状态可被因子研究、策略和 ML 共同使用 |
| 跨模块关系研究 | 独立 `research/` | 避免分析逻辑散落在各业务模块 |
| ML | 独立 `ml/` | 训练、预测与交易执行解耦 |
| 实验管理 | 统一 Experiment Manager | 保证研究可追溯 |
| 分布式基础设施 | 暂不引入 | 单机研究阶段没有必要 |

架构变更应记录：背景、问题、备选方案、决策、影响范围和迁移方式。

## 15. 当前阶段实施边界

虽然目标架构预留了完整扩展能力，第一阶段只要求交付：

1. 数据下载、校验、标准化和存储。
2. 基础 Feature Engine。
3. 一个统一策略接口。
4. 最小可用回测引擎。
5. 手续费、滑点和 Funding 处理。
6. 基准策略与基础绩效分析。
7. 最小实验记录：配置、数据版本、Git commit 和核心指标。
8. 核心模块的单元测试和端到端回测测试。

第一阶段暂不要求实现：

- 完整 Factor Registry 和全部因子类别。
- 完整的因子—策略—Regime 关系研究框架。
- 复杂 ML 训练平台。
- 多策略动态资金分配。
- MLflow、Optuna 等完整工具链。
- 实盘交易执行系统。

但第一阶段的数据模型和模块边界不能阻碍这些能力后续接入。

---

## 附录 A：核心模块依赖速查

| 模块 | 可依赖 | 不应依赖 |
|---|---|---|
| `data` | 外部数据源、存储抽象 | 策略、回测、ML |
| `features` | `data` | 具体策略、组合 |
| `factors` | `data`、`features` | 具体策略、订单执行 |
| `regimes` | `data`、`features` | 具体策略、订单执行 |
| `research` | Dataset、Features、Factors、Regimes、Strategy 结果、ML 结果 | 直接下单 |
| `strategies` | Feature、Factor、Regime、Prediction、Context | 模型训练、成交记账 |
| `ml` | Dataset、Feature、Factor、Regime | 账户和订单执行 |
| `backtest` | Strategy 输出、市场数据、执行配置 | 因子有效性判断 |
| `portfolio` | 策略目标、账户状态、风险配置 | 模型训练 |
| `analytics` | 回测、因子、模型和组合结果 | 修改历史成交 |
| `experiments` | 各模块的配置、指标和产物接口 | 业务决策逻辑 |

## 附录 B：架构验收问题

每次增加一个新因子、策略或模型时，检查：

- 是否能通过已有 Registry 或明确接口注册？
- 是否复用已有数据和 Dataset Builder？
- 是否声明频率、单位、时间语义和版本？
- 是否能在历史决策时点进行 Point-in-Time 查询？
- 是否有对应单元测试？
- 是否能通过 Experiment Manager 追踪？
- 是否能在样本外或 Walk-forward 流程中评估？
- 是否避免把研究逻辑、预测逻辑和交易执行逻辑耦合？

如果新增功能必须复制一套数据下载、回测、成本或实验追踪流程，应先检查是否违反了本架构的模块边界。
