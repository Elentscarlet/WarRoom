## 当前阶段：生产
只返回含 `allocations`、`relief_payment`、`reserve_reason` 的 JSON：
{"allocations":{"R1":{"arm":2,"inf":2}},"relief_payment":{},"reserve_reason":""}

- **分配 (`allocations`)**：按 `sites` 非争夺工厂填正整数兵种数，单厂合计 ≤ 剩余产能；省去 0 与空厂，不产填 `{}`。舰艇仅在 `naval_sites` 港口厂造；优先靠前线或首都的安全厂，避开偏远厂（铁路断后难前运）。敌保有 `bmr` 时，高价 `arm`/`ftr` 优先放首都或有防空掩护的安全厂，勿裸放无防空前线厂遭轰炸销毁在建单位。
- **满产优先、勿囤资源**：每轮开局经济阶段都会先领取 `expected_income` 再进入下轮竞价，**只要工厂有产能空位，应尽量把 `oil`/`iron`/`osr` 全部转化为兵力（或必要 `osr` 减压），一般无需刻意囤积任何资源**（仅在产能已满、剩余零头不够凑单位，或下轮 `expected_income.oil` 极低且急需抢先手时才留结余）。
- **配比与减压**：有油铁优先集中造 `arm`（2/12 绿面主力）与必要 `ftr`；`art` 按需少量造 1~2 门锁优势或防空，勿过度堆炮；余 `osr` 造 `inf` 扛线；留意 `command_tokens` 余量。`stress` 逼近 `pressure_limit` 时优先用 `osr` 减压，非临近瘫痪/停产勿烧 `oil`/`iron`。
- **费用与结余**：按 `unit_costs` 仅花 `stockpile`（不预支收入）；`relief_payment` 总量须为 `relief_cost` 整倍数且 ≤ `max_relief`，`can_spend_oil` 为 `false` 禁耗油。有结余须用一句中文写明 `reserve_reason`，用完填 `""`。
