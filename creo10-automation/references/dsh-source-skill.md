---
name: creo10-automation
description: 用 mcp__creo10__* 工具自动化本机 Creo Parametric 10 零件：查参数/质量属性、复制模型、导入闭合实体做加料(ADD)/减料(CUT)、改参再生、导出 STEP、ModelCheck。每次调用返回带 verification + gate 的回执，必须按回执里的 recovery 决策处理，不许自行宣布成功。
whenToUse: 任务要读取或修改 Creo 零件（体积/质量、打孔、凸台、参数、导出 STEP、ModelCheck），且会话里能看到 mcp__creo10__* 工具时加载本技能。工具不存在时说明 MCP 未装，先用 plugin_manager 装 creo10-mcp bundle。
---

# Creo 10 自动化（MCP 版）

工具由 DSH 的 `@deepseek-ai/dsh-mcp-client` 以 stdio 挂载，统一前缀 `mcp__creo10__`。
服务端是 `src/server.py`；回执与 trace 落在 `CREO10_LOG\runs\`（默认 `<repo>\logs\runs`，
下面的路径变量都可被同名环境变量覆盖）。

| 变量 | 含义 | 默认 |
|---|---|---|
| `CREO10_OUT` | 导出/产物目录 | `<repo>\out` |
| `CREO10_LOG` | 回执、trace、桥日志 | `<repo>\logs` |
| `CREO10_BRIDGE_URL` | Creo.JS 桥 | `http://127.0.0.1:8790/api` |
| `CREO10_TEMPLATE` | 公制模板 | 自动探测 `mmns_part_solid_abs.prt` |
| `CREO10_PYTHON` | 带 cadquery/OCP 的解释器 | 自动探测 `<repo>\.venv` |

## 0. 三条铁律

1. **先复制，再改。** 任何写入都先 `copy_model`，原模型零损伤；对非本会话副本的写入需要
   `confirm_token: "ALLOW-INPLACE"`，只有用户明确同意才填。
2. **只看 gate，不看语气。** `status=completed` 才代表交付；`ok=false` 时读
   `verification[]` 找出 FAIL 项和 `recovery.decision`，按它处理。
3. **同一个失败最多重试 2 次。** 第 3 次直接停下报告，不要换着法子硬试。

## 1. 标准作业流

```
connect_session                    → 拿 session_id（后续每个调用都带）
get_model_info                     → 确认模型在、看体积/参数基线
copy_model                         → 得到副本（记住 new_name）
create_feature / set_parameter     → 改副本
export_file                        → 出 STEP，回执里有哈希与回读体积
verify_geometry                    → 对导出件做独立体检（闭合性/体积/包围盒）
close_session                      → 释放
```

`connect_session` 的 `allow_launch: true` 会在 8790 无响应时冷启动 Creo（40–60 s）；
不想让它自己开就传 `false`，它会返回 `environment_missing`。

**新件的正确姿势**：`create_part` 建出来是**英寸件**（桥用 `S.CreatePart`，不读
`config.pro` 的模板）。要公制件就 `copy_model(model="mmns_part_solid_abs", new_name=...)`
——空件、公制、且自动登记为本会话副本，后续写入不需要 `confirm_token`。

## 2. 常用调用

只读：

```json
{"session_id":"s-xxxxxx","model":"mmns_part_solid_abs"}
```

打一个 Φ20 通孔（减料）：

```json
{"session_id":"s-xxxxxx","model":"poc_base_xxxx","kind":"cut",
 "geometry":{"type":"cylinder","radius":10,"height":40,"center":[0,0,10]},
 "expected_delta_volume":-6283.185}
```

加凸台：

```json
{"session_id":"s-xxxxxx","model":"poc_base_xxxx","kind":"add",
 "geometry":{"type":"box","length":100,"width":60,"height":20,"center":[0,0,10]},
 "expected_delta_volume":120000}
```

改参：

```json
{"session_id":"s-xxxxxx","model":"poc_base_xxxx","name":"POC_CUT_DIA","value":20}
```

导出：

```json
{"session_id":"s-xxxxxx","model":"poc_base_xxxx","out_path":"<CREO10_OUT>/x.stp"}
```

`geometry.type` 支持 `cylinder`、`box`、`ring`、`step_file`（后者用 `path` 指到已存在的
STEP）。服务端会用 cadquery 生成几何并做闭合自检，再把短路径（≤32 字符）喂给桥。

## 3. 回执怎么读

```json
{"ok": false, "status": "blocked",
 "verification": [{"name":"readback_ok","status":"FAIL","detail":"20 != 25"}],
 "gate": {"pass": false, "failed": [{"name":"readback_ok"}]},
 "error": {"kind":"verification_failed"},
 "recovery": {"decision":"retry","hint":"重试 1 次仍不符则 block"},
 "trace": "<CREO10_LOG>/runs/r-....jsonl"}
```

决策表：

| recovery.decision | 你该做什么 |
|---|---|
| `retry` | 同参数重试一次；仍失败则停 |
| `fallback_backend` | 换通道（J-Link 未装 → 实际只能停） |
| `replan_required` | 能力缺口（如原生拉伸），改用"合成 STEP + 导入"，或告诉用户做不到 |
| `user_action_required` | 停下来问用户（材料、覆盖、图纸复核） |
| `block` | 环境/策略问题，报告并停 |
| `fail` | Creo 崩溃/许可掉线，人工介入 |

`produced_this_run` 为 `false` 或 `null` 的导出**不算交付**（可能是旧文件）。
`verify_geometry` 的 `volume` 与 `get_model_info` 的 `volume` 偏差应 ≤0.5%。

## 4. 已知限制（别浪费轮次去试）

- **原生特征（拉伸/旋转/扫描）不可用**：`pfcFeature.CreateFeature` 没在 Creo.JS 暴露。
  只能外部合成闭合 STEP 再 `import_feature`。传 `geometry.type: "sweep"` 会直接
  `capability_gap`。
- `PTC_MATERIAL_NAME` **写不进去**（`XToolkitNotValid`），材料必须走材料库。
- **参数类型要显式**：传字符串却按 `double` 写，回读是 `null`（服务端已修：缺省先沿用
  同名参数已有类型，再按值推断；仍不符会自动换一种类型补试一次）。数值参数同理，
  `set_parameter` 可选传 `"type": "string" | "double" | "int" | "bool"`。
- 无材料时 `mass` 按密度 1.0 算，**没有工程意义，只用 `volume`**。
- STEP 路径 >32 字符会 `XStringTooLong`；服务端已自动生成短路径，别自己传长路径。
- 非水密实体导进 Creo 会退化成 0.01 mm 薄片，所以服务端导入前一律闭合自检。
- 导出扩展名会被桥归一为 `.stp`（请求 `.step` 也落成 `.stp`）。
- 出图/PDF 未验证，`drawing` 能力标 L1，必须人工复核。
- 导入的 STEP 是**死几何**：改 `mn/z/β` 这类驱动参数不会再生出新的齿形，只能重建 STEP 再导入。

## 5. 出问题时

1. `recover` + `action:"diagnose"`：看进程树（parametric/xtop/nmsd/zbcefr）与
   `CREO10_LOG\bridge_report.jsonl` 尾部。
2. 桥页面没起来（`page-loaded` 之后没有 `api` 行）→ `recover` + `action:"reload_bridge"`
   （写 `cmd.txt` = reload，页面 1.2 s 轮询消费）。
3. 进程树崩了 → `recover` + `action:"launch_creo"`。**永远不要杀 nmsd.exe**（许可证守护）。

## 6. 实测基线（Creo 10.0 / 2023073）

100×60×20 方块 + Φ20 通孔：V0=120000，ΔV=-6283.185307179607
（与 π·10²·20 一致），导出 11485 bytes，OCP 回读 113716.8146928204，偏差 0.0%。
整链路 13 步、约 17–19 s（含字符串参数回读）。
63 齿斜齿轮（mn2/z63/β12°、da131.95、宽 35）导入：207637 mm³，回读偏差 0.0001%。
看到数量级差很多的数就先怀疑参数或单位（英寸/毫米差 25.4³），而不是信任回执。
