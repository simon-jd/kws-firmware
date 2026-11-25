# SPDX-License-Identifier: Apache-2.0
cmake_minimum_required(VERSION 3.20.0)

# Our pure-logic library (ring, scheduler/accounting, wire format, features) is a Zephyr module.
list(APPEND ZEPHYR_EXTRA_MODULES ${CMAKE_CURRENT_SOURCE_DIR}/../lib/kwscore)

# Upgrade demo: build the same app as another version (e.g. upgrade/VERSION.next) without editing app/VERSION.
# Set KWS_VERSION_FILE in the environment (sysbuild does not forward app_* CMake variables); it is cached so
# that re-runs keep it. The signed image version follows it.
if(DEFINED ENV{KWS_VERSION_FILE})
  set(KWS_VERSION_FILE $ENV{KWS_VERSION_FILE} CACHE FILEPATH "App VERSION file override" FORCE)
endif()
if(KWS_VERSION_FILE)
  set(VERSION_FILE ${CMAKE_CURRENT_SOURCE_DIR}/../external/zephyr/VERSION ${KWS_VERSION_FILE})
  set(VERSION_TYPE KERNEL APP)
endif()

find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(kws_firmware)

target_sources(app PRIVATE
  src/main.c
  src/version.c
  src/consumer.c
  src/report.c
  src/infer_tflm.cpp
  model/model_data.c
)
target_sources_ifdef(CONFIG_SHELL app PRIVATE src/shell_cmds.c)
target_sources_ifdef(CONFIG_KWS_INPUT_TIMER app PRIVATE src/producer_timer.c src/clip.c)
target_sources_ifdef(CONFIG_KWS_INPUT_STREAM app PRIVATE src/producer_stream.c)
target_include_directories(app PRIVATE src model)
# Banner version = the version the image is signed with (app_version.h always reads app/VERSION).
target_compile_definitions(app PRIVATE KWS_FW_VERSION="${APP_VERSION_STRING}")

if(CONFIG_KWS_SELFTEST)
  target_sources(app PRIVATE src/selftest.c)
  # Expected top label per window of the known clip, from the host evaluation.
  set(st_inc ${ZEPHYR_BINARY_DIR}/include/generated/expected_top.inc)
  set(st_csv ${CMAKE_CURRENT_SOURCE_DIR}/audio/expected_results.csv)
  set(st_gen ${CMAKE_CURRENT_SOURCE_DIR}/../scripts/gen_expected_top.py)
  add_custom_command(OUTPUT ${st_inc} COMMAND ${PYTHON_EXECUTABLE} ${st_gen} ${st_csv} ${st_inc}
    DEPENDS ${st_csv} ${st_gen} COMMENT "Generating expected_top.inc")
  add_custom_target(kws_expected_top DEPENDS ${st_inc})
  add_dependencies(app kws_expected_top)
endif()

if(CONFIG_KWS_CLIP_EMBEDDED)
  set(gen_dir ${ZEPHYR_BINARY_DIR}/include/generated)
  generate_inc_file_for_target(app ${CMAKE_CURRENT_SOURCE_DIR}/audio/clip.bin ${gen_dir}/clip.inc)
endif()
