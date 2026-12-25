## 当前阶段：生产
只返回含 `allocations`、`relief_payment`、`reserve_reason` 的 JSON：
{"allocations":{"R1":{"art":2,"inf":1}},"relief_payment":{},"reserve_reason":"留油下轮竞价"}

- **分配 (`allocations`)**：按 `sites` 非争夺工厂填正整数兵种数，单厂合计 ≤ 剩余产能；省去 0 与空厂，不产填 `{}`。舰艇仅在 `naval_sites` 港口厂造；优先靠前线或首都的安全厂，避开偏远厂（铁路断后难前运）。
- **配比与减压**：有油铁优先集中造 `arm`（2/12 绿面主力）与必要 `ftr`；`art` 按需少量造 1~2 门锁优势或防空，勿过度堆炮；缺油用 `osr` 造 `inf` 扛线；留意 `command_tokens` 余量。`stress` 逼近 `pressure_limit` 时优先用 `osr` 减压，非临近瘫痪/停产勿烧 `oil`/`iron`。
- **费用与结余**：按 `unit_costs` 仅花 `stockpile`（不预支收入）；`relief_payment` 总量须为 `relief_cost` 整倍数且 ≤ `max_relief`，`can_spend_oil` 为 `false` 禁耗油。库存可跨轮保留，有结余须用一句中文写明 `reserve_reason`，用完填 `""`。
