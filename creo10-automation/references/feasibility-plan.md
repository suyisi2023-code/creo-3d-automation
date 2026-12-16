# DeepSeek Harness 接入 Creo Parametric 10.0 自动化 Skill 可行性方案

> 版本 v1.0 ｜ 2026-11-28 ｜ 面向技术评审与项目立项
> 蓝本：`wzyn20051216/solidworks-automation-skill`（MIT，v2.0.1/v2.1.0）
> 目标平台：Creo Parametric 10.0.0.0（build 2023073），Windows x64
> 宿主框架：DeepSeek Harness（下称 DSH）
> 本机取证：`D:\creo-poc`（已在运行的 Creo.JS 桥 POC）+ 本方案附录 A 的实测清单

---

## 0. 结论速览（TL;DR）

| 问题 | 结论 |
|---|---|
| 技术上是否可行 | **可行**。自然语言 → 参数修改 → 再生 → 导出 STEP/PDF 的闭环，本机已有可复现的最小验证（Creo.JS 桥 + 质量属性 + 导入特征加减料 + STEP 导出 + OCP 体积互证） |
| 主通道怎么选 | **双通道**：POC 期走 **Creo.JS 内嵌 WebServer**（零新增依赖、已跑通）；正式产品走 **J-Link 异步连接**（官方 API、能力面最全），但 **本机尚未安装 J-Link 组件与 JDK**，必须在阶段 0 做安装验证 |
| 风险最高的一环 | 不是 AI，而是 **Creo 侧能力缺口**：`CreateFeature` 在 Creo.JS 中未实现、`pfcIntfNeutral` 未实现、裸 `RetrieveModel` 失效、STEP 路径 ≤32 字符等（附录 C 全部为实测结论），必须用"能力矩阵 + 补偿通道"消化 |
| 建议排期 | 阶段 0 环境验证 0.5–1 周 → 阶段 1 核心链路 1–2 周 → 阶段 2 能力扩展 2–3 周 → 阶段 3 Harness 集成 1–2 周 → 阶段 4 高级功能 3–4 周，合计 **8–10 周** |
| 立项建议 | **立 POC**，2 周内以"改参 → 再生 → 出图/出 STEP → 证据包"一条链路作为 go/no-go 判据；J-Link 安装与特征创建能力是唯二需要提前拍板的前提 |

一句话：**这件事的难点不在"让大模型说话"，而在"让 Creo 老老实实承认自己做完了"** —— 这正是 SolidWorks-Automation-Skill 的全部价值所在，也是本方案的主线。

---

## 1. 项目背景与目标

### 1.1 为什么参考 SolidWorks-Automation-Skill

SolidWorks 那条路线已经趟出了"AI 操作桌面 CAD"的三个非显然结论，直接决定 Creo 方案的设计：

1. **"工具调用成功"不等于"任务成功"**（`Tool success is not treated as task success.`）。
   CAD 的 API 大量返回 `S_OK` 而模型并未改变：选择集为空、特征被压缩、再生失败但返回值仍是 0、导出写了 0 字节文件。若 Agent 以"调用没报错"为完成判据，就会稳定地产出**假成功**。
2. **必须有独立的执行核（Execution Core）**，把状态机、能力路由、验证、恢复、证据、留痕从 Agent 手里拿走。Agent 只负责"想"，不负责"判"。
3. **能力必须分级并带版本**。同一个 API 在 SW2022 能跑、在 SW2024 抛异常（该仓库用 `blocked_revisions: 34.1.1` 直接封禁 `ISetHoldLines`）。Creo 的版本漂移同样剧烈（本机 10.0.0.0 build 2023073 上 `GetMassProperty()` 直接抛 `XToolkitGeneralError`，只有 `GetMassPropertyWithDensity` 通道可用）。

把这三条搬到 Creo，本方案的骨架就已经和"让 LLM 写几段 VB 宏"彻底区分开了。

### 1.2 目标

实现闭环：

```
自然语言 → 意图解析 → 任务拆解 → 工具调用 → Creo 执行 → 结果验证 → 证据交付
```

拆成可验收的四条：

| 编号 | 目标 | 验收口径 |
|---|---|---|
| G1 | 自然语言驱动参数化改型 | "把这件齿轮齿数改成 24、齿宽 30，再生并导出 STEP" 一句话完成，产物体积与 OCP 独立重建互证偏差 ≤0.5% |
| G2 | 只读信息问答 | 参数表 / 尺寸 / 特征树 / 装配结构 / BOM / 质量属性 可查，且每条结论带来源（模型名+参数名+单位） |
| G3 | 工程图与导出 | 视图生成、标注、PDF/DXF/STEP/IGES 导出，落盘文件通过"本轮新增"门禁 |
| G4 | 破坏性操作可审计可回滚 | 覆盖保存、删除特征、批量导出前必须确认；每次运行留 `run_id` + 证据包 + `trail.txt` |

**非目标（明确排除）**：曲面造型自由建模、模具分型、NC 刀路生成、仿真求解、PDM/Windchill 集成。这些在 Creo 里是独立产品线，接进来会让 POC 失焦。

### 1.3 成功判据（项目级）

- 12 条名义场景（nominal）首次通过率 ≥90%；
- **逃逸的假成功（escaped false completion）= 0**：即"系统报告完成但产物不对/不存在"的次数必须为零；宁可报 `blocked`；
- 单条链路（改参→再生→导出）端到端 ≤180 s（不含 Creo 冷启动）；
- 任何失败都能落到 10 类 `ErrorKind` 之一并给出恢复建议，不允许"未知错误"。

---

## 2. 参考架构对标（SolidWorks vs Creo）

### 2.1 对象模型映射

| 能力域 | SolidWorks（COM） | Creo · J-Link（Java pfc*） | Creo · Pro/TOOLKIT（C） | Creo · Creo.JS（本机桥） | 置信度 |
|---|---|---|---|---|---|
| 会话连接 | `SldWorks.Application` / `ISldWorks` | `pfcAsyncConnection`（异步）/ 进程内同步 | `ProEngineerStart` / `ProSession` | 页面内 `Creo.JS WebServer` → `POST :8790/api` | J-Link 待验证；桥 **实测** |
| 打开模型 | `OpenDoc6` | `pfcSession.RetrieveModel` / `RetrieveModelWithOpts` | `ProMdlRetrieve` | `open`（内置双通道回退） | **实测** |
| 模型对象 | `ModelDoc2` | `pfcModel` → `pfcPart` / `pfcAssembly` / `pfcDrawing` | `ProMdl` / `ProPart` / `ProAssembly` / `ProDrawing` | `S.ListModels()` 的 JS 数组元素 | 部分实测 |
| 特征树 | `FeatureManager` / `IFeature` | `pfcFeature` / `pfcFeatureOwner` | `ProFeature` + `ProSolidFeatVisit` | `eval` 遍历 pfc 面 | 待验证 |
| 参数 | `IParameter` / `CustomPropertyManager` | `pfcParameter` / `pfcParameterOwner` | `ProParameter` + `ProParameterValueGet/Set` | `params` / `param_get` / `param_set` | **实测** |
| 尺寸/关系 | `IDimension` / `EquationMgr` | `pfcDimension` / `pfcRelation` | `ProDimension` / `ProRelation` | 需 `eval` 走 pfc | 待验证 |
| 装配/BOM | `AssemblyDoc` / `Component2` | `pfcAssembly` / `pfcComponent` / `pfcComponentPath` | `ProAssembly` / `ProAsmcomp` | `eval` | 待验证 |
| 工程图 | `DrawingDoc` / `View` | `pfcDrawing` / `pfcView` / `pfcDrawingCreate` | `ProDrawing` + `ProDrawingView` | `eval` 走 `pfcDrawing` | 待验证 |
| 导出 | `SaveAs` / `ExportPDF` | `pfcExport3D` / `pfcIntfStep` / 2D 导出指令 | `ProOutput` / `ProPlotfile` | `export_step`（落盘为 `.stp`） | STEP **实测**；PDF 待验证 |
| 质量属性 | `IMassProperty` | `pfcSolid` 质量属性方法 | `ProSolidMassPropertyGet` | `mass_props2`（WithDensity，唯一可靠） | **实测** |
| 再生 | `EditRebuild3` | `pfcSolid` 再生 | `ProSolidRegenerate` | `regen` | **实测** |
| 单位/模板 | 文档模板 | 模板 `.prt` + `template_solidpart` | 同上 | `create_part` 默认 **inch**（坑） | **实测** |
| 审查/检查 | 无内建（靠第三方） | — | ModelCheck（独立工具） | `eval` → `S.ExecuteModelCheck` | **实测** |

### 2.2 可迁移的架构对标（比 API 映射更重要）

| SolidWorks Skill 的做法 | Creo 版对应做法 | 迁移难度 |
|---|---|---|
| `capabilities.yaml`：`backend_catalog` + `operation_routes` + `capabilities(level/verified_versions/limitations/allowed_modes)` | 同构改写：后端 = `creojs` / `jlink` / `otk` / `manual`；`verified_versions: [10.0.0.0/2023073]`；`limitations` 直接抄本机 14 条实测坑 | 低（换数据即可） |
| Execution Core 六模块（state / capability / trace / verification / recovery / execution） | 同构，且本机 `D:\creo-poc\kernel` 已有 state/capability/verification/recovery/trace/gate 六件套原型 | 低 |
| `verification` 归一化 `pass/warn→PASS`、`fail→FAIL`、`blocked→BLOCKED`，聚合优先级 `BLOCKED>FAIL>WARN>PASS`，顶层 PASS 不得覆盖 required check 的 FAIL | 原样照搬（这是"防假成功"的核心不变量） | 低（纯逻辑） |
| 10 类 `ErrorKind` + 6 种 `RecoveryDecision` + `DEFAULT_MAX_RETRIES=2`，只决策不执行 | 原样照搬，映射表见附录 C | 低 |
| `Trace` append-only JSONL，写失败不影响执行 | 照搬；Creo 侧另加 `trail.txt`（Creo 自带的命令日志）作为第二证据源 | 低 |
| `producedThisRun` 三值门禁（true/false/null）核对产物是否本轮新增或内容变化 | 照搬；Creo 侧用 文件哈希 + mtime + `trail.txt` 命令行三重交叉 | 中 |
| 43 场景评测（12 nominal + 31 robustness） | 先做 12 nominal + 8 robustness，跑通再补 | 中 |
| 五层架构（Agent → Skill/MCP/CAD Studio → Execution Core → Backend Router → Tools → CAD → Verification/Recovery/Evidence） | 保留五层，但把 "CAD Studio 桌面台" 换成 **FastAPI 中间服务 + 串行会话队列**（Creo 单实例、单会话，天然要求串行化） | 中 |

> **关键差异**：SolidWorks 是**进程内 COM**，一个 Python 进程就能直接持有 `SldWorks.Application`；Creo 是**独立进程 + 多种连接范式**，必须先决定"谁连着谁"。这个差异决定了本方案的中间服务层不是可选的装饰，而是必需品 —— 它同时承担"连接持有者""串行锁""能力路由""证据收集"四件事。

---

## 3. 技术栈与接口选型

### 3.1 四条通道的真实对比（含本机实测状态）

| 通道 | 形态 | 能力面 | 本机现状（2026-11-28 实测） | 结论 |
|---|---|---|---|---|
| **J-Link 同步** | Java 类库，jar 由 Creo 内嵌 JVM 加载 | 最全（pfc 全家桶） | **未安装**：`Common Files` 下无 `jlink` 目录、全盘无 `jlink.jar`、无系统 JDK（仅 gpost 自带 jre） | 正式产品首选，**需阶段 0 安装验证** |
| **J-Link 异步** | 外部 JVM + `pfcAsyncConnection` 连运行中的 Creo | 与同步同面 | 同上，未验证 | **推荐**：外部进程模型，天然适配 Python/FastAPI 架构 |
| **Pro/TOOLKIT** | C/C++ DLL，注册进 Creo | 最底层、最全 | **SDK 缺失**（`protoolkit\includes` 不存在，只有 `protk_appls`/`otk_appls` 示例）；**本机无 MSVC** | **排除**：需装 SDK + VS 2022，投入产出比最差，且要维护 ABI |
| **WebLink** | 浏览器端 JS（`Pro/Web.Link`） | 窄；Creo 4 起被 Creo.JS 取代 | 仅 `weblinkdoc` + `weblinkexamples` + PDF | 不采用（已被 Creo.JS 覆盖） |
| **Creo.JS 内嵌 WebServer** | 页面内 JS + HTTP，`POST 127.0.0.1:8790/api` | 中高（pfc 子集；`CreateFeature`、`pfcIntfNeutral` 未实现） | **已跑通**：`serve.py`（8765，PID 32160 在跑）+ `creojs.js` 影子副本（29 处 `alert` 改 `breport`）+ `config.pro` 已配 | **POC 立即开工的通道** |
| "Creo REST API" | — | — | — | **不成立**：Creo Parametric 桌面版无官方 REST；REST 化要靠我们自己的 FastAPI 层 |

> 澄清一个常见误解：网上说的 "Creo REST" 多指 Windchill / ThingWorx / Creo Model-Based Definition 的云服务，与本机桌面 Creo 无关。**本方案里的 "HTTP 接口" 全部由我们自建的 FastAPI 中间层提供。**

### 3.2 选型决策

**决策 D1（双通道）**：抽象一个 `Channel` 适配器接口，同一套能力矩阵支持多后端：

```python
class Channel(Protocol):
    def connect(self, opts) -> SessionInfo: ...
    def call(self, op: str, args: dict, timeout_s: float) -> dict: ...
    def health(self) -> Health: ...
    def close(self) -> None: ...
```

- `CreoJsChannel`：`POST http://127.0.0.1:8790/api`，body `{"op": ..., ...}`；**已实测**。
- `JLinkChannel`：`jpype.startJVM(classpath=[jlink.jar])` → `pfcAsyncConnection.connect(...)` → 包装成同一 `call(op, args)` 语义；**待验证**。
- `OtkChannel`：**不在 POC 范围**（无 MSVC）。
- `ManualChannel`：`trail.txt` 回放 / mapkey 触发（兜底，零开发但脆弱）。

这样做的收益：**能力矩阵写一次，后端可换**。当 J-Link 装好且验证通过，把 `creojs` 降级为 fallback，业务代码零改动 —— 这正是 SolidWorks 那个仓库 `backend_catalog` + `operation_routes` 的设计意图。

**决策 D2（AI 框架职责边界）**：DSH 只做三件事 —— 意图识别、任务拆解、工具调用编排；**不做**几何判断、不做成功判定、不直接读写模型。判定权在服务层的 `verification` + `gate`。

**决策 D3（中间服务层）**：Python **FastAPI** 暴露 HTTP，同时以 **MCP server** 形态注册进 DSH（`mcp__creo10__*`）。

⚠️ 本机现状：bundled Python 3.12.14 与 `D:\creo-poc\.venv`（cadquery 2.8.0 / cadquery-ocp 7.9.3.1.1）**均未安装** fastapi / uvicorn / pydantic / httpx / jpype / mcp。两条路：

- **快路（零依赖）**：沿用 `serve.py` 的 `http.server` + 标准库，先打通链路；缺点是手写路由与校验。
- **正路**：`pip install fastapi uvicorn pydantic httpx jpype1 mcp`（需要联网），一次性成本约 10 分钟。

建议：阶段 0 先试"正路"，pip 不通就用"快路"顶上，**不让依赖问题阻塞 POC**。

### 3.3 版本与依赖清单

| 组件 | 版本/路径 | 备注 |
|---|---|---|
| Creo Parametric | 10.0.0.0 build 2023073，`C:\Program Files\PTC\Creo 10.0.0.0` | `parametric.exe` 42.6 MB；启动脚本 `D:\creo-poc\jsbridge\parametric.bat` |
| config.pro | `D:\creo-poc\jsbridge\config.pro` | 已含 `web_browser_homepage`、`mass_property_calculate automatic`、`template_solidpart ... mmns_part_solid_abs.prt` |
| 桥静态服务 | `D:\creo-poc\jsbridge\serve.py` → 127.0.0.1:**8765** | DSH 捆绑 Python 常驻；`/cmd` 长轮询（1.2 s）消费 `cmd.txt` |
| 桥 API | 页面内 WebServer → 127.0.0.1:**8790**/api | 仅 Creo 运行时可用 |
| 几何引擎 | `D:\creo-poc\.venv\Scripts\python.exe`（Python 3.12.14 + cadquery 2.8.0） | 用于 cutter 合成与 OCP 体积互证，**不要用 bundled python** |
| 证据日志 | `D:\creo-poc\logs\evidence.jsonl`、`logs\bridge_report.jsonl` | append-only |
| ModelCheck | `eval` → `S.ExecuteModelCheck`，报告落 `D:\creo-poc\out\mc_report` | 外部 bat 版是死路（静默退出），已实测 |

---

## 4. 系统架构设计

### 4.1 全局数据流

```
┌──────────────────────────────────────────────────────────────────────┐
│ ① 交互层   DSH Web GUI (127.0.0.1:65064) / CLI / 定时任务             │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ 自然语言
┌───────────────────────────────▼──────────────────────────────────────┐
│ ② 编排层   DSH Agent（deepseek-flash）                                │
│   意图解析 · 任务拆解 · 工具选择 · 结果转述 · 破坏性操作向人确认        │
│   持有：creo10-automation Skill（SKILL.md + references/*.md）         │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ MCP: mcp__creo10__<tool>  (JSON Schema)
┌───────────────────────────────▼──────────────────────────────────────┐
│ ③ 工具层   FastAPI / MCP server（creo10-mcp）                         │
│   /connect /model /param /feature /export /drawing /check /verify      │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ 进程内调用（同进程，非网络）
┌───────────────────────────────▼──────────────────────────────────────┐
│ ④ 执行核   Execution Core                                            │
│   state ─ capability ─ policy ─ execute ─ verify ─ recover ─ gate     │
│   RunStatus: created→running→verifying→retrying→(completed|blocked)    │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ Channel.call(op, args)
┌───────────────────────────────▼──────────────────────────────────────┐
│ ⑤ 适配层   Channel                                                    │
│   CreoJsChannel(8790) │ JLinkChannel(async) │ OtkChannel(排除) │ Manual│
└───────────────────────────────┬──────────────────────────────────────┘
                                ▼
┌──────────────────────────────────────────────────────────────────────┐
│ ⑥ Creo 会话   parametric.exe / xtop.exe（单实例，串行占用）           │
│   零件 .prt · 装配 .asm · 工程图 .drw · ModelCheck · 许可证 nmsd      │
└───────────────────────────────┬──────────────────────────────────────┘
                                ▼
   产物：.stp/.step · .iges · .stl · .pdf · .dxf · mc_report
   证据：evidence.jsonl · trail.txt.1..N · 产物哈希/mtime · OCP 互证报告
```

### 4.2 各层职责与边界

| 层 | 职责 | 明确不做 | 失败时 |
|---|---|---|---|
| ① 交互 | 接收指令、展示证据包、二次确认 | 不解析 CAD 语义 | 提示重述 |
| ② 编排 | 拆解为工具序列、组织自然语言回答 | **不判定成功**、不碰文件 | 把 `blocked` 转述给人 |
| ③ 工具 | 参数校验、鉴权、路径白名单、会话串行锁、组装 envelope | 不做几何推理 | 返回 `invalid_argument` |
| ④ 执行核 | 状态机、能力路由、重试/降级决策、验证聚合、门禁 | **不自己调 CAD**（只发决策） | 落 `error_kind` + `recovery` |
| ⑤ 适配 | 协议转换、连接保活、超时、错误码翻译 | 不解释业务 | 抛 `backend_unavailable` |
| ⑥ Creo | 真正改模型 | — | 由 ⑤ 翻译异常 |

### 4.3 六个关键设计决策（及理由）

| 编号 | 决策 | 理由 |
|---|---|---|
| D1 | Channel 适配器可插拔 | Creo 的接口生态注定"没有唯一正解"；本机 J-Link 未装、Creo.JS 能用，必须能换后端而不改业务 |
| D2 | 验证放在服务层，不在 Agent | Agent 会"自我说服"；几何互证必须是独立算子的确定性计算（OCP 重建体积 vs Creo 导出体积，容差 0.5%） |
| D3 | 只读默认 + `dry_run` 默认 true + 破坏性操作 `confirm_token` | 一次误覆盖 `.prt` 的代价远大于多问一句 |
| D4 | 单会话串行队列（`asyncio.Lock` + 队列），超时 180 s | Creo 单实例；并发调用会导致选择集串台、再生踩踏 |
| D5 | 证据三重交叉：`trail.txt` + JSONL + 产物哈希/mtime | 单一证据可伪造/可遗漏；三重交叉才能支撑 `producedThisRun=true` |
| D6 | 能力分级 L0–L3 + `verified_versions` 锁死 10.0.0.0/2023073 | 换 build 就可能翻车（本机已踩 `GetMassProperty` 抛异常） |

### 4.4 运行状态机

```
created ──▶ running ──▶ verifying ──┬─▶ completed        (verification PASS 且无 required FAIL)
   │            │                    ├─▶ retrying ──▶ (≤2 次) ──▶ completed | blocked
   │            │                    └─▶ blocked          (BLOCKED 优先于 FAIL/WARN/PASS)
   │            └─▶ failed            （不可恢复：invalid_argument / policy_blocked / fatal）
   └─▶ blocked（前置条件不满足：environment_missing / capability_gap）
```

不变量（照搬 SolidWorks 版，全部为硬约束）：

1. `completed` **必须**有至少一条 `verification` 记录，且无任何 required check 为 FAIL/BLOCKED；
2. 顶层 PASS **不得**覆盖任一 required check 的 FAIL（防"平均分掩盖事故"）；
3. `blocked` 永远向上传播，不允许被降级为 warn；
4. 重试上限 2 次，超限即 `blocked` 并交还 Agent 重规划（`replan_required`）；
5. `trace` 写失败不得中断执行（证据降级但不阻塞）。

---

## 5. 核心功能模块（Skill 能力定义）

能力分级沿用 SolidWorks 仓库语义并本地化：

- **L0 不可用**：通道无此能力（如 Creo.JS 的 `CreateFeature`）
- **L1 实验**：能跑通但不保证，需人工复核
- **L2 稳定**：本机回归通过，可用于生产
- **L3 受门禁**：稳定但带前置检查（如导入件必须水密）

| # | 模块 | 能力 | 通道 | 验证方式 | 等级 |
|---|---|---|---|---|---|
| M1 | **环境连接** | 启动/附着 Creo；版本探测；许可证存活（`nmsd.exe` 必须在）；桥健康（`ping`）；模型清单 | creojs / jlink | `ping`+`info`+进程树 | creojs **L2**；jlink **L0→L2 待验** |
| M1b | 生命周期 | 打开 `.prt/.asm/.drw`（双通道回退）；另存副本；关闭 | creojs `open`/`copy_model` | 返回 `via` 字段 + 模型清单 | **L2** |
| M2 | **信息读取** | 参数表、单参数、质量/体积/表面积、模型单位、特征树、装配结构、BOM | creojs `params`/`mass_props2`/`eval` | 值域合理性 + 单位校验 | 参数/质量 **L2**；特征树/BOM **L1** |
| M3 | **参数化建模** | 改参 → 再生 → 回读比对；新特征：外部 STEP 导入 ADD/CUT；模板族驱动 | creojs `param_set`/`regen`/`import_feature` | 回读一致 + `deltaV` 断言 + OCP 互证 | 改参 **L2**；导入特征 **L2**；原生建特征 **L0** |
| M4 | **工程图自动化** | 视图生成、尺寸/注释、导出 PDF/DXF | creojs `eval`（pfcDrawing） | 页数/视图数 + 文件非空 + 文本抽取抽检 | **L1（待验证）** |
| M5 | **数据导出** | STEP / IGES / STL / DXF / PDF；批量 | creojs `export_step`；2D 走 `eval` | 落盘存在 + 大小>0 + OCP 回读体积 | STEP **L2**；其余 **L1** |
| M6 | **质量与审查** | ModelCheck 分级探测、报告归档 | creojs `eval` → `S.ExecuteModelCheck` | 报告文件 + 退出码 | **L2** |
| M7 | **交付门禁** | 按任务类型核对证据完整性，出 PASS/FAIL | 服务层 `gate.py` | 证据自检 | **L2**（本机原型已有） |
| M8 | **恢复** | 桥体检、页面重载、进程重启手册、Unit 级 API 变体切换 | `recovery.py` | 恢复后 `ping` 通 | **L2** |

### 5.1 M1 环境连接（细化）

```text
creo_connect_session
  ├─ 前置检查：parametric.exe 是否在跑？8790 是否 listen？nmsd.exe 是否存活？
  ├─ 附着：channel=creojs → POST {op:"ping"} → 失败则 {op:"info"} 取版本
  ├─ 冷启动：channel=creojs 且 allow_launch → 执行 parametric.bat（受控），
  │           轮询 /cmd 消费与 8790 listen，最长 240 s
  └─ 返回：{session_id, creo_version:"10.0.0.0/2023073", channel, license:"ok",
            models:[...], bridge_uptime_s}
```

失败分支：`environment_missing`（Creo 未装/路径错）、`backend_unavailable`（8790 不响应）、`policy_blocked`（`allow_launch=false` 时请求冷启动）。

### 5.2 M3 参数化建模（最关键、也是唯一有硬缺口的地方）

Creo 的"造特征"有三条路，按可靠性排序：

| 路线 | 做法 | 优点 | 缺点 | 本机状态 |
|---|---|---|---|---|
| A. 外部 STEP + `import_feature(ADD/CUT)` | cadquery 合成闭合实体 → 导出 STEP → 导入做加料/减料 | **已跑通**，几何可控，可断言 `deltaV` | 需要 venv + cadquery；STEP 路径 ≤32 字符；非水密会退化成 0.01 mm 薄片 | **L2 实测** |
| B. 模板族 / 特征驱动器 | 预置含 suppressed 特征的 `.prt`，改参 + 抑制状态切换 + 再生 | 符合 Creo 原生习惯，无外部依赖 | 需人工预建模板，覆盖面受模板限制 | 待建 |
| C. 原生 API 建特征 | J-Link `pfcFeature` 创建 / Pro/TOOLKIT `ProFeatureCreate` | 最正统 | J-Link 未装；Creo.JS `CreateFeature` 未实现 | **L0** |

**POC 策略**：A 打底（立刻可用）+ B 扩展（覆盖 80% 常规需求）+ C 留待 J-Link 落地。

打孔（减料）标准作业流（本地已验证）：

```
recipes.py cyl r h cx cy cz → out/demo5.step（短名！）
  → recipes.py check（闭合实体自检，非水密直接拒）
  → import_feature(model, "D:/creo-poc/out/demo5.step", mode="cut", make_solid=true)
  → 断言 importOk === true 且 deltaV > 0
  → OCP 预测体积 vs Creo 实测体积，偏差 ≤0.5%
  → export_step 留档（注意落盘为 .stp）
```

### 5.3 M4 工程图自动化（风险最高的"待验证"模块）

Creo 出图的三段式：**建视图 → 标尺寸/注释 → 导出**。三段的风险依次递增：

| 段 | 做法 | 风险 |
|---|---|---|
| 建视图 | `pfcDrawing` 创建一般视图/投影视图/剖视图，需指定父视图与放置点 | 视图放置对坐标系敏感，失败常静默 |
| 标注 | 自动标注依赖 `pfcDimension`/`pfcNote`，需正确选择参照 | 参照选错 → 标到别的边；**必须人工抽检** |
| 导出 | 2D 导出指令 / `ProPlotfile` | 落盘 0 字节、字体缺失、线宽丢失 |

因此 M4 的验收不能只看"文件存在"，必须是：**页数正确 + 视图数正确 + PDF 文本层可抽取关键字（图号/材料/比例）+ 人工抽检 1 页**。这也是本方案里唯一保留"人工复核"硬门禁的模块（对应 `manual_review_required=true`）。

### 5.4 M7 交付门禁（防假成功的最后一道闸）

按任务类型定义 required checks：

| 任务类型 | 必须通过的检查 |
|---|---|
| `query`（只读问答） | 模型存在 + 字段有来源 + 单位标注 |
| `modify_param` | 回读一致 + `regen` 成功 + 质量/体积变化在预期方向 |
| `add_material` / `remove_material` | `importOk` + `deltaV` 符号正确 + OCP 互证 ≤0.5% |
| `export` | 产物本轮新增（哈希/mtime）+ 大小>0 + 可回读（STEP 用 OCP） |
| `drawing` | 页数/视图数 + 文本层关键字 + 人工复核标记 |
| `batch` | 逐件汇总 + **任一失败即整体 FAIL**（不允许"部分成功"当成功） |

`producedThisRun` 判定规则（三值）：

| 值 | 含义 | 触发条件 |
|---|---|---|
| `true` | 本轮新产出或内容变化 | 哈希变化 且 mtime 落在 run 窗口 且 `trail.txt` 有对应导出命令 |
| `false` | 未产出 | 文件不存在或哈希未变 |
| `null` | 无法判定 | 时钟漂移/文件被外部占用/证据缺失 → **按 FAIL 处理**，不允许当 PASS |

---

## 6. 核心工作流示例

### 6.1 示例 A：改参数并导出 PDF（含破坏性确认）

**用户指令**："把 `gear_pair.prt` 的齿数改成 24、齿宽 30，再生，然后出一张 A3 PDF 给我，别覆盖原文件。"

| # | 动作 | 工具 | 关键参数 | 期望结果 | 校验 | 失败处理 |
|---|---|---|---|---|---|---|
| 1 | 连接 | `creo_connect_session` | `channel=creojs`, `allow_launch=false` | `session_id`, 版本 10.0.0.0/2023073 | `ping` 通 | `backend_unavailable` → 提示先启 Creo |
| 2 | 备份 | `copy_model` | `new_name=gear_pair_run42` | 新件 | 新件在 `list_models` 中 | `verification_failed` → 中止（不冒险改原件） |
| 3 | 读前值 | `creo_get_model_info` | `include=[params]` | `Z=20, B=25` | 值域合理（Z 整数 8–200） | `invalid_argument` |
| 4 | 改参 | `creo_set_parameter` | `[{name:"Z",value:24},{name:"B",value:30}]`, `dry_run=false` | `applied:2` | — | 单参失败 → 回滚该参 |
| 5 | 再生 | `regen` | `model=gear_pair_run42` | `ok` | 再生后 `mass_props2` 体积变化方向正确 | `verification_failed` → 检查父子关系/丢失参照 |
| 6 | 回读 | `creo_get_model_info` | `include=[params,mass_props]` | `Z=24,B=30`, 新体积 | 与第 3 步比对，变化幅度在物理预期内（±30%） | 不一致 → `blocked` |
| 7 | 出图 | `creo_generate_drawing` | `template=A3`, `views=[front,top,iso]`, `export={format:pdf,path:"D:/creo-poc/out/gear_pair_run42.pdf"}` | 视图 3 个 | 页数 1，视图数 3 | 视图缺失 → `manual_review_required` |
| 8 | 导 PDF | （同上合并） | — | 文件 | 文本层含"24"与图号；大小>10 KB | 0 字节 → `verification_failed` |
| 9 | 门禁 | `gate`（内部） | `task_type=modify_param+drawing` | PASS | 6 项证据齐全 | 任一 FAIL → `blocked` |
| 10 | 交付 | — | — | 回复："已生成 `gear_pair_run42`，Z 20→24、B 25→30、体积 X→Y（+Z%），PDF 在 …；原件未动" | — | — |

**确认机制（本例未触发，但必须实现）**：若用户说"直接改原件"，第 2 步备份变成**强制**，且第 4 步需 `confirm_token`（由用户在对话中显式确认后签发，有效期 5 min，绑定 `run_id` + 模型 + 参数集）。无 token 时服务层直接返回 `policy_blocked`，并在回复里要求确认。

### 6.2 示例 B：打孔减料（走已验证的补偿路径）

**用户指令**："在 `bracket.prt` 顶面打 4 个 φ8 通孔，位置按 40×30 阵列。"

| # | 动作 | 工具/脚本 | 校验点 |
|---|---|---|---|
| 1 | 附着 + 备份 | `connect` → `copy_model(bracket_run57)` | 新件存在 |
| 2 | 读几何基准 | `get_model_info(include=[mass_props, units])` | 单位是 mm（inch 件要拒绝或换算） |
| 3 | 合成 cutter | `recipes.py cyl 4 40 30 ...` → `D:/creo-poc/out/k57.step` | 路径长度 ≤32；`recipes.py check` 闭合 |
| 4 | 导入减料 | `import_feature(mode="cut", make_solid=true)` | `importOk===true` 且 `deltaV>0` |
| 5 | 几何互证 | venv 里 OCP 重建 → 体积对比 | 偏差 ≤0.5%（本机齿轮件实测 +0.002%） |
| 6 | 留档 | `export_step` → `.stp` | 落盘名是 `.stp` 不是 `.step` |
| 7 | 证据 | `trace.log` + `gate.check` | 全绿才 `completed` |

> 第 3 步的"路径 ≤32 字符"和"必须是闭合实体"是本机实测硬坑（`XStringTooLong` / 0.01 mm 退化薄片），已写进能力矩阵的 `limitations`，Agent 无需知道，服务层强制执行。

---

## 7. 工具定义草案（Harness Tool Schema）

### 7.1 统一返回信封（所有工具共用）

```json
{
  "ok": true,
  "run_id": "r-20261128-0042",
  "status": "completed",
  "data": { },
  "evidence": [
    {"kind": "trail",     "path": "D:/creo-poc/jsbridge/trail.txt.3", "sha256": "…"},
    {"kind": "artifact",  "path": "D:/creo-poc/out/bracket_run57.stp", "bytes": 812344, "sha256": "…"},
    {"kind": "ocp_check", "expected": 867770.30, "actual": 867787.21, "delta_pct": 0.002}
  ],
  "produced_this_run": true,
  "error": null,
  "recovery": null
}
```

失败时：

```json
{
  "ok": false,
  "run_id": "r-20261128-0043",
  "status": "blocked",
  "data": {},
  "evidence": [],
  "produced_this_run": null,
  "error": {"kind": "capability_gap", "message": "CreateFeature not implemented in Creo.JS",
            "detail": {"op": "create_feature", "channel": "creojs"}},
  "recovery": {"decision": "fallback_backend", "hint": "改用 step_import 路径或切换 jlink 通道"}
}
```

`error.kind` 取值（10 类，Creo 化映射见附录 C）：`transient | invalid_argument | environment_missing | tool_unavailable | backend_unavailable | verification_failed | user_action_required | policy_blocked | capability_gap | fatal`。

`recovery.decision` 取值（6 种）：`retry | fallback_backend | replan_required | user_action_required | block | fail`。

### 7.2 工具 1：`creo_connect_session`（完整示例）

```json
{
  "name": "creo_connect_session",
  "description": "Attach to a running Creo Parametric session or start one. Returns a session_id used by every other creo tool. Fails with environment_missing when Creo is not installed and backend_unavailable when the channel does not answer.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "channel": {
        "type": "string",
        "enum": ["creojs", "jlink"],
        "default": "creojs",
        "description": "Transport used to reach Creo. creojs talks to the in-Creo JS WebServer on 127.0.0.1:8790; jlink uses the async J-Link connection."
      },
      "allow_launch": {
        "type": "boolean",
        "default": false,
        "description": "Start Creo when no session is running. Takes up to 240 s; leave false unless the user asked for a cold start."
      },
      "creo_exe": {
        "type": "string",
        "description": "Override the Creo launcher, e.g. the parametric.bat that carries config.pro. Defaults to the configured install."
      },
      "timeout_s": {"type": "number", "minimum": 5, "maximum": 300, "default": 30}
    },
    "required": [],
    "additionalProperties": false
  },
  "risk": "low",
  "mutating": false
}
```

### 7.3 工具 2：`creo_get_model_info`（完整示例）

```json
{
  "name": "creo_get_model_info",
  "description": "Read parameters, dimensions, mass properties, feature tree, assembly structure or BOM from an open Creo model. Read-only. Values are returned with their units; mass properties use the density-carrying channel because the plain variant raises XToolkitGeneralError on Creo 10.0.0.0 build 2023073.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "session_id": {"type": "string"},
      "model": {"type": "string", "description": "Model name as listed by the session, or an absolute .prt/.asm/.drw path."},
      "include": {
        "type": "array",
        "items": {"type": "string",
                  "enum": ["params", "dimensions", "mass_props", "features", "assembly", "bom", "units"]},
        "default": ["params", "mass_props"],
        "description": "Sections to return. features/assembly/bom can be large; request them only when the question needs them."
      },
      "depth": {"type": "integer", "minimum": 1, "maximum": 6, "default": 2,
                "description": "Assembly traversal depth for assembly/bom."},
      "density": {"type": "number", "exclusiveMinimum": 0,
                  "description": "Density in g/cm3 for mass_props. Omit to use the model material or 1.0."}
    },
    "required": ["session_id", "model"],
    "additionalProperties": false
  },
  "risk": "low",
  "mutating": false
}
```

### 7.4 工具 3：`creo_set_parameter`

```json
{
  "name": "creo_set_parameter",
  "description": "Write model parameters and optionally regenerate. Defaults to a dry run that reports what would change. Read back values after a real write to confirm; a 0 return code is not a confirmation.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "session_id": {"type": "string"},
      "model": {"type": "string"},
      "parameters": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "name": {"type": "string"},
            "value": {"type": ["number", "string"]},
            "unit": {"type": "string", "description": "Unit for numeric values, e.g. mm. Defaults to the model unit."}
          },
          "required": ["name", "value"],
          "additionalProperties": false
        }
      },
      "regen": {"type": "boolean", "default": true, "description": "Regenerate after writing."},
      "dry_run": {"type": "boolean", "default": true},
      "confirm_token": {"type": "string",
                        "description": "Required when the write targets the original model instead of a copy, or when the parameter list comes from an untrusted source."}
    },
    "required": ["session_id", "model", "parameters"],
    "additionalProperties": false
  },
  "risk": "medium",
  "mutating": true
}
```

### 7.5 工具 4：`creo_create_feature`

```json
{
  "name": "creo_create_feature",
  "description": "Add or remove material. Creo.JS cannot create native features, so the default method imports a closed STEP body as an ADD or CUT feature; the volume delta is asserted after the import. Insufficient evidence leaves the run blocked rather than completed.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "session_id": {"type": "string"},
      "model": {"type": "string"},
      "method": {"type": "string", "enum": ["step_import", "template_driver", "native"],
                 "default": "step_import",
                 "description": "step_import uses an externally built closed body; template_driver toggles suppressed features in a prepared template; native needs a J-Link channel."},
      "kind": {"type": "string", "enum": ["add", "cut"]},
      "geometry": {
        "type": "object",
        "description": "Shape recipe or path handed to the geometry engine (cadquery venv). For step_import the produced path must stay under 32 characters.",
        "properties": {
          "recipe": {"type": "string", "enum": ["cylinder", "box", "ring", "gear", "step_file"]},
          "params": {"type": "object"},
          "position": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
          "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
        }
      },
      "expected_delta_v": {"type": "number",
                           "description": "Predicted volume change in mm3 from the geometry engine. The run fails verification when the measured delta differs by more than 0.5%."},
      "dry_run": {"type": "boolean", "default": true},
      "confirm_token": {"type": "string"}
    },
    "required": ["session_id", "model", "kind", "geometry"],
    "additionalProperties": false
  },
  "risk": "high",
  "mutating": true
}
```

### 7.6 工具 5：`creo_export_file`

```json
{
  "name": "creo_export_file",
  "description": "Export a model to STEP, IGES, STL, DXF or PDF. The written artifact is checked for existence, size and freshness in this run; STEP is read back by an independent geometry kernel for a volume cross-check.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "session_id": {"type": "string"},
      "model": {"type": "string"},
      "format": {"type": "string", "enum": ["step", "iges", "stl", "dxf", "pdf"]},
      "path": {"type": "string",
               "description": "Absolute path inside the configured output root. Creo may normalize the extension: a .step request lands as .stp."},
      "overwrite": {"type": "boolean", "default": false,
                    "description": "Refuse to overwrite an existing file unless true or the file was produced by this run."},
      "verify": {"type": "boolean", "default": true,
                 "description": "Read the artifact back (geometry kernel for STEP/STL, text layer for PDF) before reporting success."}
    },
    "required": ["session_id", "model", "format", "path"],
    "additionalProperties": false
  },
  "risk": "medium",
  "mutating": true
}
```

### 7.7 工具 6：`creo_generate_drawing`

```json
{
  "name": "creo_generate_drawing",
  "description": "Create or update a drawing: place views from a template, add dimensions and notes, then export. Drawing output always carries manual_review_required=true until a human confirms the sheet.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "session_id": {"type": "string"},
      "model": {"type": "string"},
      "drawing": {"type": "string", "description": "Existing .drw to update; omit to create a new drawing from the template."},
      "template": {"type": "string", "description": "Sheet template, e.g. A3 or a .drw template path."},
      "views": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "type": {"type": "string", "enum": ["general", "projected", "section", "detail", "auxiliary"]},
            "orientation": {"type": "string", "enum": ["front", "top", "right", "iso", "back", "bottom", "left"]},
            "scale": {"type": "number", "exclusiveMinimum": 0},
            "position": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
          },
          "additionalProperties": false
        }
      },
      "annotations": {
        "type": "object",
        "properties": {
          "dimensions": {"type": "boolean", "default": true},
          "notes": {"type": "array", "items": {"type": "string"}},
          "balloons": {"type": "boolean", "default": false}
        }
      },
      "export": {
        "type": "object",
        "properties": {
          "format": {"type": "string", "enum": ["pdf", "dxf"]},
          "path": {"type": "string"}
        }
      }
    },
    "required": ["session_id", "model", "template"],
    "additionalProperties": false
  },
  "risk": "medium",
  "mutating": true
}
```

### 7.8 支撑工具（内部，可暴露）

| 工具 | 用途 | 风险 |
|---|---|---|
| `creo_run_check` | 跑 ModelCheck（`S.ExecuteModelCheck`），报告归档 | low |
| `creo_verify_geometry` | OCP 重建 vs 导出件体积互证（容差 0.5%） | low |
| `creo_list_artifacts` | 列出本轮产物 + 哈希 + 新鲜度 | low |
| `creo_recover` | 桥体检 / 页面重载 / 进程重启（受控） | medium |
| `creo_close_session` | 释放会话与锁，可选保存 | medium |

### 7.9 注册进 DSH 的两种形态

| 形态 | 做法 | 适用 |
|---|---|---|
| **MCP server（推荐先做）** | FastAPI 同时暴露 MCP（stdio 或 streamable-http）；在 profile 里装一个**仅配置**的 bundle，`cordis.patch.yml` 插入已安装的 `@deepseek-ai/dsh-mcp-client`，配 `serverName: creo10`、`transport: streamable-http`、`url`、`failOnStartupError: true`。工具随后以 `mcp__creo10__<tool>` 出现 | 迭代快、与语言无关、可被其它 Agent 复用 |
| 原生 DSH 插件 | 在 bundle 里 `defineTool` + zod schema，直接进 Tool Registry | 需要 DSH 内深度集成（权限、UI 卡片）时 |

验证方式：装完后直接调 `mcp__creo10__creo_connect_session`，返回 `session_id` 即通。

### 7.10 Skill 层封装（`SKILL.md` 草案）

```markdown
---
name: creo10-automation
description: 通过 Creo.JS 桥或 J-Link 控制 Creo Parametric 10 零件与工程图：读参数/质量属性、改参再生、STEP 加减料、导出 STEP/PDF/DXF、ModelCheck 与交付门禁。用于本机 D:\creo-poc 环境。
whenToUse: 任务涉及 Creo 模型、参数化改型、工程图或 STEP/PDF 导出时加载。
metadata:
  platform: Creo Parametric 10.0.0.0/2023073
  channels: [creojs, jlink]
  output_root: D:/creo-poc/out
---

## 约束（必须遵守）
- 质量属性只用带密度通道；裸 GetMassProperty 在 build 2023073 抛 XToolkitGeneralError。
- 导入 STEP 必须闭合实体；非水密会退化成 0.01 mm 薄片。
- import_feature 的 STEP 路径 ≤32 字符；导出扩展名会被归一为 .stp。
- 新件默认 inch；mm 件用 mmns_part_solid_abs.prt 复制。
- 破坏性操作先备份、再确认（confirm_token）；默认 dry_run。

## 标准作业流
读参数 → 备份副本 → 改参 → 再生 → 回读 → 验证 → 导出 → 门禁 → 交付
```

要点（与 DSH Skill 规则一致）：目录名与 `name` 必须是 kebab-case、只扫一层、`description` ≤500 字符（catalog 展示用）、`name`+`description` 必填；`whenToUse` 决定自动加载时机。放置位置按优先级：`<projectRoot>/.dsh/skills/`（100）> `.agents/skills/`（200）> 自定义目录（300）> `<dshHome>/skills/`（400）> `<agentsHome>/skills/`（500）> 内置（600）。本机已有 `C:\Users\<用户名>\.dsh\skills\creo10-ai`，新 Skill 建议并列放 `creo10-automation`，用 `write` 创建后即生效（无需重启）。

---

## 8. 实施路径与里程碑

### 8.1 阶段总览

| 阶段 | 周期 | 目标 | 交付物 | 退出判据（Go/No-Go） |
|---|---|---|---|---|
| **P0 环境与依赖** | 0.5–1 周 | 确认"能用什么通道" | 环境事实清单、通道可用性结论、依赖安装记录 | 至少一个通道能 `ping` 通并读到参数 → Go；否则 No-Go（先解决安装） |
| **P1 环境验证** | 1–2 周 | 打通最小闭环 | `connect → info → param_set → regen → export_step` 脚本 + 证据包 | 端到端跑通 3 次，STEP 体积互证 ≤0.5% → Go |
| **P2 核心接口开发** | 2–3 周 | 能力矩阵 M1–M3、M5、M7 | FastAPI 服务 + 8 个工具 + 门禁 + 错误分类 | 12 条 nominal 场景 ≥9 条通过 → Go |
| **P3 Harness 集成** | 1–2 周 | Skill + MCP 装进 DSH | `creo10-automation` Skill、MCP bundle、自然语言端到端 | 用户一句话完成"改参+导出"，Agent 不产生假成功 → Go |
| **P4 高级功能** | 3–4 周 | 工程图 M4、批量、ModelCheck、恢复 | 出图链路、批量导出、故障恢复手册 | 出图人工抽检通过率 ≥80%，假成功 = 0 → 验收 |

合计 **8–10 周**（单人或 1.5 人）。若 J-Link 安装受阻，P0/P1 走 Creo.JS，P4 之前再补 J-Link，不阻塞主线。

### 8.2 各阶段任务分解

**P0（0.5–1 周）**

1. 记录本机事实（已部分完成，见附录 A）：Creo 版本、`config.pro`、桥端口、Python 运行时、cadquery venv。
2. 判定 J-Link：`Common Files` 下有无 `jlink`；全盘搜 `jlink.jar`；有无 JDK 17。**本机结论：均无 → 需安装 Creo 的 J-Link 可选组件 + JDK**（安装包与许可证需 IT 配合，是一条外部依赖）。
3. 判定 Pro/TOOLKIT：`protoolkit\includes` 是否存在 + MSVC 是否可用。**本机结论：SDK 缺失 + 无 MSVC → 排除。**
4. 依赖安装：`fastapi uvicorn pydantic httpx`（可选 `jpype1 mcp`）；跑不通则退回 `http.server`。
5. 产出：`docs/env-facts.md` + 通道决策记录（ADR-001）。

**P1（1–2 周）**

1. `Channel` 抽象 + `CreoJsChannel`（`ping/info/list_models/open/params/param_set/regen/mass_props2/export_step`）。
2. `state.py`：会话快照、模型清单、单位识别。
3. 最小链路脚本 + 3 次重复运行记录。
4. OCP 互证脚本（venv）：STEP 回读体积 vs Creo 值，输出 `delta_pct`。
5. 产出：`poc/run_min_loop.py`、`out/*.stp`、`logs/evidence.jsonl`、`docs/P1-report.md`。

**P2（2–3 周）**

1. FastAPI 骨架：路由、pydantic 模型、路径白名单、会话锁、`run_id`。
2. 工具实现 M1–M3、M5、M7；错误码映射（附录 C）。
3. `capabilities.yaml`：后端目录 + 操作路由 + 能力等级 + `verified_versions: ["10.0.0.0/2023073"]` + `limitations`（14 条实测坑）。
4. `gate.py`：六类任务的 required checks + `producedThisRun` 三值判定。
5. 评测集：12 nominal + 8 robustness（脚本化，可重复）。
6. 产出：可运行的 MCP server、评测报告（含首次通过率）。

**P3（1–2 周）**

1. Skill 编写与落盘（`C:\Users\<用户名>\.dsh\skills\creo10-automation\SKILL.md` + `references/`）。
2. MCP bundle 安装（`plugin_manager` 或手工 patch），验证 `mcp__creo10__*` 可见可调。
3. 端到端对话测试：10 条真实用户话术，记录"是否需要澄清/是否假成功"。
4. 产出：Skill 包、bundle、对话测试记录。

**P4（3–4 周）**

1. M4 工程图：视图 → 标注 → 导出 PDF/DXF，人工复核流程。
2. 批量：多模型循环 + 汇总报告 + 任一失败即整体 FAIL。
3. ModelCheck 分级接入（报告归档 + 失败分级）。
4. 恢复：桥重载、进程重启、API 变体切换（如 `RetrieveModelWithOpts`）。
5. 产出：出图样例 3 套、批量报告、恢复手册。

---

## 9. 风险评估与应对

| # | 风险 | 概率 | 影响 | 早期信号 | 应对 | 兜底 |
|---|---|---|---|---|---|---|
| R1 | **J-Link 组件未安装**，正式通道迟迟不可用 | 高（已确认） | 高 | `Common Files\jlink` 不存在 | P0 立即走 IT 安装流程，明确"J-Link 可选组件 + JDK 17"；同时 POC 走 Creo.JS | Creo.JS 单通道先行，能力缺口用模板族/STEP 导入补 |
| R2 | 环境依赖重：Creo 冷启动 3–5 min、许可证 `nmsd.exe` 敏感 | 高 | 中 | 启动超时、`ping` 不通 | 常驻 Creo 不关；`allow_launch` 默认 false；启动脚本固定 `config.pro`；**绝不杀 `nmsd.exe`** | 提示用户手工启动，服务层只做附着 |
| R3 | 接口不稳定/版本漂移（实测 14 条坑） | 高 | 高 | 同一 op 在新 build 抛异常 | `capabilities.yaml` 锁 `verified_versions`；`limitations` 写死禁用清单；能力分级 | 降级到补偿路径（STEP 导入 / 模板族 / mapkey） |
| R4 | 原生建特征能力缺失（`CreateFeature` 未实现） | 已确认 | 高 | `capability_gap` | A 路线（STEP 加减料）+ B 路线（模板族）覆盖；C 路线等 J-Link | 明确告知用户"此形状需预建模板"，不硬做 |
| R5 | 再生失败（父子关系断、外部参照丢失、尺寸冲突） | 中 | 高 | `regen` 返回异常 / 体积不变 | 改参前备份；再生后必回读；失败即 `blocked` 不重试盲改 | 回滚到备份副本，保留现场证据 |
| R6 | **AI 误操作**（覆盖原件、删特征、批量误导出） | 中 | 极高 | 出现无 `confirm_token` 的写操作 | 只读默认 + `dry_run` 默认 true + 备份强制 + 路径白名单 + `confirm_token` 绑定 `run_id` | 原件只读挂载思路：所有写操作先 `copy_model` |
| R7 | 假成功（报完成但产物不对） | 中 | 极高 | `producedThisRun` 为 `null` 却报 PASS | 三重证据交叉 + 门禁硬 FAIL + 逃逸假成功计数纳入验收 | 宁可 `blocked`；评测里把假成功单列指标 |
| R8 | 单会话并发踩踏（选择集串台） | 中 | 中 | 偶发"改错对象" | 全局串行队列 + `asyncio.Lock` + 180 s 超时 | 队列满时拒绝新任务并提示 |
| R9 | 工程图标注不可靠 | 高 | 中 | 标到相邻边 | `manual_review_required=true` 硬门禁；只做"视图+基本尺寸"，复杂标注人工 | PDF 文本层抽检 + 人工确认 |
| R10 | STEP 路径/扩展名/单位等低级坑反复出现 | 高 | 低 | `XStringTooLong`、`.stp`、inch | 服务层强制规整（短名、扩展名归一、单位换算），不暴露给 Agent | 单测覆盖 |
| R11 | 长事务超时（大装配再生 >180 s） | 中 | 中 | 请求超时但 Creo 仍在算 | 异步任务 + 轮询 `run_id` 状态；超时不等于失败 | 提供 `creo_get_run_status` |
| R12 | 证据链被"美化"（Agent 复述不实） | 中 | 高 | 回复里有结论但无 evidence | 回复模板强制引用 `evidence[]` 路径；无证据不允许说"已完成" | 服务层在 envelope 里给 `verdict` 字段，Agent 只能转述 |

**风险应对的三条总原则**：

1. **能力不足就承认**（`capability_gap` 交还 Agent 重规划），不猜、不硬试；
2. **不确定就 `blocked`**，`blocked` 是合法且被鼓励的终态；
3. **破坏性操作永远慢一步**：备份 → 确认 → 执行 → 验证。

---

## 10. 结论

### 10.1 可行性判定

| 维度 | 判定 | 依据 |
|---|---|---|
| 技术可行 | ✅ 可行 | 本机已跑通 "连接 → 读参数/质量 → 改参 → 再生 → STEP 加减料 → 导出 → 体积互证 → ModelCheck" 的完整链路；DSH 侧工具/Skill 机制完备（MCP + Skill 目录 + 写文件即生效） |
| 工程可控 | ⚠️ 有条件可行 | 条件一：J-Link 是否可装（决定正式通道）；条件二：接受"原生建特征缺失，用 STEP 导入/模板族补偿" |
| 风险可接受 | ✅ 可接受 | 主要风险集中在"能力缺口"与"环境依赖"，两者都有明确的补偿路径和降级策略；最危险的"假成功"已有门禁设计 |

### 10.2 建议

1. **先立 POC，不立大项目**。2 周，1 条链路（改参 → 再生 → 导出 → 证据），用真实零件跑 3 次。这条链路通了，后面全是加法；不通，说明 J-Link/环境有硬障碍，及时止损。
2. **POC 期用 Creo.JS 通道，不自找麻烦**。它零依赖、已跑通；J-Link 的安装与验证并行推进，别让"等装软件"卡住进度。
3. **把 `capabilities.yaml` 当成一等公民**。14 条实测坑（附录 C）就是它的 `limitations` 字段，这是整个方案最贵的资产，比任何 prompt 都值钱。
4. **门禁先写，功能后写**。先有"什么算完成"的判定，再往里填能力；反过来做，就会得到一堆"能跑但不可信"的工具。

### 10.3 决策树

```
J-Link 能在 2 周内装上并 ping 通？
├─ 是 → 主通道 jlink（能力最全）→ Creo.JS 降为 fallback → 按 8–10 周正常推进
└─ 否 → 主通道 creojs
        ├─ 需求以"改参+导出+出图"为主？（80% 的场景）
        │   ├─ 是 → 完全可交付，M4 出图 + 人工复核即可
        │   └─ 否（需复杂新特征）→ 建模板族；模板覆盖不到的形状明确拒绝
        └─ 备份方案：J-Link 装好后热切换（Channel 抽象已就位，业务零改动）
```

---

## 附录 A：本机环境事实（2026-11-28 实测）

| 项 | 值 |
|---|---|
| Creo 安装 | `C:\Program Files\PTC\Creo 10.0.0.0`（`Parametric`、`Common Files`、`InstallManager`、`Distributed Services Manager`） |
| Creo 版本 | 10.0.0.0 build 2023073（依 Skill 记录） |
| `parametric.exe` | 42,588,640 bytes |
| J-Link | **不存在**：`Common Files` 无 `jlink` 目录；`Get-ChildItem -Recurse -Filter 'jlink*'` 无结果 |
| Pro/TOOLKIT | 仅 `protk_appls`、`otk_appls` 示例；**`protoolkit\includes` 不存在**（SDK 未装） |
| WebLink | 仅 `weblinkdoc`、`weblinkexamples`、`README.txt`、`weblinkug.pdf`、`Web_RelNotes.pdf` |
| Creo.JS | `Common Files\creojs`：`creojsdoc`、`creojsug.pdf`(2.19 MB)、`Creojs_RelNotes.pdf` |
| MSVC | **未安装**（`C:\Program Files\Microsoft Visual Studio` 与 x86 均无） |
| JDK | **无系统 JDK**；仅 `Common Files\x86e_win64\gpost\ncjlibs\jre` 自带 jre |
| 桥静态服务 | `serve.py`（PID 32160，DSH 捆绑 Python 3.12.14）监听 `127.0.0.1:8765` |
| 桥 API | `127.0.0.1:8790` —— 采样时 Creo 未运行，端口未监听（`zbcefr` 进程存活，`parametric`/`xtop` 未运行） |
| Python | 捆绑 3.12.14；`D:\creo-poc\.venv` 3.12.14 仅含 cadquery 2.8.0 / cadquery-ocp 7.9.3.1.1 |
| 缺依赖 | fastapi、uvicorn、pydantic、httpx、jpype1、mcp、pyyaml 均未安装 |
| Node | PATH 中无 node |
| config.pro | `web_browser_homepage http://127.0.0.1:8765/index.html`、`web_link_* yes`、`mass_property_calculate automatic`、`template_solidpart ...mmns_part_solid_abs.prt` |

## 附录 B：能力矩阵示例（YAML 骨架）

```yaml
backend_catalog:
  creojs:
    kind: http_js
    endpoint: http://127.0.0.1:8790/api
    verified_versions: ["10.0.0.0/2023073"]
    status: stable            # 本机已跑通
  jlink:
    kind: java_async
    requires: [jlink_component, jdk17]
    verified_versions: []
    status: unavailable       # 未安装
  otk:
    kind: c_dll
    requires: [protoolkit_sdk, msvc]
    status: excluded
operation_routes:
  mass_props:        {primary: creojs.mass_props2, fallback: []}
  param_write:       {primary: creojs.param_set,   fallback: []}
  feature_cut:       {primary: creojs.import_feature, fallback: [manual.trail_replay]}
  feature_native:    {primary: jlink.create_feature,   fallback: []}
  export_step:       {primary: creojs.export_step, fallback: [manual.trail_replay]}
  drawing_pdf:       {primary: creojs.eval_drawing, fallback: [manual.plotter]}
capabilities:
  get_mass_properties:
    level: L2
    backend: creojs.mass_props2
    limitations:
      - "bare GetMassProperty raises XToolkitGeneralError on this build; density channel only"
      - "density defaults to 1.0 when material missing"
  import_feature:
    level: L2
    backend: creojs.import_feature
    allowed_modes: [ADD, CUT]
    limitations:
      - "STEP path limited to 32 characters (XStringTooLong)"
      - "non-watertight body degrades to a 0.01 mm sheet"
      - "check importOk, not the top-level ok"
  create_native_feature:
    level: L0
    reason: "pfcFeature creation not exposed in Creo.JS"
  export_step:
    level: L2
    limitations: ["ExportIntf3D normalizes the extension to .stp"]
  generate_drawing:
    level: L1
    manual_review_required: true
```

## 附录 C：错误分类映射（Creo 版）

| ErrorKind | Creo 侧的典型触发 | 处理决策 |
|---|---|---|
| `transient` | 桥偶发超时、Creo 忙 | `retry`（≤2 次，退避 5/15 s） |
| `invalid_argument` | 参数名不存在、非法尺寸、路径越界 | `user_action_required`（问用户） |
| `environment_missing` | Creo 未安装、`config.pro` 缺、许可证失效 | `block`（提示安装/启动） |
| `tool_unavailable` | 该 op 在通道未实现（`CreateFeature`） | `replan_required`（换路径） |
| `backend_unavailable` | 8790 不响应、`pfcAsyncConnection` 连不上 | `fallback_backend` → `block` |
| `verification_failed` | 体积不符、文件 0 字节、回读不一致 | `retry`（1 次）→ `block` |
| `user_action_required` | 需确认覆盖、需选材料、需人工看图纸 | `user_action_required` |
| `policy_blocked` | 无 `confirm_token` 的破坏性写、路径不在白名单 | `block`（向用户要授权） |
| `capability_gap` | 原生建特征、曲面、仿真等 | `replan_required`（交还 Agent） |
| `fatal` | Creo 崩溃、许可证掉线、进程消失 | `fail` + 人工介入 |

**实测教训清单（14 条，进 `limitations`）**

1. 质量属性只用 `mass_props2`（带密度）；裸 `GetMassProperty()` 抛 `XToolkitGeneralError in ProSolidMassPropertyGet`。
2. 导入 STEP 必须是闭合实体，否则退化成 0.01 mm 薄片。
3. `CreateFeature` 在 Creo.JS 未实现 → 走"外部合成 STEP + `import_feature`"。
4. `pfcIntfNeutral` 未实现 → 用 `pfcIntfStep`。
5. 外部 bat 版 ModelCheck 是死路（静默退出）→ 用 `eval` 走 `S.ExecuteModelCheck`。
6. 每步查 `ok`；`import_feature` 要看 `importOk === true`。
7. 桥死先看 `logs/bridge_report.jsonl` 尾部（`page-loaded` 后无 `api` = 页面没启动完；`creojs-alert` = 被屏蔽的 alert）。
8. `nmsd.exe` 绝不能杀；重启只杀 `parametric`/`xtop`/`zbcefr` 树，再从 `D:\creo-poc\jsbridge` 启 `parametric.bat`。
9. `import_feature` 的 STEP 路径 ≤32 字符（`XStringTooLong`）→ `D:/creo-poc/out/` + 短名。
10. `ExportIntf3D` 把扩展名归一为 `.stp`。
11. `S.GetModel(name)` 需 2 参且不可靠；`S.ListModels()` 返回 JS 数组（`.length`/`.FileName`）。
12. 裸 `RetrieveModel` 抛 `XToolkitNotFound` → 一律 `RetrieveModelWithOpts`（桥 `open` 已内置回退）。
13. 新件默认 inch；mm 件 = 复制 `mmns_part_solid_abs.prt` → `open` → `copy_model`（参数键 `new_name`）；`template_solidpart` 只在启动时生效。
14. `param_set` 写 `PTC_MATERIAL_NAME` 抛 `XToolkitNotValid`（材料走材料库）；普通字符串参数可设。

## 附录 D：术语表

| 术语 | 含义 |
|---|---|
| Creo.JS | Creo 内嵌的 JavaScript API（pfc 对象的 JS 绑定），由 Creo 内的 WebServer 承载；Pro/Web.Link 的官方后继 |
| J-Link | PTC 的 Java API；同步模式在 Creo 进程内运行，异步模式由外部 JVM 通过 `pfcAsyncConnection` 连接 |
| Pro/TOOLKIT | PTC 的 C/C++ SDK，编译 DLL 注册进 Creo |
| `pfc*` | J-Link/Creo.JS 的类命名空间（`pfcModel`、`pfcParameter` …） |
| `Pro*` | Pro/TOOLKIT 的 C 函数前缀（`ProMdl`、`ProParameter` …） |
| trail.txt | Creo 自动记录的命令日志，每次会话一份，可回放 |
| ModelCheck | PTC 的模型质量检查工具，可 API 调用并出报告 |
| OCP / cadquery | 开源几何内核与建模库；本机用于合成 cutter 与体积互证 |
| `producedThisRun` | 产物新鲜度三值判定（true/false/null） |
| 假成功（false completion） | 系统报告完成，但产物不存在/不正确 |

## 附录 E：证据与参考

| 材料 | 位置 |
|---|---|
| 本机 Creo.JS 桥 POC | `D:\creo-poc\jsbridge\`（`serve.py`、`config.pro`、`web\creojs.js`） |
| 补偿内核原型 | `D:\creo-poc\kernel\`（state / capability / verification / recovery / trace / gate） |
| 几何配方 | `D:\creo-poc\kernel\recipes.py`、`gear_part.py` |
| 证据日志 | `D:\creo-poc\logs\evidence.jsonl`、`bridge_report.jsonl` |
| Creo.JS 文档 | `Common Files\creojs\creojsug.pdf`；本地文本抽取 `D:\creo-poc\docs\creojsug.txt`(513 KB) |
| 配置项全表 | `D:\creo-poc\docs\configoptions.txt`(361 KB) |
| 蓝本仓库 | `https://github.com/wzyn20051216/solidworks-automation-skill`（MIT） |
| 蓝本解析 | 本工作区 `SolidWorks-Automation-Skill-深度技术解析.md` |
| DSH 工具/Skill 规范 | 已安装 DSH 的 `dsh-doc` skill：`references/tool-design.md`、`references/mcp-bundle.md`、`docs/subsystems/skills.md` |
