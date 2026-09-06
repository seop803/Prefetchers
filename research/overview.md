# Project Overview

**Goal:** build toward a runtime-aware, ML-assisted hardware prefetch
*controller* — something that arbitrates between or corrects existing
prefetching mechanisms based on observed runtime behavior, rather than a new
static prediction table. The plan is staged rather than jumping straight to
an ML model, since the literature review (see
[`paper_reviews.md`](paper_reviews.md)) shows that most existing designs
have well-known, workload-dependent failure modes (`mcf`-style pointer
chasing, accuracy/coverage/timeliness trade-offs) that a controller needs a
concrete baseline understanding of before it can usefully arbitrate.

## Current stage: baseline audit

The archived results and implementation have unresolved provenance and
adaptation limitations. Read [the audit](implementation_audit.md) before
using them as evidence of a particular algorithmic failure mode.

This repository currently covers the **baseline** stage:

1. A ChampSim fork with an original **Best-Offset Prefetcher (BOP)**
   implementation (`prefetcher/bop/`), evaluated against ChampSim's built-in
   `next_line`, `ip_stride`, `va_ampm_lite`, and `spp_dev` prefetchers.
2. Accuracy / coverage / timeliness instrumentation added to ChampSim's stats
   pipeline (see `NOTICE.md`) so every prefetcher can be compared on the same
   footing.
3. A workload set chosen for behavioral diversity rather than convenience
   (see [`workload_selection.md`](workload_selection.md)).
4. Results and per-workload analysis in
   [`results/baseline_comparison.md`](results/baseline_comparison.md).

## Planned next stages

Following the structure sketched during project setup:

- **ML generation** — a lightweight model that generates or scores prefetch
  candidates using the accuracy/coverage/timeliness feature interface built
  in the baseline stage, informed by the reading on ICML'18 "Learning Memory
  Access Patterns", "A New Formulation of Neural Data Prefetching" (ISCA'24),
  and CLIP (MICRO'23).
- **Runtime control** — gating, candidate selection, and arbitration logic
  sitting above one or more baseline prefetchers, testing workload-dependent hypotheses after validating the baseline
  implementation and collecting phase-level learning telemetry. Micro-Armed Bandit
  (MICRO'23), IPCP (ISCA'20), and Alecto (HPCA'25) are the closest prior work
  here.

See [`methodology.md`](methodology.md) for how experiments in the current
stage are run, and [`paper_reviews.md`](paper_reviews.md) for the literature
this plan is built on.
