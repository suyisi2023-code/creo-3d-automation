# DSH 工具到 WorkBuddy 的映射

本文件说明把 DeepSeek Harness 版 `mcp__creo10__*` 工具迁移到 WorkBuddy 时的对应关系。安全门禁与回执规则以 `SKILL.md` 为准，不因后端更换而放宽。

## 后端识别

在会话工具列表中按优先级识别：

1. `mcp__creo10__*`：DSH 风格桥。直接参考 `dsh-source-skill.md` 的调用 JSON，工具名原样使用。
2. `mcp__dnk-mcp-creo__*`：DNK MCP Creo（OTK C++ 桥 + TypeScript）。支持检查、建模、装配、出图、导出；默认只读，写入需显式授权。
3. `mcp__creoson__*` / `cae_lanes.creo`：CREOSON（J-Link async REST）。需要本机装有 J-Link。
4. 无以上工具：离线模式，只用 `scripts/make_closed_step.py`。

## 能力对照

| 能力 | DSH 源工具 | DNK MCP Creo | CREOSON | 离线替代 |
|---|---|---|---|---|
| 连接会话 | `connect_session` | 由 MCP server 管理连接 | 启动 server 后连接 | 无 |
| 读模型信息 | `get_model_info` | inspect 类工具 | 文件/参数查询 | spec 解析计算 |
| 复制模型 | `copy_model` | copy / save as | 文件复制 | 不改源文件 |
| 加料/减料 | `create_feature` | author geometry 类工具 | 几何事务 | STEP 合成 |
| 改参数 | `set_parameter` | parameter 类工具 | 参数事务 | spec 驱动重建 |
| 导出 STEP | `export_file` | export 类工具 | 导出事务 | 脚本导出 |
| 几何校验 | `verify_geometry` | 读回 + 体积/包围盒 | 回读校验 | OCP 回读 |
| 会话恢复 | `recover` | 重启 MCP server | 重启 server | 报告环境缺失 |

## 参数转换注意

- 参数类型必须显式：`string` / `double` / `int` / `bool`。传字符串却按 `double` 写会回读 `null`。
- 尺寸单位默认毫米。英寸/毫米差 25.4³，体积异常时先怀疑单位。
- 圆柱几何用 `radius` + `height` + `center`，轴向默认 Z。
- 盒体用 `length` / `width` / `height` + `center`。
- STEP 输出路径保持短（≤32 字符）。

## 门禁不变量

无论后端如何切换，以下条件必须保持：

- 写入前先复制，原模型零损伤。
- 每次写操作后读回验证，体积偏差 ≤0.5%。
- 回执必须包含 `verification`、`gate`、`recovery`。
- `status=completed` 且 `gate.pass=true` 才算交付。
- 离线产物必须标注 `creo_written: false`。
- 同一失败最多重试 2 次。
