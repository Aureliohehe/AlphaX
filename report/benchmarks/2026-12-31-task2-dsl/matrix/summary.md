# DSL Rolling Operator Benchmark

- Version: `dsl-rolling-benchmark-v1`, seed=31, repeats=3
- Semantic parity (rtol=1e-10, atol=1e-12): **True**; all NaN masks equal: **True**; max abs diff: 8.882e-16

| Shape | Op | Rows | Window | Old median ms | New median ms | Speedup | Old peak MB | New peak MB | max abs diff |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| small_60x10_w5 | ts_rank | 600 | 5 | 25.56 | 1.34 | 19.1× | 0.111 | 0.067 | 0.000e+00 |
| small_60x10_w5 | ts_slope | 600 | 5 | 5.24 | 1.44 | 3.6× | 0.099 | 0.067 | 2.220e-16 |
| small_60x10_w5 | ts_resi | 600 | 5 | 7.22 | 1.33 | 5.4× | 0.099 | 0.067 | 6.106e-16 |
| small_60x10_w5 | ts_rsquare | 600 | 5 | 10.78 | 1.38 | 7.8× | 0.099 | 0.067 | 5.551e-16 |
| base_200x30_w20 | ts_rank | 6000 | 20 | 229.31 | 2.88 | 79.8× | 0.641 | 0.470 | 0.000e+00 |
| base_200x30_w20 | ts_slope | 6000 | 20 | 32.68 | 2.45 | 13.4× | 0.641 | 0.470 | 4.163e-17 |
| base_200x30_w20 | ts_resi | 6000 | 20 | 51.78 | 2.61 | 19.8× | 0.641 | 0.470 | 4.441e-16 |
| base_200x30_w20 | ts_rsquare | 6000 | 20 | 109.54 | 3.16 | 34.6× | 0.641 | 0.470 | 6.661e-16 |
| wide_120x100_w20 | ts_rank | 12000 | 20 | 521.08 | 4.70 | 111.0× | 1.336 | 0.930 | 0.000e+00 |
| wide_120x100_w20 | ts_slope | 12000 | 20 | 72.99 | 4.56 | 16.0× | 1.336 | 0.930 | 4.163e-17 |
| wide_120x100_w20 | ts_resi | 12000 | 20 | 117.64 | 4.38 | 26.8× | 1.336 | 0.930 | 8.882e-16 |
| wide_120x100_w20 | ts_rsquare | 12000 | 20 | 182.45 | 4.93 | 37.0× | 1.336 | 0.930 | 7.772e-16 |
| long_1000x10_w20 | ts_rank | 10000 | 20 | 481.81 | 3.00 | 160.7× | 1.049 | 0.805 | 0.000e+00 |
| long_1000x10_w20 | ts_slope | 10000 | 20 | 54.07 | 2.68 | 20.1× | 1.046 | 0.805 | 4.163e-17 |
| long_1000x10_w20 | ts_resi | 10000 | 20 | 90.01 | 2.87 | 31.4× | 1.046 | 0.805 | 4.441e-16 |
| long_1000x10_w20 | ts_rsquare | 10000 | 20 | 155.68 | 2.93 | 53.1× | 1.046 | 0.805 | 6.661e-16 |
| window_300x20_w120 | ts_rank | 6000 | 120 | 168.07 | 3.25 | 51.7× | 0.623 | 0.468 | 0.000e+00 |
| window_300x20_w120 | ts_slope | 6000 | 120 | 23.43 | 2.77 | 8.5× | 0.621 | 0.544 | 4.337e-18 |
| window_300x20_w120 | ts_resi | 6000 | 120 | 37.61 | 4.86 | 7.7× | 0.621 | 0.545 | 4.441e-16 |
| window_300x20_w120 | ts_rsquare | 6000 | 120 | 60.94 | 3.27 | 18.6× | 0.621 | 0.546 | 4.441e-16 |
| window_400x10_w252 | ts_rank | 4000 | 252 | 77.62 | 2.49 | 31.2× | 0.465 | 0.358 | 0.000e+00 |
| window_400x10_w252 | ts_slope | 4000 | 252 | 10.76 | 2.23 | 4.8× | 0.462 | 0.543 | 1.735e-18 |
| window_400x10_w252 | ts_resi | 4000 | 252 | 17.12 | 2.24 | 7.7× | 0.462 | 0.543 | 4.441e-16 |
| window_400x10_w252 | ts_rsquare | 4000 | 252 | 34.92 | 2.59 | 13.5× | 0.462 | 0.545 | 5.551e-16 |

## Rolling-statistics linear candidate (O(n) cumulative sums)

| Shape | Op | Linear median ms | Linear peak MB | Normal allclose | Offset 1e12 max abs diff |
| --- | --- | ---: | ---: | ---: | ---: |
| base_200x30_w20 | ts_slope | 1.97 | 0.493 | True | 3.337e-03 |
| base_200x30_w20 | ts_resi | 5.05 | 0.495 | True | 3.125e-02 |
| base_200x30_w20 | ts_rsquare | 2.31 | 0.497 | True | 5.068e-01 |

Peak memory is `tracemalloc` peak traced allocation for one call after warm-up; timing excludes GC and memory tracing and reports repeated samples in `summary.json`.
