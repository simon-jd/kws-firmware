# Footprint raw reports

The figures in [`../footprint.md`](../footprint.md) come from the files in this directory.
`host/tests/test_footprint_doc.py` reads them and checks the page against them.

| File | What it is | Built from |
|---|---|---|
| `6fc098b-frdm-mcuboot-rom.log` | `rom_report` of the app image (`build/app-frdm-mcuboot/app`) | commit `6fc098b` |
| `6fc098b-frdm-mcuboot-ram.log` | `ram_report` of the same image | commit `6fc098b` |
| `6fc098b-linker-and-images.log` | verbatim excerpts: linker memory-region summaries of the `frdm-mcuboot`, `frdm` and `frdm-stream` builds, and the image sizes | commit `6fc098b` |
| `ref-neutron-rom.log` | `rom_report` of the upstream `samples/boards/nxp/tflm_neutron` sample (`build/ref-neutron`) | commit `4bc8897` (pinned Zephyr, sample unchanged) |

## How they were made

Task 6 (commit `6fc098b`, `h2: refactor summary`; firmware banner `git=6fc098b01301`), from a pristine build in a fresh
git worktree on 2026-12-02:

```bash
bash scripts/build.sh frdm-mcuboot      # also frdm and frdm-stream for the RAM comparison
bash scripts/footprint.sh               # build/logs/footprint-rom.log, build/logs/footprint-ram.log
```

`6fc098b-frdm-mcuboot-rom.log` and `6fc098b-frdm-mcuboot-ram.log` are `build/logs/footprint-rom.log` and
`build/logs/footprint-ram.log` of that build. `6fc098b-linker-and-images.log` holds the linker's memory-region
summary blocks from `build/logs/build-frdm-mcuboot.log` (lines 344–348: MCUboot; lines 940–944: the app),
`build/logs/build-frdm.log` (lines 582–585) and `build/logs/build-frdm-stream.log` (lines 611–614), and the image
sizes and SHA-256 recorded right after the build (`stat -c %s` and `sha256sum` of `zephyr.bin`, `zephyr.signed.bin`
and `app/audio/clip.bin`). Each block names its source file and line range; the lines themselves are unchanged. The
whole build logs (≈ 100–140 KB each) stay in the build host's evidence archive.

Neutron sample (commit `4bc8897`, 2026-12-03, build only):

```bash
bash scripts/build-refs.sh neutron      # FLASH 216,988 B, RAM 165,264 B, as in docs/results/m0/
. scripts/env.sh
west build -d build/ref-neutron -t rom_report > build/logs/ref-neutron-rom.log 2>&1
```

`ref-neutron-rom.log` is that `build/logs/ref-neutron-rom.log`.

## The one change: absolute paths

`size_report` prints the absolute paths of the build host. They are replaced, and nothing else in the files is
changed:

1. In the text, the checkout that was built (a git worktree) becomes `<checkout>`, the directory that `external/`
   and `.venv/` resolve to (the west workspace of the main checkout) becomes `<workspace>`, and any other path under
   the home directory would start with `<home>` (none occurs in these files).
2. In the trees, `size_report` splits such a prefix into one node per path component (`home`, the account name,
   `Desktop` and two more directory names). Each such run of five single-child nodes is folded into one node,
   `<checkout>` or `<workspace>`, written on the line of the first component with the same size, percentage,
   address and section columns. The children keep their lines and their indentation, so they sit four levels
   deeper than the folded node. One run is folded in each tree: `/` → `<checkout>` in both `6fc098b` reports
   (in the ROM report it holds `app/` and `lib/kwscore/`, in the RAM report only `app/`), `/` → `<workspace>` in
   the Neutron report (its `external/` resolves through the workspace).

Sizes and percentages are copied, not recomputed. SHA-256 of the files before the replacement, for comparison with the
build host's archive:

| File here | Source file | SHA-256 of the source |
|---|---|---|
| `6fc098b-frdm-mcuboot-rom.log` | `footprint-rom.log` | `f0dda04f4a75561caa32ff536e13ac1a6fd81af45a9e468082943f4b33c0bd46` |
| `6fc098b-frdm-mcuboot-ram.log` | `footprint-ram.log` | `f737d90a3b75d4f1496addf9897a63dc910b89209dc8083b7ee90af125ac89e7` |
| `6fc098b-linker-and-images.log` | `build-frdm-mcuboot.log` | `b1d6a657f0b4737293add2b3687e53c9630b37ff3513875ed6cf04fe92baa9d9` |
| | `build-frdm.log` | `b44d5eb821e1a7cbf0e335460aa0ec26977bf7b58b5d4c613342ebb11304593f` |
| | `build-frdm-stream.log` | `782b31f45f903bca928d0c8d0aa2280fcfedab50696d65f3b739e1ce530c7b38` |
| | image sizes record | `86b387cf37746bcff6c67f04949e1bcb2fc6a98b155e0df3c1240dfe945e3720` |
| `ref-neutron-rom.log` | `ref-neutron-rom.log` | `80e0491753477ea060f606d422221057c3fbf37fa9f22a20f5b937cf8748f78b` |

The image size moves by a few bytes with the checkout path (see `../footprint.md`); the Neutron rebuild at `4bc8897`
gives the same FLASH and RAM as the M0 build of the sample
(`../m0/2026-12-02T081332Z-samples.log`), and the same Neutron breakdown as the page quoted before the rebuild.
