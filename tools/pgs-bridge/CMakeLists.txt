# ps2x_pgs: paraLLEl-GS renderer bridge for the PS2Recomp runtime (loaded at run
# time with PS2X_GS_RENDERER=gpu). Kept a separate DLL: paraLLEl-GS is LGPL-3.0.
cmake_minimum_required(VERSION 3.18)
if (POLICY CMP0091)
    cmake_policy(SET CMP0091 NEW)
endif()
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
project(ps2x_pgs LANGUAGES CXX C)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

set(PARALLEL_GS_STANDALONE ON CACHE BOOL "" FORCE)
if(MSVC)
    add_compile_options($<$<CONFIG:Release>:/Zi>)
    add_link_options($<$<CONFIG:Release>:/DEBUG>)
endif()
# PARALLEL_GS_DIR: the (patched) paraLLEl-GS source; default: next to this folder
if(NOT PARALLEL_GS_DIR)
    set(PARALLEL_GS_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../parallel-gs)
endif()
add_subdirectory(${PARALLEL_GS_DIR} ${CMAKE_BINARY_DIR}/parallel-gs)

add_library(ps2x_pgs SHARED pgs_bridge.cpp gs_frame_interp.cpp postfx.cpp critters.cpp fire.cpp)
target_link_libraries(ps2x_pgs PRIVATE parallel-gs)
target_include_directories(ps2x_pgs PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../PS2Recomp/ps2xRuntime/include/runtime/gs)
target_compile_definitions(ps2x_pgs PRIVATE NOMINMAX _CRT_SECURE_NO_WARNINGS)
if(ANDROID)
    target_link_libraries(ps2x_pgs PRIVATE log android)
    target_link_options(ps2x_pgs PRIVATE "-Wl,-z,max-page-size=16384") # devices with 16 KB pages
endif()

# pgs_replay: plays a recorded GS stream (PGS_STREAM_RECORD) through ps2x_pgs.dll (tests).
add_executable(pgs_replay pgs_replay.cpp)
target_include_directories(pgs_replay PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../PS2Recomp/ps2xRuntime/include/runtime/gs)
target_compile_definitions(pgs_replay PRIVATE NOMINMAX _CRT_SECURE_NO_WARNINGS)
