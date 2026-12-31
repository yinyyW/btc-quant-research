# Development Roadmap

## 1. 项目目标

本项目是一个面向 BTCUSDT USDT-M 永续合约市场的量化研究平台。

项目以量化研究为核心，逐步建立从数据采集、特征工程、因子研究、市场状态识别、策略研究、回测分析，到多策略组合和机器学习的完整研究流程。

项目不仅关注策略收益，还关注：

- 数据质量和数据可追溯性。
- 因子有效性及其稳定性。
- 不同市场状态下的策略表现。
- 多策略之间的相关性和组合效果。
- 回测结果的真实性和可复现性。
- 研究过程中的数据泄漏和未来函数问题。

当前阶段以历史数据研究和回测为主，不涉及实盘自动交易。

---

## 2. 整体开发阶段

| 阶段    | 名称               | 核心目标                             |
| ------- | ------------------ | ------------------------------------ |
| Phase 0 | 项目基础设施       | 建立项目工程基础                     |
| Phase 1 | 数据基础设施       | 完成历史数据采集、存储和校验         |
| Phase 2 | 特征工程           | 建立统一的 Feature Engine            |
| Phase 3 | 因子研究           | 实现因子计算、评估和分析             |
| Phase 4 | 市场状态识别       | 建立 Market Regime Engine            |
| Phase 5 | 策略研究           | 建立策略定义、信号生成和策略评估体系 |
| Phase 6 | 回测与组合管理     | 建立事件驱动回测和多策略组合分析     |
| Phase 7 | 机器学习研究       | 建立 ML Dataset、训练和预测流程      |
| Phase 8 | 实验管理与研究报告 | 实现完整的研究可复现性               |

阶段之间存在依赖关系，但允许在基础模块稳定后并行开展部分研究工作。

---

## 3. Phase 0：项目基础设施

### 目标

建立规范、可测试、可扩展的 Python 项目基础。

### 核心任务

- 初始化 Python 项目及依赖管理。
- 建立统一项目目录结构。
- 配置 CLI 命令入口。
- 配置日志和异常处理。
- 配置代码格式化、静态检查和测试工具。
- 建立统一配置管理机制。
- 建立基础 CI 流程。
- 编写 README 和项目设计文档。

### 交付物

- 可安装的 Python Package。
- 可运行的 CLI。
- 基础日志和配置模块。
- Pytest 测试框架。
- Ruff 代码检查和格式化。
- GitHub Actions 基础工作流。
- 项目文档。

### 验收标准

- 可以通过 `uv sync` 安装项目。
- 可以通过 `uv run btc-quant --help` 查看 CLI。
- 测试和代码检查可以正常运行。
- 项目可以在干净环境中安装和启动。

---

## 4. Phase 1：数据基础设施

### 目标

建立稳定、可重复执行的数据采集、存储、查询和校验体系。

### 数据范围

第一阶段聚焦 Binance BTCUSDT USDT-M 永续合约：

- OHLCV Klines。
- Mark Price Klines。
- Index Price Klines。
- Funding Rate。

### 核心任务

**数据采集**

- 支持指定交易对、数据类型和时间范围。
- 支持历史数据分页下载。
- 支持增量下载。
- 支持断点续传和失败重试。
- 支持限流处理。
- 支持重复数据识别。

**数据存储**

- 建立 Raw 和 Processed 两层数据结构。
- 使用 Parquet 存储历史数据。
- 使用 DuckDB 提供数据查询能力。
- 建立 Dataset Metadata。
- 支持数据版本和 Schema 版本管理。

**数据校验**

- 检查缺失数据和重复数据。
- 检查时间连续性。
- 检查 OHLC 合法性。
- 检查价格和成交量异常。
- 检查 Funding 数据完整性。
- 输出数据质量报告。

**数据查询**

- 提供统一的数据查询接口。
- 支持按交易对、数据集、频率和时间范围查询。
- 业务模块不直接依赖 Binance 原始数据格式。

### 交付物

- Data Downloader。
- Data Storage。
- Data Validator。
- Dataset Metadata Manager。
- Data Query Interface。
- 数据管理 CLI。
- 数据字典和数据质量报告。

### 验收标准

- 可以完整下载指定时间范围的数据。
- 重复执行下载不会产生重复数据或破坏已有数据。
- 支持增量下载和断点续传。
- 可以通过 DuckDB 查询历史数据。
- 可以识别常见数据质量问题。
- 数据时间统一使用 UTC。
- 明确区分 `event_time`、`available_time` 和 `recorded_time`。
- 测试不依赖真实 Binance API。

---

## 5. Phase 2：特征工程（Feature Engineering）

### 目标

建立统一的 Feature Engine，为因子研究、策略研究和机器学习提供标准化输入。

### 核心任务

**基础特征**

- 收益率：Return、Log Return。
- 均线：SMA、EMA。
- 波动率：Historical Volatility。
- 动量：Momentum、ROC。
- 趋势：ADX。
- 价格区间：Rolling High、Rolling Low。
- 成交量：Volume Change、Volume MA。
- 波动区间：ATR、ATR Percentage。

**衍生品特征**

- Funding Rate。
- Funding Rate Rolling Mean。
- Funding Rate Z-Score。
- Open Interest Change（在对应数据源接入后）。
- Basis 和 Basis Change。

**Feature Engine**

- 统一特征计算接口。
- 支持特征参数配置。
- 支持批量计算。
- 支持滚动窗口计算。
- 支持特征缓存。
- 支持特征版本管理。
- 支持特征结果持久化。

### 交付物

- Feature Registry。
- Feature Calculator。
- Feature Pipeline。
- Feature Storage。
- 特征配置文件。
- 特征计算测试。

### 验收标准

- 特征计算结果正确。
- 不同模块可以复用相同特征。
- 特征参数和版本可追溯。
- 正确处理窗口预热期。
- 不使用决策时点之后才可获得的数据。
- 可以基于历史数据重复生成相同结果。

---

## 6. Phase 3：因子研究（Factor Research）

### 目标

建立系统化的量化因子研究体系，分析不同市场信息对未来收益的解释能力和预测能力。

### 核心任务

**因子分类**

- Trend Factors。
- Momentum Factors。
- Volatility Factors。
- Volume Factors。
- Funding Factors。
- Derivatives Factors。

**因子评估**

- 因子分布分析。
- 因子收益关系分析。
- IC 和 Rank IC。
- 因子分组收益。
- 多空收益。
- 因子稳定性分析。
- 不同时间区间的表现分析。

**因子关系分析**

- 因子相关性。
- 因子冗余分析。
- 因子组合。
- 因子有效性随市场环境变化的研究。

**研究工具**

- 因子计算接口。
- 因子评估接口。
- 因子分析报告。
- 因子版本管理。

### 交付物

- Factor Registry。
- Factor Engine。
- Factor Evaluator。
- Factor Analyzer。
- 因子研究 Notebook。
- 因子分析报告。

### 验收标准

- 因子定义和计算逻辑可追溯。
- 因子评估结果可以重复生成。
- 支持不同时间窗口和参数。
- 明确因子方向和未来收益定义。
- 处理重叠收益、自相关和样本非独立问题。
- 不将单一 BTC 时间序列直接当作传统股票横截面因子研究。

---

## 7. Phase 4：市场状态识别（Market Regime）

### 目标

建立市场状态识别体系，研究不同市场环境下的价格行为、因子表现和策略适用性。

### 核心任务

**趋势状态识别**

- Uptrend。
- Downtrend。
- Range。
- Unknown。

**波动率状态识别**

- Low Volatility。
- Normal Volatility。
- High Volatility。
- Extreme Volatility。

**可扩展市场维度**

- Liquidity State。
- Volume State。
- Funding State。
- Derivatives State。

**Regime Engine**

- 支持规则型市场状态识别。
- 支持不同识别方法。
- 支持状态持续时间分析。
- 支持市场状态转换分析。
- 支持历史状态可视化。

**研究分析**

- 不同市场状态下的因子表现。
- 不同市场状态下的收益和波动。
- 不同市场状态下的策略表现。
- 市场状态与因子有效性的关系。

### 交付物

- Regime Engine。
- Regime Registry。
- Regime Analyzer。
- 市场状态历史数据。
- 市场状态分析报告。

### 验收标准

- 趋势和波动率状态独立定义。
- 状态识别逻辑可配置、可追溯。
- 历史状态不使用未来数据。
- 可以分析市场状态转换。
- 可以按市场状态分析因子和策略表现。

---

## 8. Phase 5：策略研究（Strategy Research）

### 目标

建立统一策略研究框架，将 Feature、Factor 和 Market Regime 组合成可执行的交易决策。

### 核心任务

**策略定义**

- 策略元数据管理。
- 策略参数管理。
- 策略版本管理。
- 策略依赖的 Feature、Factor 和 Regime 管理。

**策略信号**

- Long。
- Short。
- Flat。
- Target Exposure。

**策略研究**

- 趋势策略。
- 均值回归策略。
- 动量策略。
- Funding 策略。
- 波动率策略。
- 多因子组合策略。
- Regime-aware 策略。

**策略分析**

- 信号分布。
- 信号持续时间。
- 多空信号表现。
- 不同市场状态下的策略表现。
- 参数敏感性。
- 策略稳定性。

### 交付物

- Strategy Interface。
- Strategy Registry。
- Strategy Runner。
- Signal Generator。
- 策略配置文件。
- 策略研究报告。

### 验收标准

- 策略定义与回测执行解耦。
- 策略可以独立运行和测试。
- 策略参数和版本可追溯。
- 策略信号具有明确的生成时间和可用时间。
- 策略不直接处理撮合、手续费和 Funding 账户结算。
- 支持多种策略共用同一套研究基础设施。

---

## 9. Phase 6：回测与组合管理（Backtesting & Portfolio）

### 目标

建立可信的回测引擎和多策略组合管理体系，模拟永续合约交易过程。

### 核心任务

**回测引擎**

- 支持历史数据驱动。
- 支持订单生成和撮合。
- 支持市价单和限价单的基础模拟。
- 支持手续费。
- 支持滑点。
- 支持仓位管理。
- 支持逐笔交易记录。
- 支持资金费率结算。
- 支持账户权益计算。

**永续合约会计**

- Position Accounting。
- Realized PnL。
- Unrealized PnL。
- Trading Fees。
- Funding Cashflows。
- Equity Curve。
- Leverage。
- Gross Exposure。
- Net Exposure。

**组合管理**

- 支持多个策略同时运行。
- 支持策略资金权重。
- 支持策略风险预算。
- 支持策略最大敞口。
- 支持组合级风险约束。
- 支持同一交易对的订单净额汇总。

**绩效分析**

- Total Return。
- Annualized Return。
- Sharpe Ratio。
- Sortino Ratio。
- Maximum Drawdown。
- Calmar Ratio。
- Win Rate。
- Profit Factor。
- Turnover。
- Exposure。
- Funding PnL。
- Fee Impact。

**风险分析**

- 不同策略之间的相关性。
- 策略收益贡献。
- 策略回撤贡献。
- 组合风险敞口。
- 杠杆变化。
- 极端行情表现。

### 交付物

- Event-driven Backtesting Engine。
- Order Manager。
- Execution Simulator。
- Position Manager。
- Accounting Engine。
- Portfolio Manager。
- Performance Analyzer。
- 回测报告。

### 验收标准

- 回测过程具有明确的事件和执行时间语义。
- 信号生成与实际成交时间分离。
- 不允许使用尚未收盘的 K 线最终值。
- 正确处理手续费、滑点和 Funding。
- 账户权益可以通过现金流和持仓重新核算。
- 同一标的多个策略的订单和仓位可以正确净额处理。
- 相同数据、配置和代码版本可以复现回测结果。

---

## 10. Phase 7：机器学习研究（ML Research）

### 目标

建立完整的机器学习研究流程，将传统因子研究与机器学习预测结合。

### 核心任务

**Dataset Builder**

- Feature Dataset。
- Factor Dataset。
- Regime Dataset。
- Label Dataset。
- 数据集版本管理。

**Label Engineering**

- Future Return。
- Direction Label。
- Volatility Label。
- Triple Barrier Label。

**模型训练**

- Linear Regression。
- Logistic Regression。
- Random Forest。
- XGBoost / LightGBM。
- 其他适合时序研究的模型。

**模型评估**

- 分类指标。
- 回归指标。
- 预测稳定性。
- 不同市场状态下的预测效果。
- 预测结果与交易收益的关系。

**模型管理**

- Model Registry。
- Model Version。
- Training Configuration。
- Model Artifacts。
- Prediction Storage。

**模型接入策略**

- ML Signal。
- Regime Classification。
- Return Prediction。
- Volatility Prediction。
- ML-assisted Strategy。

### 交付物

- Dataset Builder。
- Label Generator。
- Model Trainer。
- Model Evaluator。
- Model Registry。
- Prediction Pipeline。
- ML 研究报告。

### 验收标准

- 使用时间序列切分，而非随机打乱数据。
- 训练集、验证集和测试集严格隔离。
- 支持 Purging 和 Embargo。
- 预处理参数只能使用训练集拟合。
- Label 的可用时间符合真实时间语义。
- 模型预测结果可以追溯到模型、特征和数据版本。
- 预测结果不能回填到历史决策时点造成未来数据泄漏。

---

## 11. Phase 8：实验管理与研究报告（Experiment Management）

### 目标

建立统一研究实验管理体系，使因子、策略、回测和机器学习实验具有完整的可追溯性和可复现性。

### 核心任务

**实验管理**

- Experiment Registry。
- 实验配置快照。
- 数据版本记录。
- Git Commit 记录。
- 参数记录。
- 实验状态管理。
- 实验结果存储。

**实验对比**

- 不同因子版本对比。
- 不同策略版本对比。
- 不同参数组合对比。
- 不同市场状态下的结果对比。
- 不同模型版本对比。
- 多策略组合对比。

**报告管理**

- 自动生成研究报告。
- 自动生成回测报告。
- 图表和指标持久化。
- 实验结果归档。
- 支持历史实验检索。

### 交付物

- Experiment Manager。
- Experiment Registry。
- Experiment Comparison。
- Report Generator。
- 实验归档目录。

### 验收标准

- 每个实验都有唯一标识。
- 实验记录包含数据版本、代码版本和配置快照。
- 可以比较不同实验结果。
- 可以根据实验记录重新运行研究。
- 报告和结果可以长期保存和检索。

---

## 12. 跨阶段工程要求

以下要求不是某个阶段的独立功能，而是贯穿整个项目。

### 12.1 数据与时间语义

- 所有时间统一使用 UTC。
- 区分 `event_time`、`available_time` 和 `recorded_time`。
- 所有研究和回测流程遵守 Point-in-Time 原则。
- 不允许使用决策时点之后才可获得的数据。
- 数据集和计算结果必须具备版本信息。

### 12.2 可复现性

- 关键计算结果必须可以重复生成。
- 记录数据版本和 Schema 版本。
- 记录代码 Git Commit。
- 记录参数和配置快照。
- 重要实验结果必须持久化。

### 12.3 测试

- 核心模块具备单元测试。
- 模块之间具备集成测试。
- 关键数据流程具备端到端测试。
- 测试使用 Mock 或固定测试数据。
- 不依赖外部服务才能完成常规测试。

### 12.4 工程质量

- 模块职责清晰。
- 统一异常处理和日志规范。
- 统一配置管理。
- 核心业务逻辑与 CLI 解耦。
- 避免不必要的基础设施复杂度。
- 保持项目可以在本地环境独立运行。

---

## 13. 当前开发优先级

建议按照以下顺序推进：

| 优先级 | 工作内容               | 原因                     |
| ------ | ---------------------- | ------------------------ |
| P0     | Phase 0 项目基础设施   | 保证项目可开发、可测试   |
| P0     | Phase 1 数据基础设施   | 所有研究模块的基础       |
| P1     | Phase 2 特征工程       | 统一研究输入             |
| P1     | Phase 3 因子研究       | 建立量化研究能力         |
| P1     | Phase 4 市场状态识别   | 支持条件化研究           |
| P2     | Phase 5 策略研究       | 将研究结果转化为交易逻辑 |
| P2     | Phase 6 回测与组合管理 | 验证策略和组合效果       |
| P3     | Phase 7 机器学习研究   | 扩展预测和策略研究能力   |
| P3     | Phase 8 实验管理       | 完善研究可复现性         |

### 当前里程碑

**Milestone 1：完成数据基础设施**

当前首先完成 Phase 0 和 Phase 1。

阶段完成后，项目应该能够：

1. 下载 BTCUSDT 历史 K 线和 Funding 数据。
2. 将数据保存为标准化 Parquet 文件。
3. 通过 DuckDB 查询历史数据。
4. 执行数据完整性和质量检查。
5. 通过 CLI 管理数据。
6. 记录数据集元信息和版本。
7. 使用自动化测试验证完整数据流程。

完成 Milestone 1 后，再进入 Feature Engineering。

---

## 14. 非目标与暂缓事项

为了避免项目过早复杂化，以下内容暂不作为早期开发目标：

- 实盘自动交易和真实资金管理。
- 高频交易和低延迟撮合。
- 多交易所统一交易执行。
- 分布式数据采集系统。
- Kafka、Redis、Kubernetes 等复杂基础设施。
- 复杂的实时流处理架构。
- 过早引入复杂的模型训练平台。

后续只有在明确的研究需求出现时，再逐步引入相关能力。

---

## 15. Roadmap 维护原则

本路线图是项目的阶段规划，不代表所有功能已经实现。

每个阶段开始前，应明确：

- 阶段目标。
- 核心业务功能。
- 数据 Schema。
- CLI 接口。
- 单元测试和集成测试。
- 阶段验收标准。

每个阶段结束后，应更新：

- 已完成的功能。
- 当前模块和接口状态。
- 测试结果。
- 已知问题。
- 下一阶段依赖。

如需调整开发范围，应优先保证数据正确性、时间语义、可复现性和模块边界，不应为了提前交付而牺牲核心研究基础设施的质量。
