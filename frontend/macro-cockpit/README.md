# 全球宏观驾驶舱（托管扩展包一期）

页面路由 `/macro`，侧栏位于「看板」与「自选」之间。所有后端接口位于
`/api/extensions/macro.cockpit/`，由托管包 `setup(registrar)` 注册，
不进入主仓路由表，也不声明任何核心 Provider dataset。

## 构建与安装

```bash
cd frontend/macro-cockpit
python3 build.py 1.0.0     # → packages/macro-cockpit-1.0.0.zip
```

在「设置 → 导入与备份」上传 ZIP，确认来源可信后安装，**重启后端**再刷新浏览器。
导航顺序由主仓 `frontend/src/lib/navOrder.ts` 的 `/macro` 基准位决定。

## 目录

- `extension.yaml` — 托管包清单（id `macro.cockpit`，v1 契约）
- `backend/macro_store.py` — 取数、落盘缓存、as-of / fail-closed 口径
- `backend/macro_rules.py` — 规则解释层（变化雷达 / 五类驱动 / A股映射）
- `backend/macro_ai.py` — AI 结构化 JSON harness（白名单校验、缓存、降级）
- `backend/extension.py` — 路由与 `startup(context)`
- `frontend/src/` — Page Pack SDK v1 自包含页面，`build.py` 打包为 `extension.mjs`

## 接口

| 接口 | 说明 |
| --- | --- |
| `GET /status` | 就绪状态、缓存年龄 |
| `GET /snapshot` | 序列 + 卡片 + 规则 facts + 已缓存 AI 解读 |
| `POST /refresh` | 强制刷新全部数据源 |
| `POST /explain` | 生成或复用 AI 结构化解读（`{"force": true}` 重新生成） |

## 数据与口径

- FRED `fredgraph.csv`（免密钥）、美国财政部 TIPS 实际收益率曲线 XML、
  WeStock CLI（`us_usd_index` / `fuZQ` / `fuGC`）、gold-api 现货金。
- 各序列保留自己的发布日期与 `stale_days`；拒绝未来日期；WeStock 当日未完成
  K 线一律剔除；单源失败回退上次缓存并标记 `stale`，不插值、不伪造。
- 变化口径：日频近 20 个交易日，收益率用 bp，价格/指数用 %。
- CME FedWatch 概率、通胀掉期、2Y 盈亏平衡通胀率不可得，明确展示缺失或替代口径；
  `fuZQ` 隐含政策利率按 `100 − 期货价格` 换算并标注来源。

缓存与安装文件都在 `data/`（私有仓库忽略）：`data/macro/snapshot.json`、
`data/macro/explanation.json`、`data/extensions/macro.cockpit/`。换机只需重新上传 ZIP。
