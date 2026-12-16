---
name: creo10-automation
version: 1.0.0
display_name: Creo 10 自动化
display_name_en: Creo 10 Automation
description: 在 WorkBuddy 中处理 Creo Parametric 零件自动化任务：读取或修改零件、打孔、加凸台、改参再生、导出 STEP、ModelCheck，或把 DeepSeek Harness 版 Creo Skill 接入 WorkBuddy。执行前必须探测 Creo 后端；有可用 MCP 桥时按安全门禁调用，无后端时切换到离线 STEP 合成与几何自检，且不得声称已写入 Creo 模型。触发词：Creo 建模、Creo 自动化、creo10、改参再生、导出 STEP、打孔、凸台、ModelCheck。
description_zh: 为 WorkBuddy 提供 Creo Parametric 自动化工作流：后端能力探测、安全门禁、离线 STEP 合成与回读校验，并保留 DSH 原版 Skill 作为参考。无 Creo 后端时只产出离线候选，不谎称已修改模型。
description_en: WorkBuddy workflow for Creo Parametric automation with backend probing, safety gates, offline STEP synthesis and geometry verification. Falls back to offline candidates instead of claiming live model changes.
agent_created: true
---

# Creo 10 自动化（WorkBuddy 版）

## 适用范围与硬边界

本技能用于 Creo Parametric 零件的参数化修改、特征增删、STEP 导出与几何验证。它改编自 DeepSeek Harness（DSH）的 `creo10-automation` Skill，但运行宿主换成 WorkBuddy。

必须遵守的边界：

- 禁止使用 `pfc.*` COM / `pfcasyncmt.dll` 驱动 Creo。本机已验证该外部自动化路径不可用，不要再尝试。
- 禁止把离线生成的 STEP 说成“已修改 Creo 模型”。离线产物必须标注 `mode: "offline"` 和 `creo_written: false`。
- 禁止在没有回执验证的情况下宣布成功。`status=completed` 且 `gate.pass=true` 才算交付。
- 禁止绕过“先复制再改”：任何在线写入都先复制原模型，原模型零损伤。

## 第一步：能力探测（每次任务必做）

按顺序执行两步探测，结果决定后续模式。

**1. 运行环境探针：**

```bash
python scripts/probe_creo_env.py
```

记录输出中的 `kernel.ocp`、`creo_js_bridge.reachable`、`processes`、`suggested_mode`。

**2. 检查当前会话工具列表：**

按优先级查找 Creo 后端工具：

1. 工具名含 `mcp__creo10__` → DSH 风格桥，可直接按 `references/dsh-source-skill.md` 的调用 JSON 操作。
2. 工具名含 `mcp__dnk-mcp-creo__` 或 `mcp__creoson__` → 用对应后端工具，参数按该后端文档转换，安全门禁不变。
3. 没有任何 Creo 工具 → 进入离线模式。

**模式判定：**

- `live` 模式：存在 Creo MCP 工具，且桥可达（`creo_js_bridge.reachable=true`）。
- `offline` 模式：缺少任一条件。此时只做离线几何准备与校验，不声称已操作 Creo。
- 若 `kernel.ocp=false`，离线模式只能做解析计算（体积/偏差），不能生成 STEP；返回 `recovery.decision: "block"`。

## 三条铁律

1. **先复制，再改。** 在线写入前调用 `copy_model` 生成副本；原模型零损伤。对非本会话副本的写入需要用户明确同意后才填 `confirm_token: "ALLOW-INPLACE"`。
2. **只看 gate，不看语气。** 检查回执里的 `verification[]` 与 `gate.pass`，不根据工具返回的文字描述判断成功。
3. **同一失败最多重试 2 次。** 第 3 次停止并按决策表报告，不换着法子硬试。

## 标准作业流（live 模式）

按以下顺序调用后端工具；每次调用都带 `session_id`：

```
connect_session        → 拿 session_id；allow_launch 默认 false
get_model_info         → 确认模型存在，记录体积/参数基线
copy_model             → 得到副本，记住 new_name
create_feature / set_parameter → 改副本；参数类型必须显式
export_file            → 出 STEP，回执含哈希与回读体积
verify_geometry        → 独立体检：闭合性/体积/包围盒
close_session          → 释放会话
```

工具名与参数映射见 `references/tool-mapping.md`。简要对应：

| 源 DSH 工具 | WorkBuddy 在线做法 | 离线替代 |
|---|---|---|
| `connect_session` | 调用已发现的后端 connect 工具 | 无，返回 `environment_missing` |
| `get_model_info` | 后端读取体积/参数 | 由 spec 解析计算预期体积 |
| `copy_model` | 后端复制模型 | 不改源文件，spec 作为新方案 |
| `create_feature` / `set_parameter` | 后端写入副本 | `scripts/make_closed_step.py` 合成候选 STEP |
| `export_file` | 后端导出 | 脚本生成 `.stp`，标注 offline |
| `verify_geometry` | 后端回执校验 | 脚本 OCP 回读校验 |
| `recover` | 后端诊断 | 报告环境缺失，不重试 |

## 离线模式（无 Creo 后端）

离线模式的产物是**候选 STEP + 校验回执**，供用户手动导入 Creo，不是已生效的模型修改。

**1. 写 spec JSON**，例如：

```json
{
  "base": {"shape": "box", "length": 100, "width": 60, "height": 20},
  "features": [
    {"kind": "cut", "shape": "cylinder", "radius": 10, "height": 40, "center": [0, 0, 10]},
    {"kind": "add", "shape": "box", "length": 20, "width": 20, "height": 10, "center": [50, 30, 25]}
  ]
}
```

支持 `box`、`cylinder`、`ring`；`kind` 为 `cut` 或 `add`。

**2. 执行合成与校验：**

```bash
python scripts/make_closed_step.py --spec spec.json --out candidate.stp --receipt receipt.json
```

脚本输出回执 JSON，包含 `analytic_volume`、`actual_volume`、`volume_delta_pct`、`verification`、`gate`、`recovery`。

**3. 判定：** 只有 `gate.pass=true` 且 `mode="offline"` 的回执才能交付。交付时必须说明：这是离线候选，未写入 Creo；需要用户在 Creo 里手动导入或另行配置 MCP 桥。

## 回执与恢复决策

每次交付都附回执：

```json
{
  "ok": true,
  "status": "completed",
  "mode": "live|offline",
  "creo_written": true|false,
  "verification": [{"name": "readback_ok", "status": "PASS|FAIL", "detail": "..."}],
  "gate": {"pass": true, "failed": []},
  "recovery": {"decision": "none|retry|fallback_backend|replan_required|user_action_required|block|fail"}
}
```

按 `recovery.decision` 处理：

| decision | 处理 |
|---|---|
| `retry` | 同参数重试一次；仍失败则停 |
| `fallback_backend` | 换通道；没有替代后端就停 |
| `replan_required` | 能力缺口，改用离线 STEP 合成，或明确告知做不到 |
| `user_action_required` | 停下来问用户（材料、覆盖、图纸复核） |
| `block` | 环境/策略问题，报告并停 |
| `fail` | Creo 崩溃或许可掉线，人工介入 |

离线校验基准：解析体积与 OCP 回读体积偏差应 ≤0.5%；超差视为 FAIL。

## 已知限制

- 原生拉伸/旋转/扫描在 DSH 桥里不可用，只能外部合成闭合 STEP 再导入。
- 非水密实体导入 Creo 会退化成薄片；离线脚本必须先做闭合自检。
- STEP 路径超过 32 字符可能触发 `XStringTooLong`；使用短路径。
- 导出扩展名常被桥归一为 `.stp`。
- 无材料时质量按密度 1.0 计算，没有工程意义，只用体积。
- 出图/PDF 未验证，必须人工复核。
- 完整实测坑与限制见 `references/dsh-source-skill.md` 和 `references/feasibility-plan.md`。

## 资源索引

- `scripts/probe_creo_env.py`：探测 OCP 内核、Creo.JS 桥、Creo 进程与 J-Link 线索。
- `scripts/make_closed_step.py`：按 spec 合成闭合实体、导出 STEP、OCP 回读校验，输出回执。
- `references/dsh-source-skill.md`：DSH 原版 Skill 全文。
- `references/tool-mapping.md`：DSH 工具到 WorkBuddy 后端的映射与门禁规则。
- `references/feasibility-plan.md`：完整可行性方案与实测附录。
- `assets/example_spec.json`：可直接运行的示例 spec（100×60×20 方块 + Φ20 通孔）。
