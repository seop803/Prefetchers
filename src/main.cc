/*
 *    Copyright 2023 The ChampSim Contributors
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

/*
 * Modified by seop803 (2026): added --baseline-demand-miss option and an
 * end-of-run accuracy/coverage summary block. See NOTICE.md for details.
 */

#include <algorithm>
#include <charconv>
#include <fstream>
#include <map>
#include <numeric>
#include <string>
#include <vector>
#include <CLI/CLI.hpp>
#include <fmt/core.h>

#include "cache.h" // for CACHE
#include "champsim.h"
#ifndef CHAMPSIM_TEST_BUILD
#include "core_inst.inc"
#endif
#include "defaults.hpp"
#include "environment.h"
#include "ooo_cpu.h" // for O3_CPU
#include "phase_info.h"
#include "stats_printer.h"
#include "tracereader.h"
#include "vmem.h"

namespace champsim
{
std::vector<phase_stats> main(environment& env, std::vector<phase_info>& phases, std::vector<tracereader>& traces);
}

#ifndef CHAMPSIM_TEST_BUILD
using configured_environment = champsim::configured::generated_environment<CHAMPSIM_BUILD>;

const std::size_t NUM_CPUS = configured_environment::num_cpus;

const unsigned BLOCK_SIZE = configured_environment::block_size;
const unsigned PAGE_SIZE = configured_environment::page_size;
#endif
const unsigned LOG2_BLOCK_SIZE = champsim::lg2(BLOCK_SIZE);
const unsigned LOG2_PAGE_SIZE = champsim::lg2(PAGE_SIZE);

#ifndef CHAMPSIM_TEST_BUILD
int main(int argc, char** argv) // NOLINT(bugprone-exception-escape)
{
  configured_environment gen_environment{};

  CLI::App app{"A microarchitecture simulator for research and education"};

  bool knob_cloudsuite{false};
  long long warmup_instructions = 0;
  long long simulation_instructions = std::numeric_limits<long long>::max();
  std::string json_file_name;
  std::vector<std::string> trace_names;
  std::vector<std::string> baseline_miss_args;

  auto set_heartbeat_callback = [&](auto) {
    for (O3_CPU& cpu : gen_environment.cpu_view()) {
      cpu.show_heartbeat = false;
    }
  };

  app.add_flag("-c,--cloudsuite", knob_cloudsuite, "Read all traces using the cloudsuite format");
  app.add_flag("--hide-heartbeat", set_heartbeat_callback, "Hide the heartbeat output");
  auto* warmup_instr_option = app.add_option("-w,--warmup-instructions", warmup_instructions, "The number of instructions in the warmup phase");
  auto* deprec_warmup_instr_option =
      app.add_option("--warmup_instructions", warmup_instructions, "[deprecated] use --warmup-instructions instead")->excludes(warmup_instr_option);
  auto* sim_instr_option = app.add_option("-i,--simulation-instructions", simulation_instructions,
                                          "The number of instructions in the detailed phase. If not specified, run to the end of the trace.");
  auto* deprec_sim_instr_option =
      app.add_option("--simulation_instructions", simulation_instructions, "[deprecated] use --simulation-instructions instead")->excludes(sim_instr_option);

  auto* json_option =
      app.add_option("--json", json_file_name, "The name of the file to receive JSON output. If no name is specified, stdout will be used")->expected(0, 1);

  app.add_option("--baseline-demand-miss", baseline_miss_args,
                 "Baseline demand miss count (no-prefetch run) for coverage calculation. "
                 "Format: CACHE_NAME:COUNT (e.g., cpu0_L2C:12345). Repeatable for multiple caches.");

  app.add_option("traces", trace_names, "The paths to the traces")->required()->expected(NUM_CPUS)->check(CLI::ExistingFile);

  CLI11_PARSE(app, argc, argv);

  // Reject invalid baselines before paying the cost of a simulation.
  std::map<std::string, uint64_t> baseline_miss_map;
  for (const auto& arg : baseline_miss_args) {
    const auto sep = arg.find(':');
    uint64_t count = 0;
    if (sep == std::string::npos || sep == 0 || sep + 1 == arg.size()) {
      fmt::print(stderr, "Invalid baseline '{}': expected CACHE_NAME:COUNT\n", arg);
      return 1;
    }
    const auto name = arg.substr(0, sep);
    const char* first = arg.data() + sep + 1;
    const char* last = arg.data() + arg.size();
    const auto parsed = std::from_chars(first, last, count);
    bool known_cache = false;
    for (const auto& cache : gen_environment.cache_view())
      known_cache = known_cache || cache.NAME == name;
    if (parsed.ec != std::errc{} || parsed.ptr != last || !known_cache || baseline_miss_map.count(name)) {
      fmt::print(stderr, "Invalid baseline '{}': use a unique, exact cache name and an unsigned integer count\n", arg);
      return 1;
    }
    baseline_miss_map.emplace(name, count);
  }

  const bool warmup_given = (warmup_instr_option->count() > 0) || (deprec_warmup_instr_option->count() > 0);
  const bool simulation_given = (sim_instr_option->count() > 0) || (deprec_sim_instr_option->count() > 0);

  if (deprec_warmup_instr_option->count() > 0) {
    fmt::print("WARNING: option --warmup_instructions is deprecated. Use --warmup-instructions instead.\n");
  }

  if (deprec_sim_instr_option->count() > 0) {
    fmt::print("WARNING: option --simulation_instructions is deprecated. Use --simulation-instructions instead.\n");
  }

  if (simulation_given && !warmup_given) {
    // Warmup is 20% by default
    // NOLINTNEXTLINE(cppcoreguidelines-avoid-magic-numbers,readability-magic-numbers)
    warmup_instructions = simulation_instructions / 5;
  }

  std::vector<champsim::tracereader> traces;
  std::transform(
      std::begin(trace_names), std::end(trace_names), std::back_inserter(traces),
      [knob_cloudsuite, repeat = simulation_given, i = uint8_t(0)](auto name) mutable { return get_tracereader(name, i++, knob_cloudsuite, repeat); });

  std::vector<champsim::phase_info> phases{
      {champsim::phase_info{"Warmup", true, warmup_instructions, std::vector<std::size_t>(std::size(trace_names), 0), trace_names},
       champsim::phase_info{"Simulation", false, simulation_instructions, std::vector<std::size_t>(std::size(trace_names), 0), trace_names}}};

  for (auto& p : phases) {
    std::iota(std::begin(p.trace_index), std::end(p.trace_index), 0);
  }

  fmt::print("\n*** ChampSim Multicore Out-of-Order Simulator ***\nWarmup Instructions: {}\nSimulation Instructions: {}\nNumber of CPUs: {}\nPage size: {}\n\n",
             phases.at(0).length, phases.at(1).length, std::size(gen_environment.cpu_view()), PAGE_SIZE);

  auto phase_stats = champsim::main(gen_environment, phases, traces);

  fmt::print("\nChampSim completed all CPUs\n\n");

  champsim::plain_printer{std::cout}.print(phase_stats);

  for (CACHE& cache : gen_environment.cache_view()) {
    cache.impl_prefetcher_final_stats();
  }

  for (CACHE& cache : gen_environment.cache_view()) {
    cache.impl_replacement_final_stats();
  }

  // ----- Prefetcher Evaluation Metrics -----
  // Find Simulation phase (non-warmup) ROI stats
  auto sim_phase_it = std::find_if(phase_stats.begin(), phase_stats.end(),
                                   [](const champsim::phase_stats& p) { return p.name == "Simulation"; });
  if (sim_phase_it != phase_stats.end()) {
    fmt::print("\n=== Prefetcher Evaluation Metrics ===\n");
    fmt::print("  Accuracy = pf_useful / pf_issued\n");
    fmt::print("  Coverage = (baseline_demand_miss - current_demand_miss) / baseline_demand_miss\n");
    fmt::print("  (counting: pf_useful @ cache.cc:try_hit/handle_miss, pf_issued @ cache.cc:prefetch_line,\n");
    fmt::print("             demand_miss(LOAD+RFO) @ cache.cc:handle_miss)\n\n");

    for (const auto& cache_stat : sim_phase_it->roi_cache_stats) {
      // Aggregate LOAD + RFO misses across all CPUs (current_demand_miss)
      long current_demand_miss = 0;
      for (std::size_t cpu = 0; cpu < NUM_CPUS; ++cpu) {
        current_demand_miss += cache_stat.misses.value_or(std::pair{access_type::LOAD, cpu}, long{});
        current_demand_miss += cache_stat.misses.value_or(std::pair{access_type::RFO,  cpu}, long{});
      }

      // Accuracy
      std::string accuracy_str;
      if (cache_stat.pf_issued > 0) {
        accuracy_str = fmt::format("{:.4f}", static_cast<double>(cache_stat.pf_useful) / static_cast<double>(cache_stat.pf_issued));
      } else {
        accuracy_str = "-";
      }
      fmt::print("{} ACCURACY: {} (pf_useful={} / pf_issued={})\n",
                 cache_stat.name, accuracy_str, cache_stat.pf_useful, cache_stat.pf_issued);

      // Coverage
      auto baseline_it = baseline_miss_map.find(cache_stat.name);
      if (baseline_it != baseline_miss_map.end()) {
        uint64_t baseline = baseline_it->second;
        std::string coverage_str;
        if (baseline > 0) {
          coverage_str = fmt::format("{:.4f}", (static_cast<double>(baseline) - static_cast<double>(current_demand_miss)) / static_cast<double>(baseline));
        } else {
          coverage_str = "-";
        }
        fmt::print("{} COVERAGE: {} (baseline_demand_miss={} current_demand_miss={})\n",
                   cache_stat.name, coverage_str, baseline, current_demand_miss);
      } else {
        fmt::print("{} COVERAGE: - (no baseline provided; run without prefetcher and pass --baseline-demand-miss {}:{})\n",
                   cache_stat.name, cache_stat.name, current_demand_miss);
      }
      fmt::print("\n");
    }
  }
  // ------------------------------------------

  if (json_option->count() > 0) {
    if (json_file_name.empty()) {
      champsim::json_printer{std::cout}.print(phase_stats);
    } else {
      std::ofstream json_file{json_file_name};
      champsim::json_printer{json_file}.print(phase_stats);
    }
  }

  return 0;
}
#endif
