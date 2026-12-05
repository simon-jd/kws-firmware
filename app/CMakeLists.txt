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
  # Zephyr's own VERSION file comes first, as in Zephyr's version.cmake. This runs before find_package(Zephyr):
  # sysbuild passes ZEPHYR_BASE to the app, a plain build takes it from the environment (west, scripts/env.sh).
  if(DEFINED ZEPHYR_BASE)
    set(kws_zephyr_base ${ZEPHYR_BASE})
  else()
    set(kws_zephyr_base $ENV{ZEPHYR_BASE})
  endif()
  if(NOT EXISTS "${kws_zephyr_base}/VERSION")
    message(FATAL_ERROR "KWS_VERSION_FILE needs ZEPHYR_BASE (got '${kws_zephyr_base}')")
  endif()
  set(VERSION_FILE ${kws_zephyr_base}/VERSION ${KWS_VERSION_FILE})
  set(VERSION_TYPE KERNEL APP)
endif()

find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(kws_firmware)

# Zephyr merges boards/<board>.conf only while CONF_FILE is not cached yet. A build directory first configured
# without it keeps the stale CONF_FILE under -p auto and silently builds without the board's FPU/CMSIS options.
if(CONFIG_BOARD_FRDM_MCXN947_MCXN947_CPU0)
  set(kws_board_conf frdm_mcxn947_mcxn947_cpu0.conf)
  set(kws_board_syms CONFIG_FPU CONFIG_CMSIS_DSP CONFIG_TENSORFLOW_LITE_MICRO_CMSIS_NN_KERNELS)
elseif(CONFIG_BOARD_MPS2_AN521_CPU0)
  set(kws_board_conf mps2_an521_cpu0.conf)
  set(kws_board_syms CONFIG_CMSIS_DSP CONFIG_TENSORFLOW_LITE_MICRO_CMSIS_NN_KERNELS)
endif()
set(kws_board_missing)
foreach(sym ${kws_board_syms})
  if(NOT ${sym})
    list(APPEND kws_board_missing ${sym})
  endif()
endforeach()
if(kws_board_missing)
  list(JOIN kws_board_missing " " kws_board_missing)
  message(FATAL_ERROR "${kws_board_missing} not set: boards/${kws_board_conf} was not merged "
    "(stale CONF_FILE in the CMake cache: '${CONF_FILE}'). Rebuild pristine (west build -p always ...).")
endif()

target_sources(app PRIVATE
  src/main.c
  src/version.c
  src/consumer.c
  src/report.c
  src/infer_tflm.cpp
)
if(CONFIG_TFLM_NXP_NEUTRON)
  # The compiler, headers, driver and firmware are an ABI-matched SDK release.
  set(NEUTRON_SDK_ROOT "$ENV{NEUTRON_SDK_ROOT}" CACHE PATH "eIQ Neutron SDK 3.3.1")
  set(mcxn ${NEUTRON_SDK_ROOT}/target/mcxn94x)
  set_target_properties(neutron_driver PROPERTIES IMPORTED_LOCATION ${mcxn}/mcxn/libNeutronDriver.a)
  set_target_properties(neutron_firmware PROPERTIES IMPORTED_LOCATION ${mcxn}/mcxn/libNeutronFirmware.a)
  target_include_directories(tflm_nxp_neutron BEFORE PUBLIC ${mcxn}/driver/include ${mcxn}/common/include)
  target_compile_options(tflm_nxp_neutron PRIVATE -include ${CMAKE_CURRENT_SOURCE_DIR}/src/neutron_error_compat.h)

  set(compiled ${CMAKE_CURRENT_BINARY_DIR}/neutron_model)
  set(convert ${CMAKE_CURRENT_SOURCE_DIR}/../scripts/convert_neutron.py)
  set(compiler ${NEUTRON_SDK_ROOT}/bin/neutron-compiler)
  add_custom_command(OUTPUT ${compiled}/model_data.c ${compiled}/model_data.h
    BYPRODUCTS ${compiled}/dscnn_int8.tflite ${compiled}/dscnn_mcxn94x.tflite
    COMMAND ${PYTHON_EXECUTABLE} ${convert} ${compiler} ${CMAKE_CURRENT_SOURCE_DIR}/model ${compiled}
    DEPENDS ${compiler} ${convert} model/model_data.c model/model.sha256 VERBATIM)
  target_include_directories(app BEFORE PRIVATE ${compiled})
  target_sources(app PRIVATE ${compiled}/model_data.c)
else()
  target_sources(app PRIVATE model/model_data.c)
endif()
target_sources_ifdef(CONFIG_SHELL app PRIVATE src/shell_cmds.c)
target_sources_ifdef(CONFIG_KWS_FLASH_CACHE_RESTORE app PRIVATE src/flash_cache.c)
target_sources_ifdef(CONFIG_KWS_INPUT_TIMER app PRIVATE src/producer_timer.c src/clip.c)
target_sources_ifdef(CONFIG_KWS_INPUT_STREAM app PRIVATE src/producer_stream.c)
target_include_directories(app PRIVATE src model)
# Banner version = the version the image is signed with (app_version.h always reads app/VERSION).
target_compile_definitions(app PRIVATE KWS_FW_VERSION="${APP_VERSION_STRING}")

# Banner git= = the commit of this tree, -dirty with uncommitted changes. Recomputed on every build: Zephyr's
# app_version.h (APP_BUILD_VERSION) is regenerated only when VERSION or Zephyr's own git index changes, so it stayed
# at the commit of a build directory's first configure.
find_package(Git QUIET)
set(kws_git_h ${ZEPHYR_BINARY_DIR}/include/generated/kws_git.h)
add_custom_target(kws_git_describe
  COMMAND ${CMAKE_COMMAND} -DGIT=${GIT_EXECUTABLE} -DSRC=${CMAKE_CURRENT_SOURCE_DIR} -DOUT=${kws_git_h}
          -P ${CMAKE_CURRENT_SOURCE_DIR}/cmake/kws_git.cmake
  BYPRODUCTS ${kws_git_h}
  COMMENT "Recording the source commit for the banner")
add_dependencies(app kws_git_describe)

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
