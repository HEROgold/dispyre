# Dispyre

Opinionated, personal discord api wrapper + framework

## Installation

```bash
git clone https://github.com/HEROgold/dispyre.git
cd dispyre
uv sync
```

## Usage

```python
import dispyre
```

## Resolving partials

A payload often carries only a partial, such as the `PartialGuild` inside an
invite. Three calls turn it into the full model:

```python
dispyre.use(dispyre.Resolver(api))      # once, before creating the tasks that call fetch
guild = await partial.fetch()           # a full Guild
dispyre.feed(event_name, payload)       # in the gateway loop, when the cache is on
```

The cache is off by default. `Resolver(api, cache={})` turns it on. The cache
is unbounded, so a caller who needs a limit passes their own `MutableMapping`,
for example an LRU. A cached entry is updated with the fields the partial
sets. Merging replaces nested models and lists wholesale instead of merging
them. Some partials need the parent id as a keyword, such as
`role.fetch(guild_id=...)`.

## Development

```bash
uv sync
uv run prek install
just check   # lint + typecheck + test
```

See `justfile` (`just --list`) for all available tasks; every recipe wraps a
plain Python script under `scripts/`, so `uv run scripts/<name>.py` always
works even without `just` installed.

## Documentation

Docs are built with [Zensical](https://zensical.org) from `docs/`. Preview
locally with `just docs`.

## License

Custom non-commercial license — see [LICENSE](LICENSE). Commercial use
requires explicit written permission.
