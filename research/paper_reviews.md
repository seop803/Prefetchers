# Paper Reviews

> Audit note (2026-09-06): these are historical literature/selection notes,
> not a verified reproduction study. Per-workload expectations are hypotheses;
> the corrected logs do not establish offset convergence or throttling causes.
> Exact paper claims and bibliography still need checking against primary texts.
> See [the implementation audit](implementation_audit.md) and
> [recomputed results](results/baseline_comparison.md).


Literature review conducted as background for this project — a survey of
hardware and ML-based prefetching papers, read with an eye toward what a
runtime-adaptive / ML-assisted prefetch *controller* would need to exploit or
correct for. Reviews are written against a fixed checklist (below) so they
stay comparable across papers.

## Review checklist

Every paper is read for:

1. **Problem definition** — 이 논문이 해결하려는 문제는?
2. **Motivation** — 핵심 아이디어는?
3. **Where it works** — 어떤 workload / 어떤 패턴에서 잘 되는가?
4. **Where it fails** (most important) — 언제, 왜 깨지는가?
5. **Attack surface** — 무엇을 고려하지 않았는가? 무엇이 부족한가? 어떤 구조가 실패를 야기하는가?

Required write-up format: *problem definition → motivation → main idea →
conclusion*, plus a "연구와 연결" (connection to this project) section.

## Reading list

| # | Paper | Venue |
|---|---|---|
| 1 | Sandbox Prefetching | HPCA 2014 |
| 2 | Best-Offset Hardware Prefetching (BOP) | HPCA 2016 |
| 3 | Signature Path Prefetcher (SPP) | MICRO 2016 |
| 4 | Spatial Memory Streaming (SMS) | ISCA 2006 |
| 5 | IPCP | ISCA 2020 |
| 6 | A New Formulation of Neural Data Prefetching | ISCA 2024 |
| 7 | Learning Memory Access Patterns | ICML 2018 |
| 8 | Micro-Armed Bandit | MICRO 2023 |
| 9 | CLIP | MICRO 2023 |
| 10 | Alecto | HPCA 2025 |
| 11 | Feedback Directed Prefetching | HPCA 2007 |

Written notes for Sandbox and BOP follow. Only BOP has a custom module in
this repository; there is no Sandbox implementation or Sandbox result set.
The remaining titles are a reading list, not evidence that those papers
have been reviewed or reproduced.

---

## Best-Offset Hardware Prefetching (BOP) — HPCA 2016

**Problem definition**

1. 기존 offset 기반의 prefetcher는 고정된 accurate offset은 잘 찾으나, timeliness를
   고려하지 않아서 성능에 한계가 존재.
2. prefetch의 주 목적은 memory latency를 줄이는 것인데, accuracy·coverage만
   고려해서는 latency를 충분히 가릴 수 없음.

**Motivation**

offset scoring에 timeliness를 추가해서 가장 높은 accuracy·timeliness를 갖는
offset을 online으로 학습한다면 성능을 더 개선할 수 있다.

**Main idea**

1. offset 선정에 timeliness를 고려해서, hit contribution이 가장 높은 offset을
   현재 prefetch할 후보로 선택.
2. RR (Recent Requests) table을 활용해 과거 access 패턴을 참고하여 현재
   offset의 timeliness 및 accuracy를 판단.

**Contribution**

1. 낮은 hardware overhead로 timeliness까지 갖춘 고성능 prefetching이 가능.
2. spatial locality가 높거나 stride가 일정한 패턴에 특히 강함 — offset이 더
   큰 패턴까지 커버 가능.
3. Sandbox 같은 별도 control layer 없이도, offset selection 단계 자체에서
   높은 accuracy·timeliness를 확보.

**Where it fails / limitations**

1. timeliness보다 coverage가 중요한 패턴에서는 약함.
2. 고정된 offset set을 사용하기 때문에 리스트 밖의 패턴은 잡지 못함.
3. 한 번에 offset 1개만 prefetch하므로, 다양한 pattern이나 phase 전환에
   취약함.
4. low-score throttling으로 인해, prefetcher 효율이 낮아지면 조금이라도
   얻을 수 있는 이득까지 못 받는 경우가 생김.

**Connection to this project**

Main idea로 강조되진 않았지만, low-score throttling 정책은 이 프로젝트가
목표로 하는 "prefetch control"의 한 형태로 볼 수 있다. 다만 BOP는 low score가
나오면 단순히 prefetching을 끄기만 할 뿐, *왜* low score가 나왔는지에 대한
분석은 하지 않는다 — 이는 `429.mcf`처럼 전반적으로 low score가 나와 prefetcher
전체가 꺼지는 workload에서 비최적 의사결정으로 이어질 수 있다. 이 프로젝트의
BOP 구현에도 동일한 low-score throttling을 넣었고, `mcf`·`omnetpp`에서 왜 낮은
점수가 나오는지 그 원인을 ML feature로 분류해 throttling 로직을 세우는 것이
다음 단계 목표다. 또한 `lbm`에서 큰 개선이 관찰되는지를 BOP 구현이 제대로
됐는지 확인하는 주요 지표로 사용하고 있다 (see
[`research/results/baseline_comparison.md`](results/baseline_comparison.md)).

---

## Sandbox Prefetching — HPCA 2014

**Problem definition**

1. 과도한 prefetching으로 인한 bandwidth 낭비 및 cache pollution 문제가 존재.
2. accuracy ↔ coverage trade-off — 앞으로의 prefetch 연구에서도 계속 주목해야
   하는 축.

**Motivation**

confirmation-based prefetcher의 정확한 pattern 확보와, immediate prefetcher의
즉각적인 prefetch 속도, 이 두 가지 장점만 취할 수 있다면? 그리고 그 logic의
구현 overhead까지 줄일 수 있다면? → 실제 메모리 시스템에 영향을 주지 않는
"실험실(sandbox)" 환경을 두고, hardware overhead를 줄이기 위해 Bloom filter를
사용한다. 즉각적 prefetch는 원래 불필요한 prefetch도 많이 하므로, sandbox
안에서 가장 정확하다고 평가된 prefetcher만 즉각적으로 내보낸다.

**Main idea**

위 두 가지(confirmation 방식의 정확성 + immediate 방식의 속도)를 sandbox
evaluation 구조로 결합한 것이 핵심. memory-intensive workload, 특히 규칙적인
stride가 있는 패턴에 강하다 — 본 연구에서도 `lbm`, `milc`, `libquantum`에서
큰 개선이 관찰됨. 반대로 access pattern이 불규칙하거나 bandwidth가 제한된
환경에서는 취약한데, 결국 sandbox 안에서 후보를 고르는 방식이므로 candidate
prefetcher 자체가 안 먹히는 workload에서는 sandbox도 무력하다. 즉각성을 위해
공격적으로 prefetch하기 때문에 bandwidth 소모가 크고, 불규칙한 패턴처럼 효율이
떨어지는 상황에서는 오히려 손해가 될 수 있다.

**Trade-offs identified**

- accuracy ↑ → coverage ↓
- coverage ↑ → bandwidth ↑
- timeliness ↑ → aggressiveness ↑

**Where it fails / limitations**

정확한 prefetch를 "판단"하는 방법일 뿐이므로, 기반 prefetcher 자체가 통하지
않는 불규칙 workload에서는 효과가 없다. 높은 정확도·높은 공격성을 확보해도,
그 prefetch가 *적시에(timely)* 도착하는지는 별도로 보장되지 않는다.

**Connection to this project**

1. accuracy ↔ coverage ↔ timeliness 사이에는 상호 trade-off가 있으므로, ML
   feature 설계 시 이 지표들 간의 관계를 함께 모델링해야 한다.
2. "여러 prefetch 후보 중 가장 정확한 것을 선택한다"는 아이디어는 이 프로젝트가
   지향하는 prefetch-control 개념의 원조 격이지만, sandbox 내부 prefetcher의
   한계에 그대로 종속된다는 문제가 있다. 이 한계를 ML로 보정할 수 있다면
   (candidate quality를 ML로 보정) 충분한 기여가 될 수 있다.

**Conclusion**

부정확한 prefetch는 cache pollution·bandwidth 문제를, 지나치게 신중한
prefetch는 latency 문제를 낳는다. Sandbox는 정확한 "실험실" 환경을 만들어
공격적이면서도 정확한 prefetch를 하도록 하지만, 여전히 불규칙 패턴과
timeliness 문제에는 취약하다.
