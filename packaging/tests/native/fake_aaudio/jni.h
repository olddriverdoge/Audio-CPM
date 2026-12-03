// Minimal JNI stub for host-side tests of aaudio_sink.cpp. Not Android ABI.
#pragma once
#include <cstdint>
#include <cstddef>

typedef int32_t jint;
typedef int64_t jlong;
typedef unsigned char jboolean;
typedef float jfloat;
typedef void* jstring;
typedef void* jobject;
typedef void* jclass;

#define JNIEXPORT
#define JNICALL
#define JNI_TRUE 1
#define JNI_FALSE 0

struct FakeDirectBuffer {
    void* data;
    jlong capacity;
};

struct _JNIEnv {
    void* GetDirectBufferAddress(jobject b) {
        return reinterpret_cast<FakeDirectBuffer*>(b)->data;
    }
    jlong GetDirectBufferCapacity(jobject b) {
        return reinterpret_cast<FakeDirectBuffer*>(b)->capacity;
    }
    jstring NewStringUTF(const char*) { return nullptr; }
};
typedef _JNIEnv JNIEnv;
