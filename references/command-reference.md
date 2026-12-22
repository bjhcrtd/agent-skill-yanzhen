# yanzhen 命令参考（v1.0.0）

本文件是施工图：全部参数、字段、错误码、缺口类别、回执模板。脚本在 `../scripts/yanzhen.py`，只用标准库。
本文出现的文件与参数以技能目录为基准；脚本的绝对路径同样可用，cwd 任意。

## 1. 子命令与参数

| 子命令 | 作用 | 写什么 |
| --- | --- | --- |
| `receipt` | 回执模式一条命令完成：校验 → 取证 → 裁决 → 输出回执 | **什么都不写**（不建目录、不写临时文件） |
| `freeze` | 台账模式立约：校验 + 冻结 + 写创世记录 | 状态目录内 contract / ledger / state |
| `prove` | 台账模式取证：执行机器条目、处理判读与用户提交、追加记录 | 状态目录内 ledger / state |
| `judge` | 台账模式裁决：完整性校验 + 六态裁决 + 回执 | 状态目录内 receipt.md |
| `revise` | 台账模式修订：归档旧契约、升版本、记一条 revise 记录 | 状态目录内归档 / contract / ledger / state |
| `--selftest` | 自检（11 组断言，纯内存 + 系统临时目录） | 无 |
| `--fixtures` | 跑全部夹具（可跟夹具名） | 无（临时工作区跑完即删） |

公共参数：

| 参数 | 适用 | 语义 |
| --- | --- | --- |
| `--workdir` | 全部 | 工作区根，默认当前目录。条目 cwd、产物路径、判读产物、默认状态目录都相对它解析。目录不存在 → exit 2 |
| `--state-dir` | freeze / prove / judge / revise | 状态目录，默认工作区下 .yanzhen。相对路径按工作区解析，绝对路径原样用。receipt 不接受它 |
| `--contract` | receipt / freeze / revise | 必填；`-` 表示从 stdin 读 UTF-8 JSON；读不到 → exit 2 |
| `--evidence` | prove | 可选；省略 = 只跑机器条目 |
| `--only` | prove | 可重复；只处理这些条目，其他条目不动；id 不在契约里 → exit 2 |
| `--show-items` | receipt | 先输出人类可读条目表，空行后再输出回执 |
| `--version` | 全部 | 输出 yanzhen 1.0.0 |

## 2. 契约（schema 必须等于 yanzhen.contract/1）

```json
{
  "schema": "yanzhen.contract/1",
  "source": {"kind": "user-message", "ref": "可选来源标注", "text": "逐字来源文本"},
  "items": [{"id": "D1", "statement": "一句可判定的陈述", "quote": "来源引文", "class": "machine"}]
}
```

顶层：

| 字段 | 类型 | 必填 | 规则 |
| --- | --- | --- | --- |
| schema | string | 是 | 必须等于 yanzhen.contract/1 |
| 来源对象 kind | 枚举 | 是 | user-message / user-file / task-ticket |
| 来源对象 ref | string | 否 | 只做留痕，不解析 |
| 来源对象 text | string | 是 | 逐字来源文本；quote 必须在其规范化结果里连续出现 |
| items | array | 是 | 建议 3–8 条；0 条拒收；>12 只给提示；<3 只给提示 |
| version / digest / frozen_at | — | 否 | 脚本写入，输入里带着会被覆盖或忽略 |

条目公共字段：id（`^[A-Za-z0-9][A-Za-z0-9_.-]{0,15}$`，唯一）、statement（1–300 字符）、quote（来源引文，逐字）、class（machine / attested / user）。

机器验证专有：

| 字段 | 必填 | 默认 | 规则 |
| --- | --- | --- | --- |
| command | 是 | — | argv 数组，长度 ≥1，元素非空字符串；只有 ${PYTHON} 一个占位符 |
| cwd | 否 | . | 相对工作区；禁绝对路径、禁 .. 越界 |
| timeout | 否 | 60 | 秒，1–300 |
| expect.exit_code | 否 | 0 | 期望退出码，允许非 0（负向检查） |
| expect.stdout_has | 否 | [] | 全部必须命中；字面量子串，re: 前缀为正则；比对走匹配视图（CRLF 归一为 LF、去末尾换行） |
| expect.stdout_absent | 否 | [] | 任一命中即观测未达成；同样走匹配视图 |
| expect.artifacts | 否 | [] | 必须存在的产物（相对工作区），存在则记尺寸与 sha256 |

**观测门槛**：stdout_has / stdout_absent / artifacts 三者至少一项非空，否则拒收（只声明退出码不算证据）。

**匹配视图**：`stdout_has` / `stdout_absent` 比对前先把 `\r\n` 与孤立 `\r` 归一成 `\n`，再去掉末尾换行（`rstrip('\n')`）。Windows 子进程 stdout 是 CRLF，所以 `re:CHARS=\d+$`、`re:CHARS=\d+\Z`、`re:^CHARS=\d+`、`re:CHARS=\d+\s*$` 与字面量都能命中。视图只用于匹配：台账里的 `stdout_head`、`stdout_bytes`、`stdout_sha256` 仍取原始字节。代价是 CR 在视图里看不到——针对 CR 本身的断言（如 `re:\r`）不会命中，要查回车请改用可见字面量或 artifacts 观测。

判读验证专有：artifact（产物路径，相对工作区）、evidence_quote（产物里的逐字引文，不是来源引文）、judgement（判什么，≤200 字符）。

用户确认专有：judgement（要用户确认什么，≤200 字符）；user_confirm 只在回执模式可写（台账模式写它会被拒收，改用 prove --evidence）。

跨类别可选：blocked（外部阻塞原因，只在回执模式可写）。**同一次调用每个条目只产出一条记录**：取证已产出结果（达成或被拒）时 blocked 被忽略并给提示；取证没产出结果时才记外部阻塞——已经拿到的失败证据不会被外部阻塞标记盖掉。由此可知 blocked **只对本次没产出取证结果的条目生效**：`machine` 条目一定会产出记录（accepted 或 rejected），给它写 blocked 必被忽略并得到 `W-BLOCK-IGNORED`；`--only` 没选中的条目直接跳过，对它写 blocked 同样不生效。

未知字段：忽略 + stderr 提示，不阻断。

## 3. 证据文件（prove --evidence）

```json
{
  "schema": "yanzhen.evidence/1",
  "attest": ["D4"],
  "user": [{"id": "R4", "said": "用户确认原话，逐字"}],
  "block": [{"id": "A2", "reason": "外部状态本环境读不到"}]
}
```

- schema 必须等于 yanzhen.evidence/1；出现未知顶层键直接拒收。
- attest：条目 id 列表，必须是 attested 条目；引文与产物已在契约里冻结，这里只提交"我主张该引文此刻仍在产物里"。
- user：id 必须是 user 条目，said 必须是非空逐字原话（模型不得代写）。
- block：reason 必填；任意类别条目。
- 三个数组都可缺省；契约里没有的 id、类别不匹配、reason 为空都会让 prove 以 exit 2 拒绝整份文件，一条都不追加。

## 4. 台账与完整性

一行一条 JSON、只追加、序号从 1 连续递增。字段：seq、kind（genesis / proof / block / revise）、at（UTC，只留痕不进回执）、contract_version、item（genesis 与 revise 为 null）、digest（该条目的内容摘要）、status（accepted / rejected / blocked）、category、detail、observation、evidence、items_added / items_removed / items_changed（仅 revise）、prev_hash、hash。

- observation（机器条目）：argv、cwd、exit_code、expect_exit_code、timeout_seconds、duration_ms、stdout_bytes / stdout_sha256 / stdout_head、stderr_*、artifacts 数组（path、exists、bytes、sha256）。输出截断存前 2000 字符，但模式匹配在完整输出上做。
- evidence（判读）：artifact、sha256、bytes、evidence_quote、judgement、line；evidence（用户确认）：said；block：reason。

哈希算法（定死）：

```
canonical(obj) = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
hash      = sha256(canonical(本条去掉 hash 字段))
prev_hash = 上一条的 hash（第 1 条为 64 个 0）
digest    = sha256(canonical(条目去掉 digest 字段))
```

完整性校验 7 条（judge 与 prove 都跑，逐条产出问题并点名行号）：每行必须是带必需字段的 JSON 对象；seq 等于行号（查删行与插行）；prev_hash 等于上一行 hash（查插入与删除）；hash 等于按内容重算的值（查改字段）；第 1 行必须是 genesis；尾锚 state 的 ledger_seq / ledger_head 与最后一行一致（查末尾截断或追加）；state、契约、末条记录的契约版本一致。

诚实边界：这套机制防手改、误改、漏写、错序，**不防**持有脚本且愿意重算整条链的人；要更强的保证得把末条 hash 锚到外部系统（本技能不做、不联网）。另外：没有声明产物的机器条目不会因为工作区变化而失效。

## 5. 错误码（exit 2）与提示码（stderr）

校验类：E-CONTRACT-READ、E-CONTRACT-JSON、E-CONTRACT-SCHEMA、E-SOURCE-TEXT、E-NO-ITEMS、E-ITEM-FIELDS、E-ID-FORM、E-ID-DUP、E-CLASS、E-QUOTE-NOT-IN-SOURCE、E-NO-MACHINE、E-MACHINE-NO-COMMAND、E-MACHINE-NO-OBSERVATION、E-CMD-PLACEHOLDER、E-TIMEOUT-RANGE、E-PATH-ABSOLUTE、E-PATH-ESCAPE、E-PATTERN-REGEX、E-ATTESTED-FIELDS、E-USER-FIELDS。

调用与状态类：E-ARGS、E-ALREADY-FROZEN、E-NOT-FROZEN、E-STATE-CORRUPT、E-UNKNOWN-ITEM、E-EVIDENCE-JSON。

E-STATE-CORRUPT 覆盖「状态文件读不到 / 不是合法 JSON / 是合法 JSON 但结构类型损坏」：contract.json 顶层不是对象、items 不是数组、items 为空、条目不是对象或缺非空字符串 id 或 class 不在 machine / attested / user 里；state.json 顶层不是对象、schema 不是 yanzhen.state/1、ledger_seq 不是整数、ledger_head 不是字符串、contract_version 不是整数；以及状态目录缺 ledger.jsonl / state.json。**类型合法但取值不对**（ledger_seq 数错、ledger_head 对不上、contract_version 不一致）照旧走「台账完整性校验失败」exit 1；ledger.jsonl 混入 `[]`、`"abc"`、或台账为空同样仍是 exit 1。判据只有一条：修法是「改一个值」的归完整性失败，修法是「重新立约或从备份恢复」的归 exit 2。

退出码 2 的输出块形态（写到 stdout，且不含"通过"二字）：

```
输入错误（INPUT-ERROR），未产生回执。
契约校验失败：2 项
- [E-MACHINE-NO-OBSERVATION] 条目 K3：machine 条目只声明了期望退出码；至少还要一项非退出码观测
- [E-QUOTE-NOT-IN-SOURCE] 条目 K1：来源引文不是来源文本的连续子串。引文片段："输出要能被脚本直接消费"
```

提示码（只进 stderr、不阻断、不进回执）：W-MANY-ITEMS（>12 条）、W-FEW-ITEMS（<3 条）、W-UNKNOWN-FIELD、W-VAGUE-WORDING（空泛措辞候选）、W-UNSOURCED-NUMBER（陈述里的数字在来源引文里找不到候选）、W-TRIVIAL-COMMAND（平凡命令候选）、W-PYTHON-FALLBACK、W-BLOCK-IGNORED、W-ARTIFACT（产物无法按文本解析或过大，已按拒收处理）。

## 6. 缺口类别（11 类，编码 / 中文名 / 补证方向 / 桶）

| 编码 | 中文名 | 固定补证方向 | 桶 |
| --- | --- | --- | --- |
| no-evidence | 无证据 | 重跑取证：该条尚无证据记录，先执行取证再裁决 | 待补证 |
| artifact-changed | 产物已变更致证据失效 | 重新取证：产物哈希与取证时不一致，重跑该条取证并复核产物 | 待补证 |
| item-revised | 条目已修订致证据失效 | 重新取证：条目已修订，旧证据作废；按现行条目重跑取证 | 待补证 |
| exit-code-mismatch | 命令退出码不符预期 | 重跑该条检查命令，使其退出码符合声明 | 阻塞 |
| command-timeout | 命令超时 | 延长该条 timeout 或让命令更快结束，重跑；确认命令不会等待交互输入 | 阻塞 |
| command-unavailable | 命令不可执行 | 检查 command 首元素可执行文件与 cwd 是否存在，再重跑 | 阻塞 |
| observation-unmet | 观测未达成 | 重跑并确认声明的产物已生成、且 stdout 命中声明的模式 | 阻塞 |
| quote-not-found | 引文无法定位 | 核对产物当前文本并提交逐字引文（忽略空白差异），或修订该条 | 阻塞 |
| awaiting-user | 待用户确认 | 取得用户对该项的原话表态，并按模式交回证据 | 待确认 |
| external-blocked | 外部阻塞 | 外部状态本技能读不到，请由用户确认，或改由可读回执替代 | 外部阻塞 |
| ledger-integrity | 台账完整性失败 | 台账被改动或损坏；从备份恢复台账，或按现行契约重新立约（旧台账归档保留） | 阻塞（清单第 1 条） |

缺口清单排序：台账完整性 → 阻塞 → 待补证 → 待确认 → 外部阻塞；同桶内先按上表类别顺序、再按条目顺序。

## 7. 状态判定（自上而下，首个命中即定）

| # | 条件 | 状态 | 缺口类别 |
| --- | --- | --- | --- |
| 0 | 台账完整性校验失败（全局） | 未裁决 | ledger-integrity |
| 1 | 契约里存的摘要与重算摘要不一致（契约文件被手改） | 失效 | item-revised |
| 2 | 该条目没有任何记录 | 用户条目→待确认；其他→未验证 | awaiting-user / no-evidence |
| 3 | 最新记录的摘要与现行条目摘要不一致（条目已修订） | 失效 | item-revised |
| 4 | 最新记录是 block | 外部阻塞 | external-blocked |
| 5 | 最新记录 status 为 rejected | 被拒 | 记录里的类别 |
| 6 | 记录时存在的产物现在缺失或哈希不符 | 失效 | artifact-changed |
| 7 | 判读记录的引文现在定位不到 | 被拒 | quote-not-found |
| 8 | 否则 | 达成 | — |

六种状态在回执里的写法：达成 / 未验证 / 失效 / 被拒 / 待确认 / 外部阻塞；类别列写机器验证 / 判读验证 / 用户确认。

## 8. 回执模板

```
模式：{mode_label}｜结论：{verdict_line}
（空行）
计数：条目 {n} ｜ 机器验证 {a} ｜ 判读验证 {b} ｜ 用户确认 {c} ｜ 未验证 {d} ｜ 失效 {e} ｜ 被拒 {f} ｜ 待确认 {g} ｜ 外部阻塞 {h}
（空行）
| id | 陈述 | 类别 | 状态 | 证据摘要 |
| --- | --- | --- | --- | --- |
| … |
（空行）
缺口清单（阻塞 → 待补证 → 待确认 → 外部阻塞）：   ← 仅未通过时出现
1. {id} ｜ {中文类别名} ｜ {固定补证方向}（详情：{detail}）
（空行）
警示：其中 {n} 条为判读验证、非机器验证（{id, id}）。   ← 通过且判读数 > 0
说明：其中 {n} 条由用户确认（{ids}）；外部状态未由本技能核实（本技能不联网）。   ← 通过且用户确认数 > 0
说明：本回执涉及外部状态，本技能未联网、未核实外部事实。   ← 未通过且契约含用户确认条目
（空行）
页脚：工具 yanzhen 1.0.0 ｜ 契约版本 {v} ｜ 模式 {mode_label} ｜ {footer_note}
```

- 通过时结论行写"通过（N/N 条达成）"；未通过写"未通过（剩余 m 项未达成：阻塞 x、待补证 y、待确认 z、外部阻塞 w）。不得宣称完成。"（只列非零桶）。
- 台账完整性失败时：结论行写"未通过（台账完整性校验失败）。不得宣称完成。"，计数全 0 并追加一行"计数不可用：台账完整性校验未通过"，逐条表状态列统一写"未裁决"。
- 页脚：回执模式带"轻量回执：未留档、未防篡改；需留档或跨回合复核请走台账模式"，台账模式只保留"本回执只声明出具时刻的状态，不保证发现所有缺陷"。
- 未通过的回执会把契约与证据里的三个短语折叠（各插一个间隔点）：已完成、可以交付、全部通过。这是措辞门禁，不改字面来源。
- 表格单元里的竖线转义、换行折成空格；证据摘要整条 ≤120 字符，摘要里的片段类 ≤30 字符，条目表的方式列 ≤80 字符。

示例一（台账模式，未通过，展示缺口排序）：

```
模式：台账｜结论：未通过（剩余 2 项未达成：阻塞 1、待补证 1）。不得宣称完成。

计数：条目 4 ｜ 机器验证 1 ｜ 判读验证 1 ｜ 用户确认 0 ｜ 未验证 0 ｜ 失效 1 ｜ 被拒 1 ｜ 待确认 0 ｜ 外部阻塞 0

| id | 陈述 | 类别 | 状态 | 证据摘要 |
| --- | --- | --- | --- | --- |
| D1 | 各区域 Q4 合计与明细表重算一致 | 机器验证 | 失效 | 产物已变更：reports/q4.md #3f9a1c02 → #b71e55da |
| D2 | 开头摘要不超过 120 字 | 机器验证 | 被拒 | exit 2（期望 0） |
| D3 | 结论段每个数字都能在正文表格找到 | 机器验证 | 达成 | exit 0；stdout 命中 "UNTRACED=0" |
| D4 | 结论对最高区域的表述与表格一致 | 判读验证 | 达成 | 引文 @第 27 行：华东区 Q4 合计 1,280 万元… |

缺口清单（阻塞 → 待补证 → 待确认 → 外部阻塞）：
1. D2 ｜ 命令退出码不符预期 ｜ 重跑该条检查命令，使其退出码符合声明（详情：exit 2，期望 0）
2. D1 ｜ 产物已变更致证据失效 ｜ 重新取证：产物哈希与取证时不一致，重跑该条取证并复核产物（详情：产物 reports/q4.md 哈希已变）

页脚：工具 yanzhen 1.0.0 ｜ 契约版本 v1 ｜ 模式 台账 ｜ 本回执只声明出具时刻的状态，不保证发现所有缺陷
```

示例二（回执模式，通过，判读警示 + 轻量页脚）：

```
模式：回执（轻量）｜结论：通过（4/4 条达成）

计数：条目 4 ｜ 机器验证 3 ｜ 判读验证 1 ｜ 用户确认 0 ｜ 未验证 0 ｜ 失效 0 ｜ 被拒 0 ｜ 待确认 0 ｜ 外部阻塞 0

| id | 陈述 | 类别 | 状态 | 证据摘要 |
| --- | --- | --- | --- | --- |
| D1 | 各区域 Q4 合计与明细表重算一致 | 机器验证 | 达成 | exit 0；stdout 命中 "ALL_MATCH 4/4"；产物 reports/q4.md #3f9a1c02 1893 B |
| D2 | 开头摘要不超过 120 字 | 机器验证 | 达成 | exit 0；stdout 命中 "CHARS=112" |
| D3 | 结论段每个数字都能在正文表格找到 | 机器验证 | 达成 | exit 0；stdout 命中 "UNTRACED=0" |
| D4 | 结论对最高区域的表述与表格一致 | 判读验证 | 达成 | 引文 @第 27 行：华东区 Q4 合计 1,280 万元… |

警示：其中 1 条为判读验证、非机器验证（D4）。

页脚：工具 yanzhen 1.0.0 ｜ 契约版本 未冻结（回执模式） ｜ 模式 回执（轻量） ｜ 轻量回执：未留档、未防篡改；需留档或跨回合复核请走台账模式；本回执只声明出具时刻的状态，不保证发现所有缺陷
```

## 9. 依赖与运行时

- 解释器：Python ≥ 3.8（托管 3.13 实测）。只用标准库：argparse、json、hashlib、subprocess、pathlib、os、sys、re、unicodedata、zipfile、xml.etree.ElementTree、tempfile、shutil、io、datetime、time、contextlib。
- 零第三方依赖，因此**不建** requirements.txt；不存在"要么装包才能跑"这一步，复制目录即可用。
- 不联网（无 socket / urllib 调用）、不依赖 git、不依赖 hook、不读环境变量做配置、不需要凭证。
- 子进程：bytes 捕获 + UTF-8 解码（errors=replace），`shell=False`，stdin 接空设备，超时后由 subprocess 回收子进程；输出截断只影响存储不影响判定。
- 平台：Windows 与 POSIX 均可；路径全用 pathlib 组合；stdout 与写入文件统一 LF。
- 注意：子进程 stdout 在 Windows 上是 CRLF。匹配按「匹配视图」判（CRLF 归一为 LF、去末尾换行），所以 `re:` 里的 `$` / `\Z` 也能命中；存储的 `stdout_head` / `stdout_bytes` / `stdout_sha256` 仍取原始字节，回执摘要与哈希不受影响。
