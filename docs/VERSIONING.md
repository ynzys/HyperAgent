# HyperAgent 版本号规则

HyperAgent 从 `0.1.0` 开始启用版本号规则。当前版本 `0.1.5` 是补丁版本，用于后续功能迭代、修复发布和回归定位。

## 当前基线

- 当前稳定版本：`0.1.5`
- Git tag：`v0.1.5`
- Changelog：[`CHANGELOG.md`](../CHANGELOG.md)

## 版本格式

使用 SemVer 风格的三段式版本号：

```text
MAJOR.MINOR.PATCH
```

在 `0.x` 阶段，HyperAgent 仍处于产品边界快速收敛期，因此版本语义按下面规则执行。

## 递增规则

- `0.1.1`、`0.1.2`、`0.1.3`、`0.1.4`、`0.1.5`：修复 bug、补充文档、微小 UI 调整，且不改变用户可见流程或接口边界。
- `0.2.0`、`0.3.0`：新增功能、调整核心流程、改变 API/持久化/权限/运行时边界，或引入需要重点回归的 UI 行为。
- `1.0.0`：产品边界、核心数据模型、桌面壳和主要用户流程进入可长期兼容维护状态。

## 发布流程

1. 确认工作区中待发布改动已提交，且没有误混入无关文件。
2. 同步更新版本字段：
   - `backend/pyproject.toml`
   - `frontend/package.json`
   - `frontend/package-lock.json`
   - `frontend/src-tauri/Cargo.toml`
   - `frontend/src-tauri/Cargo.lock`
   - `frontend/src-tauri/tauri.conf.json`
3. 更新 `CHANGELOG.md`，将待发布内容从 `Unreleased` 移到目标版本。
4. 运行与改动范围匹配的测试或构建验证。
5. 提交版本更新，提交信息建议为 `chore: release vX.Y.Z`。
6. 创建 annotated tag：

```powershell
git tag -a vX.Y.Z -m "HyperAgent X.Y.Z"
```

7. 推送时先推送提交，再推送 tag；推送前确认 tag 指向预期提交。

## 命名约定

- Git tag 固定使用 `v` 前缀，例如 `v0.1.0`。
- 文档中描述版本时使用裸版本号，例如 `0.1.0`。
- 自动化、打包和安装产物优先读取 manifest 中的版本字段，不手写重复版本号。
