# tools/ — 本地构建

本目录包含 KylinOCR 的本地构建脚本 `build.py`，用于在开发机上执行与 CI
一致的构建/测试/E2E/发布流程，无需推送 `v*-rc*` tag 或依赖 GitHub runner。

> 本文件由 `app-ci-workflow-creator` 在生成 `tools/build.py` 后同步生成。修改
> `build.py` 的 CLI/参数时必须同步更新本文件。

> **命名约定：** `APP_NAME=kylinocr` 为无空白单一 token（小写 kebab slug，
> 与 KylinArtifacts product 一致）。Dart 的 **pub 包名**仍是 `kylin_ocr`
> ——它与资产文件名是两回事。

## 一致性约定（重要 — Rule 0: local-script-first）

`tools/build.py` 是构建逻辑的**唯一权威来源（single source of truth）**：
`.github/workflows/ci.yml` / `release.yml` 的每个 job 只做编排（触发器、
matrix、secrets、artifact 上传下载），构建/打包/发布逻辑一律委托给本脚本，
**不在 YAML 内联**。工程师在本地运行的就是 CI 运行的同一条命令。

| build.py 模式 | 对应 CI job | 做什么 |
|---|---|---|
| `--check-version` | `ci.yml` → `verify-version` | 版本门禁（rule 8）：tag 基础版本必须等于 `wrappers/dart/pubspec.yaml` 与 `kylin_ocr.version` |
| `--lint-only` | `ci.yml` → `lint` | `flutter analyze`（静态检查） |
| `--test-only` | `ci.yml` → `test` | `flutter test`（三平台 matrix） |
| `--package-only` | `ci.yml` → `build-test-package`；`release.yml` → `package-kylin-ocr` | `flutter pub get` + `dart pub publish --dry-run` 校验 + tar 打包（排除 `.dart_tool`/`build`）+ `.sha256` |
| `--e2e` | `ci.yml` → `e2e-core` | 解包安装到 `bin/` 并加入 PATH，运行 `tests/e2e/run-core.sh`（不存在则 skip-until-present 空跑） |
| `--publish` | `ci.yml` → `publish-test-package` | 发布到 **KylinArtifacts**（product `kylinocr` + 复合平台标签 `dart-any`——语言是 asset 维度，不是独立 product；`-rcN` → `non-official`，否则 `official`），经 `kyart.py`，manifest 推送到 Gitee primary |
| （默认） | — | 质量门 + 组装（完整本地预发布构建） |
| `--all` / `--package-core` | `release.yml` → `build-core` | 经 `scripts/package.sh` 重建原生核心（宿主 OS，需平台工具链 + onnxruntime） |

约束：
- 版本来源优先级：`--version` > `KYLIN_OCR_VERSION` 环境变量 > git tag > pubspec
- **版本一律归一化为带 `v` 前缀的完整 tag 原文**（`0.1.0-rc1` 与 `v0.1.0-rc1`
  都收敛到 `v0.1.0-rc1`）——SSoT（unified-build-engine.md Contract v1.0）要求
  资产名里的 `<version>` 与 tag 逐字节一致
- 发布渠道：二进制 SDK 走 **KylinArtifacts**（B.4b），不用 pub registry；
  `release.yml` 的 hosted-pub 仅为可选附加渠道，不在本脚本范围
- 版本形态决定 release-type：`-rcN` → `non-official`（QA 渠道），否则 `official`
- 输出目录 `<repo>/dist/out/`（gitignore；`dist/` 是唯一分发根，见 `AGENTS.md`）；
  `bin/`（`--e2e` 安装目标）与 `build.py`、本文档之外的产物均已 gitignore

## 平台说明

KylinOCR 是 SDK（`project_form: sdk`），**不**产出单一二进制。原生核心
`core/` 通过 `scripts/package.sh` 在**宿主 OS 本地**构建（不可跨平台编译）。
Dart 包本身与架构无关。

| 组件 | 构建方式 | 跨平台 |
|------|----------|--------|
| 原生核心 `core/` | `scripts/package.sh`（需平台工具链 + onnxruntime） | 否（宿主 OS） |
| Dart 包 `kylin_ocr` | `flutter pub publish --dry-run` 校验 + tar | 是（arch-agnostic） |

## 用法

```bash
# 查看本脚本做什么
python tools/build.py --list

# 质量门 + 组装（完整本地预发布构建，不发布）
python tools/build.py

# 版本门禁（= ci.yml verify-version job）
python tools/build.py --check-version --version v0.1.0-rc1

# 只跑静态检查（= ci.yml lint job）
python tools/build.py --lint-only

# 只跑质量门（= ci.yml test job）
python tools/build.py --test-only

# 只组装包（= ci.yml build-test-package / release.yml package-kylin-ocr）
python tools/build.py --package-only --version v0.1.0-rc1

# E2E：安装到 bin/ 并跑 tests/e2e/run-core.sh（= ci.yml e2e-core）
python tools/build.py --e2e --version v0.1.0-rc1

# 发布到 KylinArtifacts QA 渠道（= ci.yml publish-test-package）
export GITEE_RELEASE_TOKEN=<gitee PAT>          # manifest 推送凭据
export GH_TOKEN=<github PAT>                    # 或已 `gh auth login`
python tools/build.py --publish --version v0.1.0-rc1 \
  --kylinartifacts-dir /path/to/KylinArtifacts   # 或 export KYLIN_OPC_DIR=<workspace>/KylinLab.OPC

# 额外重建原生核心（需平台工具链，可能需 sudo）
python tools/build.py --all

# 运行集成测试
python tools/build.py --integration
```

每次运行只接受一个模式（`--check-version` / `--lint-only` / `--test-only` /
`--package-only` / `--e2e` / `--publish` 互斥）。

## 产物

默认输出到 `<repo>/dist/out/`：

```
dist/out/
  kylinocr-<version>-dart-any.tar.gz
  kylinocr-<version>-dart-any.tar.gz.sha256
```

其中 `<version>` 是带 `v` 前缀的完整 tag（如 `v0.1.0-rc1`）。

**资产命名契约**（SSoT `unified-build-engine.md` Contract v1.0 /
`app-ci-workflow-creator` Rule 1.4 + B.4b）：SDK 语言绑定资产为
`<product>-<version>-<language>-<platform>.<ext>`，例：

```
kylinocr-v0.1.0-rc1-dart-any.tar.gz
│        │         │      │
│        │         │      └─ <platform>  any 或 <os>-<arch>（arch 只 x64/arm64）
│        │         └──────── <language>  dart（asset 维度，不是独立 product）
│        └────────────────── <version>   带 v 前缀的完整 tag 原文
└─────────────────────────── <product>   小写 kebab slug
```

构建文件名与 KylinArtifacts 存储资产名**逐字节相同**（SSoT §4.3），故发布时
不发生重命名，本地构建与 CI 构建可互换。

`--publish` 将 tarball 发布到 KylinArtifacts 的 `kylinocr` product（复合平台
标签 `dart-any`），QA 拉取：

```bash
kyart pull --product kylinocr --version v0.1.0-rc1 --platform dart-any
```

同一版本重复发布是幂等更新（覆盖同一 slot），不会报错。

## 环境要求

- Python 3.8+（仅标准库）
- `flutter` / `dart` 在 `$PATH`（质量门/组装）
- `--publish`：KylinArtifacts 工具链（`--kylinartifacts-dir` 或
  `KYLIN_OPC_DIR`）+ `GITEE_RELEASE_TOKEN`（manifest 推送）+ GitHub 凭据
  （`GH_TOKEN`/`GITHUB_TOKEN` 或 `gh auth token`）
- （`--all` / `--package-core` 时）平台原生工具链 + onnxruntime（见
  `scripts/package.sh`）
