# Creo 10 automation for WorkBuddy

本仓库保存从 DeepSeek Harness 版 CREO Skill 改写而来的 WorkBuddy 版本，以及离线 STEP 合成的示例产物。

## 目录结构

- `creo10-automation/` — WorkBuddy 用户级 Skill 的完整内容
  - `SKILL.md` — 工作流、安全门禁、模式判定
  - `scripts/` — 环境探测与 STEP 合成校验脚本
  - `references/` — DSH 原版 Skill、工具映射、可行性方案
  - `assets/example_spec.json` — 可直接运行的示例 spec
- `artifacts/candidate.stp` — 离线生成的候选 STEP
- `artifacts/receipt.json` — 对应的校验回执

## 当前状态

- 已安装 `cadquery-ocp 7.9.3.1.1` + `vtk 9.6.2`，`OCP` 可导入。
- 离线 STEP 合成已跑通：100x60x20 方块 + Φ20 通孔，解析体积与 OCP 回读体积偏差 0.0%，shell 闭合，`gate.pass=true`。
- Creo.JS 桥（127.0.0.1:8790）不可达，无 J-Link 线索；**尚未接入 live Creo 后端**。
- `candidate.stp` 是离线候选，`creo_written=false`，未写入任何 Creo 模型。

## 用法

```bash
python creo10-automation/scripts/probe_creo_env.py
python creo10-automation/scripts/make_closed_step.py \
  --spec creo10-automation/assets/example_spec.json \
  --out candidate.stp --receipt receipt.json
```

## 安全约定

- 禁止用 pfc COM / `pfcasyncmt.dll` 驱动 Creo（本机已验证不可用）。
- 在线写入前先复制模型；只看 gate 回执，不靠文字判断成功。
- 同一失败最多重试 2 次；离线产物不得声称已修改 Creo 模型。
