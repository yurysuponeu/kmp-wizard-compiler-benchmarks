# kmp-wizard compiler benchmarks

A small Kotlin Multiplatform project (Android / iOS / JS / Wasm / JVM / Native /
Ktor server) used as a fixture for benchmarking the Kotlin compiler across
targets. The project itself is the stock KMP wizard output; the value is in the
build wiring that lets a compiler developer point any Kotlin build at it and
collect a structured per-phase report.

## What you get

1. A reproducible Gradle invocation per target that runs a single Kotlin compile
   task in isolation (no daemon, no cache, no parallelism, no Yarn lock store).
2. A JSON build report written to `buildjson/<target>/` containing per-phase
   timings (CODE_ANALYSIS, IR_LINKING, CODE_GENERATION, BACKEND, ...).
3. `buildjson/inspect_report.py` — a reader that prints a per-task breakdown of
   the compiler pipeline metrics from those JSON reports.

## Pointing the build at a custom Kotlin

The build reads the Kotlin version, repo, and compiler flags from Gradle
properties (see `build.gradle.kts` and `settings.gradle.kts`):

| Property                            | Effect                                                                 |
| ----------------------------------- | ---------------------------------------------------------------------- |
| `kotlin_repo_url`                   | Extra Maven repo prepended to plugin and dependency resolution         |
| `kotlin_version`                    | Overrides the `kotlin` version in the version catalog                  |
| `kotlin.native.version`             | Kotlin/Native distribution version                                     |
| `kotlin_language_version`           | Sets `languageVersion` on every Kotlin compile task                    |
| `kotlin_api_version`                | Sets `apiVersion` on every Kotlin compile task                         |
| `kotlin_additional_cli_options`     | Space-separated args appended to `freeCompilerArgs`                    |

Two common sources for a custom build:

- **mavenLocal** — publish your Kotlin build with `./gradlew install` in the
  Kotlin repo, then pass `-Pkotlin_repo_url=file://$HOME/.m2/repository` (or
  drop the property and add `mavenLocal()` to `settings.gradle.kts` if you
  prefer).
- **JetBrains dev repo** — e.g.
  `-Pkotlin_repo_url=https://packages.jetbrains.team/maven/p/kt/dev/` with a
  `-dev-NNNN` version.

## Running a benchmark

Pick the task for your target, then run the command below. The flags matter:
they isolate the measurement (`--no-parallel --max-workers=1
--no-build-cache`, daemon off), skip Yarn lock writes for JS/Wasm
(`-x kotlinStoreYarnLock`), and request a JSON report under
`buildjson/<target>/`.

| Target | Gradle task                                |
| ------ | ------------------------------------------ |
| JVM    | `compileKotlinJvm`                         |
| JS     | `compileProductionExecutableKotlinJs`      |
| Wasm   | `compileProductionExecutableKotlinWasmJs`  |
| Native | `linkReleaseFrameworkIosArm64`             |

Example — Wasm, against a JetBrains dev build:

```shell
./gradlew clean compileProductionExecutableKotlinWasmJs \
  --no-parallel --max-workers=1 --no-build-cache \
  -x kotlinStoreYarnLock \
  -Pkotlin_repo_url="https://packages.jetbrains.team/maven/p/kt/dev/" \
  -Pkotlin_version=2.4.20-dev-3418 \
  -Pkotlin.native.version=2.4.20-dev-3418 \
  -Pkotlin_language_version=2.4 \
  -Pkotlin_api_version=2.4 \
  -Pkotlin.native.enableKlibsCrossCompilation=false \
  -Pkotlin_additional_cli_options=-Xdetailed-perf \
  -Pkotlin.build.report.output=JSON \
  -Pkotlin.build.report.json.directory=buildjson/wasm \
  -Dorg.gradle.daemon=false
```

For another target, replace the task name and the
`-Pkotlin.build.report.json.directory` value (e.g. `buildjson/jvm`,
`buildjson/js`, `buildjson/native`). `-x kotlinStoreYarnLock` is only relevant
for JS/Wasm but is harmless on JVM/Native. `-Xdetailed-perf` is what makes the
report include the per-phase breakdown — keep it.

The JSON report lands at
`buildjson/<target>/kmp-wizard-build-<timestamp>-0.json`.

## Reading the report

```shell
python3 buildjson/inspect_report.py buildjson/wasm
# or a single file
python3 buildjson/inspect_report.py buildjson/wasm/kmp-wizard-build-2026-05-14-12-24-34-0.json
# or every target at once
python3 buildjson/inspect_report.py buildjson
```

For each Kotlin compile/link task in the report it prints:

- The stage label — `STAGE 1` (klib/code gen), `STAGE 2` (klibs → binary), or
  `JVM-SINGLE` (frontend + bytecode in one task).
- The task class and wall-clock total.
- A table of pipeline metrics (`COMPILER_PERFORMANCE`, `CODE_ANALYSIS`,
  `IR_LINKING`, `CODE_GENERATION`, `BACKEND`, ...) with both the raw value
  reported under that name and the sum of its direct children, plus `% of CP`
  for descendants. Use both columns: parent metrics like `COMPILER_PERFORMANCE`
  or `CODE_GENERATION` are sometimes missing a raw entry, in which case the
  children-sum is authoritative.
- A `derived COMPILER_PERFORMANCE` / `derived CODE_GENERATION` line that
  computes those parents when they aren't emitted raw.
- For Native, the top BACKEND children (LLVM passes) — but trust the raw
  `BACKEND` value, not the children-sum: LLVM passes are reported with a
  flattened dotted hierarchy and the children double-count.
- An `IR_PRE_LOWERING` top-5 phases and `CODE_GENERATION` children breakdown
  when present.

Stage-2 tasks (klib linking) now emit a full pipeline breakdown for all
backends — `IR_LINKING`, `IR_LOWERING`, and `BACKEND` are present for JS,
Wasm, and Native. The same metrics table format applies to both stages.
