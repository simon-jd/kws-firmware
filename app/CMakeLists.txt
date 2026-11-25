# SPDX-License-Identifier: Apache-2.0
cmake_minimum_required(VERSION 3.20.0)

# Our pure-logic library (ring, scheduler/accounting, wire format, features) is a Zephyr module.
list(APPEND ZEPHYR_EXTRA_MODULES ${CMAKE_CURRENT_SOURCE_DIR}/../lib/kwscore)

find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(kws_firmware)

target_sources(app PRIVATE
  src/main.c
  src/version.c
)
target_include_directories(app PRIVATE src)
