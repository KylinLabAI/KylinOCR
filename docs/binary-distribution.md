# 二进制分发与本地 pub 发布流程

> 将 `KylinOCR` 从"源码引用(snapshot)"升级为"像外部用户一样消费二进制(已发布包)"。
> 本文件定义整套分发链路的设计与约定，供后续 GitHub workflow 实现参照。

## 目标

- SanCask 等消费方**不源码引用** `KylinOCR`（不用 `path:` / `git submodule`），只依赖**已发布的 `kylin_ocr` 包**。
- 原生结果（预编译库 / iOS framework / Android `.so`）随包分发，消费端**不需要 `KylinOCR` 源码树**。
- 版本可见、可复现、可审计：一切产物经 GitHub Release / 私有 pub 源流转。

## 分发链路总览

```
[GitHub workflow]
   1. build   : 构建原生产物（core/local 动态库；iOS framework；Android .so）
   2. release : 产物上传到 GitHub Release 资产（命名见下）
   3. package : 下载资产 → 打入 kylin_ocr 包（ios/framework、android/jniLibs）
   4. publish : dart pub publish 到本地/私有 pub 源（hosted）
              ↓
[SanCask 消费]
   5. pubspec 依赖 kylin_ocr: ^0.1.0（hosted 源），删除 dependency_overrides 的 path
   6. flutter pub get + pod install + 构建/真机验证
```

## 原生产物矩阵与命名约定

| 目标 | 产物 | Release 资产名 |
|---|---|---|
| core/local 通用动态库 | `libkylin_{ocr,cls,det,rec}.so/.dylib` | `kylin_core-<os>-<arch>-<ver>.tar.gz` |
| iOS | `kylin_ocr/ios/Frameworks/KylinOcrCore.xcframework` | `KylinOcrCore-ios-<ver>.xcframework.tar.gz` |
| Android | `libraries/*.so`（jniLibs） | `kylin_ocr-android-<arch>-<ver>.tar.gz` |

- 版本 `<ver>` 与 Dart 包版本一致（见【版本约定】）。
- `<arch>` 取值：`arm64` / `x86_64` / `arm-v7a` / … （按构建矩阵）。
- 产物一律使用 `kylin_*` 命名；禁止再出现 `sancask_*`。

## GitHub workflow 约定（已实现：`.github/workflows/release.yml`）

- 触发：打 tag（`v0.1.0`）→ 触发 build + release；手动 workflow_dispatch 也可。
- Job 拆分（各 job 独立、可复用）：
  1. `build-core`（矩阵：平台/架构）→ 上传产物为 workflow artifact。
  2. `release-assets`：汇总 artifact → 创建 GitHub Release → 上传资产（用上面的命名）。
  3. `package-kylin-ocr`：下载资产 → 重组包内 `ios/`、`android/` → 生成 `kylin_ocr` 包。
  4. `publish-local-pub`：`dart pub publish` 到本地/私有 pub 源（hosted）。
- 网络权限注意：内网消费方访问私有 pub 源时，需在 SanCask 侧配置 hosted 源（`PUB_HOSTED_URL` 或 `--hosted-url`）。
- 本地单机发布可直接用 `scripts/publish_local_pub.sh`（配合 `PUB_HOSTED_URL`）。

## 打包进包的关键规则

- **iOS**：`kylin_ocr/ios/` 内置 `KylinOcrCore.xcframework`，删除 `kylin_ocr.podspec` 中反查 `${PODS_ROOT}/../../../kylin_ocr/scripts/sync_ios_core.sh` 的 `script_phase`；`source_files`/vendored 指向包内 framework。消费端**不再需要 `KylinOCR` 源码树**。
- **Android**：预编译 `.so` 放入 `android/.../src/main/jniLibs/<abi>/`；不使用依赖 `../../core/` 源码路径的 build 脚本。
- **core/local 动态库**（供 Dart FFI 等直接 link）：打入包内 `lib/<os>/<arch>/`，随包分发。

## 本地/私有 pub 源发布（消费前）

- 用 `pub_server` 起本地 hosted 源（默认 `:8080`），或内网的私有 pub registry。
- 发布：`dart pub publish`（hosted 指向该源）。
- 消费方声明：`kylin_ocr: ^0.1.0`，并从 hosted 源解析。
- 本地验证流程：
  1. `kylin_ocr` 包内产物就绪 + 无 `script_phase` 源码依赖。
  2. `dart pub publish --dry-run` 通过。
  3. 发布到本地源。
  4. SanCask `flutter pub get` 从 hosted 拉取（先删除 dev 的 `dependency_overrides.kylin_ocr`）。
  5. `flutter analyze` + `flutter test test/services/ocr_engine_test.dart` + `flutter build ios`/`pod install` 全绿。

## SanCask 消费侧改动（验收标准）

- `pubspec.yaml`：`kylin_ocr: ^0.1.0`（依赖），**删除** `dependency_overrides.kylin_ocr` 的 `path:`。
- iOS Podfile：无手动 sync 钩子（由包内 framework 承担）。
- 无 `path:`/`git:` 指向 `KylinOCR` 源码；`flutter pub get` 锁文件显示 `kylin_ocr` `source: hosted`。

## 版本约定

- Dart 包版本（`kylin_ocr` `s.version`/pubspec `version`）与原生 Release tag 一致（如 `v0.1.0` ↔ `0.1.0`）。
- 语义化：`^0.1.0` 内兼容；破坏性变更升 minor（仍 0.x 时谨慎）。
- 每次发布生成 Release 资产 + 对应 hosted 包；保留历史 tag 供回滚。

## 后续待办

- [x] 落实 GitHub workflow 到 `.github/workflows/release.yml`（已实现：build → release → package → publish）。
- [x] 本地/私有 pub 发布脚本 `scripts/publish_local_pub.sh`（配合 `PUB_HOSTED_URL`；`pub_server` 参考实现无空安全，推荐用空安全 registry 或内网私有源）。
- [ ] 确定本地/私有 pub registry 地址与部署方式（云端 / 内网单机）。
- [ ] 确定 iOS xcframework、Android .so 的签名/公证策略（如需要）。
- [ ] SanCask 侧配置 hosted 源并做一次端到端真机验证（依赖 kylin_ocr ^0.1.0 正式发布或私有源可达）。