// SPDX-License-Identifier: MIT
// Lets the Android runtime compile on the PC, for tests/smoke.cc.
#pragma once
#include <stdio.h>
enum { ANDROID_LOG_INFO = 4, ANDROID_LOG_ERROR = 6 };
#define __android_log_print(prio, tag, ...) (fprintf(stderr, tag ": "), fprintf(stderr, __VA_ARGS__), fputc('\n', stderr))
