# Outline: "Add Vast.ai to your orchestrator" (docs.vast.ai page)

Status of each section:

- **DRAFT**: written below, ready for review. Facts come from `RESEARCH.md`.
- **WAITS ON 1342**: needs code from the GitHub Actions GPU runner (CWORK-1342).
- **WAITS ON 1343**: needs code from vast-resume, the self-resuming interruptible jobs tool (CWORK-1343).
- **TODO**: short, no dependency, not written yet.

Things marked *(unverified)* must be checked before the page ships. The page itself should not carry these markers.

| # | Section | Status |
|---|---|---|
| 0 | Who this page is for | DRAFT |
| 1 | The five calls | DRAFT |
| 2 | Good-host filters | DRAFT |
| 3 | Pricing a search correctly | DRAFT |
| 4 | Creating an instance | DRAFT |
| 5 | Waiting until it is ready | DRAFT |
| 6 | Labels and cleanup | DRAFT |
| 7 | Interruptible instances: bids, outbids, resume | WAITS ON 1343 |
| 8 | SSH and ports | DRAFT (short) |
| 9 | Errors, rate limits, and silent failures | DRAFT |
| 10 | Running from CI | WAITS ON 1342 |
| 11 | Volumes and data | TODO (links only) |
| 12 | The reference module | WAITS ON 1342 and 1343 (skeleton exists) |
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
| `rented` | `{"eq": false}` | Not already rented by someone else. |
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
        "runtype": "args",          # keep the image's entrypoint; "ssh_direct" replaces it with Vast's
        "args": ["-c", command],
        "onstart": "/bin/sh",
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
- **Choose the runtype on purpose.** `args` runs your image as is. `ssh`, `ssh_direct` and `jupyter` replace the entrypoint with Vast's and run your `onstart` after it.
- **`onstart` is limited to 4048 characters.** Compress and base64 longer scripts, or bake them into the image.
- **`env` is a JSON object**, not a `-e` string. Ports are keys like `"-p 8080:8080": "1"`.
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

"Running" is not "ready". Ready means: `running`, the ports you asked for appear in `ports`, and your service answers. Set a deadline for the whole wait (for example 15 minutes) and destroy on timeout. An instance that never starts still bills its disk.

## 6. Labels and cleanup (DRAFT)

Your tool will lose track of instances: a crash between create and saving the ID, a user's laptop going to sleep, a cancelled CI job. Vast bills each one until it is destroyed. Plan for it from the start.

**Label every instance** so you can find it again without your own database:

```
<tool>-<owner or project>-<run id>
```

- Keep it under 60 characters (dstack's limit; Vast does not document one).
- *(unverified)* Which characters are allowed. Volume names reject `-`; check instance labels before choosing a separator.
- Users can relabel an instance (`vastai label instance`). That removes it from your cleanup, which is the safe direction.

**Sweep for orphans** on a schedule, and when your tool starts:

1. List with `GET /api/v1/instances/`, following `next_token` until it is null. There is no prefix match (`like` returns HTTP 400), so filter labels on your side. For one exact label, `select_filters={"label": {"eq": "..."}}` works.
2. Keep instances whose label starts with your prefix and that your tool does not know about, older than a grace period (`start_date`).
3. Include stopped instances. An instance stopped by an outbid keeps its disk and keeps billing storage.
4. Destroy each one, then list again to confirm it is gone. Do not trust the destroy response alone; one user found the CLI's destroy can exit 0 without destroying.

**Add a deadline on the instance itself.** Your tool can die too. Every instance has `CONTAINER_ID` and `CONTAINER_API_KEY` in its environment (in PID 1's environment; SSH sessions may not see them). A last line in `onstart` can destroy the instance after a maximum run time, even if your tool never comes back:

```sh
(sleep 14400; vastai destroy instance "$CONTAINER_ID" -y --api-key "$CONTAINER_API_KEY") &
```

*(unverified)* Whether `vastai` is installed in every image. The REST call is the fallback: `curl -X DELETE -H "Authorization: Bearer $CONTAINER_API_KEY" https://console.vast.ai/api/v0/instances/$CONTAINER_ID/`.

**Tag your traffic** so Vast can see which tool rented. SkyPilot sets `__SOURCE=skypilot` in every instance's env. *(open question for Vast: what they can count; see the ticket.)*

## 7. Interruptible instances: bids, outbids, resume (WAITS ON 1343)

Planned content:

- Search with `"type": "bid"` (section 3) and create with `price`.
- How Vast bills an interruptible instance: at your bid, or at the clearing price. *(unverified; dstack's maintainer says at the bid)*
- Choosing a bid: `min_bid` loses first. The strategy and its numbers come from vast-resume (CWORK-1343) and the spot-bid measurements in CWORK-1277.
- Detecting an outbid from the API: dstack treats `cur_state == intended_status == next_state == "stopped"` as outbid. Confirm against vast-resume's watcher.
- Raising a bid with change-bid, or destroying and re-renting elsewhere.
- Checkpoint and resume: from vast-resume's design.
- Correct a doc conflict: Vast's agent skill says an interruptible instance is interrupted by "a lower bid"; the FAQ says "higher bids".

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

## 10. Running from CI (WAITS ON 1342)

Planned content, from the GitHub Actions GPU runner:

- One label per CI run, and a cleanup job that always runs and destroys by label (MastersThesis does this; the runner will too).
- Refusing untrusted fork PRs.
- Copy-paste workflow, linked to the runner's own docs page.

## 11. Volumes and data (TODO, links only)

- Volumes are local to one machine; an instance on another machine cannot attach one ([Volumes](https://docs.vast.ai/guides/instances/storage/volumes.md)).
- Move data between machines with object storage or the Hugging Face Hub. Bandwidth is billed per byte in both directions at the host's price (`inet_down_cost`, `inet_up_cost`); include it when ranking offers for data-heavy jobs.

## 12. The reference module (WAITS ON 1342 and 1343)

A small Python package that does sections 1 to 9 correctly, for tools to copy or depend on. The skeleton in `src/vast_integrator/` has the signatures and docstrings. Bodies come from the 1342 runner and 1343 vast-resume code once they exist, so there is one implementation, not three.

## 13. Checklist before you ship (DRAFT)

- [ ] Search sends `allocated_storage`, `order`, and `limit`.
- [ ] Spot uses a separate `"type": "bid"` search.
- [ ] Good-host filters on by default, and user-overridable.
- [ ] Every instance has your label prefix.
- [ ] A failed create with a `new_contract` destroys that instance.
- [ ] The ready wait has a deadline and exits on `exited`, `offline`, `unknown`, and OCI errors.
- [ ] Destroy is idempotent and confirmed by listing.
- [ ] An orphan sweep runs on start and on a schedule, and includes stopped instances.
- [ ] Each instance has an on-box deadline with `CONTAINER_API_KEY`.
- [ ] The user's account key never leaves your tool.
- [ ] 429s back off; list calls use `/api/v1/instances/`.
