cmake_minimum_required(VERSION 3.20.0)
list(APPEND ZEPHYR_EXTRA_MODULES ${CMAKE_CURRENT_SOURCE_DIR}/../../../lib/kwscore)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(kwscore_wire)
target_sources(app PRIVATE src/main.c)

# Golden vectors shared with host/tests (tests/vectors/wire_*.bin) -> C initialisers.
set(gen_dir ${ZEPHYR_BINARY_DIR}/include/generated)
foreach(v ramp dense wrap zeros control)
  generate_inc_file_for_target(app ${CMAKE_CURRENT_SOURCE_DIR}/../../vectors/wire_${v}.bin
    ${gen_dir}/wire_${v}.bin.inc)
endforeach()
foreach(v overrun cap_then_truncated cap_bad_magic all_11 truncated one_short short crc proto)
  generate_inc_file_for_target(app ${CMAKE_CURRENT_SOURCE_DIR}/../../vectors/wire_reject_${v}.bin
    ${gen_dir}/wire_reject_${v}.bin.inc)
endforeach()
