<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <img src="docs/hero.svg" alt="Journalist Finder" width="100%" />
</p>

<p align="center">
  <strong>媒体名单情报</strong>
</p>

<p align="center">
  <img alt="verification" src="https://img.shields.io/badge/verification-21_tests_passing-20c997?style=flat-square" />
  <img alt="runtime" src="https://img.shields.io/badge/runtime-Python_3.11-111827?style=flat-square" />
  <img alt="data" src="https://img.shields.io/badge/data-Glasser-2563eb?style=flat-square" />
  <img alt="license" src="https://img.shields.io/badge/license-MIT-6b7280?style=flat-square" />
</p>

> 所有数据（新闻搜索、署名、LinkedIn / X、文章正文）都来自 [Glasser](https://glasser.ai)，一个 key 用多家数据源。LLM 走 [Token360](https://www.token360.ai)，每一步都用实测选出的便宜模型。联系方式只找 LinkedIn 和 X。见[核心技术栈](#核心技术栈)。

# Journalist Finder

> 找到已经在报道你这个领域的记者，并给他们一个真正会关心的理由。

| 输入 | 情报引擎 | 输出 |
|---|---|---|
| 品牌定位、发布内容、主题和竞品 | 按署名搜新闻、相关性打分、A / B 分层、LinkedIn / X 查找、原文引语 | Tier A/B 媒体名单、近期文章、pitch 角度、LinkedIn / X |

产品发布时，Journalist Finder 从报道反推记者：搜索近 30 天里关于你的品类、主题和竞品的新闻，读出每篇文章的署名。持续在写这个领域的记者，就是你的媒体名单。每位记者会被打分、分层、查找 LinkedIn 和 X，并拿到围绕他自己近期文章写的 pitch 角度。

> **验证范围：** 21 个自动化测试在本地通过。Glasser 和 LLM 调用都被 mock，默认 CI 不联网。每一步的 endpoint 和模型都拿 6 份历史报告做过实测对比（[benchmarks/](benchmarks/)），并用默认配置完整跑过两次真实 campaign。真实运行前请检查品牌文件和关键词数量：成本随关键词数增长。

---

## 解决什么问题

手工做媒体名单又慢又容易过时：

- 媒体数据库里记者的条线往往是几个月前的，不是他这个月在写什么。
- 媒体名单不等于人的名单：同一家媒体里，大部分记者根本不会报道你。
- 就算找对了记者，没有联系方式、没有和他自己文章相关的角度，也没法行动。

Journalist Finder 把整个流程自动化：**搜报道 → 读署名 → 打分 → 分层 → 找联系方式 → 写 pitch → 出报告**。一条命令生成可直接用于外联的 HTML、CSV 和 Markdown 报告。

## 给谁用

创始人主导的产品发布、PR 和传播团队，以及准备发布外联的代理公司。每个品牌用一个可复用的配置文件。

---

## 输入

唯一必需的输入是品牌文件。把 [examples/brands/evermind.yaml](examples/brands/evermind.yaml) 复制到 `brands/<brand>.yaml`（已被 Git 忽略，因为里面可能有未公开的发布信息）。

| 字段 | 作用 |
|---|---|
| `brand` | 品牌名和报告标题 |
| `one_liner` / `positioning` | 产品定义，用于打分、分层和 pitch |
| `launch` | 这次发布的内容，是 pitch 角度的素材 |
| `themes` | 品类短语，每个都是一次新闻搜索 |
| `competitors` | 竞品，也会被搜索，报道过竞品的记者也可能报道你 |
| `do_not` | 系统不能编造的说法或角度 |

### 怎么写好品牌文件

品牌文件就是全部的 brief，它的质量决定结果。每个字段喂给不同的步骤：

| 字段 | 用在 | 怎么写 |
|---|---|---|
| `one_liner` | 打分、分层、pitch | 一句事实：它是什么、做什么。不要写口号。 |
| `positioning` | 打分、分层、pitch | 3–6 句：解决什么问题、给谁用、有什么不同。LLM 据此判断记者是否匹配。 |
| `launch` | pitch | 这次发布的具体内容，给记者能用的事实。 |
| `themes` | 新闻搜索 | 5–10 个记者会写进标题的短语。**每个主题都是一次搜索**，多一个就多一份成本。 |
| `competitors` | 新闻搜索、分层 | 报道过竞品的记者最可能报道你，尽量列全。 |
| `do_not` | pitch | 你无法证实的说法（数字、客户、时间），模型不会用。 |

**示例：EverMind**（完整文件：[examples/brands/evermind.yaml](examples/brands/evermind.yaml)）

```yaml
brand: EverMind
one_liner: "Memory is the defining line between a tool and an agent."
positioning: >
  EverMind builds long-term memory for AI agents (EverOS and EverMe): memory that
  evolves across sessions instead of a one-off context window.
launch: >
  EverOS v1: an open-source agent memory layer with self-evolving memory across sessions.
themes: [AI memory, long term memory for AI, AI agents, agent memory, self-evolving AI]
competitors: [Letta, mem0, Zep, MemGPT]
do_not: [invented benchmark numbers, customer names or logos you have no permission to use]
```

为什么有效：主题都是真实标题里会出现的词，竞品能把已经在报道这个品类的记者带进来。

常见错误：

- **把口号当主题**（"the future of trustworthy AI"）：没有标题这么写，搜不到东西。用记者的说法。
- **只有一个很宽的主题**（"AI"）：名单会被泛科技记者填满。一个宽主题配几个具体主题。
- **不写竞品**：会漏掉最可能关心你的记者。
- **定位太薄**：打分和分层没有参照，结果会很噪。
- **发布内容含糊**：pitch 会变得空泛。给出事实。

`discovery`、`tiering`、`enrich`、`budget` 下的字段都有默认值，见示例文件里的注释。

## 跑一次 campaign

```bash
uv pip install -e .            # 或 pip install -e .
cp .env.example .env           # 填 GLASSER_API_KEY 和 TOKEN360_API_KEY
journofinder campaign brands/<brand>.yaml
```

`--no-paid-contacts` 只从记者自己的页面找 LinkedIn / X；`--skip-discovery` 复用库里已有的文章。运行结束时会打印本次 Glasser 和 LLM 花费。

## 流程

```text
1. 发现     对每个关键词（品牌、主题、竞品）用 Exa 和 Firecrawl 搜近 30 天新闻，各取 100 条。
            Exa 结果自带署名；其余先免费抓文章页的作者标签，再用 exa:/contents 补。
            通讯社、机构署名和垃圾站会被去掉。再用少量网页搜索补上新闻索引漏掉的 newsletter 作者。
2. 聚合     署名变成记者（姓名 + 媒体），附上他在窗口内的文章。
3. 打分     根据近期标题给每位记者 0-100 的相关性分。
4. 分层     分批判为 A（优先 pitch）、B（值得 pitch）或 drop，附一句理由。
5. 联系方式  对每位 A 和 B 找 LinkedIn 和 X：先看记者的作者页（免费），再用 X 用户搜索、
            Apollo 人员匹配和一次网页搜索。每个结果都过姓名校验，不做任何猜测。
6. Pitch    给每位 Tier A 和分数最高的 Tier B 写贴合他文章的角度。
            对排名靠前的 Tier A：从最新文章里摘 2-3 句原文引语，原文里找不到就丢弃。
```

## 核心技术栈

每一步的 endpoint 和模型都拿 6 份历史报告实测后选定（详见 [benchmarks/discovery.md](benchmarks/discovery.md)、[benchmarks/contacts.md](benchmarks/contacts.md) 和 [benchmarks/llm-models.md](benchmarks/llm-models.md)）。所有数据来自 Glasser，所有 LLM 调用都走 Token360。Sonnet 只在对比里当参照，从不作为默认。

| 步骤 | 默认 | 成本 | 实测结果 |
|---|---|---|---|
| 新闻搜索 | Exa + Firecrawl | 约 $0.15 / 关键词 | Tier-A 召回 61%（单个 API 最好 57%） |
| 署名 | Exa，再抓页面，再 exa:/contents | $0–0.001 / 篇 | Exa 文章 62% 带署名 |
| 网页补充 | Glasser 网页搜索 + `deepseek-v4.1-flash` | $0.30 / $1.20 | 补上新闻索引漏掉的 newsletter 作者 |
| 相关性 | `glm-5.3-flash` | $0.15 / $0.50 | Spearman 0.33（Sonnet 0.36） |
| 分层 | `glm-5.3-flash` | $0.15 / $0.50 | 68% 一致（Sonnet 55%） |
| Pitch 角度 | `glm-5.3-flashx` | $0.37 / $1.25 | 盲评 5.6 / 10（Sonnet 6.4） |
| 引语 | `glm-5.3-flash` | $0.15 / $0.50 | 保留 15 句，0 句编造 |
| LinkedIn | 页面 → Apollo → 网页搜索 | $0–0.02 / 人 | 60 / 70 一致 |
| X | 页面 → X 用户搜索 | $0–0.0007 / 人 | 39 / 64 一致 |

LLM 成本是每 100 万 token 的美元价，输入 / 输出。所有模型都关闭 thinking。

具体 endpoint 和可选项：

- **新闻搜索：** `exa:/search`（news 类别）+ `firecrawl:/v2/search`（news，自定义日期）。也支持但默认关闭：`dataforseo:/v3/content_analysis/search/live`（只看新闻页）、`brave:/news/search`、`tinyfish:/search`。
- **署名：** Exa 结果自带；否则读文章页的 JSON-LD / 作者 meta 标签（免费），再用 `exa:/contents`（每页 $0.001，批量）。
- **网页补充：** `anyapi:/brave.search`，再由 LLM 从结果里读出记者名，只保留搜索真实返回的 URL。
- **LinkedIn / X：** 先看记者的作者页（免费）；X 再用 `anyapi:/twitter.search_users`，LinkedIn 再用 `apollo:/api/v1/people/match` 和一次 `anyapi:/brave.search`。
- **引语：** 用 `exa:/contents` 取文章正文。

## 输出

每次 campaign 生成 `reports/<brand>.html`、`.csv` 和 `.md`，核心信息相同：

- Tier A/B 名单，Tier A 在前，drop 的记者不出现，按媒体类型分组（全国性一线媒体、科技、加密、AI 垂直、健康 / 科学、newsletter / 博客）
- 每位记者一张卡片：匹配理由、相关性分数、近期文章、LinkedIn / X 和 pitch 角度
- 排名靠前的 Tier A 记者附**原文引语**，摘自他们最新的文章
- 一份扁平 CSV，可直接放进表格或外联工具

## 示例报告

两份用默认配置真实运行生成的报告，可在线查看：

| 品牌 | 是什么 | 记者（A / B） | 报告 |
|---|---|---|---|
| EverMind | AI agent 的长期记忆 | 52（18 / 34） | [查看报告](https://beizhangnina.github.io/journalist-finder/examples/reports/evermind/report.html) · [源文件](examples/reports/evermind/report.html) |
| Apodex | 解决难题的自进化研究模型 | 52（33 / 19） | [查看报告](https://beizhangnina.github.io/journalist-finder/examples/reports/apodex/report.html) · [源文件](examples/reports/apodex/report.html) |

为公开发布做了打码：去掉邮箱和电话，LinkedIn 和 X 只保留首字母（如 `linkedin.com/in/j•••`、`@a•••`）且不可点击，每位记者只显示第一个 pitch 角度。姓名、媒体、分层、分数、近期文章和引语均为原始生成结果。真实运行会显示完整联系方式和全部角度。

---

## 单独命令

| 命令 | 作用 |
|---|---|
| `campaign <brand.yaml> [--no-paid-contacts] [--skip-discovery]` | 跑完整流程并生成报告 |
| `tier <search_id> <journalist_id> <A\|B\|drop>` | 手动改分层，重跑时保留 |
| `enrich <search_id> <brand.yaml>` | 重跑 LinkedIn / X 查找和引语 |
| `show <search_id> <brand.yaml> [--out x.html]` | 用已存数据重新生成报告 |

## 配置和 key

```bash
cp .env.example .env

GLASSER_API_KEY=     # 数据：新闻搜索、署名、LinkedIn / X、文章正文。https://app.glasser.ai/keys
TOKEN360_API_KEY=    # LLM：打分、分层、pitch 角度、引语。https://www.token360.ai
```

可选设置（都有默认值，见 `.env.example`）：

| 变量 | 默认 | 作用 |
|---|---|---|
| `JOURNO_NEWS_PROVIDERS` | `exa,firecrawl` | 新闻搜索数据源；另可选 `dataforseo`、`brave`、`tinyfish` |
| `JOURNO_RELEVANCE_MODEL` / `_CLASSIFY_` / `_PITCH_` / `_DEEPDIVE_` / `_DISCOVERY_MODEL` | 见核心技术栈 | 每一步的模型 |
| `OPENROUTER_API_KEY` / `LLM_API_KEY` + `LLM_BASE_URL` | 空 | 换用 OpenRouter 或其他 OpenAI 兼容网关 |

品牌文件里，`discovery.per_query` 设每个关键词取多少条（默认 100），`enrich.paid_lookups` 开关付费的 LinkedIn / X 查找，`enrich.quotes_top_n` 设多少位 Tier A 记者附引语（默认 10）。

key 只存在本地，不要贴到聊天里。`.env` 已被 Git 忽略。

## Benchmark 小结

详见 [benchmarks/discovery.md](benchmarks/discovery.md)：我们测了 Glasser 上所有支持日期范围的新闻 endpoint（Exa、Firecrawl、Brave、Tinyfish、DataForSEO），用 6 份历史报告各自的 30 天窗口和关键词重放。每个关键词取 100 条时，只用 Exa 能找到报告里 57% 的 Tier-A 记者；加上 Firecrawl 提到 61%，再加 DataForSEO 也只到 64%。Glasser 上没有 NewsAPI.ai；用它自己的 key 实测，两次 campaign 只多出 3 位 Tier-A 记者，付费墙媒体的署名也比 Exa + Firecrawl 少，所以没有纳入。联系方式方面，免费作者页加 Apollo 加一次网页搜索，LinkedIn 与报告 70 人里 60 人一致；X 用户搜索把 X 一致数从 64 人里 16 人提高到 39 人。可以用 [scripts/](scripts/) 里的脚本拿你自己的历史报告重跑；输出只有汇总数字，缓存在 `.bench-cache/`（已被 Git 忽略）。

## 成本

两次默认配置的真实 campaign（30 天窗口）：

| Campaign | 关键词 | 记者（A / B） | LinkedIn / X | Glasser | Token360 | 用时 |
|---|---:|---|---|---:|---:|---|
| EverMind | 10 | 52（18 / 34） | 43 / 24 | $2.46 | $0.10 | 约 7 分钟 |
| Apodex | 17 | 52（33 / 19） | 49 / 23 | $4.01 | $0.15 | 约 11 分钟 |

Glasser 花费大部分来自新闻搜索（每个关键词、每家数据源 100 条），所以成本随主题和竞品数量增长。调低 `discovery.per_query` 或从 `discovery.providers` 去掉 `firecrawl` 可以省钱，召回也会随之下降。`--no-paid-contacts` 会关掉 Apollo、X 搜索和网页查找。LLM 成本按 Token360 标价和实际 token 用量计算，每次 campaign 结束时打印。

## 测试

```bash
uv pip install -e ".[dev]"
pytest
```

## License

MIT，见 [LICENSE](LICENSE)。
