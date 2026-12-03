// android/log.h stub for host tests.
#pragma once
#include <cstdio>
#include <cstdlib>
#define ANDROID_LOG_INFO 4
#define ANDROID_LOG_WARN 5
#define __android_log_print(prio, tag, ...) \
    do { if (getenv("AAUDIO_TEST_LOG")) { std::printf("[%s] ", tag); std::printf(__VA_ARGS__); std::printf("\n"); } } while (0)
