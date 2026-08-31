# tools/ — 本地构建

本目录包含 KylinOCR 的本地构建脚本 `build.py`，用于在开发机上执行与 CI
逐字节一致的构建/测试/发布流程，无需推送 `test-*` tag 或依赖 GitHub runner
即可完成质量门、组装与发布验收。

> 本文件由 `app-ci-workflow-creator` 在生成 `tools/build.py` 后同步生成。修改
> `build.py` 的 CLI/参数时必须同步更新本文件。

> **命名约定：** `APP_NAME=kylin_ocr` 为无空白单一 token。

## 一致性约定（重要）

`build.py` 中的命令**必须**与以下 workflow 保持一致：

- `.github/workflows/ci.yml`（`test` 质量门 + `build-test-package` 组装）
- `.github/workflows/release.yml`（`package-kylin-ocr` 组装 + `publish-local-pub` 发布）

约束：
- 质量门：`flutter analyze` + `flutter test`（与 `ci.yml` 的 `test` job 一致）
- 组装：对 `wrappers/dart` 打 tar 包，排除 `.dart_tool` / `build`（与
  `release.yml` 的 `package-kylin-ocr` 一致）
- 发布：设定 `PUB_HOSTED_URL` 后 `dart pub publish --force`（与
  `release.yml` 的 `publish-local-pub` 一致）
- 默认输出目录 `<repo>/dist/out/`（gitignore；`dist/` 是唯一分发根，见
  `AGENTS.md`）；`build.py` 与本文档作为开发工具提交

## 平台说明

KylinOCR 是 SDK（`project_form: sdk`），**不**产出单一二进制。原生核心
`core/` 通过 `scripts/package.sh` 在**宿主 OS 本地**构建（不可跨平台编译）。
Dart 包本身与架构无关。

| 组件 | 构建方式 | 跨平台 |
|------|----------|--------|
| 原生核心 `core/` | `scripts/package.sh`（需平台工具链 + onnxruntime） | 否（宿主 OS） |
| Dart 包 `kylin_ocr` | `flutter pub publish` | 是（arch-agnostic） |

## 用法

```bash
# 查看本脚本做什么
python tools/build.py --list

# 质量门 + 组装（dry-run 形式，不发布）
python tools/build.py

# 额外重建原生核心（需平台工具链，可能需 sudo）
python tools/build.py --all

# 运行集成测试
python tools/build.py --integration

# 真实发布到私有 pub 源（需 PUB_HOSTED_URL）
export PUB_HOSTED_URL=https://your-pub-source
python tools/build.py --publish

# 指定版本（默认优先级：--version > KYLIN_OCR_VERSION 环境变量 > git tag > pubspec）
python tools/build.py --version v0.1.0

# 自定义输出目录 / 跳过校验和
python tools/build.py --out-dir dist
```

## 产物

默认输出到 `<repo>/dist/out/`：

```
dist/out/
  kylin_ocr-<version>.tar.gz
  kylin_ocr-<version>.tar.gz.sha256
```

每次组装会生成对应的 `.sha256` 校验和文件。`--publish` 会在校验后解开压缩包
并 `dart pub publish --force` 到 `PUB_HOSTED_URL` 指向的私有 pub 源。

## 环境要求

- Python 3.8+（仅标准库）
- `flutter` / `dart` 在 `$PATH`
- （`--all` 时）平台原生工具链 + onnxruntime（见 `scripts/package.sh`）
- （`--publish` 时）私有 pub 源地址写入 `PUB_HOSTED_URL`
