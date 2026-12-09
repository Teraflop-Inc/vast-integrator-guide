# Outline: "Add Vast.ai to your orchestrator" (docs.vast.ai page)

Every section is **DRAFT**: written, ready for review. Facts come from `RESEARCH.md`, the two tools this page draws on (the GitHub Actions GPU runner, CWORK-1342, and vast-resume, CWORK-1343), docs.vast.ai pages, and live tests of the reference module on 2026-12-09. Sources per section are at the end of this file, after the page.

Text inside `{/* ... */}` is an MDX comment for the editor, not shown on the page.

| # | Section | Status |
|---|---|---|
| 0 | Who this page is for | DRAFT |
| 1 | The five calls | DRAFT |
| 2 | Good-host filters | DRAFT |
| 3 | Pricing a search correctly | DRAFT |
| 4 | Creating an instance | DRAFT |
| 5 | Waiting until it is ready | DRAFT |
| 6 | Labels and cleanup | DRAFT |
| 7 | Interruptible instances: bids, outbids, resume | DRAFT |
| 8 | SSH and ports | DRAFT (short) |
| 9 | Errors, rate limits, and silent failures | DRAFT |
| 10 | Running from CI | DRAFT |
| 11 | Volumes and data | DRAFT (short) |
| 12 | The reference module | DRAFT |
| 13 | Checklist before you ship | DRAFT |

---

## 0. Who this page is for (DRAFT)

You maintain a tool that rents GPUs for its users: a multi-cloud launcher, a job scheduler, a CI runner, an agent framework. You want Vast as one of its clouds.

This page is the short list of what to get right. Each item below has bitten a real open-source integration. The API reference has every endpoint; this page says which ones to call, in what order, and what to check.

If you are driving your own account from a coding agent instead, use the [Vast agent skill and plugins](https://docs.vast.ai/guides/get-started/agents.md).

## 1. The five calls (DRAFT)

An integration needs five calls. Everything else is optional.

| Step | Call | Notes |
|---|---|---|
| Search | `POST /api/v0/bundles/` | Filters as JSON. Send `limit`, `order` and `allocated_storage` (section 3). |
| Create | `PUT /api/v0/asks/{offer_id}/` | Returns the instance ID as `new_contract`. Set a `label` (section 6). |
| Watch | `GET /api/v0/instances/{id}/` | Read `actual_status`, `status_msg`, `ports`, `public_ipaddr`. |
| List | `GET /api/v1/instances/` | Pages of up to 25, cursor in `next_token`. Filter with `select_filters`. The old `GET /api/v0/instances/` list returns HTTP 410. |
| Destroy | `DELETE /api/v0/instances/{id}/` | Stops all billing. Treat `no_such_instance` as success. |

Optional: `PUT /api/v0/instances/bid_price/{id}/` to change a bid ([change bid](https://docs.vast.ai/api-reference/instances/change-bid.md)), and the instance `logs` call for debugging.

All calls take `Authorization: Bearer <key>`. Ask your users for a key scoped to what your tool does ([permissions](https://docs.vast.ai/api-reference/permissions.md)); a read-only dashboard needs only `instance_read`.

## 2. Good-host filters (DRAFT)

Vast is a marketplace. Hosts differ in network, driver, and uptime. An unattended tool must filter, because nobody is watching to pick another machine.

A starting set, used in some form by dstack, tempera, and others:

| Filter | Value | Why |
|---|---|---|
| `verified` | `{"eq": true}` | Hosts that passed Vast's checks. |
| `rentable` | `{"eq": true}` | Can be rented now. |
| `rented` | `{"eq": false}` | Leaves out offers on machines where you already rent GPUs. `true` includes them. |
| `reliability2` | `{"gte": 0.98}` | Past uptime. Across 2190 live offers on 2026-12-08, 71% were at or above 0.98. dstack defaults to 0.9. |
| `direct_port_count` | `{"gte": 1}` or more | Direct ports, so SSH and your services do not go through a proxy. Ask for as many as you expose. |
| `inet_down` | `{"gte": 500}` (Mbps) | Image and model downloads. A slow host can spend more time downloading than computing. |
| `cuda_max_good` | `{"gte": 12.8}` | Highest CUDA version the host driver supports. Match your image. |
| `disk_space` | `{"gte": <GB you need>}` | Disk is fixed at create time. |
| `datacenter` | `{"eq": true}` | Optional. Datacenter hosts only. Fewer offers, higher bandwidth prices. |

Let your users override each value. Publish your defaults in your own docs so users know why an offer was skipped.

## 3. Pricing a search correctly (DRAFT)

Three request fields change what you get back. Leave them out and your price comparison is wrong.

- **`allocated_storage`**: the disk you will rent, in GB. `dph_total` includes disk at this size. The default is 8 GB, so a search for a 120 GB job underprices every offer (one user measured about $0.05/hr low).
- **`order`**: the default is by Vast's `score`, not price. If you take the first offer, send `"order": [["dph_total", "asc"]]`.
- **`limit`**: the default is 64 offers. Send a larger limit if you filter or rank on your side.

On-demand and interruptible offers come from two different searches:

```python
import requests

BUNDLES = "https://console.vast.ai/api/v0/bundles/"

def search(api_key, filters, disk_gb, max_price, kind):
    """kind is "ondemand" or "bid". With "bid", dph_total is the minimum bid plus storage."""
    body = {
        **filters,
        "type": kind,
        "dph_total": {"lte": max_price},
        "allocated_storage": disk_gb,
        "order": [["dph_total", "asc"]],
        "limit": 200,
    }
    r = requests.post(BUNDLES, json=body, headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
    r.raise_for_status()
    return r.json()["offers"]
```

With `"type": "bid"`, `dph_total` in the response is the minimum bid plus storage (on 2026-12-08, one machine showed 0.869 on-demand and 0.204 in the bid search). So the same price cap works for both. If you send only the default search with a cap, machines whose on-demand price is above the cap disappear, along with their cheap interruptible price. That is dstack issue #4516.

## 4. Creating an instance (DRAFT)

```python
def create(api_key, offer_id, image, label, disk_gb, command, bid=None):
    body = {
        "image": image,
        "disk": disk_gb,
        "label": label,
        "runtype": "args",          # keep the image's entrypoint; "ssh" and "jupyter" replace it with Vast's
        "args": ["sh", "-c", command],  # with "ssh" or "jupyter", send the command as "onstart" instead
        "env": {"-p 8080:8080": "1", "MY_TOOL": "1"},
        "cancel_unavail": True,     # fail now if the offer was taken
    }
    if bid is not None:
        body["price"] = bid         # makes it interruptible
    r = requests.put(f"https://console.vast.ai/api/v0/asks/{offer_id}/", json=body,
                     headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
    data = r.json()
    if r.status_code != 200 or not data.get("success"):
        # A failed create can still create an instance (for example, a bid that is too low).
        if data.get("new_contract"):
            destroy(api_key, data["new_contract"])
        raise RuntimeError(data.get("msg") or r.text)
    return data["new_contract"]
```

Rules:

- **A failed create can leave an instance behind.** When the response says `success: false` but carries a `new_contract`, a stopped instance exists. Destroy it. dstack and the vast-ai-skill both hit this.
- **Offers go stale between search and create.** Try the next offer, or search again. `cancel_unavail` fails fast.
- **Never resend a create that got no clear answer.** A timeout, a dropped connection or a 5xx can come after the instance was made. Look it up by its label instead (section 7). Both the GitHub Actions runner and vast-resume do this.
- **Choose the runtype on purpose.** `args` runs your image as is. `ssh`, `ssh_direct` and `jupyter` replace the entrypoint with Vast's and run your `onstart` after it.
- **`onstart` is limited to 4048 characters.** Compress and base64 longer scripts, or bake them into the image.
- **`env` can be a JSON object.** Ports are keys like `"-p 8080:8080": "1"`. The API reference shows the Docker-flag string form (`"-e A=1 -p 8080:8080"`); the object form was tested on 2026-12-09 and mapped the port.
- **Never put the user's account API key on the instance.** The host machine belongs to someone else. Every instance already has `CONTAINER_API_KEY`, a key that can only start, stop or destroy that instance (section 6).

## 5. Waiting until it is ready (DRAFT)

Poll `GET /api/v0/instances/{id}/` every 5 to 10 seconds, with a deadline.

| `actual_status` | Meaning | What to do |
|---|---|---|
| (empty), `created` | Accepted, not started | Wait. If `status_msg` contains `OCI runtime create failed`, the image cannot start: destroy. |
| `loading` | Pulling the image | Wait. Not billed for GPU while loading. Large images can take 10 minutes. |
| `scheduling` | Waiting for the GPU to free up (after a stop or an outbid) | Wait or destroy, depending on your deadline. |
| `running` | Container is up | Check `ports` and `public_ipaddr` are filled, then check your own process. |
| `exited`, `offline`, `unknown` | Will not reach `running` | Destroy and try another offer. |
| any, with `is_bid` true and `intended_status` `stopped` | Outbid (section 7) | Destroy and try another offer, or raise the bid. |
| no instance returned (`"instances": null`) | Destroyed, by you, a self-destroy, or the user | Stop waiting. |

"Running" is not "ready". Ready means: `running`, the ports you asked for appear in `ports`, and your service answers. Set a deadline for the whole wait (for example 15 minutes) and destroy on timeout. An instance that never starts still bills its disk.

## 6. Labels and cleanup (DRAFT)

Your tool will lose track of instances: a crash between create and saving the ID, a user's laptop going to sleep, a canceled CI job. Vast bills each one until it is destroyed. Plan for it from the start.

**Label every instance** so you can find it again without your own database:

```
<tool>:<run id>:a<attempt>
```

- One fixed prefix per tool (`mytool:`), so a sweep can find all of them. One label per create attempt, so you can tell a late instance from an earlier attempt apart from the current one (section 7).
- Do not allow the separator inside the parts. With `:` as the separator, a run named `a:a1` would match run `a`'s attempt-1 instances.
- Vast documents no limits on labels. On 2026-12-09, labels of 100 characters, and labels with `:`, `/`, `@`, `+`, `=`, `.`, `_`, `-` and spaces, were set and read back unchanged. dstack keeps its names to 60 characters; staying under that is safe.
- Users can relabel an instance (`vastai label instance`). That removes it from your cleanup, which is the safe direction.

**Sweep for orphans** on a schedule, and when your tool starts:

1. List with `GET /api/v1/instances/`, following `next_token` until it is null. There is no prefix match (`like` returns HTTP 400), so filter labels on your side. For one exact label, `select_filters={"label": {"eq": "..."}}` works.
2. Keep instances whose label starts with your prefix and that your tool does not know about, older than a grace period (`start_date`).
3. Include stopped instances. An instance stopped by an outbid keeps its disk and keeps billing storage.
4. Destroy each one, then list again to confirm it is gone. Do not trust the destroy response alone; one user found the CLI's destroy can exit 0 without destroying.

**Add a deadline on the instance itself.** Your tool can die too. Every instance has `CONTAINER_ID` and `CONTAINER_API_KEY` in its environment (in PID 1's environment; SSH sessions may not see them). The key can only manage its own instance. A line at the start of your command (runtype `args`) or of `onstart` (the SSH and Jupyter runtypes) can destroy the instance after a maximum run time, even if your tool never comes back:

```sh
(sleep 14400
 printf 'Authorization: Bearer %s\n' "$CONTAINER_API_KEY" |
   curl -fsS -m 30 -X DELETE -H @- "https://console.vast.ai/api/v0/instances/$CONTAINER_ID/") >/dev/null 2>&1 &
```

The key goes to `curl` on stdin, so it does not show in the process list. Not every image has `curl` (`python:3.12-slim` does not); the reference module's version (section 12) falls back to `python3`, retries, and reads the variables from `/proc/1/environ` when the shell lacks them. Do not use the `vastai` CLI here: most images do not include it.

**Tag your traffic** so Vast can see which tool rented. SkyPilot sets `__SOURCE=skypilot` in every instance's env; do the same with your tool's name, and put it in your User-Agent.

## 7. Interruptible instances: bids, outbids, resume (DRAFT)

Interruptible instances are the cheapest way to rent on Vast, often 50% or more below on-demand. Your tool has to handle three things on-demand never does: choosing a bid, noticing an outbid, and moving the work.

**How priority works** ([Instance Types](https://docs.vast.ai/guides/instances/choosing/instance-types.md)):

- On-demand instances always win. Among interruptible instances, the highest bid wins.
- The loser is paused, not destroyed: its processes are killed, its disk is kept, and it starts again on its own if its bid wins again later.
- A paused instance keeps billing storage ([Billing](https://docs.vast.ai/guides/reference/billing.md): "Stopping an instance does not avoid storage costs").

**Search and price.** Use the `"type": "bid"` search from section 3. Each offer's `min_bid` is the lowest bid Vast will accept, and its `dph_total` is that bid plus storage.

**Choose a bid with a ladder.** `min_bid` is a floor, not the price that wins. In tests on 2026-11-09, bids of exactly `min_bid` were accepted in 2 of 20 tries; a ladder from 1.0x to 2.0x of `min_bid` won 12 of 20, at a median 7.5% over the floor. A ladder that works:

```python
LADDER = [1.0, 1.05, 1.1, 1.2, 1.35, 1.5, 1.75, 2.0]

def bids(min_bid, max_price):
    return [round(min_bid * m, 5) for m in LADDER if min_bid * m <= max_price]
```

Send each rung as `price` in the create request, with `"cancel_unavail": true`. A losing rung then returns HTTP 410 `no_such_ask` and creates nothing, so you can climb to the next rung or offer. Vast returns the same 410 when the offer is gone, so you cannot tell the two apart. Without `cancel_unavail` (the default for interruptible creates is `false`), a losing bid creates a paused instance that bills storage until you destroy it.

**What the instance is priced at.** On a live interruptible rental on 2026-12-09, the instance's `dph_base` was the bid sent with the create. After a bid change it showed the new bid within 10 seconds. Storage comes on top, in `dph_total`. So budget at your bid, not at `min_bid`.

**Detect an outbid.** Poll `GET /api/v0/instances/{id}/`. When another bid takes the GPU, `intended_status` and `cur_state` become `stopped` within about a second, while `actual_status` can still say `running` for a while. `is_bid` is `true` on interruptible instances. So:

```python
def is_outbid(inst):
    return inst.get("is_bid") and "stopped" in (inst.get("intended_status"), inst.get("actual_status"))
```

A user's own stop of an interruptible instance looks the same; if your tool stops instances itself, remember which.

Plan for these, measured on live rentals of RTX 3090s between 2026-12-08 and 12-09:

- **No warning.** In 4 of 4 forced outbids, no SIGTERM reached the container before it was killed. Save work on an interval, not on a signal.
- **Cheap offers get outbid fast.** In four test jobs on 2026-12-08, other renters outbid two of them 54 seconds after renting, one while it was still pulling its image. Check for an outbid in the ready wait (section 5), not only after the job starts.

**After an outbid, pick one:**

| Option | How | When |
|---|---|---|
| Wait | Leave it paused. It restarts on the same machine when its bid wins again. | Nothing is waiting on the result. The disk bills meanwhile. |
| Raise the bid | `PUT /api/v0/instances/bid_price/{id}/` with `{"client_id": "me", "price": <new bid>}` ([change bid](https://docs.vast.ai/api-reference/instances/change-bid.md)) | The data on this machine's disk matters. |
| Move | Destroy the paused instance, rent another offer, restart from your last checkpoint. | The job saves its state off the machine. Fastest to recover. |

If you move, destroy the paused instance first. Otherwise it keeps billing storage and can wake up later and run the same job a second time.

**Resuming somewhere else.** A job can only move if its state lives off the machine: volumes are local to one machine (section 11). The job saves checkpoints to object storage on an interval and loads the newest one on start. In four recoveries in the live tests above, a new instance was rented 4.5 to 11.7 seconds after the outbid. The job's first new step came 33 and 39 seconds after the outbid on two hosts that already had the image; 142.5 seconds on a host that had the image but took 107 seconds to download a tool the job fetched at start (rclone); and 188 seconds on a host that had to download the image. Put the tools your job needs in the image.

Two things go wrong when a tool re-rents automatically. Both are about an old instance coming back:

- **A paused instance can resume.** Its bid can win again after you rented a replacement, and then two copies of the job write the same checkpoints. Give each attempt its own label (`<tool>:<job>:a<attempt>`) and its own place to write. Before an instance publishes a checkpoint as the latest one, have it check that its attempt is still the current one, read from your storage (a small "lease" object your tool updates before each rent). An instance that finds a newer attempt stops and destroys itself with `CONTAINER_API_KEY`.
- **A create can time out after it went through.** Never resend a create that got no clear answer (a timeout, a dropped connection, or a 5xx). List instances with that attempt's exact label for about 30 seconds and adopt the one you find. If none appears, move to a new attempt number before renting again, so an instance that shows up late carries an old label and fails its lease check. Destroy any instance labeled with an older attempt.

Because `:` separates the parts of the label, a job name must not contain `:`. Otherwise job `a:a1` would match the attempt-1 instances of job `a`.

## 8. SSH and ports (DRAFT, short)

- Ports map to random external ports. Read the real mapping from the instance's `ports` field (`"8080/tcp": [{"HostPort": "41234"}]`), with `public_ipaddr`. Do not guess from `ssh_port`.
- Up to 64 open ports per instance ([Networking & Ports](https://docs.vast.ai/guides/instances/connect/networking.md)).
- With `runtype: "args"`, run your own SSH server and expose its port, as dstack does. With `ssh_direct`, Vast runs SSH and installs the account's keys.
- User reports to handle: some hosts write `/root/.ssh/authorized_keys` with the wrong owner, and sshd refuses it (fix ownership in `onstart`); the SSH gateway rejects `BatchMode=yes`.

## 9. Errors, rate limits, and silent failures (DRAFT)

- **429**: rate limits are per endpoint and per key and IP. There is no `Retry-After` header. Back off on your side (for example 1, 2, 4, 8 seconds) and poll less often.
- **Error bodies vary.** Most look like `{"success": false, "error": "...", "msg": "..."}`; some have only `msg` or plain text. Check the HTTP status and `success`, and keep the raw text for your logs.
- **410 `deprecated_endpoint`** on `GET /api/v0/instances/`. Move list calls to `/api/v1/instances/`.
- **401 asking for two-factor authentication** when renting from an account with 2FA whose session has expired (user report). Tell your user what to run; do not retry.
- **The CLI's exit code is not a result.** If you shell out to `vastai`, parse its JSON (`--raw`) and confirm state with a list.
- **Pin your client library.** An open version range let one tool install an old SDK that could not launch anything.

## 10. Running from CI (DRAFT)

In CI, jobs are canceled, runners die, and nobody watches the Vast console, so instances leak unless cleanup is built in. The `vast-gpu-runner` GitHub Action shows the whole pattern. The parts that carry over to any CI tool:

**Three jobs, one label.** A `start` job on a free hosted runner searches and rents, a GPU job runs on the rented machine, and a `stop` job destroys it. The stop job must run even when the GPU job fails or is canceled (in GitHub Actions, `if: ${{ always() }}`). Label each instance with the repository, run ID, run attempt and a random suffix (`gha:<owner>/<repo>:<run_id>:<attempt>:<random>`), so `stop` destroys exactly its own instance and never another matrix job's.

**Cleanup in layers.** Any one of them can fail, so a CI integration needs all four:

| Layer | Fires when |
|---|---|
| The stop job | After the GPU job, always. Destroys by label, then lists to confirm it is gone. |
| Self-destroy when the work ends | The instance destroys itself with `CONTAINER_API_KEY` once its one job is done. |
| Maximum runtime | The instance destroys itself after a fixed time (the action's default: 4 hours), whatever happens. |
| Janitor | A scheduled job destroys this repository's labeled instances older than a maximum age. |

An instance that never started has no `start_date`, so the janitor cannot age it. For those, the janitor asks the CI system about the run in the label and destroys the instance once that run has completed or been deleted. If it cannot tell, it leaves the instance and warns.

**A create with no answer.** If the create request times out or returns a 5xx, do not rent again: the instance may exist. Look it up by its label and use it, or destroy it.

**Retry on another machine.** If an instance does not become ready in time (the action waits 10 minutes), destroy it and rent the next offer, skipping machines that already failed. The action makes 3 attempts.

**Keep secrets off the machine.** The host of a rented machine can read everything in it.

- The Vast API key and the CI admin token stay on the hosted runner. The rented machine gets only what it needs to take one job: a GitHub just-in-time runner config, which registers one runner for one job.
- Give the GPU job no secrets, set the workflow's `permissions` to read-only, and check out with `persist-credentials: false`.
- Give the runner only a label unique to the run. A shared label lets any queued job that asks for it take the machine.

**Refuse fork pull requests by default.** A workflow triggered by a fork's pull request would run the fork's code on a machine you pay for. The action checks `pull_request`, `pull_request_target`, `pull_request_review`, `pull_request_review_comment`, `workflow_run`, `check_run`, `check_suite`, `status`, and `issue_comment` on a pull request, and refuses when the code comes from a fork or it cannot tell. To allow forks, require approval for outside contributors in the repository's Actions settings.

**What to expect.** In seven test runs on 2026-12-08 and 12-09, each on one RTX 3090 offered at $0.17 to $0.18 per hour, the runner was usually online 86 to 156 seconds after the start job began searching. One run took 449 seconds because the host had to download the image first. One offer listed at $0.170 per hour showed $0.208 per hour on the running instance, so report the instance's `dph_total`, not the offer's, when you show cost.

A copy-paste workflow, the inputs, and the janitor workflow are in the *GPU CI with GitHub Actions* guide.{/* Link to that page once it is published. */} The same shape, one label per run plus a cleanup job that always runs and destroys by label, appears in an open-source benchmark workflow ([Nasus20202/MastersThesis](https://github.com/Nasus20202/MastersThesis/blob/1869694ae29774747fb4621b6edcc684c6945765/.github/workflows/benchmark-vast.yaml#L182-L215)).

## 11. Volumes and data (DRAFT, short)

- **Volumes stay on one machine.** A volume can only be attached to instances on the machine it was created on ([Volumes](https://docs.vast.ai/guides/instances/storage/volumes.md)). An attach from another machine fails with HTTP 403 "access denied to volumes", which does not say "wrong machine". If your tool may rent a different machine next time (any interruptible job, section 7), keep the data off the machine.
- **Move data with object storage or the Hugging Face Hub.** Copy from inside the instance with your own tools, or use Cloud Sync, which copies between an instance and Amazon S3, Backblaze, Dropbox, Google Drive or Hugging Face, even while the instance is stopped ([Cloud Sync](https://docs.vast.ai/guides/instances/storage/cloud-sync.md)). Cloud Sync copies the storage credentials onto the host, so give it a key scoped to one bucket. `vastai copy` moves data between two instances; between instances on the same machine or local network it is not charged as bandwidth ([Data Movement](https://docs.vast.ai/guides/instances/storage/data-movement.md)).
- **Bandwidth is billed per byte in both directions, at each host's own price,** in every instance state ([Billing](https://docs.vast.ai/guides/reference/billing.md)). Offers carry the prices as `inet_down_cost` and `inet_up_cost`, in $/GB. It is not in `dph_total`. On 2026-12-09 the median upload price on verified 1x RTX 4090 interruptible offers was $0.0117/GB; a 1 GB checkpoint uploaded every 5 minutes then costs about $0.14/h, 38% of the median 4090 minimum bid ($0.373/h). Include bandwidth when you rank offers for data-heavy jobs, and let users filter on it (`"inet_up_cost": {"lte": 0.005}`).

## 12. The reference module (DRAFT)

`vast_integrator` is a small Python package that does sections 1 to 9 the way this page describes. Copy the parts you need, or depend on it. It uses only the standard library, so it adds nothing to your dependency tree.{/* Repository link: set when the repository is public. */}

| Module | What it does | Section |
|---|---|---|
| `client` | `VastClient`: bearer auth, a User-Agent naming your tool, backoff on 429, 5xx and network errors. A create is never resent: a timeout or 5xx on it raises `OutcomeUnknown`. 2FA errors raise `TwoFactorRequired`. | 9 |
| `offers` | `HostFilters` (the good-host defaults, each overridable), `search_offers` (sends `allocated_storage`, `order` and `limit`; `kind="bid"` for interruptible prices), `search_both`, `job_cost` (hours plus bandwidth). | 2, 3 |
| `instances` | `create_instance` (destroys the leftover of a failed create), `create_first_available` (walks offers and bid ladders, one label per attempt, adopts an unclear create by label), `wait_ready` (exits on `exited`, `offline`, `unknown`, OCI errors, outbids, and the deadline, and destroys on failure), `list_instances` (follows `next_token`), `find_by_label`, `find_by_prefix`, `destroy_instance` (idempotent, confirmed by listing). | 1, 4, 5, 6 |
| `cleanup` | `make_label` and `parse_label` (`<tool>:<run>:a<attempt>`), `sweep_orphans` (the janitor: unknown instances past a grace period, stopped ones included, with a hook for instances that never started), `self_destroy_line` (the on-instance deadline). | 6 |
| `bids` | `bid_ladder`, `bids_for_offer`, `is_outbid`, `change_bid`. | 7 |

```python
from datetime import timedelta
from vast_integrator import (
    CreateSpec, HostFilters, VastClient, create_first_available, destroy_instance,
    label_prefix, make_label, search_offers, sweep_orphans, wait_ready,
)

client = VastClient(api_key, tool_name="mytool/1.2")
sweep_orphans(client, prefix=label_prefix("mytool"), known_ids=my_db.instance_ids(), grace=timedelta(minutes=15))

offers = search_offers(client, HostFilters(gpu_names=("RTX 4090",)), disk_gb=40, max_price=0.60)
spec = CreateSpec(
    image="vllm/vllm-openai:latest", label=make_label("mytool", run_id), disk_gb=40,
    runtype="ssh", command="vllm serve Qwen/Qwen3-8B --port 8000", ports=(8000,),
    max_runtime_s=4 * 3600,  # the instance destroys itself after 4 hours, whatever happens
)
rental = create_first_available(client, offers, spec)
my_db.save(rental.instance_id, rental.label)
ready = wait_ready(client, rental.instance_id, ports=(8000,), deadline_s=1200, check=my_health_check)
print(ready.public_ip, ready.ports[8000])
...
destroy_instance(client, rental.instance_id)
```

For interruptible instances, search with `kind="bid"` and pass `bids_for=bids_for_offer(max_price)` to `create_first_available`.

The package has unit tests against a fake Vast API, and a script that rents real instances and checks each step. On 2026-12-09 that script rented four instances on GPUs at $0.03 to $0.05 per hour and checked search, create, the ready wait (with an HTTP check on a mapped port), labels, listing, the janitor, the on-instance deadline (with `curl` and with `python3`), idempotent destroy, and an interruptible rental with a bid change. It cost under $0.01. A fifth instance, rented separately, checked the on-instance deadline with runtype `ssh`.

## 13. Checklist before you ship (DRAFT)

- [ ] Search sends `allocated_storage`, `order`, and `limit`.
- [ ] Spot uses a separate `"type": "bid"` search.
- [ ] Good-host filters on by default, and user-overridable.
- [ ] Every instance has your label prefix.
- [ ] A failed create with a `new_contract` destroys that instance.
- [ ] The ready wait has a deadline and exits on `exited`, `offline`, `unknown`, and OCI errors.
- [ ] Destroy is idempotent and confirmed by listing.
- [ ] A create with no clear answer is never resent; the instance is looked up by its attempt label.
- [ ] Interruptible bids climb a ladder above `min_bid`; outbids are read from `intended_status`.
- [ ] An orphan sweep runs on start and on a schedule, and includes stopped instances.
- [ ] Each instance has an on-box deadline with `CONTAINER_API_KEY`.
- [ ] The user's account key never leaves your tool.
- [ ] 429s back off; list calls use `/api/v1/instances/`.

---

# Sources (not part of the page)

Read on 2026-12-09 unless noted. "Runner" is Teraflop-Inc/vast-gpu-runner at `500f4588`; "vast-resume" is Teraflop-Inc/vast-resume at `f91f0b08`. "Live" is `scripts/live_check.py` on 2026-12-09, results in `runs/live-2026-12-09.json`, plus one SSH-runtype run of the module (instance 64982182, self-destroyed 69 s after running).

| Section | Claim | Source |
|---|---|---|
| 4 | `args` keeps the entrypoint and takes `args`/`args_str`; `onstart` runs after Vast's entrypoint with SSH/Jupyter runtypes | https://docs.vast.ai/api-reference/creating-instances-with-api.md, "Entrypoint Behavior" |
| 4 | `env` as an object maps ports | Live: instance 64981846, `ports` had `8080/tcp` -> 40958 |
| 4, 7 | Never resend an unclear create; adopt by label | Runner `src/clients.mjs` (`retryUnsure`), `src/modes.mjs` (`findCreated`); vast-resume `src/vast_resume/vast.py` (`VastUnclear`), `cli.py` (`adopt_after_unclear`) |
| 5 | Outbid row, `"instances": null` row | vast-resume `docs/test-results.md`; live: GET on destroyed 64981846 returned 200 `{"instances": null}` |
| 1, 6 | DELETE on a destroyed instance returns 404 `no_such_instance` | Live: second DELETE on 64981846 |
| 6 | Labels of 100 characters and with `: / @ + = . _ -` and spaces are kept | Live: `label_probe` on 64981846 |
| 6 | On-instance deadline works with `CONTAINER_API_KEY` | Live: 64981848 (`python3` path, `python:3.12-slim`, runtype `args`), 64982182 (`python:3.12`, runtype `ssh`) |
| 6 | Janitor destroys unknown labeled instances, skips known ones | Live: 64981847 destroyed, 64981846 and 64981848 skipped |
| 7 | Priority rules, paused not destroyed, resumes automatically | https://docs.vast.ai/guides/instances/choosing/instance-types.md, https://docs.vast.ai/guides/reference/faq/rental-types.md |
| 7 | Stopped instances bill storage | https://docs.vast.ai/guides/reference/billing.md |
| 7 | `cancel_unavail` defaults to false for interruptibles; 410 `no_such_ask` | https://docs.vast.ai/api-reference/instances/create-instance.md |
| 7 | Losing bid without `cancel_unavail` creates a stopped instance | dstack `api_client.py` lines 15-29 (RESEARCH.md) |
| 7 | 2 of 20 at `min_bid`, 12 of 20 with the ladder, median 7.5% | vast-resume `RESEARCH.md` (measurements of 2026-11-09); ladder values from vast-resume `cli.py` `LADDER` |
| 7 | Same 410 for a lost bid and a gone offer | vast-resume `RESEARCH.md`, `cli.py` comment |
| 7 | `dph_base` equals the bid and follows a bid change | Live: 64982064, bid $0.02667 then $0.02934 |
| 7 | Outbid shows in `intended_status`/`cur_state` in 0.7 to 0.9 s, `actual_status` lags | vast-resume `docs/test-results.md` |
| 7 | No SIGTERM in 4 of 4 forced outbids; 2 of 4 jobs outbid naturally at 54 s | vast-resume `docs/test-results.md` (3 forced on 12-08, live3 on 12-09) |
| 7 | Recovery 4.5 to 11.7 s to rent; to first step 33 s (demo1), 38.8 s (demo2 #2), 142.5 s (demo2 #3, 107 s rclone download), 187.5 s (live3, image pull) | vast-resume `docs/test-results.md` |
| 7 | Lease fencing, per-attempt labels, no `:` in job names | vast-resume `README.md` ("Fencing", "Renting twice"), `cli.py` `check_job_name` |
| 7 | Change bid endpoint and body | https://docs.vast.ai/api-reference/instances/change-bid.md |
| 10 | Three jobs, labels, four cleanup layers, janitor for unstarted instances, retries, secrets, forks, timings | Runner `README.md`, `docs/vast-docs-page.md`, `src/modes.mjs`, `src/lib.mjs` |
| 10 | Cleanup job by label in another project | MastersThesis `benchmark-vast.yaml` lines 182-215 (RESEARCH.md) |
| 11 | Volumes are local to one machine | https://docs.vast.ai/guides/instances/storage/volumes.md |
| 11 | 403 "access denied to volumes" across machines | RESEARCH.md, test of 2026-12-03 |
| 11 | Cloud Sync providers, credentials on host, works while stopped | https://docs.vast.ai/guides/instances/storage/cloud-sync.md, https://docs.vast.ai/guides/instances/storage/data-movement.md |
| 11 | Bandwidth billed per byte both ways in every state | https://docs.vast.ai/guides/reference/billing.md |
| 2 | `rented: true` includes offers where the calling user already rents GPUs | https://docs.vast.ai/api-reference/search/search-offers.md |
| 2 | `inet_down` in Mbps | The search-offers reference says MB/s. Inferred Mbps from observed values: a live search reported in review of this draft on 2026-12-09 returned a median of 1092 and a maximum of 15802, implausible as MB/s (15802 MB/s is about 126 Gbit/s). Not rerun here. |
| 11 | `inet_down_cost`/`inet_up_cost` in $/GB | https://docs.vast.ai/api-reference/search/search-offers.md |
| 11 | Median upload $0.0117/GB, 4090 median min_bid $0.373, $0.14/h, 38% | vast-resume `docs/test-results.md` ("Bandwidth, from live offers") |
| 12 | What the module does; live run results (the script rented 64981846, 64981847, 64981848 and 64982064; 64982182 was the separate SSH run) | This repository: `src/vast_integrator/`, `tests/`, `runs/live-2026-12-09.json` |

Claims cut or changed while finishing:

- Section 4's code sent `"args": ["-c", command]` with `"onstart": "/bin/sh"`. The docs say `onstart` is for the SSH and Jupyter runtypes, so the example now sends `["sh", "-c", command]`.
- Section 4 said `env` "is a JSON object, not a `-e` string". The API reference documents the string form; the rule now says the object form works (tested).
- Section 6's `vastai destroy instance` deadline line assumed the CLI is in the image. Replaced with a REST call; tested.
- Section 6's tag line carried an open question for Vast about what it can count. Removed from the page.
- Section 7's planned dstack outbid test (`cur_state == intended_status == next_state == "stopped"`) was replaced by vast-resume's measured test (`is_bid` and `intended_status == "stopped"`).
- Section 7's planned note on Vast's agent skill saying "a lower bid" interrupts (vast-cli `vastai/SKILL.md` line 156, still on master `fbbe4c2b`) is left off the page; the page states the rule from the Instance Types page. The skill line should be fixed upstream.

