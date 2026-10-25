# DeepSeek Harness 工作流适配说明

本项目没有直接嵌入或执行 DeepSeek Harness 的 JavaScript 工作流，而是吸收其公开架构原则，落成适合 PPT 生产环境的声明式 Python 编排层。

## 已采用的原则

- 一切能力均通过角色白名单工具暴露；Agent 不能直接修改数据库、Deck IR 或执行任意脚本。
- 工作流由阶段、并行子任务和流水线构成，Writer 与 Creative Designer 都按页并行。
- 每个工作流、阶段、Agent 任务和工具调用都有开始/结束/失败事件。
- 子任务失败按类型处理：模型或网络瞬时错误可重试；取消、预算、任务上限和契约错误立即终止。
- Supervisor 只产生经过 Pydantic 校验的 `RunPlan`，不会执行模型生成的代码。
- `agent_runs.result_json.workflow` 保存阶段 checkpoint；数据库中的 `agent_tasks` 保存每次尝试、耗时和估算 Token。

## 针对 PPT 场景的增强

- `restyle` 复用现有正文，只运行视觉、创意、审核和渲染阶段。
- 创意布局先生成、后审核，Reviewer 能检查最终构图而不只检查文案。
- Review Issue 带 `content / visual / brand / source / workflow` 维度，返工只重跑必要阶段。
- Visual Director 输出主题、模板、构图、密度和视觉母题，并检查整套页面的重复率。
- 可选 PPTAgent 失败在 `auto` 模式下作为可观察回退处理，在 `required` 模式下阻止交付。

## 有意保留的差异

DeepSeek Harness 面向通用编码 Agent，允许更自由的插件和工作流脚本；本项目处理用户文件和可导出的办公文档，因此采用固定阶段解释器、严格数据模型和服务端权限检查，避免把模型输出当作可执行代码。
