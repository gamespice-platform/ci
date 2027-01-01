The checks and release packaging that every project in the [GameSpice](https://github.com/gamespice-platform) family shares. It is three reusable GitHub Actions workflows (`validate`, `release` and `release-maps`) and a set of shell and Python scripts. A repository adds about twenty lines of workflow and needs to know nothing else. Fixing a check is one commit here, not one per repository.

This is the shared CI of the GameSpice family, MIT licensed and built with Claude Code. Its own scripts have Python tests under `tests/`. The games in [Zee's Games](https://zeesgames.com) run on live servers, and every one of them is checked and released by these workflows.

## Install / Getting started

1. Add the `ci.yml` below to your repository.
2. Reproduce it locally with [Running the scripts yourself](#running-the-scripts-yourself): import, parse every script, run the suites.
3. Push. A failing check names the script and the line.
4. To release, push a tag such as `v1.2.3`. `release.yml` packages it (see [Releases](#releases)).

```yaml
jobs:
    validate:
        uses: gamespice-platform/ci/.github/workflows/validate.yml@v1
```

`@v1` is a floating tag. It always points at the newest `v1.x.y`, so a project on `@v1` gets fixes with no edit. Pin a full tag such as `@v1.3.5` for a build that cannot change under you. In a game, `./game.sh test` runs the same steps CI does.

## What it does

| Feature | State |
| --- | --- |
| `validate.yml`: import, parse every script, run the suites under a timeout | Works, runs on every Zee's Games repository |
| Standing checks: no JavaScript string evaluation, no Valve-origin files, Windows-safe names | Works |
| `release.yml`: addon zip, game tarball with `SHA256SUMS`, optional game pack | Works |
| `release-maps.yml`: one pack per map | Works |
| Pinned Godot runtime (`godot.pin`, SHA512 checked) | Works |
| Hygiene gates (comments, logging, markdown wrap, texture memory, web size) with shrink-only baselines | Works, opt in with `hygiene: true` |
| Profile check (`profiles: true`) | Works, opt in |
| README `## Status` check | Advisory only: warns, never fails |

## Calling it

`.github/workflows/ci.yml`:

```yaml
name: CI
on:
    push:
        branches: [main]
    pull_request:
    workflow_dispatch:

jobs:
    validate:
        uses: gamespice-platform/ci/.github/workflows/validate.yml@v1.4.0
        secrets:
            DEPS_TOKEN: ${{ secrets.GS_DEPS_TOKEN }}
```

`.github/workflows/release.yml`:

```yaml
name: Release
on:
    push:
        tags: ['v*']

jobs:
    validate:
        uses: gamespice-platform/ci/.github/workflows/validate.yml@v1.4.0
        secrets:
            DEPS_TOKEN: ${{ secrets.GS_DEPS_TOKEN }}
    release:
        needs: validate
        uses: gamespice-platform/ci/.github/workflows/release.yml@v1.4.0
        permissions:
            contents: write
```

The release runs `validate` as its own job instead of calling it from inside `release.yml`. A reusable workflow cannot take an expression for a ref, so nesting would pin the inner one to a branch, and a release would run scripts that do not match its workflow.

## Credentials

Nothing is needed today. Every repository in the family is public, so a clone needs no credential and the checks pass with no secret set.

The callers still pass `GS_DEPS_TOKEN`. It is normally empty and `resolve-deps.sh` treats it as optional. If a repository goes private, creating the secret is the whole change. It must be a personal or app token, not the built-in `GITHUB_TOKEN`, which only reaches the repository the workflow runs in. Release needs no cloud credential, signing key or registry login.

## Inputs of `validate.yml`

| Input | Default | What it does |
| --- | --- | --- |
| `suites` | auto-detect | Scenes to run, space separated, relative, without `.tscn`. |
| `suite-timeout` | `300` | Seconds any one suite may run. Past it, the suite has failed. Set `1800` for a long suite, or locally `SUITE_TIMEOUT=1800 scripts/check.sh`. `0` means no limit. |
| `godot` | `true` | `false` for a repository that is not a Godot project. It skips the runtime. |
| `shell-command` | none | A command to run in the checkout, instead of or as well as the Godot check. |
| `efficiency` | `false` | Run the size, per-frame hazard and duplication gates against baselines under `ci/efficiency/`. |
| `hygiene` | `false` | Run the hygiene gates below. They report only unless `hygiene-blocking` is `true`. |
| `profiles` | `false` | Check every `cfg/` profile against its schema. |
| `perf` | `false` | Run the perf smoke against `ci/perf/smoke.json`. |

`release.yml` takes `version` (empty means take it from the tag, the only value that cannot disagree with what was pushed) and `prerelease`. A game also passes `pack: true` (and `pack-exclude-dirs` for folders beyond `addons examples tools screenshots images .github`). `bundle: true` adds the download that opens in a stock Godot (see [Releases](#releases)). `native: true` adds the Windows and Linux x86_64 desktop builds.

## What it checks

| Check | What it does |
| --- | --- |
| Every script parses | Imports first, because that registers the `class_name` globals. Then compiles the files git tracks. With gs-core's `tools/gs_parse_all.gd` this is one process; `PARSE_PER_FILE=1` forces one process per script. Any output for a script is a failure. |
| Linked maps | A comment `# bootstrap-link: <repo>/<dir> ci` above an ignored path in a game's `.gitignore` makes `resolve-deps.sh` shallow-clone that repository and link the folder. The trailing `ci` opts in, because one maps repository is 1.8 GB. |
| No JavaScript string evaluation | Fails on `JavaScriptBridge.eval`, `GSWeb.eval*`, `eval(` or `new Function(` in tracked `.gd`, `.js` and `.html`. The web origin's CSP forbids it. A real exception carries a `js-eval: allow <reason>` comment. |
| No Valve-origin files | Uses gs-cloud's `tools/check_valve_files.py --git`: no `.vpk`, `.vtf`, `.vmt`, `.mdl`, `.vvd`, `.vtx`, `.phy`, `.ani` and no `textures/orig` folder. |
| Windows-safe names | Fails on `* ? : " < > |` or a backslash in a name, a name ending in a dot or space, a reserved device name (CON, NUL, COM1 and so on) or two paths that differ only by case. |
| Suites run | Each suite scene runs under a timeout, and its output is read even when it exits 0, because a script error inside a test can leave checks silently unrun. |

Auto-detection runs `examples/*.tscn` whose name contains `selftest` or starts with `headless_`. Other scenes may open a window or wait for a peer, which is indistinguishable from a hang on a runner. A repository with no detectable suite is reported and passes, and the summary lists it.

## Releases

| Repository | What a release ships |
| --- | --- |
| Addon | A zip of `addons/<name>/` only, so it installs by unpacking at a project root. `plugin.cfg`'s version is stamped from the tag in the artifact, never committed. |
| Game or other | The tracked tree as a tarball, built with `git archive` so gitignored addon links are not shipped. |
| Game with `pack: true` | Also `<name>-<version>-pack.zip`: the tracked tree without `addons/`, plus the imported outputs its `.import` markers name (moved to `_imported/`), and a `requires.json` of the addon API levels it needs, so an older client refuses it before mounting. |
| Game with `bundle: true` | Also `<name>-<version>-bundle.zip` and `.tar.gz`: the tracked tree with every linked addon copied in at the commit resolved (no symlinks, no `.git`), `REQUIRED_ADDONS.md` (addon, repository, ref, commit, licence) and `README-FIRST.txt` (install Godot 4.7+, unzip, open, play). Content packs stay on the CDN. Built by `scripts/package-bundle.sh`; `scripts/check-bundle.sh` unzips it into an empty directory, imports and parses it before the release exists. Refuses `*-source` and `zed` repositories, Valve-origin files and symlinks. |
| Game with `native: true` | Also `<name>-<version>-windows-x86_64.zip` and `-linux-x86_64.zip`: the game exported with the pinned engine's export templates (`godot.pin`, checksum-checked, cached with the runtime), the executable and its `.pck` side by side (`embed_pck=false`), every GDExtension library for that platform beside the executable and each runtime-loaded native (`addons/*/native/*.cfg`) in `<cfg name>/`. Presets come from the game's `export_presets.example.cfg`, else `ci/native/export_presets.cfg` here; the `cfg/*.yml` include filter is checked first. The natives each platform needs are the release the game's `.gitignore` pins (`# bootstrap-natives:`), checksum-checked, so a platform without a library fails rather than shipping the GDScript fallback. No map pack is in the pck: the folders the game's `.gitignore` links from a `*-maps` repository (`# bootstrap-link:`) and `maps/custom`, `maps/imported[_dm]`, `worlds[_dm]` are appended to every preset's `exclude_filter`, and a pck that still holds one fails the build naming the folder (`pck-top.py --forbid`); maps come from the CDN, or from a dropped or uploaded file, at runtime. Gates before the release exists: the Linux build boots headless (`--quit-after`) with no script error or library that fails to load; the Windows zip must hold the exe, the pck and every dll. Built by `scripts/package-native.sh`; A zip over 2 GB (the release asset cap, `GS_NATIVE_MAX_ASSET_BYTES`) is attached as `<zip>.01`, `.02`, ... (`cat <zip>.0* > <zip>` joins them), all in `SHA256SUMS`. macOS is not built. |
| Maps repository | `release-maps.yml` makes one pack per map: it checks the game out beside the maps, imports, and runs `scripts/package-subpacks.sh`. Inputs are `game`, and optionally `maps-dir`, `link-at` and `game-ref`. |

Every release carries a `SHA256SUMS`. Before a release is created, `scripts/check-pack-static.py` refuses a pack that carries a pre-rename `dot_*` addon or `Dot*` class, one uid owned twice, or (input `pack-deny`, a regex) a matching text file; `scripts/check-pack-publish.sh` runs the content publisher's own `--dry-run` on the built pack, so a pack the publisher would refuse after the tag (a `groups.json` rule that matches nothing, a path it rejects) blocks the release instead; then `scripts/server-compat.sh` checks that the newest `gs-server-deploy` release can run the pack, and `scripts/check-pack-boot.sh` (input `pack-boot`, default true; a game pack with `game.yml`) boots it mounted on a host built at that release's `addons.lock` tags with gs-cloud's `pack_boot_probe`, so a script that does not compile or a `class_name` the host owns blocks the release (a pack that cannot be judged blocks it too). A game that needs an addon API level no server release has yet fails here. `server-compat: false` opts out. `host-lock: <path>` (with `pack`, a path in the caller's checkout to the host's `addons.lock`) judges `requires.floor.json` against the levels that lock pins; a missing or empty lock fails the release, and leaving it empty changes nothing. A release does not publish to the content origin and does not sign anything. The signing key lives in one deployment on purpose.

## The runtime

`godot.pin` pins one Godot version and its SHA512. A mismatch is fatal. The digests are committed here by a person reading the release's own `SHA512-SUMS.txt`, never read from beside the binary. The pin is a copy of the one in gs-server-deploy, which is authoritative and guards against drift. Move both in the same change.

## Hygiene gates

Opt in with `hygiene: true`. Each gate has a shrink-only baseline under `ci/efficiency/`, made with `--init` and lowered with `--update`. Existing debt never fails; only new violations do.

`check-readme-status.py` is advisory and runs in every `validate` run: it warns when a README lacks a single `## Status` section directly above the licence.

| Script | What it finds |
| --- | --- |
| `check-comments.py` | Comment blocks over 3 lines, banners, commented-out code and history (dates, "found by"). |
| `check-logging.py` | A `const CHANNEL` in a file that never logs, `push_warning` calls, and runtime `print` (examples, tools and editor scripts are exempt). |
| `check-markdown-wrap.py` | Paragraphs hard-wrapped over several lines in a `.md`. |
| `check-texture-memory.py` | A texture of 2048 px or more whose `.import` is not VRAM compressed (`compress/mode` 2 or 4): the fleet's importer defaults keep 3D textures lossless, 4 to 8 times the memory. Also a tracked `.glb` over 60000 triangles or 24 surfaces (draw calls), baseline `ci/efficiency/model-budget.tsv`. |
| `texture-vram-audit.py` | Not a gate: lists the lossless or lossy `.import` textures of a repository with their resident MiB and, with `--apply`, rewrites them to VRAM compression (`compress/mode=2`, normal maps flagged). Compare frames before keeping the change. |
| `check-suite-checks.py` | A suite whose `const CHECKS` differs from the total in its last log. |
| `check-generated.py` | A generated file that differs from what its command in `ci/generated.tsv` produces. |
| `check-web-size.py` | A web build file over its budget in `ci/web-budget.tsv`. |
| `web-build-report.py` | Report only: raw and gzip bytes per web build file, and the pck by folder, extension and largest files (reads Godot 4 pcks). Run it before and after an export change. |
| `comment-report.py`, `duplication-cross.sh` | Reports only; always exit 0. |

## Profile check

With `profiles: true`, `scripts/check-profiles.sh <project>` runs GameSpice Profile's `tools/profile_check.gd` over `cfg/addon/*`, `cfg/game/*` and `cfg/server/*`. It reports unknown keys, wrong types, out-of-range values, NaN and infinity, a missing or cyclic `extends`, duplicate ids and unread `.yaml` files, one `path: message` line each. A project without `cfg/` passes. Pass a project's own kinds with `--schema <script>`.

## Running the scripts yourself

They take a directory and work the same on a laptop as on a runner.

```bash
scripts/fetch-godot.sh --version               # the pinned version
scripts/resolve-deps.sh ../gs-cloud --print   # what that project declares
GODOT=godot scripts/check.sh ../gs-cloud      # import, parse, run the suites (with the natives .gitignore pins)
scripts/package.sh ../gs-cloud 0.2.0 --out /tmp/out
scripts/ci-local.sh ../game-x                  # HEAD of a checkout, checked as CI will (fresh addons from main, ci.yml's timeout and suites)
```

Before `git tag` on a game, run `GODOT=godot scripts/pre-tag.sh ../game-x`. It reads `pack*`, `host-lock` and `server-compat` from the game's `release.yml`, builds the pack the tag would build and runs both release gates strictly: `check-pack-static.py` (with `pack-deny`) `server-compat.sh` and `check-pack-boot.sh` (needs a gs-cloud checkout: `GS_CLOUD`, default `../gs-cloud`; `pack-boot: false` skips it). Nonzero means the release would be red. The same build runs on every push in `validate.yml` (`scripts/pack-gates.sh`): with `pack: true` and the same `pack-*` inputs as its release job, or, without that input, from the caller's own `release.yml` when it says `pack: true` (so a pack repository cannot forget the input and stay green while its release goes red). The static gate and the publisher dry run fail the build, the boot gate runs when server-compat is satisfied and a pack that does not boot fails the build; server-compat only emits a `::warning::` and a summary line, because an addon that is not yet tagged is a normal state on main. `release.yml` is unchanged and stays the final authority.

Run `ci-local.sh` before pushing: `game.sh test` runs against the sibling working trees `addons/` links to, which can be older or newer than the addon tips CI clones, so a green local run says nothing about an addon that moved since.

Before pushing new art from an addon that games vendor (zee-gs-weapons), run `python3 ../gs-ci/scripts/check-vendored-art.py` in it. It reads git objects only, takes about a second, and lists every game under `~/godot` whose vendored copy is stale or missing a weapon model the art table names, with the `tools/sync-art.sh <game>` command that fixes it. The same check runs in the system pre-push hook when the addon's main is pushed (it lists the games and lets the push through; `OWNER_HOOK_VENDORED_ART=strict` refuses, `off` skips) and in `efficiency-nightly.sh`.

With `--pack`, `--host-lock <shell addons.lock>` (or `HOST_LOCK=`) judges the game's `requires.floor.json` against the addon levels that lock pins (gs-core's `GSAddonApi.pinned_levels`, via `scripts/lock_pins.gd`, passed to `gs_requires.gd` as `--pin`): a floor above what that shell ships fails the pack. Without it nothing changes.

`check-gd-perf.py` reads only tracked files, so a game's linked addons are invisible to its own hot list. An `addons: linked` line in the game's `ci/efficiency/gd-perf-hot.txt` lints every linked addon repository that has its own hot list, with that repository's hot list and baseline: a hit the addon already baselines passes, a new one fails the game too. `--update` and `--init` never write into an addon; shrink its baseline in its own repository. A glob under `addons/` in the game's hot list (`addons/x/x_tick.gd`) hot-lists addon code the game calls per tick; those keys ratchet in the game's `ci/efficiency/gd-perf-addons.tsv` (`--init` writes it when missing). `--no-addons` skips both, `--addons` forces the first.

The hot path is Rust, in every repository: `check-gd-perf.py` fails NEW GDScript in tick/frame code (a new function, or more code lines in an existing one), with no GDScript fallback or twin. Tick code starts at `_process`, `_physics_process`, `tick`/`step`/`simulate` names, the traced functions (below), the functions of a hot-listed file that gs-sim calls by name (`scripts/data/rust-calls.txt`) and overrides of the hooks gs-sim asks a subclass for, and is everything those reach by name; other functions of a hot-listed file are not tick code. HUD scripts, `examples/`, `tests/` and `tools/` are out. A marker above a function qualifies only as `# native-twin: GSSimClass.method` (the body calls it and has no loop) or `# hot-script: hud|menu|rules|hook <why>`. A rules or hook function, accessor or lambda with a `for`/`while` loop also needs `WRITE IT IN RUST` in the comment and must not run every tick or frame by its name (`_process`, `_physics_process`, `tick`/`step`/`simulate` names, `_draw`, `_integrate_forces`, `_process_modification`) or by a frame signal connection (a `CONNECT_ONE_SHOT` one does not count); `hud` and `menu` excuse those too. The trailing comment on the `func` or lambda line counts as the comment above it. A marked, untraced function is also skipped by the `gd-perf` per-function kinds, which, typing included, count only in the tick functions of a hot-listed file: member declarations and other functions are not held to them. An empty `Callable()` is not a dynamic call. Because a handed or called-by-name function with a loop passes on its marker, a function that does run per tick must be in `scripts/data/tick-functions.tsv` to be refused: re-run the trace after gs-sim changes. A traced function, or an override of one, is never excused by `hot-script`: only by `native-twin` or by going away. The strict ratchet also starts from the engine's input and draw callbacks, functions and lambdas handed to a `GSSim*` object, a frame signal or a `*_fn`/`*_cb`/`*_hook` slot that gs-sim or hot script calls, and from `scripts/data/tick-functions.tsv`, the functions a call-graph trace found running per tick or frame. That file is a list of what must be Rust, not a baseline; `python3 -I scripts/trace-tick.py <repos dir> <out dir>` makes a new trace (its cold list, one edge a line with the evidence, is gs-sim's `ci/trace-cold.tsv`), then `python3 scripts/gen-tick-functions.py <out dir>/tick-trace.tsv <gs-sim dir>` rewrites it, `rust-slots.txt`, `rust-calls.txt`, `rust-hooks.txt` and `rust-hook-classes.txt` (run it again after gs-sim gains a call by name or a hook). A `_process` or `_physics_process` that stays needs its `native-twin` marker, a comment containing `WRITE IT IN RUST`, and nothing in it but guards and the native call. Existing code is recorded in `ci/efficiency/gd-hot-native.tsv` and `gd-hot-strict.tsv` (`--init-native`, once); `--update` only shrinks them, and the pre-push hook refuses a raised or padded one.

`resolve-deps.sh` wants a token only when it actually clones.

| Script | What it does |
| --- | --- |
| `efficiency-trend.py` | Reads `efficiency-report.sh` output on stdin, appends the totals to a history file and prints the change. `--strict` exits 1 if size, hazards or duplicate clusters grew. |
| `efficiency-nightly.sh` | The nightly check in one command: report, then the trend with `--strict`. |
| `rollout-caller.sh <repo>` | Turns the efficiency gates on for one repository: baselines first, then the flags. |
| `perf-smoke.sh [--init\|--update] [--scene S] [--seconds N] [--warmup N] <project>` | Loads the main scene headless for N seconds (default 5) and compares load time, frame time, node count and memory with `ci/perf/smoke.json`. Fails when more than 20% over budget (timings get 2.5 times that, and are compared only on the kind of host the budget was timed on: a GitHub runner does not time against a dev-box budget). `--init` records the budget, `--update` only lowers it. Scene is `--scene`, else the budget's `scene`, else the main scene; the budget's `env` (written by `--init --env KEY=VALUE`, repeatable) is exported to the run, so a game pins its random map and every host loads the same one. The first N frames (`--warmup`, else the budget's `warmup_frames`, else `PERF_WARMUP_FRAMES`, else 10) are left out of `frame_ms` and the window restarts after them, so a heavy start-up frame does not swamp a short window; `first_frame_ms` and `frame_median_ms` are printed, never compared. `--warmup 0` is the old measurement; a non-integer is an error. Run it under `heavy`. |

## Why this repository is public

A reusable workflow in a private repository can only be called by repositories of the same account. The family has two owners, so a private gs-ci would serve only half of it. Nothing here is secret: it is YAML and scripts, and every credential arrives from the caller.

## Used by

### Zee's Games

Zee's Games is a collection of games I made on GameSpice, for demonstration and for fun. They show what the platform can do, and they run on live servers you can join. Anybody can create games on GameSpice, and everything in the family is its own repository and can be used separately from the games.

Every repository in the family, the games and the addons alike, calls these workflows from its own `ci.yml`, so a game cannot ship without passing them. It is not vendored into `addons/`. The whole collection is at [zeesgames.com](https://zeesgames.com).

## Documentation

- [`docs/design.md`](docs/design.md): the design of the workflows and scripts.
- [`docs/ci-speedups.md`](docs/ci-speedups.md): CI and test speedups.
- [`docs/efficiency-rollout.md`](docs/efficiency-rollout.md): turning the efficiency gates on and scheduling the nightly report.
- [`docs/web-template.md`](docs/web-template.md): the custom web export template.
- [`docs/native-template.md`](docs/native-template.md): the Windows and Linux release templates that compress textures at runtime, and their gate.
- [`docs/history.md`](docs/history.md): what changed and why.

## Status

GameSpice is still a big work in progress and in active development. A lot of it works, but it is not ready yet.

GameSpice and the games built on it are now over 1.5 million lines of code as a whole. There is a lot to it, and that is a big part of why things take time. It is developed by one person right now, [gamemann](https://github.com/gamemann).

Expect rough edges and breaking changes. No dates are promised. Report problems on the [issue tracker](https://github.com/gamespice-platform/ci/issues).

## Licence

MIT. See [LICENSE](LICENSE). Only the TMC back-end web infrastructure is not open source.
