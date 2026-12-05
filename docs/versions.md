# Versions

Every tool, firmware component, model and dataset used by this repo. Each task updates this file.

| Component | Version / commit | Source | Recorded |
|---|---|---|---|
| Host | Linux 7.0.0-42-generic, build host (i9-13900K, 128 GB, RTX 4090) | - | 2026-11-25 |
| Python | 3.14.4 (system); uv 0.13.5 | system | 2026-11-25 |
| CMake / Ninja | 4.2.3 / 1.13.2 | system | 2026-11-25 |
| Zephyr | v4.5.0 = `41d10b59730406bbab4ca9f1fbbe9e96aafb4966` | github.com/zephyrproject-rtos/zephyr (manifest/west.yml) | 2026-11-25 |
| Zephyr SDK | 1.0.1: minimal `ca9bc0ff66fafca1dac9d592a36d953cf16d096a9d09b1c0357f021cf9f6a7eb`, arm-zephyr-eabi `21b85981cb5a1818d9bc53d82af80f208946ec038b982ff1907287572ed3a634`, hosttools `4d90f2d9a42802bc76bfaacd2bb52e6c30a046a425148e1ed1a7311cb66bde60` (sha256, match release sha256.sum; checked by `scripts/setup-tools.sh`) | github.com/zephyrproject-rtos/sdk-ng releases | 2026-11-25 |
| arm-zephyr-eabi-gcc | 14.3.0 (Zephyr SDK 1.0.1) | SDK | 2026-11-25 |
| QEMU | 10.0.2 (SDK host tools) | SDK | 2026-11-25 |
| west / pyocd / pytest / pyserial | 1.5.0 / 0.46.1 / 9.2.0 / 3.5 (.venv, Python 3.12; `uv venv --python 3.12` does not pin the patch release, 3.12.15 on the build host) | PyPI via uv | 2026-11-25 |
| smpmgr (SMP host for M3) | 0.20.2 (.venv) | PyPI via uv | 2026-11-25 |
| Host .venv pins | the five tools above in `pyproject.toml`; the full set (142 packages, incl. Zephyr and MCUboot requirements) in `host-constraints.txt` | `uv pip freeze` | 2026-12-01 |
| pyocd target pack | NXP.MCXN947_DFP 26.09.00 (`.pack` sha256 `309b67d2676733f9c7ea4ddf1678048d531963d232d5f2970968c77a45fe528c`); `scripts/setup-tools.sh pack`, which installs the index's newest release and only warns when it is not 26.09.00; the sha256 is a record, not checked by the script | `pyocd pack install mcxn947` (CMSIS pack index) | 2026-12-01 |
| MCUboot | `725d63c9d5bc1bb572d802e7a768daf504186daf` | Zephyr v4.5.0 west.yml | 2026-11-25 |
| tflite-micro | `43b2a106a391dd8a099ac47f2ae858630a397264` (Zephyr fork) | Zephyr v4.5.0 submanifests/optional.yaml | 2026-11-25 |
| cmsis-nn | `73591f72850bfebe95c6f30f6e75a773abb711cd` | Zephyr v4.5.0 west.yml | 2026-11-25 |
| cmsis-dsp | `45d23287f5b41be49612281a5e7c802c6a415388` | Zephyr v4.5.0 west.yml | 2026-11-25 |
| cmsis_6 / cmsis | `1c1840af7a7e757d6e2fec3ddb0e5ce0dfcc93c8` / `512cc7e895e8491696b61f7ba8066b4a182569b8` | Zephyr v4.5.0 west.yml | 2026-11-25 |
| hal_nxp | `a8b437ef366ff9a6f9bee3377dc189c4d2623f5b` | Zephyr v4.5.0 west.yml | 2026-11-25 |
| Neutron blobs (MCXN, BSD-3) | libNeutronDriver.a `452b1077…c358`, libNeutronFirmware.a `ae2dd4cc…37f1` (sha256, as listed in hal_nxp module.yml) | `west blobs fetch hal_nxp -l "neutron/mcxn/.*"` | 2026-11-25 |
| eIQ Neutron SDK (KWS NPU build) | 3.3.1+0X02c4d8fe, MCXN94x compiler, driver, firmware and headers from the same release | NXP eIQ Neutron SDK for Linux, supplied via `NEUTRON_SDK_ROOT`. [Component hashes](results/m4/runtime.log) | 2026-12-05 |
| mbedtls / tf-psa-crypto / zcbor / picolibc / segger / mldsa-native | `c43f34b9` / `765af96a` / `9164bd18` / `01254932` / `50892fdb` / `3fc19982` | Zephyr v4.5.0 west.yml | 2026-11-25 |
| MCUboot signing key | ECDSA P-256 dev key generated locally into `.tools/keys/kws-dev-ecdsa-p256.pem` (git-ignored); sha256 of public PEM starts `a3a7bd6d116d8a2d`; MCUboot mode swap-using-offset | `imgtool.py keygen` | 2026-11-25 |
| Speech Commands v0.02 | `speech_commands_v0.02.tar.gz` sha256 `af14739ee7dc311471de98f5f9d2c9191b18aedfe957f4a6ff791c709868ff58`; `speech_commands_test_set_v0.02.tar.gz` sha256 `cc2a00c1147c2254e9be3fa0f779d8c17421dc349b86366567a8edfa9acd51df` (CC BY 4.0) | storage.googleapis.com/download.tensorflow.org/data/ (same objects as download.tensorflow.org) | 2026-11-25 |
| ML stack | Python 3.12, tensorflow[and-cuda] 2.21.0, ai-edge-litert 2.4.0, numpy/scipy/soundfile (ml/uv.lock) | PyPI via uv | 2026-11-25 |
