# yanzhen（验真）

交付前的验真门：把「我做完了」变成可核验的证据。

当 agent 说「跑通了」「可以交了」时，这句话本身不是证据。yanzhen 要求先把用户原话逐字录成来源引文，再拆成逐条可判定的验收条目，然后由脚本亲自执行其中能机器判定的条目，最后给出「通过 / 未通过 + 缺口清单」的回执。证据不足时，回执明确写「不得宣称完成」，并禁止使用「已完成」「可以交付」「全部通过」三类说法。

三句边界：不教你怎么做（不输出方法论、不生成也不改交付物）；不做评价（不打分、不评好坏、不做版本对比、不做代码审查）；不联网核实外部事实（外部状态只能由用户确认，回执会写明未核实）。

## 为什么做这个技能

2026 年底的公开 Agent Skills 生态已经明显同质化：编码方法论、反 AI 味、办公文档处理、搜索、安全审查、上下文压缩、需求澄清与交接、技能发现与安装、人格蒸馏等赛道都有大量同类实现，甚至存在直接同名或近名的竞品（proof-of-done 系列）。工具在教 agent「怎么做」，但几乎没人解决用户真正焦虑的那件事：凭什么说做完了、证据在哪。

所以 yanzhen 只做一件事，把验收从「感觉」变成「可核验的条目加可执行的证据」。

差异化在四个方向：
1. 跨领域：文档、数据表、研究简报、设计产出、自动化与代码平权，机器执行只是手段而不是主语。
2. 跨 agent：纯 Python 标准库，无第三方依赖，不联网，不依赖 hook 或 git，任何能跑 Python 的宿主都能用。
3. 默认轻量：回执模式一次调用、零落盘；只有留档、交接、不可逆操作、跨回合复验才需要台账模式。
4. 确定性：六态裁决、退出码 0/1/2、禁语折叠、固定补证文案，同一份输入给出同一份输出。

## 安装

方式一：克隆本仓库，把仓库根目录（含 SKILL.md、scripts、references、templates、tests）整个放进宿主技能目录。

```bash
git clone https://github.com/bjhcrtd/yanzhen.git
mkdir -p ~/.workbuddy/skills
cp -r yanzhen ~/.workbuddy/skills/yanzhen
```

方式二：直接下载 Release 里的 yanzhen-v1.0.0.zip，解压后得到的目录就是技能目录。

安装后先跑一次自证：

```bash
cd ~/.workbuddy/skills/yanzhen
python scripts/yanzhen.py --selftest     # 期望 selftest: 11 groups, 81 assertions, ok
python scripts/yanzhen.py --fixtures     # 期望 fixtures: 25/25 ok
```

需要 Python 3.8 及以上，无 requirements.txt。

## 三种运行模式

回执模式（默认）：一次调用，零落盘。适合大多数场景——写完文档、跑完分析、改完代码，准备宣称完成之前跑一次。

台账模式：需要留档、跨会话交接、不可逆操作或跨回合复验时使用。命令为 freeze、prove、judge、revise，状态目录为 .yanzhen/，台账是 JSONL 链式 sha256 加 state.json 尾锚，可检出追加、改字段、删记录、末尾截断等篡改。

纸面模式：宿主不能运行脚本时使用。回执开头强制出现「未校验」横幅，明确告知结论是模型自述、未经执行器核验。

最小可复制示例（回执模式）：

```bash
python scripts/yanzhen.py receipt --workdir . --contract contract.json
```

契约要点：顶层包含 items 数组，每条有 id、class（machine / attested / user）、statement；machine 条目必须给 command（argv 数组）、expect（exit_code 与至少一项非退出码观测：stdout_has、stdout_absent 或 artifacts）以及 source 引文；attested 条目必须给 artifact、evidence_quote 与 judgement。完整骨架见 templates/contract.example.json，字段语义见 references/command-reference.md。

## 输出约定

退出码：0 为通过，1 为未通过，2 为输入错误（契约或状态有问题，不产出结论）。

条目六态：达成（verified）、未验证（unverified）、失效（stale）、被拒（rejected）、待确认（awaiting-user）、外部阻塞（blocked-external）。

回执固定给出结论行、条目表、缺口清单与页脚。未通过时按四个桶排序缺口，并给出固定的补证方向；禁止出现「已完成」「可以交付」「全部通过」这三类说法，会被折叠成带间隔点的形式。

## 适用与不适用

适用：任何有明确验收条件的交付。文档、报告、数据表、研究简报、设计产出、脚本、自动化任务都适用。

不适用（不触发）：纯问答或解释；头脑风暴与方案比较；只要草稿、不需要检查；找 bug 或给改进建议的代码审查；写测试或搭 CI。

不做的：不打分、不排序、不做版本对比、不替你改稿、不联网核实外部事实。

## 质量证据

自检 11 组 81 条断言、25 个回归夹具全部通过；打包校验器在 workbuddy 与 marketplace 两个口径下 0 error 0 warning；两个不同工作目录下运行输出逐字节一致；安装冒烟为真实解压后运行。

两轮独立质检：第一轮判定不通过（2 个 P1：损坏状态结构抛异常、Windows CRLF 下行尾锚点失配），修复后第二轮 12/12 条验收标准通过，rubric A 7/7、B 5/5、C 5/5，P0=0、P1=0。完整质检报告见 docs/质检报告.md，交付说明见 docs/交付说明.md。

## 已知边界

1. 匹配视图看不到 \r：正则匹配前会把 CRLF 与孤立 CR 归一为 LF 并去掉末尾换行，因此针对 CR 本身的断言不会命中，请改用可见字面量或 artifacts 观测。台账里保存的 stdout 原文、字节数与 sha256 仍是原始字节。
2. 不支持 PDF 引文定位，遇到 PDF 会显式拒收而不是假装能读；docx、xlsx、pptx 走 zip/xml 抽文本。
3. 回执模式没有跨回合的 stale 检测，需要留档与复验请用台账模式；未声明产物的条目不会 stale。
4. 链式哈希不防整链重算，篡改检测属于取证式而非防攻击式。
5. 判读验证（attested）只证明引文能在产物中逐字定位，不证明论断本身正确，回执会给出「其中 N 条为判读验证、非机器验证」的警示。
6. 外部状态读不到时只能由用户确认；blocked 只对本次未产出取证结果的条目生效，machine 条目写 blocked 会被忽略并给出 W-BLOCK-IGNORED。
7. scripts/yanzhen.py 为单文件纯标准库实现，体量偏大，后续增强会把自检与夹具引擎拆出。

## 目录结构

```text
SKILL.md                     技能主文件：触发判断、模式选择、命令、输出规范
scripts/yanzhen.py           全部确定性逻辑（回执、台账、裁决、自检、夹具）
references/command-reference.md   命令与字段的完整说明
references/proof-patterns.md      六领域的取证写法与九种伪证据对抗
references/anti-patterns.md       常见误用与反模式
templates/                   契约与证据文件骨架
tests/fixtures/              25 个回归夹具
docs/交付说明.md             安装、模式、输出约定、已知项
docs/质检报告.md             两轮独立质检的完整报告
docs/复盘与沉淀.md           从调研到打包的流程复盘与方法沉淀
docs/发布清单.json           机器可读的发布清单（哈希与校验记录）
```

## 许可

MIT，见 LICENSE。

本项目由 WorkBuddy 技能全流程创作工坊从零创作：脚本为纯 Python 标准库原创实现，未复制第三方代码；名称 yanzhen（验真）与任何同名或近名的开源技能无隶属关系。
