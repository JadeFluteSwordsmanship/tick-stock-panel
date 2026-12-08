# 全球宏观驾驶舱（托管扩展包 · 二期）

页面路由 `/macro`，侧栏位于「看板」与「自选」之间。所有后端接口位于
`/api/extensions/macro.cockpit/`，由托管包 `setup(registrar)` 注册，
不进入主仓路由表，也不声明任何核心 Provider dataset。

## 构建与安装

```bash
cd frontend/macro-cockpit
python3 build.py 1.1.3     # → packages/macro-cockpit-<version>.zip
```

在「设置 → 导入与备份」上传 ZIP，确认来源可信后安装，**重启后端**再刷新浏览器。
升级必须提升 `extension.yaml` 的版本号（同版本不同内容会被拒绝）；回退用扩展管理的
「回退」操作。导航顺序由主仓 `frontend/src/lib/navOrder.ts` 的 `/macro` 基准位决定。

## 目录

- `extension.yaml` — 托管包清单（id `macro.cockpit`，v1 契约）
- `backend/macro_store.py` — 取数、派生、落盘缓存、as-of / fail-closed 口径、模块清单
- `backend/macro_local.py` — 只读本地 parquet 计算 A 股内部结构
- `backend/macro_rules.py` — 规则解释层（变化雷达 / 五类驱动 / A股映射）
- `backend/macro_ai.py` — AI 结构化 JSON harness（白名单校验、缓存、降级）
- `backend/extension.py` — 路由与 `startup(context)`
- `frontend/src/` — Page Pack SDK v1 自包含页面，`build.py` 打包为 `extension.mjs`

## 接口

| 接口 | 说明 |
| --- | --- |
| `GET /status` | 就绪状态、版本、缓存年龄 |
| `GET /snapshot` | 66 条序列 + 卡片 + 模块清单 + 本地 A 股结构 + 规则 facts + 已缓存 AI 解读 |
| `POST /refresh` | 强制刷新全部数据源 |
| `POST /explain` | 生成或复用 AI 结构化解读（`{"force": true}` 重新生成） |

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
