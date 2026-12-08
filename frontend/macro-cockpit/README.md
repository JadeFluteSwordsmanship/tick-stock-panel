# 全球宏观驾驶舱（托管扩展包 · 三期 1.2.1）

页面路由 `/macro`，侧栏位于「看板」与「自选」之间。所有后端接口位于
`/api/extensions/macro.cockpit/`，由托管包 `setup(registrar)` 注册，
不进入主仓路由表，也不声明任何核心 Provider dataset。

## 构建与安装

```bash
cd frontend/macro-cockpit
python3 build.py 1.2.1     # → packages/macro-cockpit-<version>.zip
```

在「设置 → 导入与备份」上传 ZIP，确认来源可信后安装，**重启后端**再刷新浏览器。
升级必须提升 `extension.yaml` 的版本号（同版本不同内容会被拒绝）；回退用扩展管理的
「回退」操作。导航顺序由主仓 `frontend/src/lib/navOrder.ts` 的 `/macro` 基准位决定。

## 目录

- `extension.yaml` — 托管包清单（id `macro.cockpit`，v1 契约）
- `backend/macro_store.py` — 取数、派生、落盘缓存、as-of / fail-closed 口径、模块清单
- `backend/macro_local.py` — 只读本地 parquet 计算 A 股内部结构
- `backend/macro_rules.py` — 规则解释层（变化雷达 / 五类驱动 / A股映射 / 结构性观察 / 模块级 facts）
- `backend/macro_ai.py` — AI 结构化 JSON harness（白名单校验、按 scope 缓存、主备模型降级链、AI 配置）
- `backend/extension.py` — 路由与 `startup(context)`
- `frontend/src/` — Page Pack SDK v1 自包含页面，`build.py` 打包为 `extension.mjs`

## 接口

| 接口 | 说明 |
| --- | --- |
| `GET /status` | 就绪状态、版本、缓存年龄、AI 模型链与单模型超时 |
| `GET /snapshot` | 66 条序列 + 卡片 + 模块清单 + 本地 A 股结构 + 规则 facts + `module_facts` + 已缓存的全局/模块级 AI 解读 |
| `POST /refresh` | 强制刷新全部数据源 |
| `POST /explain` | 生成或复用 AI 解读；`{"force":true}` 重新生成，`{"scope":"module","n":"05"}` 生成模块级解读；返回 `attempts` 模型链 |
| `GET /ai-config` | 当前 AI 接入、主/备模型链、超时、推理档、配置方法与文件路径 |
| `POST /ai-config` | 保存 `fallback_models` / `timeout_s` / `reasoning_effort`，可选 `primary_model`（写入宿主 secrets.json） |

## 五个模块

| 编号 | 模块 | 主要内容 |
| --- | --- | --- |
| 00 | 宏观速览 | 回答三问：变化雷达 / 五类驱动 / A股映射，规则层 + AI 措辞 |
| 01 | 美国货币政策与利率 | 名义收益率、TIPS 实际收益率、盈亏平衡通胀、政策利率预期 |
| 02 | 全球流动性与汇率 | DXY / USDJPY / USDCNH、NFCI、WALCL / 准备金 / ON RRP / TGA、信用利差、VIX |
| 03 | 商品与避险资产 | 现货金、COMEX 金银、WTI / Brent、COMEX 铜、IMF 商品指数 |
| 04 | 美国经济基本面 | 非农 / 失业率 / 时薪、CPI / 核心 CPI / 核心 PCE 同比、零售 / 工业产出 / 信心 / 新屋开工 / GDP |
| 05 | 中国宏观与A股映射 | 社融 / M1 / M2、PPI 购进、PMI 与新订单、中美国债收益率与利差、A股指数 / 成交额 / 行业强弱 |

模块 02–05 由后端 `MODULES` 清单驱动前端渲染（图表、读数表、口径说明），
前后端不各维护一份图表清单。不同量纲的合图统一按起点归一为 100 后比较方向。

## 数据与口径

- FRED `fredgraph.csv`（免密钥，约 40 条）、美国财政部 TIPS 实际收益率曲线 XML、
  WeStock CLI（外汇/商品日K：`fxDINIW / fxUSDJPY / fxCNH / fuGC / fuSI / fuCL / fuHG / fuZQ`；
  结构化宏观：`cn_financing / cn_fundquantity / cn_cpi_ppi / cn_pmi / cn_yield_curve / us_fed_netliquidity / us_usd_index`）、
  gold-api 现货金、宿主本地 `kline_daily` / `kline_index_daily` / `ext_hy_ths` 只读 parquet。
- 各序列保留自身发布日期与 `stale_days`；WeStock 结构化宏观带 `INFO_DATE` 公告日，
  公告日未到的统计期直接丢弃；拒绝未来日期；当日未完成 bar 一律剔除；
  单源失败回退上次缓存并标记 `stale`，不插值、不伪造。
- 混合频率分别用日频近 20 交易日 / 周频近 4 周 / 月频近 3 月 / 季频近 2 季；
  收益率与利差用 bp，同比与百分点用 `diff`，价格/指数用 %。
- 派生口径全部为确定性算术：CPI / 核心 CPI / 核心 PCE 为 12 期同比，非农新增为 1 期差分，
  中美利差只在共同交易日上做差；`fuZQ` 隐含政策利率按 `100 − 价格` 换算。
- 明确缺失、不以推测值冒充：CME FedWatch 概率（403 且条款禁抓）、通胀掉期、
  2Y breakeven、ISM PMI（NAPM 已停用）、LME 铜 / Brent 期货历史 K 线（`hf_` 仅实时报价）、
  两融余额、沪深300 本地指数池。

缓存与安装文件都在 `data/`（私有仓库忽略）：`data/macro/snapshot.json`、
`data/macro/explanation.json`、`data/extensions/macro.cockpit/`。换机只需重新上传 ZIP。

## 缓存与刷新（stale-while-revalidate）

快照落盘在 `data/macro/snapshot.json`，`GET /snapshot` 命中缓存直接返回（实测约 17ms）。
缓存 TTL 6 小时；过期后**先立即返回已落盘快照**，同时后台单线程刷新，页面顶部显示
「后台刷新中」并轮询 `/status`，刷新完成后自动换上新快照。只有点击「刷新数据」
（`POST /refresh`）才同步等待 57 个数据源取数（约 19s）。首次安装或缓存损坏时
才必须同步取一次。这样切换页面永远不会卡在外部数据源上。

## 三期：图表交互、模块级解读与 AI 模型降级链

### 坐标轴与单位
- 顶部三张卡改用 `AxisSparkline`：纵轴最小值/中值/最大值 + 单位（指数点 / % / 美元每盎司），横轴首尾日期 + 变化窗口，下面另有一行「纵轴 … · 横轴 日期」说明。
- 模块 `LineChart` 纵轴 5 个刻度、横轴 5 个日期刻度与网格，图上方标「纵轴 · %」或「纵轴 · 起点=100」，下方标「横轴 · 日期（起止）」，图例保留单位后缀。

### 时间范围缩放
每个模块顶部一条共享 `TimeRangeBar`：预设 `1 年 / 3 个月 / 1 个月 / 20 天`，两个滑杆分别控制窗口长度（7 天起）与历史回看平移（scroll bar）。默认看一年；可拖到最近三个月或最近 N 天观察收益率、通胀与利差的日级变化。窗口按**日历天**截取，模块内所有图表共用同一 `anchor`（模块最晚日期），避免不同发布节奏的图表错位；月频至少保留 3 个点、周频 4 周、季频约 400 天，防止缩放后空白。

### 结构性观察与模块级 AI 解读
`macro_rules.build_module_facts()` 为每个模块生成规则 facts（读数 + 口径 + 结构性观察），`POST /explain` 的 `scope=module` 用独立固定 schema 补充措辞，页面每个模块下方都有「AI 解读 · 本模块」并展示规则证据、隐含假设和 AI 文本。全局与模块级解读按 `facts hash + scope` 分别落盘在 `data/macro/explanation.json`。

两条专门回答的结构性问题：
- **中美 2Y / 10Y 利差相对关系**：用共同交易日的确定性算术给出两端利差变化与当前 2Y−10Y 差值，说明隐含假设是「短端政策利率路径差主导、长端增长/通胀/期限溢价预期差相对收敛」，不等于对长期增长更乐观，也不等价于人民币或 A 股方向信号。
- **人民币升值与出口链归因**：USD/CNH 下行时明确人民币升值对出口链是汇兑与报价竞争力逆风；规则层已从 `受益` 中剔除出口链并改列 `承压`。若出口读数强劲应归因于外需/份额/产品结构，本页未接入出口金额序列，不做数值断言。同时修正了「美元指数走强 → 出口链受益」与人民币升值并存时自相矛盾的规则输出。

### AI 解读配置与主备模型降级
页面「AI 解读配置」栏目可见可改：主模型（设置 → AI 接入 / `secrets.json` 的 `ai_model`）、备用模型链、单模型超时、推理档，以及完整「配置方法」与文件路径。扩展自身配置落盘 `data/macro/ai_config.json`；也可用 `secrets.json` 的 `ai_fallback_models` 统一配置。

宿主 `generate_ai_text` 新增**单次调用级** `model` / `reasoning_effort` 覆盖（不改全局配置），`macro_ai._call_chain()` 按 `hy4 → hy4-flash` 逐个尝试，每个模型有硬超时，超时/报错/JSON 不合规自动切下一个，返回 `attempts` 供页面展示「哪个模型超时、哪个成功」。

> 实测根因：Hy4 / Hy4-flash 是推理模型，复杂结构化 prompt 下不关思考时 1600 个输出 token 会全部被 `reasoning_tokens` 吃掉、正文为空；放开上限则约 90s 才出正文，前端 150s 超时。解读请求用 `reasoning_effort=none` + 适度输出上限后，全局解读约 7.3s、模块解读约 2.5s，且降级链仍由单模型 25s 硬超时兜底。
