# Source from scripts: environment for building kws-firmware without relying on global state.
KWS_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export KWS_ROOT
export ZEPHYR_BASE="$KWS_ROOT/external/zephyr"
export ZEPHYR_TOOLCHAIN_VARIANT=zephyr
export ZEPHYR_SDK_INSTALL_DIR="$KWS_ROOT/.tools/zephyr-sdk-1.0.1"
export PATH="$KWS_ROOT/.venv/bin:$ZEPHYR_SDK_INSTALL_DIR/hosttools/sysroots/x86_64-pokysdk-linux/usr/bin:$PATH"
