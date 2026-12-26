| scenario | strategy | median_divergence_ms | p95_divergence_ms | max_divergence_ms | max_abs_target_error_ms |
|---|---|---|---|---|---|
| baseline | Act on arrival | 0.245 | 0.331 | 0.485 | - |
| baseline | One sample at startup | 0.242 | 0.414 | 0.548 | 0.347 |
| baseline | Latest raw sample | 0.140 | 0.172 | 0.326 | 0.288 |
| baseline | Best 4 of 8 (ChronoTick) | 0.060 | 0.093 | 0.221 | 0.182 |
| delay | Act on arrival | 0.048 | 0.103 | 0.642 | - |
| delay | One sample at startup | 0.145 | 0.258 | 0.282 | 0.208 |
| delay | Latest raw sample | 0.180 | 0.222 | 0.315 | 0.263 |
| delay | Best 4 of 8 (ChronoTick) | 0.096 | 0.153 | 0.212 | 0.190 |
| jitter | Act on arrival | 25.099 | 36.162 | 39.093 | - |
| jitter | One sample at startup | 19.188 | 25.872 | 25.873 | 16.594 |
| jitter | Latest raw sample | 16.914 | 27.654 | 30.901 | 19.708 |
| jitter | Best 4 of 8 (ChronoTick) | 7.984 | 12.960 | 15.782 | 11.304 |
| loss | Act on arrival | 0.241 | 0.338 | 100.326 | - |
| loss | One sample at startup | 0.175 | 0.360 | 0.361 | 0.236 |
| loss | Latest raw sample | 0.118 | 0.153 | 0.306 | 0.314 |
| loss | Best 4 of 8 (ChronoTick) | 0.057 | 0.091 | 0.234 | 0.169 |
| burst | Act on arrival | 0.377 | 20.247 | 80.467 | - |
| burst | One sample at startup | 0.192 | 0.214 | 0.338 | 0.238 |
| burst | Latest raw sample | 0.085 | 0.132 | 0.326 | 0.317 |
| burst | Best 4 of 8 (ChronoTick) | 0.035 | 0.067 | 0.218 | 0.193 |
| stress | Act on arrival | 115.974 | 179.976 | 218.459 | - |
| stress | One sample at startup | 92.004 | 106.305 | 106.306 | 85.233 |
| stress | Latest raw sample | 78.778 | 141.911 | 160.496 | 99.792 |
| stress | Best 4 of 8 (ChronoTick) | 41.382 | 78.920 | 101.308 | 64.699 |
| asymmetric | Act on arrival | 0.055 | 0.104 | 0.262 | - |
| asymmetric | One sample at startup | 0.155 | 0.204 | 0.261 | 10.120 |
| asymmetric | Latest raw sample | 0.159 | 0.190 | 0.382 | 10.135 |
| asymmetric | Best 4 of 8 (ChronoTick) | 0.087 | 0.129 | 0.209 | 10.107 |
| drift | Act on arrival | 0.250 | 0.334 | 0.430 | - |
| drift | One sample at startup | 4.652 | 8.448 | 8.974 | 4.573 |
| drift | Latest raw sample | 0.216 | 0.352 | 0.423 | 0.342 |
| drift | Best 4 of 8 (ChronoTick) | 0.859 | 1.137 | 1.273 | 0.707 |
