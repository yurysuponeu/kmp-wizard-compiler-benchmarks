# kmp-wizard — Kotlin compiler benchmark fixture

## Purpose

This project is a benchmarking fixture for the Kotlin compiler. It is a stock
KMP wizard project (Android / iOS / JS / Wasm / JVM / Native / Ktor) wired to
run isolated Gradle invocations and emit structured JSON build reports with
per-phase compiler timings. Compiler developers point custom Kotlin builds at
it to collect performance data.

## Running a benchmark

Always include all isolation flags. The critical ones:
- `--no-parallel --max-workers=1 --no-build-cache -Dorg.gradle.daemon=false` — measurement isolation
- `-Pkotlin_additional_cli_options=-Xdetailed-perf` — required for per-phase breakdown
- `-x kotlinStoreYarnLock` — skip Yarn lock writes (JS/Wasm only, harmless elsewhere)

| Target | Gradle task |
|--------|-------------|
| JVM    | `compileKotlinJvm` |
| JS     | `compileProductionExecutableKotlinJs` |
| Wasm   | `compileProductionExecutableKotlinWasmJs` |
| Native | `linkReleaseFrameworkIosArm64` |

Example (Wasm, JetBrains dev build):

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

## Custom Kotlin build properties

| Property | Effect |
|----------|--------|
| `kotlin_repo_url` | Extra Maven repo prepended to resolution (file:// or https://) |
| `kotlin_version` | Overrides version catalog entry |
| `kotlin.native.version` | Kotlin/Native distribution version |
| `kotlin_language_version` | Sets `languageVersion` on all Kotlin compile tasks |
| `kotlin_api_version` | Sets `apiVersion` on all Kotlin compile tasks |
| `kotlin_additional_cli_options` | Space-separated args appended to `freeCompilerArgs` |

## JSON report structure

Report lands at `buildjson/<target>/kmp-wizard-build-<timestamp>-0.json`.

Top-level keys:
- `buildOperationRecord[]` — per-task records; filter by `isFromKotlinPlugin` or `classFqName`
- `aggregatedMetrics` — totals across all Kotlin compile tasks (use for quick comparisons)
- `startParameters` — invocation context (tasks, `-P` properties, `-D` properties)

Each `buildMetrics.buildTimes.buildTimesNs` entry is a tuple `[metricDef, valueNs]`:
- `metricDef.name` — metric name (e.g. `CODE_ANALYSIS`, `BACKEND`)
- `metricDef.parent` — recursive parent chain forming the metric tree
- value is nanoseconds; divide by 1e6 for ms

## Compiler pipeline metric hierarchy

```
COMPILER_PERFORMANCE
├── COMPILER_INITIALIZATION
├── CODE_ANALYSIS
├── TRANSLATION_TO_IR
├── IR_PRE_LOWERING        (individual lowering phases as children)
├── IR_SERIALIZATION
├── KLIB_WRITING
├── IR_LINKING             (stage-2 / link tasks; present for JS, Wasm, Native)
└── CODE_GENERATION
    ├── IR_LOWERING        (present for all backends in stage-2)
    └── BACKEND            (present for all backends in stage-2;
                            for Native: LLVM passes as children — trust raw
                            value, not children-sum, due to dotted hierarchy)
```

## Gradle/IC scope (outer wrapper)

```
GRADLE_TASK → GRADLE_TASK_ACTION
  └── RUN_COMPILATION_IN_WORKER → RUN_COMPILATION
        ├── INCREMENTAL_COMPILATION_DAEMON → COMPILATION_ROUND → COMPILER_PERFORMANCE
        ├── NON_INCREMENTAL_COMPILATION_DAEMON
        └── NATIVE_IN_PROCESS
```

## Task classification

| classFqName suffix | Stage |
|--------------------|-------|
| `KotlinCompile_Decorated` | JVM single-stage |
| `KotlinNativeCompile_Decorated` | Native stage 1 (klib) |
| `KotlinNativeLink_Decorated` | Native stage 2 (link) |
| `Kotlin2JsCompile_Decorated` | JS/Wasm stage 1 (klib) |
| `KotlinJsIrLink_Decorated` | JS/Wasm stage 2 (link) |

Stage-2 tasks now emit a full pipeline breakdown (IR_LINKING, IR_LOWERING,
BACKEND) for all backends.

## Reading reports

```shell
python3 buildjson/inspect_report.py buildjson/wasm        # directory
python3 buildjson/inspect_report.py buildjson/wasm/kmp-wizard-build-2026-05-14-12-24-34-0.json
python3 buildjson/inspect_report.py buildjson             # all targets
```

For comparison/regression analysis use
`/Users/yurysup/dev/corp/reports/compile/assess_report.py` (before/after
with percentage changes, flags 10%+ regressions).
