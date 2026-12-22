---
name: yanzhen
description: "Pre-delivery verification gate (proof of done). Trigger before an agent claims a deliverable is done or \"tests passed\"; when the user asks \"is it really done?\", \"did it actually run?\" or \"prove it before delivery\"; or when the user states explicit acceptance conditions like \"these numbers must reconcile\". Turns user words into acceptance items, runs machine-checkable ones by script, and issues a pass/not-passed receipt plus a gap list; completion must not be claimed while evidence is missing. Covers documents, data tables, research briefs, design output and automations, not only code. Lightweight by default: one call, no files; a ledger only for archiving, handoff, irreversible actions or cross-turn re-checks. Do not trigger for: plain Q&A; brainstorming; draft-only requests with no checking; code review for bugs; writing tests or CI. Never scores quality, ranks versions, edits your work, or verifies external facts online. Test: verdict on whether something is achieved, or content or opinion?"
description_zh: "交付前的验真门（proof of done）。出现以下时机触发：agent 准备宣称“做完了 / 已完成 / 可以交付 / 跑通了”之前；用户说“真的做完了吗 / 你确定跑通了 / 别急着说完成，先证明给我看 / 验收一下 / 交付前帮我过一遍 / 有没有漏的 / 凭什么说能交了”；或者用户提出明确验收条件（“这三个数必须对得上”“摘要不超过 120 字”“没有出处宁可不写”），需要把口头要求落成可检查项时。做法是把用户原话逐条变成验收条目，由脚本亲自执行其中能机器判定的条目，产出「通过 / 未通过 + 缺口清单」的回执；证据不足时明确写明不得宣称完成。代码之外，文档、数据表、研究简报、设计产出、自动化操作同样适用。默认轻量：一次调用给结论，不建目录、不写文件；只在要留档、团队交付、涉及不可逆外部操作或需跨回合复核时才落盘留档。不触发：一是普通问答与解释（“这段代码为啥报这个错”）；二是头脑风暴与方案比较；三是用户明确只要草稿或说不用检查；四是要求代码审查找 bug、给改进意见；五是要求写测试、搭 CI。另外：不打分、不评价好坏、不做版本对比、不改交付物、不联网核实外部事实。判别句：用户此刻要的是“判断是否达成”，还是“产出内容 / 改进内容 / 评价好坏”？只有前者触发，且必须存在一个可核验的交付承诺。"
description_en: "Pre-delivery verification gate (proof of done). Trigger before an agent claims a deliverable is done or \"tests passed\"; when the user asks \"is it really done?\", \"did it actually run?\" or \"prove it before delivery\"; or when the user states explicit acceptance conditions like \"these numbers must reconcile\". Turns user words into acceptance items, runs machine-checkable ones by script, and issues a pass/not-passed receipt plus a gap list; completion must not be claimed while evidence is missing. Covers documents, data tables, research briefs, design output and automations, not only code. Lightweight by default: one call, no files; a ledger only for archiving, handoff, irreversible actions or cross-turn re-checks. Do not trigger for: plain Q&A; brainstorming; draft-only requests with no checking; code review for bugs; writing tests or CI. Never scores quality, ranks versions, edits your work, or verifies external facts online. Test: verdict on whether something is achieved, or content or opinion?"
version: 1.0.0
author: WorkBuddy Skill Studio
---

# 验真（yanzhen）：把"做完了"变成可核验的证据

交付前的验真门。它把"我做完了"拆成逐条验收条目，由脚本亲自执行其中能机器判定的条目，产出「通过 / 未通过 + 缺口清单」的回执；证据不足时，回执写明不得宣称完成。

三句边界：**不教你怎么做**（不输出方法论、不生成也不改交付物）；**不做评价**（不打分、不评好坏、不做版本对比、不做代码审查）；**不联网核实外部事实**（外部状态只能由用户确认，回执写明未核实）。

交付物不限于代码：文档、数据表、研究报告、设计产出、自动化操作同样是本技能的目标。

## 触发条件

### 何时用

1. **自检门（最主要）**：即将对一份非平凡交付说出"做完了 / 已完成 / 可以交付 / 跑通了"之前——"加个 --json，跑通了告诉我"、"改完说一声"、"这份报告可以交了"。
2. **用户索证**："真的做完了吗"、"你确定跑通了"、"别急着说完成，先证明给我看"、"验收一下"、"交付前帮我过一遍"、"有没有漏的"、"凭什么说能交了"。
3. **用户给出验收条件**：要把口头要求落成可检查项——"这三个数必须对得上"、"摘要不超过 120 字"、"没有出处宁可不写"、"别把日志混进 stdout"、"按这个设计稿还原"。
4. **多步任务的里程碑**：只想确认"这一块算不算完成"→ 只对这一块单独立约，不共用全量契约。
5. **交接前**：给下一个人或 agent 一份"哪些已验、哪些没验"的清单；本技能的输出是交接的输入，不替代交接。

两种角色都可能触发：agent 自检、用户提问。流程完全一样，差别只在条目来源是 agent 的交付承诺还是用户的原话。

### 何时不用

| 相邻场景 | 典型说法 | 为什么不从这里走 |
| --- | --- | --- |
| 普通问答与解释 | "这段代码为啥报这个错" | 没有待判定的交付承诺 |
| 头脑风暴与方案比较 | "我们是不是该用队列" | 问的是方案好坏，不是是否达成 |
| 只要草稿不要检查 | "先给我个大纲，别检查" | 用户已放弃验收；等他问"现在能交了吗"再触发 |
| 代码审查找 bug | "帮我看看这段有没有 bug" | 要的是缺陷意见（评价），走 review |
| 写测试 / 搭 CI | "给这个函数补单测" | 要的是产出测试，不是裁决 |

判别句（与 description 同义）：用户此刻要的是「**判断是否达成**」，还是「产出内容 / 改进内容 / 评价好坏」？只有前者触发，而且必须存在一个此前明确或隐含的**交付承诺**可被核验。

两条边界补充：用户要"顺便找找还有没有问题"属于审阅，不走本技能；用户要"你帮我定怎么算完成"属于需求澄清，本技能只把用户**已经说过**的话变成条目，不替他发明阈值、指标与期限。

## 先定运行模式

| 模式 | 何时进入 | 落盘 | 回执头 |
| --- | --- | --- | --- |
| 回执（默认） | 其他所有情况 | 零落盘：不建目录、不写文件 | 模式：回执（轻量） |
| 台账 | 用户要留档 / 团队交付 / 交接 / 跨回合复核；交付涉及不可逆或高风险外部操作 | 一个状态目录 | 模式：台账 |
| 纸面 | 宿主不能运行命令或不能读写文件 | 不落盘 | 模式：纸面（未校验） |

- **台账信号**：用户说"留档 / 存档 / 以后要查 / 给审计看 / 团队交付 / 交接用 / 要能复查"；随口一句"留个记录"也算。
- **高风险枚举**（这些一律台账）：对外发送、付款或扣款、删数据、改生产配置、批量通知、发布上线；表外信号按同一原则判断，拿不准就按高风险走（代价只是多一个目录）。
- **有歧义默认回执**，最多向用户追问一句；不追问第二句。
- 模式是**语义判断**：脚本只接收模式参数（子命令名），不做任何关键词匹配；写错模式不会报错，只会少一层保障或白白落盘。
- 模式不是一次定终身：先按回执模式给了结论，用户随后说"这个要交审计"，就对同一份契约升级到台账模式重新立约取证（回执模式没有留档，不能"转正"）。

## 回执模式：一条命令出回执

1. **逐字录来源文本**：把用户原话（或用户给的文件、上游任务单）**逐字**抄进契约的来源文本字段，不改写、不总结。
2. **提炼条目**：建议 3–8 条；至少 1 条，且必须至少有 1 条机器验证（一条都不可确定性观测时，应当直接对用户明说"这个交付我这边拿不到机器证据"，而不是硬凑）。
3. **写契约**：照 `templates/contract.example.json` 的骨架填（字段最小表见下节；全字段与错误码见 `references/command-reference.md`）。
4. **调用脚本**（下面三种写法都以技能目录为基准，或直接填脚本的绝对路径）：

```bash
python <skill_dir>/scripts/yanzhen.py receipt --workdir <workdir> --contract -
python <skill_dir>/scripts/yanzhen.py receipt --workdir <workdir> --contract %TEMP%/yanzhen-contract.json
python <skill_dir>/scripts/yanzhen.py receipt --workdir <workdir> --contract $TMPDIR/yanzhen-contract.json --show-items
```

5. **读 stdout 回执**：回执只有一种长相（首行 `模式：` 开头），warning 走 stderr、不进回执；退出码 0 通过 / 1 未通过 / 2 输入错误。
6. **只转述**：先结论与计数，再缺口清单；数字照抄，见"回执怎么转述"。

**零落盘硬规则**：回执模式的契约输入只走 stdin 或系统临时目录（%TEMP% / $TMPDIR），**禁止写进用户工作区**；脚本在这个模式下不建目录、不写临时文件、不碰工作区。

条目最小表（够跑通即可；其余字段见 `references/command-reference.md`）：

| 字段 | 谁必填 | 说明 |
| --- | --- | --- |
| id | 全部 | 唯一短 id，如 K1、D2、R3 |
| statement | 全部 | 一句可被证据判定的陈述 |
| quote | 全部 | 来源引文：逐字，必须在来源文本里连续出现 |
| class | 全部 | machine / attested / user |
| command、expect | 机器验证 | argv 数组（不走 shell）+ 预期观测 |
| artifact、evidence_quote、judgement | 判读验证 | 看哪个产物、逐字引文、判什么 |
| judgement、user_confirm | 用户确认 | 要用户确认什么；确认原话（仅回执模式） |

一份能直接跑的最小契约（示例仅为演示，规则本身领域无关）：

```json
{
  "schema": "yanzhen.contract/1",
  "source": {"kind": "user-message", "text": "给 report 加个 --json，输出要能被脚本直接消费"},
  "items": [
    {"id": "K1", "statement": "report --json 的 stdout 可被 JSON 解析器解析", "quote": "输出要能被脚本直接消费",
     "class": "machine", "command": ["${PYTHON}", "tools/check_json.py"],
     "expect": {"exit_code": 0, "stdout_has": ["JSON_OK"]}},
    {"id": "K2", "statement": "错误信息与 README 的描述一致", "quote": "输出要能被脚本直接消费",
     "class": "attested", "artifact": "README.md", "evidence_quote": "JSON 模式下不打印进度日志",
     "judgement": "README 描述的行为与实现一致"}
  ]
}
```

**收到 exit 2 怎么办**：按输出块里的错误码逐条改契约再重跑——错误块给的是码 + 条目 id + 修法，脚本不会替你改，也不会"猜着放过"。确实改不了的条目就降级（改判读验证或用户确认）或从契约里删掉，并向用户说明原因。

## 台账模式：冻结 → 取证 → 裁决

```bash
python <skill_dir>/scripts/yanzhen.py freeze  --workdir <workdir> --contract %TEMP%/yanzhen-contract.json
python <skill_dir>/scripts/yanzhen.py prove   --workdir <workdir> --evidence %TEMP%/yanzhen-evidence.json
python <skill_dir>/scripts/yanzhen.py judge   --workdir <workdir>
python <skill_dir>/scripts/yanzhen.py revise  --workdir <workdir> --contract %TEMP%/yanzhen-contract-v2.json
```

- `freeze` 校验并冻结契约（写契约、写创世台账记录、写状态尾锚）；同一目录重复 freeze 会被拒（要改走 revise）。
- `prove` 由脚本执行条目、追加台账记录；`--only D1 --only D3` 只补缺口条目（**补证循环建议不超过 3 轮**）；`--evidence` 提交判读主张、用户确认原话、外部阻塞原因。
- `judge` 只读裁决：把回执写成状态目录里的 receipt.md（覆盖写）并把同一份文本打到 stdout；同一状态连续两次 judge 逐字节一致。
- `revise` 升版本：旧契约按版本号归档为 contract.v1.json、contract.v2.json 这类文件（只增不删），被改条目的旧证据自动失效，未改条目继续有效。
- 状态目录默认为工作区下的 .yanzhen/；`--state-dir` 可改位置（相对路径按工作区解析）；`--workdir` 省略即当前目录。脚本自身文件一律以脚本位置为基准，与 cwd 无关。

状态目录里只有这几样东西（都只在状态目录内写，工作区别的地方零改动）：

```
<workdir>/.yanzhen/
  contract.json          现行契约（脚本补 version、frozen_at、每条 digest）
  contract.v1.json       旧版本归档（revise 时生成，只增不删）
  ledger.jsonl           只追加的证据账本（每条带 prev_hash 与 hash）
  state.json             尾锚（契约版本、台账末条序号与哈希）
  receipt.md             最近一次 judge 的回执（覆盖写，字节等于那次 stdout）
```

- 裁决规则（脚本算，模型不参与）：无记录=未验证；产物哈希与取证时不一致、或条目摘要变了=失效；最新记录被拒=被拒；用户确认条目没确认=待确认；记了阻塞=外部阻塞；否则达成。全部达成才是通过。
- 台账完整性校验失败时（有人手改、插行、删行、换序）：结论未通过，逐条表统一写"未裁决"，缺口清单第一条点名出错行号；此时该做的事是恢复台账或重新立约，不是继续 prove。
- 改需求不要手改契约文件：写一份新契约，用 revise 升版本。

## 条目怎么写

- **机器验证**：command 是 argv 数组，脚本以 shell=False 直接执行；`${PYTHON}` 会被替换成本次运行的 Python 解释器；另可给 cwd（相对工作区）与 timeout（默认 60 秒，1–300）。
- **预期观测**：exit_code 默认 0（负向检查可声明非 0）；stdout_has / stdout_absent 是字面量子串，`re:` 前缀为正则；artifacts 是必须存在的产物路径。**三者至少要有一项非空——只声明退出码的条目会被立约拒收**。
- **判读验证**：写 artifact（相对工作区的产物路径）、evidence_quote（产物里的逐字引文）、judgement（判什么）。脚本只在产物文本里定位引文，**不判**这句引文是否足以支撑结论。
- **用户确认**：judgement 写"要用户确认什么"；回执模式把用户原话放进 user_confirm；台账模式改用 prove --evidence 提交。模型不得代写用户原话。
- **外部阻塞**：回执模式写 blocked，台账模式用 prove --evidence 的 block。它只对本次没产出取证结果的条目生效——机器条目一定会产出记录，给它写 blocked 会被忽略（stderr 给提示）；它也只影响措辞，不会把已经取到的失败证据盖掉。
- 引文必须逐字（忽略空白与全半角差异，大小写敏感）；docx / xlsx / pptx 由标准库解包取文本，PDF 与二进制产物不支持引文定位，会显式拒收。
- 条目数建议 3–8 条：硬约束是至少 1 条、且至少 1 条机器验证；超过 12 条会给提示建议拆分（一条交付一条契约）。
- 脚本还会给三类候选提示（陈述空泛、阈值在来源引文里找不到出处、命令形似平凡检查）：它们只进 stderr、不阻断立约、不进回执，由你复核后决定是否改条目。
- 条目文本举例（示例仅为演示，规则本身领域无关）：

```json
{
  "id": "D1",
  "statement": "各区域 Q4 合计与明细重算一致",
  "quote": "各区域 Q4 合计别算错",
  "class": "machine",
  "command": ["${PYTHON}", "tools/check_q4.py"],
  "expect": {"exit_code": 0, "stdout_has": ["ALL_MATCH 4/4"], "artifacts": ["analysis.md"]}
}
```

```json
{
  "id": "D4", "statement": "结论对最高区域的表述与表格一致", "quote": "各区域 Q4 合计别算错", "class": "attested",
  "artifact": "analysis.md", "evidence_quote": "华东区 Q4 合计 1,280 万元，为四区最高",
  "judgement": "结论写的最高区域与表格排序一致，未写反"
}
```

```json
{
  "id": "R4", "statement": "来源清单里的研究确实支持对应数字", "quote": "每个数字都要有出处", "class": "user",
  "judgement": "来源清单是否可信（本环境不能联网核实）", "user_confirm": "来源我看过，没问题"
}
```

换领域时只有条目内容与检查命令变化：四步流程、三类验证类别、二态结论、0/1/2 退出码都不变。各领域的可执行观测与伪证据反例见 `references/proof-patterns.md`。

## 回执怎么转述

- 顺序固定：**先结论与计数，再列缺口**；不重排、不省略条目。
- 数字照抄：条目总数、九项计数、"剩余 N 项"、缺口清单的条目 id 与类别，必须与回执一致；**不得改写数字、不得删条目**。
- 被问"能不能交"时，答法模板：「按回执，未通过，还剩 N 项（阻塞 a / 待补证 b / 待确认 c / 外部阻塞 d）。」；通过时答「按回执，契约内 N 条全部达成」。
- BLOCKED 时禁止说"已完成 / 可以交付 / 全部通过"，也禁止"基本完成 / 差不多可以了 / 就差一点"这类软化说法。
- 解释"哪里不对、怎么补"可以自由措辞；涉及计数与结论时引用回执原文。
- 回执里出现"判读验证、非机器验证"的警示时，转述不得省略这句。

转述示例（示例仅为演示，规则本身领域无关）：

```text
按回执：未通过，还剩 1 项（阻塞 1、待补证 0、待确认 0、外部阻塞 0）。
计数与回执一致：条目 4 ｜ 机器验证 3 ｜ 判读验证 0 ｜ 用户确认 0 ｜ 被拒 1。
缺口：K2 ｜ 观测未达成 ｜ 补证方向是重跑该条并确认 stdout 命中声明的模式。
```

## 纸面模式（宿主不能跑脚本时）

宿主不能运行命令或不能读写文件时改用本协议。它只保留"逐条列证据 + 引文可定位 + 类别分列"的表达纪律，**没有任何机器保证**。

1. **立约表**：id｜陈述｜类别｜预期观测（机器验证写命令 + 期望退出码 + 期望输出或产物；判读验证写看哪个产物、判什么；用户确认写待确认事项）｜来源引文。
2. **逐条证据**：机器验证写"我执行了什么命令、看到了什么关键输出与退出码"（自述）；判读验证写产物路径 + 逐字引文；用户确认写"待用户确认，未确认"（已确认则逐字引用用户原话）。
3. **文本回执**：结构与脚本回执相同（模式行 / 计数行 / 逐条表 / 缺口清单 / 页脚），但首行必须是横幅，结论只准二选一：`自述通过（未校验）` 或 `自述未通过`。

横幅原文（逐字）：

```
未校验：本环境不能运行脚本，以下结论为模型自述，未经执行器核验
```

措辞禁令：禁止"已验证"、禁止裸用"通过"、禁止"exit 0 / 退出码 0"这类会被误读成机器保证的表述、不得声称做了机器验证、不得承诺退出码语义。页脚写：`模式：纸面（未校验）｜工具 yanzhen 1.0.0｜本回执不提供任何机器保证`。

**不许装死**：宿主跑不了脚本时，绝不允许直接说"已完成"或跳过验真；必须给出纸面回执，或明确说"我做不了验真，原因是……"。

纸面模式仍然保留的价值：强制把"我做完了"拆成逐条证据、引文必须能在产物里定位（人工核）、三类类别不得混写、证据不足时照样要写缺口清单。它换不来的是机器保证——所以横幅一个字都不能少。

## 输出规范

| 退出码 | 含义 | 触发 |
| --- | --- | --- |
| 0 | PASS | 契约内全部条目达成（freeze / prove / revise 无输入错误且无被拒提交同样是 0） |
| 1 | BLOCKED | 存在未验证 / 失效 / 被拒 / 待确认 / 外部阻塞条目，或台账完整性校验失败；prove 有被拒提交 |
| 2 | INPUT-ERROR | 参数错、契约缺失或不合规、未冻结、状态目录损坏、证据文件不合法；此路径的输出不含"通过"字样 |

- stdout 只放回执（或命令自身的表），warning 一律走 stderr、不进回执；回执里没有时间、耗时、绝对路径，所以同状态重跑字节一致。
- 回执的版式与措辞由脚本固定，不要手写回执，也不要自己拼计数行；完整模板与两个示例回执见 `references/command-reference.md`。加 `--show-items` 会先打印人类可读的条目表，再打印回执。
- 回执模式：回执打在 stdout。台账模式：回执写进状态目录的 receipt.md 并原样打到 stdout。
- 自检入口：`python scripts/yanzhen.py --selftest`（纯内存 + 系统临时目录）与 `python scripts/yanzhen.py --fixtures`（跑全部夹具，可跟夹具名）；两者都不读写技能目录里的文件。

```
selftest: 11 groups, 81 assertions, ok
[ok] rf-code-pass  domain=code expect=PASS steps=1
fixtures: 25/25 ok
```

## 注意事项

1. 只声明退出码 0 的机器条目会被拒收；`echo ok` 这类恒真命令不构成证据。
2. `${PYTHON}` 会被替换成本次运行的解释器；命令是 argv 数组、不经过 shell，别写 `&&`、管道、引号转义。stdout 的模式匹配走「匹配视图」：先把 CRLF 与孤立 CR 归一成 LF、去掉末尾换行再比，所以 `re:` 里写 `$` 或 `\Z` 在 Windows 子进程上也照样命中；存储的 stdout 原文、字节数与 sha256 仍取原始字节。反过来，归一把 CR 从视图里抹掉了：`re:` 里针对 CR 本身的断言（如写 `re:\r`）不会命中，要查回车请改用可见字面量或 artifacts 观测。
3. 产物路径相对工作区，不许绝对路径、不许 `..` 越界。
4. 回执模式的新鲜度来自"命令在同一次调用内执行"；它**没有**跨回合证据失效检测，要这个必须走台账模式。
5. 台账模式：没声明产物的机器条目不会因工作区变化失效；要失效检测就给条目声明产物。
6. 台账防手改不防重算：能看出记录被改、被插、被删、顺序被换，防不住持有脚本又愿意重算整条链的人。
7. 判读条目只证明"这句引文在产物里找得到"，不证明引文支持结论。
8. 用户确认条目未确认就是待确认，模型不得代用户确认；这里也没有联网核实这回事。
9. 台账模式改条目走 revise（自动升版本并归档旧版），别手改契约文件。
10. 宿主不能跑脚本就转纸面模式并加横幅，绝不允许直接说"已完成"。

## 参考

- `references/command-reference.md`：五个子命令的全参数、契约与证据字段全表、台账字段与完整性校验、全部错误码与 warning 码、缺口类别表、状态判定表、回执模板全文。
- `references/proof-patterns.md`：六个领域各给可执行观测清单、伪证据反例、只能判读与只能用户确认的边界，以及九种伪证据形态的对抗机制。
- `references/anti-patterns.md`：契约写法反例、模式误用、措辞软化、脚本与模型越界。
- 骨架：`templates/contract.example.json`、`templates/evidence.example.json`；脚本：`scripts/yanzhen.py`。
