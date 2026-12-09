# vast-integrator

Reference code and a docs page draft for tools that rent [Vast.ai](https://vast.ai) GPUs for their
users: multi-cloud launchers, job schedulers, CI runners, agent frameworks.

- `OUTLINE.md`: the page "Add Vast.ai to your orchestrator", section by section.
- `RESEARCH.md`: what Vast's docs cover, and what six open-source integrations get wrong.
- `src/vast_integrator/`: a small Python package (standard library only) that does each section
  correctly. Copy it or depend on it.

```python
from vast_integrator import (
    CreateSpec,
    HostFilters,
    VastClient,
    create_first_available,
    destroy_instance,
    make_label,
    search_offers,
    sweep_orphans,
    label_prefix,
    wait_ready,
)

client = VastClient(api_key, tool_name="mytool/1.0")
offers = search_offers(client, HostFilters(gpu_names=("RTX 4090",)), disk_gb=40, max_price=0.6)
spec = CreateSpec(
    image="vllm/vllm-openai:latest",
    label=make_label("mytool", run_id),
    disk_gb=40,
    runtype="ssh",
    command="vllm serve Qwen/Qwen3-8B --port 8000",
    ports=(8000,),
    max_runtime_s=4 * 3600,
)
rental = create_first_available(client, offers, spec)
ready = wait_ready(client, rental.instance_id, ports=(8000,), deadline_s=1200)
...
destroy_instance(client, rental.instance_id)
sweep_orphans(client, prefix=label_prefix("mytool"), known_ids={...})
```

## Tests

```bash
uv sync
uv run pytest                 # unit tests against a fake Vast API, no network
uv run ruff check . && uv run ruff format --check .
```

`scripts/live_check.py` rents real instances (a few cents) and destroys them. It needs `VAST_API_KEY`
and is not run by CI: `uv run python scripts/live_check.py`.
