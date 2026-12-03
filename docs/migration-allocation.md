# Migration Allocation Strategies

## 1. Scope

The three supplied allocation controllers calculate candidate VM migration allocations. They do not themselves perform the underlying VM migration.

All three use internal cloud resource models and migration services, apply target-host blacklists and source VM/host whitelists, and consider only hypervisors that are `up` and `enabled`. Hypervisors whose reported memory total is at or above `sys.maxsize` are excluded by the supplied code (comments associate this with unreachable Salt minions).

The planned allocation configuration supplied by these controllers is `{"retries": 1, "timeout": 1200}`. The precise interpretation of these fields belongs to the lower-level migration component and should be documented there.

## 2. Strategy comparison

| Strategy | Balancing objective | Source VM selection | Destination selection |
|---|---|---|---|
| Resource Balance | Reduce CPU/memory hotspots by moving non-critical VMs from hosts above configured thresholds | Sorts candidates by landscape, RAM, and priority, then randomly selects from a small top-ranked set | Selects low-memory-utilization candidates and randomizes among them |
| Critical Balance | Distribute critical VMs across eligible hypervisors while considering resource characteristics | Selects a VM whose volume/RAM feature vector is close to a calculated transfer target; cluster members receive priority | Starts with hosts having the minimum critical-VM count, then scores resource characteristics and checks memory headroom |
| Cluster Balance | Distribute each cluster's members across hypervisors | Sorts members by priority, landscape, and RAM; respects a per-source-host allocation limit | Starts with hosts having the minimum member count; critical VMs receive additional destination scoring |

## 3. Resource Balance

**Objective:** reduce CPU and memory hotspots without selecting critical-priority VMs.

Default configuration:

| Setting | Default |
|---|---:|
| `cpu_threshold` | `1` |
| `mem_threshold` | `1` |
| `max_migrations` | `1` |
| `migration_num` | `1` |

The threshold values are ratios (the default `1` represents 100%).

The controller:

1. excludes critical-priority VMs;
2. builds host CPU/memory usage and non-critical VM counts;
3. classifies eligible hosts as sources when CPU **or** memory reaches its threshold, and as targets when both remain below thresholds;
4. excludes ineligible hosts, blacklisted target hosts, whitelisted VMs/hosts, and cluster-member VMs;
5. keeps active source VMs and sorts them by landscape, RAM, and priority;
6. randomly samples from the top five candidates, capped by `migration_num`;
7. selects up to three target candidates with low memory utilization and randomizes their order;
8. creates allocation objects.

`max_migrations` is checked against the number of VMs already migrating on a source host. It should not be described as a strict cap on the number of newly planned allocations without reviewing the surrounding caller and migration lifecycle.

## 4. Critical Balance

**Objective:** distribute critical-priority VMs more evenly while considering attached-volume count and RAM characteristics.

Default configuration:

| Setting | Default |
|---|---:|
| `delta_threshold` | `1` |
| `max_migrations` | `1` |
| `weight_vol` | `0.5` |
| `weight_ram` | `0.5` |
| `target_max_usage` | `0.9` |

The controller clears server `extinfo`, loads cluster membership context, selects critical VMs, and builds normalized volume-count and RAM features. It estimates expected critical-VM counts per eligible host and identifies hosts above their expected count.

For each source/target pair, it chooses an active, non-whitelisted VM using a feature-distance calculation intended to move the source and target resource profiles toward a balanced distribution. Cluster membership is prioritized and checked against a distribution guard. The destination is selected from hosts with the minimum critical-VM count, using weighted resource scoring and a memory-headroom check.

The supplied loop visits each source host once, so it creates at most one source-target pair per source host in one pass. Increasing `max_migrations` does not by itself make the loop revisit that host for multiple pairs.

## 5. Cluster Balance

**Objective:** distribute the members of each cluster across eligible hypervisors.

Key defaults/parameters include:

- maximum of three target hypervisors considered;
- `target_num=3`;
- `migration_num=1`;
- `target_max_usage=0.95`;
- volume and RAM scoring weights of `0.5` each.

For each cluster, the controller:

1. resolves the cluster's member servers;
2. maps members to eligible hypervisors;
3. calculates an expected member distribution;
4. identifies source hosts above their expected count;
5. orders candidate VMs by priority, landscape, and RAM;
6. selects active, non-whitelisted VMs while respecting the per-source-host allocation limit;
7. chooses among hosts with the minimum cluster-member count;
8. applies blacklist and current memory-utilization filters;
9. updates in-memory planned counts so subsequent allocations account for earlier planned moves;
10. emits an allocation with cluster metadata.

Critical VMs receive additional destination scoring based on critical-VM distribution and resource characteristics. Non-critical target ordering is less explicitly resource-ranked in the supplied controller.

## 6. Review notes before production claims

The following are implementation review observations, not proof of observed production failures:

- Resource Balance can fail if the candidate list is shorter than `migration_num` when passed to `random.sample`; it also assumes a source-host-to-server mapping exists.
- Resource Balance removes cluster-member VMs after random sampling, so it does not necessarily backfill from the remaining candidates.
- Critical Balance's `max_migrations` setting does not increase the one-pair-per-source-host behavior of the current source-host iteration.
- Critical Balance and Cluster Balance use a logarithmic RAM feature transform; positive RAM values below 1 GiB should be checked carefully to avoid a `log2(0)` domain error.
- Critical Balance's cluster-member guard is inside exception handling; confirm that an exception cannot accidentally turn a safety check into a fail-open path.
- Cluster Balance filters destinations by current memory utilization but does not visibly apply the same projected post-migration RAM headroom calculation used by Critical Balance.
- Cluster Balance's expected distribution is calculated from the supplied member list; verify how members on excluded or ineligible hypervisors affect that calculation.
- The allocation controllers' exception sort branches repeat the same sort expression and do not provide a materially different fallback.

These points should be addressed or explicitly accepted before presenting the strategies as production-hardened.
