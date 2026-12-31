# 13 Factor DSL 滚动算子性能优化

本文记录 Task 2：针对已确认的 `ts_rank`、`ts_slope`、`ts_rsquare`、`ts_resi` 滚动算子瓶颈，完成 profiling、候选方案比较、实现、语义回归和不同面板形状下的对照验证。优化只改变计算实现，不改变表达式语义、NaN 规则、并列排名、窗口边界或分组排序。

## 1. 问题与 profiling

基线来自 `report/benchmarks/2026-12-31-full/`（full 模式，200 日 × 30 资产 = 6,000 行、window=20、5 次重复）：

| 表达式 | 优化前中位延迟 | 说明 |
| --- | ---: | --- |
| `ts_rank(20)` | 246.19 ms | 为同面板 `ts_mean(20)` 的 56.1 倍 |
| `ts_slope(20)` | 35.85 ms | 同类逐窗口 Python 回调 |
| `ts_rsquare(20)` | 109.54 ms（矩阵基线） | 与 `ts_slope` 共用 Python 回调模式 |
| `ts_resi(20)` | 51.78 ms（矩阵基线） | 同上 |

使用 `cProfile` 对基线 6,000 行 `ts_rank(20)` 调用剖析（`run_dsl_benchmark.py` 中保留优化前实现作为同机对照）：

- 总调用 702 ms（cProfile 下；无 profiler 时中位约 230 ms）；
- `pandas.core.window.rolling.Rolling.apply` 及其 `_apply_series`/`homogeneous_func`/`calc` 占主要时间；
- 30 个 ticker 分组各自执行一次 Python 级 rolling apply，每个窗口内 `pd.Series(values).rank(pct=True).iloc[-1]` 重新创建 Series；
- `ts_slope`/`ts_rsquare`/`ts_resi` 的 `_rolling_slope` 等函数同样每个窗口触发一次 Python 调用。

根因：现有实现在每个滚动窗口上做 Python 级回调，复杂度为 O(N×W) 次解释执行，常数开销远高于 NumPy/pandas C 向量化窗口统计；`ts_rank` 还在每个窗口构造 pandas Series 排序。

## 2. 候选方案比较

在 6,000 行、200 日 × 30 资产、window=20、seed=31 上比较（数值一致性以原逐窗口实现为参考）：

| 方案 | 时间复杂度 | 额外内存 | 正常数据耗时 | 正常数值一致性 | 病态数据稳定性 | 结论 |
| --- | --- | --- | ---: | --- | --- | --- |
| A. 原逐窗口 pandas rolling.apply | O(N×W) Python 回调 | O(N) | `ts_rank` 约 229 ms；`ts_slope` 33 ms；`ts_resi` 52 ms；`ts_rsquare` 110 ms | 参考 | 参考 | 基线 |
| B. 累积和滚动统计量（O(n) cumsum） | O(N) | 约 5×N float 临时数组 | `ts_slope` 1.97 ms；`ts_rsquare` 2.31 ms；`ts_resi` 5.05 ms | allclose (rtol=1e-10, atol=1e-12) | **不稳定**：值域加 1e12 偏移后最大绝对误差 `ts_slope` 3.34e-3、`ts_resi` 3.13e-2、`ts_rsquare` 5.07e-1；inf 会污染累积和后续窗口 | 不采用（数值语义不可靠） |
| C. 分块 `sliding_window_view` 原生向量化（采用） | O(N×W) NumPy 向量运算 | 受控 O(chunk×W)，`chunk=min(4096, 16000//W)`；单批约 ≤16k 元素/数组 | `ts_rank` 2.88 ms；`ts_slope` 2.45 ms；`ts_resi` 2.61 ms；`ts_rsquare` 3.16 ms | **全部形状 max abs diff ≤ 8.88e-16**，NaN mask 完全一致，并列排名完全一致 | 逐窗口独立计算，NaN/inf 不会跨窗口污染；大偏移下保留先减窗口均值的稳定性 | 采用 |

复杂度与内存说明：

- 方案 C 时间上仍是 O(N×W) 次 NumPy 向量比较/乘加，但常数从 Python 解释执行降为 C 级数组运算；对常见因子窗口（≤252）实测比基线快 3.6×–160.7×。
- 方案 C 不分配 N×W 的完整矩阵，`sliding_window_view` 是零拷贝视图，再按 `chunk` 分块处理；临时数组峰值受 `chunk × window` 限制。与基线相比，`ts_rank` 峰值 traced memory 全部下降；大窗口（w=252）回归算子因向量化临时数组峰值从约 0.462 MB 升至约 0.543 MB（+0.08 MB），仍为亚 MB 级，且所有形状下均为有界常量级临时内存。
- 语义保持：仍先按 `(ticker, date)` 排序，同一 ticker 内窗口包含当前行及前 W-1 行；前 W-1 行或窗口含 NaN 时输出 NaN；`ts_rank` 使用平均并列排名的百分比排名 `/(W)`；`ts_slope`/`ts_rsquare`/`ts_resi` 保持原公式和窗口 x 轴 0..W-1；结果回填原索引顺序。

## 3. 代码变更

- `quant-method/alphacrafter/alphax/factor_dsl.py`
  - 新增 `_ordered_group_bounds`、`_rolling_chunk_size`、`_rolling_rank_array`、`_rolling_regression_array`；
  - `_time_series_values` 将 `ts_rank`、`ts_slope`、`ts_rsquare`、`ts_resi` 路由到向量化实现；
  - 删除不再使用的逐窗口 Python 回调函数和旧分支；其余 `ts_mean/ts_std/ts_sum/ts_min/ts_max/ts_quantile/ts_delta/ts_zscore/ts_corr` 计算路径不变。
- `quant-method/alphacrafter/run_dsl_benchmark.py`
  - 固定版本 `dsl-rolling-benchmark-v1` 的独立对照脚本，保留优化前参考实现、当前实现和 O(n) 累积和候选，可在同机复测不同资产数/时间长度/窗口、峰值内存和数值一致性。
- `quant-method/alphacrafter/tests/test_factor_dsl_rolling.py`
  - 5 项语义回归：乱序面板/非单调索引、多 ticker、NaN 边界、并列排名、常数窗口、inf、窗口大于分组长度、窗口错误输入；并包含 120×20 面板上 `ts_rank` 向量化路径的延迟防回归检查。
- 产物：
  - `report/benchmarks/2026-12-31-task2-dsl/performance-benchmark/`（现有 Benchmark `performance` 套件 full 模式复测）
  - `report/benchmarks/2026-12-31-task2-dsl/matrix/`（多形状矩阵与候选方案对照）

## 4. 对照验证结果

### 4.1 现有 Benchmark 同协议复测

协议：`run_benchmark.py --mode full --suite performance`，200 日 × 30 资产、window=20、5 次重复、同一 seed 和固定数据结构；改动前为 `2026-12-31-full`。

| 指标 | 优化前中位数 (ms) | 优化后中位数 (ms) | 加速比 |
| --- | ---: | ---: | ---: |
| `ts_rank(20)` | 246.19 | 3.23 | **76.3×** |
| `ts_slope(20)` | 35.85 | 5.02 | **7.1×** |
| `ts_mean(20)`（未优化基线参考） | 4.39 | 3.76 | 1.2×（测量波动） |
| `ts_rank` / `ts_mean` 中位延迟比 | 56.1× | **0.86×** | — |

优化后 `performance` 套件 47 行、0 失败，全部表达式输出断言通过；结果见 `report/benchmarks/2026-12-31-task2-dsl/performance-benchmark/summary.md`。

### 4.2 多形状矩阵（3 次重复，O(N×W) 向量化 vs 原实现）

完整 24 行见 `report/benchmarks/2026-12-31-task2-dsl/matrix/summary.md`；关键结果：

| 形状（日×资产, W, 行数） | 算子 | 旧中位 ms | 新中位 ms | 加速 | 旧峰值 MB | 新峰值 MB | max abs diff |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 60×10, W5, 600 | ts_rank | 25.56 | 1.34 | 19.1× | 0.111 | 0.067 | 0.00 |
| 60×10, W5, 600 | ts_slope | 5.24 | 1.44 | 3.6× | 0.099 | 0.067 | 2.22e-16 |
| 60×10, W5, 600 | ts_rsquare | 10.78 | 1.38 | 7.8× | 0.099 | 0.067 | 5.55e-16 |
| 200×30, W20, 6000 | ts_rank | 229.31 | 2.88 | 79.8× | 0.641 | 0.470 | 0.00 |
| 200×30, W20, 6000 | ts_slope | 32.68 | 2.45 | 13.4× | 0.641 | 0.470 | 4.16e-17 |
| 200×30, W20, 6000 | ts_resi | 51.78 | 2.61 | 19.8× | 0.641 | 0.470 | 4.44e-16 |
| 200×30, W20, 6000 | ts_rsquare | 109.54 | 3.16 | 34.6× | 0.641 | 0.470 | 6.66e-16 |
| 120×100, W20, 12000 | ts_rank | 521.08 | 4.70 | 111.0× | 1.336 | 0.930 | 0.00 |
| 1000×10, W20, 10000 | ts_rank | 481.81 | 3.00 | 160.7× | 1.049 | 0.805 | 0.00 |
| 300×20, W120, 6000 | ts_rank | 168.07 | 3.25 | 51.7× | 0.623 | 0.468 | 0.00 |
| 400×10, W252, 4000 | ts_rank | 77.62 | 2.49 | 31.2× | 0.465 | 0.358 | 0.00 |
| 400×10, W252, 4000 | ts_slope | 10.76 | 2.23 | 4.8× | 0.462 | 0.543 | 1.74e-18 |
| 400×10, W252, 4000 | ts_rsquare | 34.92 | 2.59 | 13.5× | 0.462 | 0.545 | 5.55e-16 |

全矩阵语义检查：**allclose(rtol=1e-10, atol=1e-12) 全部通过，NaN mask 全部一致，最大绝对差异 8.88e-16**（仅浮点舍入差异）。

## 5. 技术权衡

- 选择逐窗口向量化而非 O(n) 累积和，是因为累积和在常规数据上 allclose 但遇到大常数偏移会产生明显消去误差，且 inf 会污染后续窗口；对量化特征（价格、成交量等可能有大基线）风险不可接受。
- 保留 O(N×W) 计算量意味着极大窗口（接近 252）下相对收益较小（本矩阵 4.8×–31×），但实现简单、语义一致性最强；分块使内存不随 N×W 全量增长。
- 峰值内存并非所有场景都低于原实现：大窗口回归算子因显式向量化临时数组略增约 0.08 MB；仍远低于面板数据本身和亚 MB 级，已在矩阵中如实报告。
- 未修改 `ts_mean/ts_std/ts_sum/ts_min/ts_max/ts_quantile/ts_delta/ts_zscore/ts_corr`，避免扩大语义风险；后续若有需要，可按同一验证流程优化。
