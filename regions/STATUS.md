# Region integration status

_Auto-generated from `regions/registry.yaml` by `scripts/build_registry.py`._

**Total: 6 regions** — 1 ready, 0 partial, 5 planned.

| | id | name | country | status |
|---|---|---|---|---|
| ✅ | `ca-qc` | Québec / Quebec | CA | ready |
| ⏳ | `ca-nl` | Terre-Neuve-et-Labrador / Newfoundland and Labrador | CA | planned |
| ⏳ | `ca-on` | Ontario / Ontario | CA | planned |
| ⏳ | `ca-bc` | Colombie-Britannique / British Columbia | CA | planned |
| ⏳ | `us-mt` | Montana / Montana | US | planned |
| ⏳ | `us-co` | Colorado / Colorado | US | planned |

## Adding a new region

1. Add an entry to `regions/registry.yaml` with `status: planned`.
2. Create `regions/<id>/region.yaml` (bbox, center, zoom, lang).
3. When ready, mirror the structure of `regions/ca-qc/`:
   `sources.yaml`, `taxonomy.yaml`, `layers.yaml`, `labels.{fr,en}.json`.
4. `python -m vanlife_pipeline all --region <id>`.
5. Flip the registry status to `partial` or `ready`.
6. `python packages/data-pipeline/scripts/build_registry.py` to regenerate the public mirrors.
