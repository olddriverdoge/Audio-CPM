// Fake AAudio API for host-side state-machine tests.
#pragma once
#include <cstdint>

typedef int32_t aaudio_result_t;

typedef enum {
    AAUDIO_OK = 0,
    AAUDIO_ERROR_DISCONNECTED = -899,
    AAUDIO_ERROR_INVALID_STATE = -895,
    AAUDIO_ERROR_UNIMPLEMENTED = -896,
    AAUDIO_ERROR_WOULD_BLOCK = -898,
} aaudio_error_t;

typedef enum {
    AAUDIO_DIRECTION_OUTPUT = 0,
    AAUDIO_DIRECTION_INPUT = 1,
} aaudio_direction_t;

typedef enum {
    AAUDIO_SHARING_MODE_EXCLUSIVE = 0,
    AAUDIO_SHARING_MODE_SHARED = 1,
} aaudio_sharing_mode_t;

typedef enum {
    AAUDIO_PERFORMANCE_MODE_NONE = 10,
    AAUDIO_PERFORMANCE_MODE_POWER_SAVING = 11,
    AAUDIO_PERFORMANCE_MODE_LOW_LATENCY = 12,
} aaudio_performance_mode_t;

typedef enum {
    AAUDIO_FORMAT_UNSPECIFIED = 0,
    AAUDIO_FORMAT_PCM_I16 = 1,
    AAUDIO_FORMAT_PCM_FLOAT = 2,
} aaudio_format_t;

typedef enum {
    AAUDIO_STREAM_STATE_UNINITIALIZED = 0,
    AAUDIO_STREAM_STATE_UNKNOWN = 1,
    AAUDIO_STREAM_STATE_OPEN = 2,
    AAUDIO_STREAM_STATE_STARTING = 3,
    AAUDIO_STREAM_STATE_STARTED = 4,
    AAUDIO_STREAM_STATE_PAUSING = 5,
    AAUDIO_STREAM_STATE_PAUSED = 6,
    AAUDIO_STREAM_STATE_FLUSHING = 7,
    AAUDIO_STREAM_STATE_FLUSHED = 8,
    AAUDIO_STREAM_STATE_STOPPING = 9,
    AAUDIO_STREAM_STATE_STOPPED = 10,
    AAUDIO_STREAM_STATE_CLOSING = 11,
    AAUDIO_STREAM_STATE_CLOSED = 12,
    AAUDIO_STREAM_STATE_DISCONNECTED = 13,
} aaudio_stream_state_t;

struct AAudioStream;
struct AAudioStreamBuilder;

AAudioStreamBuilder* fake_builder_new();
void fake_builder_free(AAudioStreamBuilder* b);
void fake_builder_set_format(AAudioStreamBuilder* b, aaudio_format_t f);
void fake_builder_set_channel_count(AAudioStreamBuilder* b, int c);
void fake_builder_set_sample_rate(AAudioStreamBuilder* b, int r);
void fake_builder_set_sharing_mode(AAudioStreamBuilder* b, aaudio_sharing_mode_t m);

// Test knobs.
void fake_stream_set_start_delay(AAudioStream* s, int get_state_calls);
void fake_stream_set_pause_delay(AAudioStream* s, int get_state_calls);
void fake_stream_set_pause_from_starting_sticks(AAudioStream* s, bool stick);
void fake_stream_set_pause_stuck(AAudioStream* s, bool stuck);
void fake_stream_set_flush_unsupported(AAudioStream* s, bool unsupported);
void fake_stream_set_write_would_block(AAudioStream* s, bool would_block);
void fake_stream_force_state(AAudioStream* s, aaudio_stream_state_t st);
int64_t fake_stream_frames_written(AAudioStream* s);
int64_t fake_stream_frames_read(AAudioStream* s);
AAudioStream* fake_last_stream();

extern "C" {
aaudio_result_t AAudio_createStreamBuilder(AAudioStreamBuilder** builder);
aaudio_result_t AAudioStreamBuilder_setDirection(AAudioStreamBuilder*, aaudio_direction_t);
aaudio_result_t AAudioStreamBuilder_setSharingMode(AAudioStreamBuilder*, aaudio_sharing_mode_t);
aaudio_result_t AAudioStreamBuilder_setPerformanceMode(AAudioStreamBuilder*, aaudio_performance_mode_t);
aaudio_result_t AAudioStreamBuilder_setFormat(AAudioStreamBuilder*, aaudio_format_t);
aaudio_result_t AAudioStreamBuilder_setChannelCount(AAudioStreamBuilder*, int32_t);
aaudio_result_t AAudioStreamBuilder_setSampleRate(AAudioStreamBuilder*, int32_t);
aaudio_result_t AAudioStreamBuilder_setDeviceId(AAudioStreamBuilder*, int32_t);
aaudio_result_t AAudioStreamBuilder_setBufferCapacityInFrames(AAudioStreamBuilder*, int32_t);
aaudio_result_t AAudioStreamBuilder_openStream(AAudioStreamBuilder*, AAudioStream**);
aaudio_result_t AAudioStreamBuilder_delete(AAudioStreamBuilder*);
aaudio_result_t AAudioStream_close(AAudioStream*);
aaudio_result_t AAudioStream_requestStart(AAudioStream*);
aaudio_result_t AAudioStream_requestStop(AAudioStream*);
aaudio_result_t AAudioStream_requestPause(AAudioStream*);
aaudio_result_t AAudioStream_requestFlush(AAudioStream*);
aaudio_stream_state_t AAudioStream_getState(AAudioStream*);
aaudio_result_t AAudioStream_write(AAudioStream*, const void*, int32_t, int64_t);
int32_t AAudioStream_getSampleRate(AAudioStream*);
int32_t AAudioStream_getChannelCount(AAudioStream*);
aaudio_format_t AAudioStream_getFormat(AAudioStream*);
aaudio_sharing_mode_t AAudioStream_getSharingMode(AAudioStream*);
int64_t AAudioStream_getFramesRead(AAudioStream*);
int64_t AAudioStream_getFramesWritten(AAudioStream*);
int32_t AAudioStream_getBufferCapacityInFrames(AAudioStream*);
aaudio_result_t AAudioStream_setBufferSizeInFrames(AAudioStream*, int32_t);
int32_t AAudioStream_getXRunCount(AAudioStream*);
}
