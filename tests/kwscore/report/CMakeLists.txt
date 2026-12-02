cmake_minimum_required(VERSION 3.20.0)
# app/src/report.c (the report thread and its queue) with the application's Kconfig, so the test runs with
# the same report and inference thread priorities and the same queue wait as the firmware. It lives under
# tests/kwscore so that the fast CI step (twister -T tests/kwscore) runs it.
set(app_dir ${CMAKE_CURRENT_SOURCE_DIR}/../../../app)
set(KCONFIG_ROOT ${app_dir}/Kconfig)
list(APPEND ZEPHYR_EXTRA_MODULES ${CMAKE_CURRENT_SOURCE_DIR}/../../../lib/kwscore)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(kws_report)
target_sources(app PRIVATE src/main.c ${app_dir}/src/report.c)
target_include_directories(app PRIVATE ${app_dir}/src ${app_dir}/model)
