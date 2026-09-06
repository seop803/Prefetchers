# Workload Selection Rationale (SPEC CPU2006)

> Audit note (2026-09-06): these are historical literature/selection notes,
> not a verified reproduction study. Per-workload expectations are hypotheses;
> the corrected logs do not establish offset convergence or throttling causes.
> Exact paper claims and bibliography still need checking against primary texts.
> See [the implementation audit](implementation_audit.md) and
> [recomputed results](results/baseline_comparison.md).


Six SPEC CPU2006 traces were selected as the baseline workload set for this
project. This document records *why* those six and not a broader or
differently-chosen set — written before running the experiments in
[`results/baseline_comparison.md`](results/baseline_comparison.md), so it
doubles as a pre-registered set of behavioral predictions.

## Goal

본 실험에서는 prefetcher의 기본 동작을 검증하고, 이후 BO(Best-Offset) 및 ML
기반 prefetcher로 확장하기 위한 baseline을 구축하기 위해 총 6개의 SPEC
CPU2006 workload를 선정하였다. 선정은 단순히 실행 시간이나 편의성을 기준으로
하지 않고, 기존 prefetching 연구에서 반복적으로 사용되며 서로 다른 memory
access behavior를 대표하는 workload를 균형 있게 포함하는 것을 목표로 하였다.

**Bottom line: this is a "behavior coverage" selection, not a "full SPEC
coverage" selection.**

## Selection principles

### 1. Memory access pattern diversity

Prefetcher의 성능은 workload의 memory access pattern에 매우 민감하다. 따라서
다음 세 가지 대표 패턴을 모두 포함하도록 구성하였다:

- Streaming / spatial-locality dominant
- Regular / short-stream (stride-like) behavior
- Irregular / pointer-chasing behavior

이러한 분류는 prefetcher 연구에서 일반적으로 사용되는 접근이며, 각 패턴에서
prefetcher의 성공/한계가 다르게 나타난다.

### 2. Literature-backed benchmark selection

선정된 workload들은 임의 선택이 아니라, 기존 prefetcher 및 memory-hierarchy
연구에서 반복적으로 사용되며 behavior가 잘 알려진 benchmark들이다 (see also
A. Jaleel's SPEC CPU2006 characterization, https://www.jaleels.org/ajaleel/):

- `lbm`, `libquantum` → streaming behavior
- `milc` → short stream / regular access
- `mcf` → pointer-chasing / irregular access
- `omnetpp` → highly irregular, challenging case

### 3. Efficient iteration for early-stage evaluation

본 연구는 다음 단계에서 BO(Best-Offset) → SPP 기반 확장 → ML prefetcher 순으로
확장될 예정이다. 따라서 초기 단계에서는 빠른 반복 실험이 가능하면서 동시에
대표성을 유지하는 최소 workload 집합이 필요하다. 각 benchmark는 여러
SimPoint trace 중 상대적으로 작은 trace를 우선 선택했는데, 이는 단순한 실행
시간 절약이 아니라 prefetcher 설계·디버깅을 위한 빠른 iteration과, 동일한
조건에서 여러 prefetcher를 반복 비교하기 위한 전략이다. 필요 시 이후 더 큰
trace나 multiple phase로 확장할 수 있다.

## Selected workloads

| Trace | Category | Expected behavior |
|---|---|---|
| `410.bwaves-945B` | Regular / streaming-like | next-line: high accuracy; stride: moderate–high; advanced prefetchers: marginal gain — "easy / well-behaved" baseline |
| `429.mcf-217B` | Pointer-chasing (irregular) | next-line: very low accuracy; stride: ineffective; advanced prefetchers: limited — classic worst case, motivates adaptive control |
| `433.milc-127B` | Mixed / partially regular | next-line: moderate; stride: partially effective; advanced prefetchers: noticeable improvement — "mid-tier" workload |
| `462.libquantum-1343B` | Streaming / sequential | next-line: near-perfect; stride: also highly effective; advanced prefetchers: minimal extra gain — "best case" |
| `470.lbm-1274B` | Regular but large-stride / misaligned | next-line: low–moderate; stride: potentially effective; advanced prefetchers: better than next-line — pattern exists but next-line fails |
| `471.omnetpp-188B` | Irregular / complex data structure | next-line: low; stride: ineffective; advanced prefetchers: limited — real-world irregular workload |

Each workload uses a trace extracted from a specific SPEC CPU2006 execution
phase (SimPoint).

## Rationale per group

**1. Streaming / spatial locality — `lbm`, `libquantum`.** 연속적인 cache
line 접근이 많아 spatial locality가 매우 강함. next-line prefetcher의 성능
상한을 확인하기에 적합하며, 기존 연구에서도 simple prefetcher가 효과적인
대표 사례로 쓰인다. → **Role:** next-line prefetcher 정상 동작 검증
(sanity check), 높은 coverage가 기대되는 baseline.

**2. Regular / short-stream — `milc`, `bwaves`.** `milc`는 짧은 길이의
반복되는 memory stream을 갖는 workload로, 단순 next-line보다 stride/offset
기반 prefetcher에서 추가 이득이 발생하는 대표 사례다. `bwaves`는
memory-intensive workload로 bandwidth와 prefetch timeliness의 영향을 함께
관찰할 수 있다. → **Role:** next-line → stride → BO로 이어지는 개선 흐름을
보여주는 중간 단계, "부분적 성공 케이스" 분석.

**3. Irregular / hard cases — `mcf`, `omnetpp`.** `mcf`는 pointer-chasing
기반으로 dependent cache miss가 많고 traditional prefetcher가 잘 동작하지
않는 대표 사례다. `omnetpp`는 복잡한 control/data interaction을 갖는 highly
irregular workload로, 많은 연구에서 prefetcher의 한계를 드러내는 benchmark로
쓰인다. → **Role:** next-line·stride prefetcher의 한계 확인, advanced
prefetcher (SPP, ML)의 필요성 제시.

## Overall coverage

| Category | Workloads | Expected behavior |
|---|---|---|
| Streaming | `lbm`, `libquantum` | next-line highly effective |
| Regular | `milc`, `bwaves` | stride / BO improvement visible |
| Irregular | `mcf`, `omnetpp` | traditional prefetcher limited |

즉, 성공 사례·부분 성공 사례·실패 사례를 모두 포함하는 구조다. 이 다양성은
workload-dependent한 prefetcher 동작을 평가할 수 있게 하고, runtime-adaptive
control 메커니즘의 필요성을 뒷받침하는 근거가 된다.
