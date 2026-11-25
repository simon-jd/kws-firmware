# SPDX-License-Identifier: Apache-2.0
cmake_minimum_required(VERSION 3.20.0)

# Our pure-logic library (ring, scheduler/accounting, wire format, features) is a Zephyr module.
list(APPEND ZEPHYR_EXTRA_MODULES ${CMAKE_CURRENT_SOURCE_DIR}/../lib/kwscore)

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

if(CONFIG_KWS_CLIP_EMBEDDED)
  set(gen_dir ${ZEPHYR_BINARY_DIR}/include/generated)
  generate_inc_file_for_target(app ${CMAKE_CURRENT_SOURCE_DIR}/audio/clip.bin ${gen_dir}/clip.inc)
endif()
