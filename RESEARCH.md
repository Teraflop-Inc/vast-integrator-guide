# CWORK-1344 research: what an integrator needs, what Vast's docs cover, what real integrations get wrong

Written 2026-12-08. Read-only. Nothing was rented, posted, or opened.

Labels on every claim:

- **opened**: read in this session; the link or file and line are given.
- **measured**: a read-only Vast API call made in this session (2026-12-08), described inline.
- **user report**: someone's own account in their repo, not checked by us.
- **inferred**: read from code, not run.

Code read at these commits (shallow clones, 2026-12-08):

| Repo | Commit |
|---|---|
| skypilot-org/skypilot | `ed49b67cd433dc89b098a4fb4c0f0d63f7e53762` |
| dstackai/dstack | `6733b0ac99012347123415276b8e4d89ea778591` |
| dstackai/gpuhunt | `e2e14ea4d66e7302127c141ec4332ab86fd2a190` |
| roanbrasil/tempera | `51a63f9d6a8e8f173d13914bcb5564f3eb45014a` |
| Nasus20202/MastersThesis | `1869694ae29774747fb4621b6edcc684c6945765` |
| Deco354/factory-farm-em | `de81c15f7b16c65e54ae7f16fc61b54d64f1d220` |
| khengari77/vast-ai-skill | `c9c38492fbfc26dbe9533069e06e501327b0d33f` |
| vast-ai/vast-cli | `fbbe4c2b6058dc0908a0681bc593b62ae609133c` |

Docs read: https://docs.vast.ai/llms.txt (659 lines) and the pages linked in the table below, fetched as `.md` on 2026-12-08.

## 1. Does Vast's documentation already cover what an integrator needs?

Short answer: **the single calls are documented well; the integration patterns are not.** "Creating Instances with the API" walks through search, create, and one status check, and the API reference covers every endpoint. What is missing is everything a tool needs to run Vast unattended for other people: which host filters matter, how to know an instance is really ready, how to find and destroy instances your tool leaked, how bids are priced and lost, and what fails silently. Those gaps are exactly where the six integrations below have bugs.

| Integrator need | Where Vast's docs cover it | Verdict |
|---|---|---|
| **Search offers with good-host filters** | [Creating Instances with the API, Step 1](https://docs.vast.ai/api-reference/creating-instances-with-api.md) shows `reliability >= 0.99`, `verified`, `rentable`. [search offers API](https://docs.vast.ai/api-reference/search/search-offers.md) lists every field. | **Partial.** No page says which filters matter for unattended work (`direct_port_count`, `cuda_max_good`, `inet_down`, `reliability2`), or why. Default `limit` is not documented (measured: 64 offers). Default order is not documented (measured: by `score`, descending; the first 8 prices were 0.59, 0.97, 0.32, 2.41, ...). That `allocated_storage` changes `dph_total` is in the field description only. |
| **Create with onstart** | [Creating Instances with the API](https://docs.vast.ai/api-reference/creating-instances-with-api.md) (fields table, runtypes, `onstart`, `args_str`, env and `-p` ports). `onstart` 4048-character limit is in the OpenAPI "Key Quirks" ([show instances page](https://docs.vast.ai/api-reference/instances/show-instances.md)). | **Covered.** |
| **Labels to find your instances** | `label` on create (same page). [label instance](https://docs.vast.ai/cli/reference/label-instance.md). [show instances (v1)](https://docs.vast.ai/api-reference/instances/show-instances.md) filters by `label` with `eq`, `in`, `neq`, ... | **Partial.** No guidance on a label scheme. No prefix match: measured, `select_filters={"label":{"like":"cwork%"}}` returns HTTP 400 "like is not a valid search op". So "find all instances my tool made" needs a client-side prefix check over pages of 25. |
| **Readiness** | Status list in [Managing Instances](https://docs.vast.ai/guides/instances/manage-instances.md) (lines 40-43). OpenAPI "Poll trap": `exited`, `unknown`, `offline` never reach `running`. Creating guide end-to-end example: `time.sleep(5)` then one GET. | **Partial.** No definition of ready (running, ports mapped, SSH answers, your process healthy). No timeout advice. Not documented: `created` with an `OCI runtime create failed` message is terminal (dstack handles it, below). Loading is not billed ([Managing Instances](https://docs.vast.ai/guides/instances/manage-instances.md) line 195). |
| **SSH or ports** | [SSH Connection](https://docs.vast.ai/guides/instances/connect/ssh.md), [Networking & Ports](https://docs.vast.ai/guides/instances/connect/networking.md) (random external port per internal port, 64-port cap), `ports` field on the instance. | **Covered.** Gaps are host bugs, from user reports: `/root/.ssh/authorized_keys` with wrong owner on some hosts; the SSH gateway rejects `BatchMode=yes` (khengari77 gotchas). |
| **Destroy and orphan cleanup** | [destroy instance](https://docs.vast.ai/api-reference/instances/destroy-instance.md). Per-instance `CONTAINER_API_KEY` that can only start, stop or destroy its own instance: [Docker Execution Environment](https://docs.vast.ai/guides/instances/docker-environment.md) line 197 and [API Hello World](https://docs.vast.ai/api-reference/hello-world.md) line 119. | **Not covered** for cleanup. Nothing on: listing and destroying leaked instances; that a failed create can still create a (stopped) instance; that a stopped instance keeps billing storage; using `CONTAINER_API_KEY` as a self-destroy deadline on the box. |
| **Bidding for interruptible** | Creating guide "Interruptible (Bid) Instances": search `type: "bid"`, create with `price`. [change bid](https://docs.vast.ai/api-reference/instances/change-bid.md). [Rental Types FAQ](https://docs.vast.ai/guides/reference/faq/rental-types.md): "Can be stopped by higher bids". | **Partial.** Not documented: with `type: "bid"`, the search's `dph_total` becomes the min bid plus storage (measured below), so a price cap works on the bid search but not on the default search. Not documented: whether the instance is billed at your bid or at the clearing price; how to detect "outbid" from the API. Vast's own agent skill says the opposite of the FAQ: "interrupted at any time by another user with a **lower** bid" ([vast-cli `vastai/SKILL.md` line 156](https://github.com/vast-ai/vast-cli/blob/fbbe4c2b6058dc0908a0681bc593b62ae609133c/vastai/SKILL.md#L156)). |
| **Volumes** | [Volumes](https://docs.vast.ai/guides/instances/storage/volumes.md), creating guide "Attaching Volumes". | **Covered.** Local to one machine. Our 2026-12-03 test (`workspace/shared/vast-research/granite-build-shared-storage.md`) found the cross-machine error is a 403 "access denied to volumes", which does not say "wrong machine". |
| **Rate limits and errors** | [Rate Limits and Errors](https://docs.vast.ai/api-reference/rate-limits-and-errors.md): HTTP 429, per endpoint and identity, no `Retry-After`, error body shapes vary. | **Covered**, without numbers. Not documented as a migration: measured, `GET /api/v0/instances/` now returns HTTP 410 `deprecated_endpoint` ("Use /api/v1/instances/ instead"). `GET /api/v0/instances/{id}/` still answers 200. |
| Scoped API keys (extra row) | [Manage API keys](https://docs.vast.ai/guides/reference/api-keys.md), [Permissions](https://docs.vast.ai/api-reference/permissions.md). | **Covered.** |
| Telling Vast which tool rented (extra row) | Not documented. vast-cli appends ` (via <agent-id>)` to its User-Agent when an AI agent runs it ([`vastai/_user_agent.py`](https://github.com/vast-ai/vast-cli/blob/fbbe4c2b6058dc0908a0681bc593b62ae609133c/vastai/_user_agent.py)), from `AI_AGENT` or a harness variable. SkyPilot tags every instance with env `__SOURCE=skypilot` ([utils.py line 228](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/provision/vast/utils.py#L228)). | **Not covered.** Whether Vast counts either is unknown. |

### Overlap with the Vast MCP work (CWORK-1262)

- CWORK-1262's research (2026-10-13) found no official Vast MCP. Since then Vast ships its own agent layer: a `vastai` agent skill (`npx skills add vast-ai/vast-cli --skill vastai`) and plugins for Claude Code, Codex and Cursor with `setup`, `status`, `cost`, `search` and `launch` commands ([Using Vast.ai with Agents](https://docs.vast.ai/guides/get-started/agents.md), opened). Its `status` command flags terminal states "so an agent's polling loop actually terminates".
- That layer is for a person (or their agent) driving their own account. This page is for a tool author whose code rents for many users, unattended. The audiences differ; the facts (filters, terminal states, cleanup, bids) are shared. The page should link the skill, and the skill could link the page.
- Overlap risk is low for the page and high for an MCP: Vast's plugins now cover most of what CWORK-1262 proposed for phase 1.

## 2. What real integrations do, and get wrong

Six codebases, read at the commits above. Line links are permalinks.

### SkyPilot (`sky/provision/vast/`)

Calls: SDK `search_offers` (query string), `create_instance`, `show_instance`, `show_instances`, `start/stop/destroy_instance`. Instances found by label `<cluster>-head` / `<cluster>-worker`.

| Problem | Where | Evidence |
|---|---|---|
| Sends `chunked=true georegion=true`; with vastai 1.11 these broke the GPU filter (issue #11308), then the API rejected them (CWORK-1287). Still in master today. | [utils.py lines 118-126](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/provision/vast/utils.py#L118-L126) | opened |
| Rents `instance_list[0]` from a search with no order and no host-quality filter (no reliability, no verified, no ports). Default order is `score`, not price (measured). | [utils.py lines 132-139](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/provision/vast/utils.py#L132-L139) | opened, measured |
| **Writes the user's account API key onto the rented host** (`echo "<key>" > ~/.vast_api_key` in onstart). The host machine belongs to a third party. Vast already injects a restricted `CONTAINER_API_KEY`. | [utils.py lines 202-205](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/provision/vast/utils.py#L202-L205) | opened; impact inferred |
| Readiness loop has no timeout and no terminal-state exit: an instance that goes `exited` or `offline` never has `RUNNING` with an `ssh_port`, so `sky launch` waits forever while disk bills. | [instance.py lines 152-164](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/provision/vast/instance.py#L152-L164) | inferred |
| `status_map` has no entry for `CREATED`, `SCHEDULING`, `OFFLINE`, `UNKNOWN`, so `query_instances` raises `KeyError` while an instance is in one of those states. | [instance.py lines 283-292](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/provision/vast/instance.py#L283-L292) | inferred |
| Spot bid is always `min_bid`. | [utils.py lines 182-183](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/provision/vast/utils.py#L182-L183) | opened |
| Only port 8080 is exposed, via a guessed `ssh_port + 1`; Vast reports real mappings in the instance's `ports` field. | [instance.py lines 313-355](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/provision/vast/instance.py#L313-L355) | opened |
| Requires `vastai-sdk>=0.1.12`; a fresh install on 2026-12-03 resolved 0.2.5, which lacks `.client`, so every launch failed. Latest is 1.14.0 (PyPI, 2026-12-08). | [dependencies.py line 265](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/setup_files/dependencies.py#L265) | opened; failure measured 2026-12-03 in granite-build-shared-storage.md |

Good: `__SOURCE=skypilot` env tag on every instance ([utils.py line 228](https://github.com/skypilot-org/skypilot/blob/ed49b67cd433dc89b098a4fb4c0f0d63f7e53762/sky/provision/vast/utils.py#L228)).

### dstack (`backends/vastai/`) and gpuhunt (`providers/vastai.py`)

dstack is the most careful integration we read. It is the best source of patterns for the page.

Calls: raw REST. `POST /api/v0/bundles/` (in gpuhunt), `PUT /api/v0/asks/{id}/`, `GET` and `DELETE /api/v0/instances/{id}/`, `GET /api/v1/instances/` for auth.

Good patterns:

- Host filters: `direct_port_count >= 1`, `reliability2 >= 0.9`, `inet_down > 128`, `verified`, `cuda_max_good >= 12.8`, `compute_cap >= 600` ([compute.py lines 63-76](https://github.com/dstackai/dstack/blob/6733b0ac99012347123415276b8e4d89ea778591/src/dstack/_internal/core/backends/vastai/compute.py#L63-L76)).
- A failed create can still create an instance: "Vast.ai creates spot instances in the stopped state and returns an error if the bid is insufficient" ([api_client.py lines 15-29](https://github.com/dstackai/dstack/blob/6733b0ac99012347123415276b8e4d89ea778591/src/dstack/_internal/core/backends/vastai/api_client.py#L15-L29)). dstack destroys it with rate-limit retries ([compute.py lines 161-169](https://github.com/dstackai/dstack/blob/6733b0ac99012347123415276b8e4d89ea778591/src/dstack/_internal/core/backends/vastai/compute.py#L161-L169), [lines 232-260](https://github.com/dstackai/dstack/blob/6733b0ac99012347123415276b8e4d89ea778591/src/dstack/_internal/core/backends/vastai/compute.py#L232-L260)).
- Terminal states: `created` plus `OCI runtime create failed`, and `cur_state == intended_status == next_state == "stopped"` (outbid) ([compute.py lines 211-225](https://github.com/dstackai/dstack/blob/6733b0ac99012347123415276b8e4d89ea778591/src/dstack/_internal/core/backends/vastai/compute.py#L211-L225)).
- Destroy treats `no_such_instance` as success, so it is idempotent ([api_client.py lines 105-115](https://github.com/dstackai/dstack/blob/6733b0ac99012347123415276b8e4d89ea778591/src/dstack/_internal/core/backends/vastai/api_client.py#L105-L115)).

Problems:

| Problem | Where | Evidence |
|---|---|---|
| No orphan cleanup for Vast: the backend does not implement `ComputeWithResourceListingSupport`, so instances lost by dstack keep billing (issue #4546). | [compute.py lines 50-53](https://github.com/dstackai/dstack/blob/6733b0ac99012347123415276b8e4d89ea778591/src/dstack/_internal/core/backends/vastai/compute.py#L50-L53) | opened (grep for the mixin in `backends/vastai/` is empty) |
| A `max_price` cap is sent as `dph_total <= max_price` on the default (on-demand) search, so cheap spot offers on machines with an expensive on-demand price never come back (issue #4516). | [gpuhunt vastai.py lines 154-157](https://github.com/dstackai/gpuhunt/blob/e2e14ea4d66e7302127c141ec4332ab86fd2a190/src/gpuhunt/providers/vastai.py#L154-L157) | opened. Measured fix path below. |
| No `allocated_storage` in the search, so `dph_total` is priced at 8 GB of disk; gpuhunt adds disk cost itself afterward. | [gpuhunt vastai.py lines 46-51, 87](https://github.com/dstackai/gpuhunt/blob/e2e14ea4d66e7302127c141ec4332ab86fd2a190/src/gpuhunt/providers/vastai.py#L46-L51) | opened |
| No `limit`, so the search returns the default 64 offers (measured), ordered by score. With strict filters that is fine; with loose ones, cheaper matches are cut. | same | measured |
| Bid is always `min_bid` (maintainer's choice on #4516: Vast bills at the bid). | [compute.py lines 144-150](https://github.com/dstackai/dstack/blob/6733b0ac99012347123415276b8e4d89ea778591/src/dstack/_internal/core/backends/vastai/compute.py#L144-L150) | opened |
| Instance name length 60 is "undocumented but names of len 60 work". | [compute.py lines 46-47](https://github.com/dstackai/dstack/blob/6733b0ac99012347123415276b8e4d89ea778591/src/dstack/_internal/core/backends/vastai/compute.py#L46-L47) | opened |

**Measured: the bid search fixes the price cap.** Same offer, two searches: on-demand `dph_total` 0.869, `min_bid` 0.202; with `"type": "bid"`, `dph_total` 0.204. Five more offers showed the same (bid-search `dph_total` = `min_bid` + storage). So a tool that wants spot under a cap sends a second search with `"type": "bid"` and the same `dph_total` cap. This is simpler than the `min_bid` filter proposed on #4516.

### tempera (`crates/tempera-cloud/src/vast.rs`, Rust)

The repo whose issue says "requires filtering out bad hosts". Its own header: "not yet exercised against a live account" ([lines 6-7](https://github.com/roanbrasil/tempera/blob/51a63f9d6a8e8f173d13914bcb5564f3eb45014a/crates/tempera-cloud/src/vast.rs#L6-L7)).

| Problem | Where | Evidence |
|---|---|---|
| **Lists instances with `GET /api/v0/instances/`, which now returns HTTP 410.** `status()` and `instances()` go through it, so status checks and any cleanup fail. | [lines 214-224](https://github.com/roanbrasil/tempera/blob/51a63f9d6a8e8f173d13914bcb5564f3eb45014a/crates/tempera-cloud/src/vast.rs#L214-L224), [lines 197-212](https://github.com/roanbrasil/tempera/blob/51a63f9d6a8e8f173d13914bcb5564f3eb45014a/crates/tempera-cloud/src/vast.rs#L197-L212) | endpoint measured (410 `deprecated_endpoint`); tempera not run |
| A create that returns `success: false` with a `new_contract` (the stopped-instance case above) is treated as plain failure; the instance is not destroyed. | [lines 181-195](https://github.com/roanbrasil/tempera/blob/51a63f9d6a8e8f173d13914bcb5564f3eb45014a/crates/tempera-cloud/src/vast.rs#L181-L195) | inferred |
| `exited` and `offline` map to `Stopped`, the same as a normal stop, so a dead host looks resumable. | [lines 132-137](https://github.com/roanbrasil/tempera/blob/51a63f9d6a8e8f173d13914bcb5564f3eb45014a/crates/tempera-cloud/src/vast.rs#L132-L137) | inferred |
| Spot bid defaults to `min_bid`. | [line 125](https://github.com/roanbrasil/tempera/blob/51a63f9d6a8e8f173d13914bcb5564f3eb45014a/crates/tempera-cloud/src/vast.rs#L125) | opened |

Good: bid search uses `"type": "bid"` and sorts by price ([lines 58-71](https://github.com/roanbrasil/tempera/blob/51a63f9d6a8e8f173d13914bcb5564f3eb45014a/crates/tempera-cloud/src/vast.rs#L58-L71)); `reliability2 >= 0.98` and `inet_down >= 100`; 404 on destroy counts as done ([lines 226-236](https://github.com/roanbrasil/tempera/blob/51a63f9d6a8e8f173d13914bcb5564f3eb45014a/crates/tempera-cloud/src/vast.rs#L226-L236)).

### Nasus20202/MastersThesis (`inference/src/inference/vast/`, Python SDK)

Calls: SDK `search_offers`, `create_instance` (`runtype="args"`), `show_instance`, `show_instances`, `logs`, `destroy_instance`.

Good: one label per CI run and a cleanup job that runs `if: always()` and destroys by label, "so an instance rented by a cancelled start goes too" ([benchmark-vast.yaml lines 182-215](https://github.com/Nasus20202/MastersThesis/blob/1869694ae29774747fb4621b6edcc684c6945765/.github/workflows/benchmark-vast.yaml#L182-L215)). Search passes `storage=` so prices include the disk, sorts by `dph_total`, and filters reliability, CUDA, ports and bandwidth ([api.py lines 56-77](https://github.com/Nasus20202/MastersThesis/blob/1869694ae29774747fb4621b6edcc684c6945765/inference/src/inference/vast/api.py#L56-L77)).

Problem: the port wait exits only on `exited`, not `offline` or `unknown`, and has no deadline of its own; the 45-minute job timeout is the backstop ([server.py lines 95-114](https://github.com/Nasus20202/MastersThesis/blob/1869694ae29774747fb4621b6edcc684c6945765/inference/src/inference/vast/server.py#L95-L114)). Inferred.

### Deco354/factory-farm-em (`scripts/vast/`, bash over the CLI) and khengari77/vast-ai-skill

Two field reports from people who ran real jobs. Both are user reports.

- The CLI "exits 0 on most failures and reports them as JSON on stderr", and `destroy instance` "exits 0 and prints nothing useful even when it fails", so they confirm a destroy by listing until the instance is gone ([factory-farm common.sh lines 159-161 and 430-441](https://github.com/Deco354/factory-farm-em/blob/de81c15f7b16c65e54ae7f16fc61b54d64f1d220/scripts/vast/common.sh#L430-L441)).
- Without `--storage`, `dph_total` was "about $0.05/hr low on a 120 GB box" ([common.sh lines 201-208](https://github.com/Deco354/factory-farm-em/blob/de81c15f7b16c65e54ae7f16fc61b54d64f1d220/scripts/vast/common.sh#L201-L208)).
- Some hosts write `/root/.ssh/authorized_keys` with an unknown owner, and sshd refuses it; fixed with an onstart loop ([common.sh lines 174-199](https://github.com/Deco354/factory-farm-em/blob/de81c15f7b16c65e54ae7f16fc61b54d64f1d220/scripts/vast/common.sh#L174-L199)).
- Create returns `success: false` with a `new_contract` when the offer was taken: a stopped box exists and must be destroyed. Renting can fail with 401 "requires Two Factor Authentication" when the 2FA session expires (about a day). ([vast-ai-skill references/gotchas.md](https://github.com/khengari77/vast-ai-skill/blob/c9c38492fbfc26dbe9533069e06e501327b0d33f/references/gotchas.md))
- Self-destroy from inside the box with `CONTAINER_ID` and `CONTAINER_API_KEY` read from `/proc/1/environ`, because SSH sessions do not see them ([self_destroy.sh](https://github.com/khengari77/vast-ai-skill/blob/c9c38492fbfc26dbe9533069e06e501327b0d33f/scripts/self_destroy.sh)).

### Others checked

- patel-uday/epochmatic: no Vast code yet (grep of the clone, 2026-12-08).
- igrgin/autoresearch-lab: read-only Vast use with a scoped `instance_read` key ([src/security/entry-contract.ts line 18](https://github.com/igrgin/autoresearch-lab/blob/c69e3e28e1efb6bf4916286c2dce9887d573276f/src/security/entry-contract.ts#L18)); no renting code yet.
- ibm-granite/granite.build: rents through SkyPilot, so it inherits SkyPilot's problems (see `granite-build-shared-storage.md`).

## 3. Patterns across all six

| Mistake | Seen in |
|---|---|
| Takes the first offer without sorting by price, or prices without the real disk | SkyPilot, gpuhunt (disk), factory-farm before its fix |
| No terminal-state exit or no deadline when waiting for ready | SkyPilot, MastersThesis, tempera |
| Failed create leaves a stopped instance that nobody destroys | tempera, SkyPilot (inferred: no handling) |
| No orphan sweep by label | dstack, SkyPilot, tempera |
| Trusts the CLI exit code or the destroy response without checking the list | factory-farm found it the hard way |
| Bids exactly `min_bid` | SkyPilot, dstack, tempera |
| Uses a deprecated endpoint | tempera (v0 list, 410 today) |
| Puts the account key on the host | SkyPilot |

## 4. Measured facts used above (2026-12-08, read-only)

| Call | Result |
|---|---|
| `GET /api/v0/instances/` | HTTP 410, `{"error":"deprecated_endpoint","msg":"/api/v0/instances/ is deprecated. Use /api/v1/instances/ instead."}` |
| `GET /api/v0/instances/1/` | HTTP 200, `{"instances": null}` |
| `GET /api/v1/instances/` | HTTP 200; fields `total_instances`, `label_counts`, `instances`, `next_token` |
| `GET /api/v1/instances/?select_filters={"label":{"like":"cwork%"}}` | HTTP 400, "like is not a valid search op" |
| `POST /api/v0/bundles/` with only `verified` and `rentable` | 64 offers, ordered by `score` descending |
| Same with `"limit": 5000` and only `rentable` | 2190 offers. Reliability deciles 0.947 to 0.998; 71% at or above 0.98 |
| Same offer, on-demand vs `"type": "bid"` search | `dph_total` 0.869 vs 0.204; `min_bid` 0.202 in both |
