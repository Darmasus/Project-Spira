# gsreplay: replays runtime GS recordings (PS2X_GS_RECORD) through paraLLEl-GS.
cmake_minimum_required(VERSION 3.18)
if (POLICY CMP0091)
    cmake_policy(SET CMP0091 NEW)
endif()
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
project(gsreplay LANGUAGES CXX C)
set(CMAKE_CXX_STANDARD 17)

set(PARALLEL_GS_STANDALONE ON CACHE BOOL "" FORCE)
add_compile_options($<$<CONFIG:Release>:/Zi>)
add_link_options($<$<CONFIG:Release>:/DEBUG>)
add_subdirectory(${CMAKE_CURRENT_SOURCE_DIR}/../parallel-gs ${CMAKE_BINARY_DIR}/parallel-gs)

add_executable(gsreplay gsreplay.cpp)
target_link_libraries(gsreplay PRIVATE parallel-gs parallel-gs-dump)
target_include_directories(gsreplay PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../parallel-gs/Granite/third_party/stb/stb)
target_compile_definitions(gsreplay PRIVATE NOMINMAX _CRT_SECURE_NO_WARNINGS)

# gsinterp: offline test bench for the frame interpolation in ../pgs-bridge.
add_executable(gsinterp gsinterp.cpp ${CMAKE_CURRENT_SOURCE_DIR}/../pgs-bridge/gs_frame_interp.cpp)
target_link_libraries(gsinterp PRIVATE parallel-gs)
target_include_directories(gsinterp PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../parallel-gs/Granite/third_party/stb/stb
                           ${CMAKE_CURRENT_SOURCE_DIR}/../pgs-bridge)
target_compile_definitions(gsinterp PRIVATE NOMINMAX _CRT_SECURE_NO_WARNINGS)

# pgsfeed: drives ps2x_pgs.dll with a recorded stream (bridge test without the game).
add_executable(pgsfeed pgsfeed.cpp)
target_include_directories(pgsfeed PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../parallel-gs/Granite/third_party/stb/stb
                           ${CMAKE_CURRENT_SOURCE_DIR}/../PS2Recomp/ps2xRuntime/include/runtime/gs)
target_compile_definitions(pgsfeed PRIVATE NOMINMAX _CRT_SECURE_NO_WARNINGS)
