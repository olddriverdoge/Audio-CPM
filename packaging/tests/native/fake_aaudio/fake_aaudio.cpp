#include "aaudio/AAudio.h"

#include <algorithm>
#include <cstdlib>

struct AAudioStreamBuilder {
    int rate = 48000;
    int channels = 2;
    aaudio_format_t format = AAUDIO_FORMAT_PCM_I16;
    aaudio_sharing_mode_t sharing = AAUDIO_SHARING_MODE_EXCLUSIVE;
    int32_t capacity = 8000;
};

struct AAudioStream {
    int rate = 48000;
    int channels = 2;
    aaudio_format_t format = AAUDIO_FORMAT_PCM_I16;
    aaudio_sharing_mode_t sharing = AAUDIO_SHARING_MODE_EXCLUSIVE;
    int32_t capacity = 8000;
    aaudio_stream_state_t state = AAUDIO_STREAM_STATE_OPEN;

    int startDelay = 2;
    int pauseDelay = 2;
    int startCountdown = 0;
    int pauseCountdown = 0;

    bool pauseFromStartingSticks = false;
    bool pauseStuck = false;
    bool flushUnsupported = false;
    bool writeWouldBlock = false;

    int64_t framesWritten = 0;
    int64_t framesRead = 0;
};

AAudioStreamBuilder* fake_builder_new() { return new AAudioStreamBuilder(); }
void fake_builder_free(AAudioStreamBuilder* b) { delete b; }
void fake_builder_set_format(AAudioStreamBuilder* b, aaudio_format_t f) { b->format = f; }
void fake_builder_set_channel_count(AAudioStreamBuilder* b, int c) { b->channels = c; }
void fake_builder_set_sample_rate(AAudioStreamBuilder* b, int r) { b->rate = r; }
void fake_builder_set_sharing_mode(AAudioStreamBuilder* b, aaudio_sharing_mode_t m) { b->sharing = m; }

void fake_stream_set_start_delay(AAudioStream* s, int calls) { s->startDelay = calls; }
void fake_stream_set_pause_delay(AAudioStream* s, int calls) { s->pauseDelay = calls; }
void fake_stream_set_pause_from_starting_sticks(AAudioStream* s, bool stick) {
    s->pauseFromStartingSticks = stick;
}
void fake_stream_set_pause_stuck(AAudioStream* s, bool stuck) { s->pauseStuck = stuck; }
void fake_stream_set_flush_unsupported(AAudioStream* s, bool unsupported) {
    s->flushUnsupported = unsupported;
}
void fake_stream_set_write_would_block(AAudioStream* s, bool would_block) {
    s->writeWouldBlock = would_block;
}
void fake_stream_force_state(AAudioStream* s, aaudio_stream_state_t st) {
    s->state = st;
    s->pauseStuck = false;
    s->startCountdown = 0;
    s->pauseCountdown = 0;
}
int64_t fake_stream_frames_written(AAudioStream* s) { return s->framesWritten; }
int64_t fake_stream_frames_read(AAudioStream* s) { return s->framesRead; }
static AAudioStream* gLastStream = nullptr;
AAudioStream* fake_last_stream() { return gLastStream; }

extern "C" {

aaudio_result_t AAudio_createStreamBuilder(AAudioStreamBuilder** builder) {
    *builder = new AAudioStreamBuilder();
    return AAUDIO_OK;
}

aaudio_result_t AAudioStreamBuilder_setDirection(AAudioStreamBuilder*, aaudio_direction_t) {
    return AAUDIO_OK;
}
aaudio_result_t AAudioStreamBuilder_setSharingMode(AAudioStreamBuilder* b, aaudio_sharing_mode_t m) {
    b->sharing = m;
    return AAUDIO_OK;
}
aaudio_result_t AAudioStreamBuilder_setPerformanceMode(AAudioStreamBuilder*, aaudio_performance_mode_t) {
    return AAUDIO_OK;
}
aaudio_result_t AAudioStreamBuilder_setFormat(AAudioStreamBuilder* b, aaudio_format_t f) {
    b->format = f;
    return AAUDIO_OK;
}
aaudio_result_t AAudioStreamBuilder_setChannelCount(AAudioStreamBuilder* b, int32_t c) {
    b->channels = c;
    return AAUDIO_OK;
}
aaudio_result_t AAudioStreamBuilder_setSampleRate(AAudioStreamBuilder* b, int32_t r) {
    b->rate = r;
    return AAUDIO_OK;
}
aaudio_result_t AAudioStreamBuilder_setDeviceId(AAudioStreamBuilder*, int32_t) {
    return AAUDIO_OK;
}
aaudio_result_t AAudioStreamBuilder_setBufferCapacityInFrames(AAudioStreamBuilder* b, int32_t f) {
    if (f > 0) b->capacity = f;
    return AAUDIO_OK;
}
aaudio_result_t AAudioStreamBuilder_openStream(AAudioStreamBuilder* b, AAudioStream** out) {
    auto* s = new AAudioStream();
    s->rate = b->rate;
    s->channels = b->channels;
    s->format = b->format;
    s->sharing = b->sharing;
    s->capacity = b->capacity;
    s->state = AAUDIO_STREAM_STATE_OPEN;
    gLastStream = s;
    *out = s;
    return AAUDIO_OK;
}
aaudio_result_t AAudioStreamBuilder_delete(AAudioStreamBuilder* b) {
    delete b;
    return AAUDIO_OK;
}
aaudio_result_t AAudioStream_close(AAudioStream* s) {
    delete s;
    return AAUDIO_OK;
}

aaudio_result_t AAudioStream_requestStart(AAudioStream* s) {
    switch (s->state) {
        case AAUDIO_STREAM_STATE_OPEN:
        case AAUDIO_STREAM_STATE_PAUSED:
        case AAUDIO_STREAM_STATE_FLUSHED:
        case AAUDIO_STREAM_STATE_STOPPED:
            s->state = AAUDIO_STREAM_STATE_STARTING;
            s->startCountdown = s->startDelay;
            return AAUDIO_OK;
        case AAUDIO_STREAM_STATE_STARTING:
        case AAUDIO_STREAM_STATE_STARTED:
            return AAUDIO_OK;
        default:
            return AAUDIO_ERROR_INVALID_STATE;
    }
}

aaudio_result_t AAudioStream_requestPause(AAudioStream* s) {
    if (s->state == AAUDIO_STREAM_STATE_STARTING) {
        if (s->pauseFromStartingSticks) {
            s->state = AAUDIO_STREAM_STATE_PAUSING;
            s->pauseStuck = true;
            return AAUDIO_OK;
        }
        return AAUDIO_ERROR_INVALID_STATE;
    }
    if (s->state == AAUDIO_STREAM_STATE_STARTED) {
        s->state = AAUDIO_STREAM_STATE_PAUSING;
        s->pauseCountdown = s->pauseDelay;
        return AAUDIO_OK;
    }
    if (s->state == AAUDIO_STREAM_STATE_PAUSING || s->state == AAUDIO_STREAM_STATE_PAUSED) {
        return AAUDIO_OK;
    }
    return AAUDIO_ERROR_INVALID_STATE;
}

aaudio_result_t AAudioStream_requestFlush(AAudioStream* s) {
    if (s->flushUnsupported) return AAUDIO_ERROR_INVALID_STATE;
    if (s->state == AAUDIO_STREAM_STATE_PAUSING || s->state == AAUDIO_STREAM_STATE_PAUSED) {
        s->state = AAUDIO_STREAM_STATE_FLUSHING;
        return AAUDIO_OK;
    }
    return AAUDIO_ERROR_INVALID_STATE;
}

aaudio_result_t AAudioStream_requestStop(AAudioStream* s) {
    if (s->state == AAUDIO_STREAM_STATE_STARTED || s->state == AAUDIO_STREAM_STATE_STARTING) {
        s->state = AAUDIO_STREAM_STATE_STOPPING;
        return AAUDIO_OK;
    }
    if (s->state == AAUDIO_STREAM_STATE_STOPPED) return AAUDIO_OK;
    return AAUDIO_ERROR_INVALID_STATE;
}

aaudio_stream_state_t AAudioStream_getState(AAudioStream* s) {
    switch (s->state) {
        case AAUDIO_STREAM_STATE_STARTING:
            if (s->startCountdown > 0) {
                --s->startCountdown;
            } else {
                s->state = AAUDIO_STREAM_STATE_STARTED;
            }
            break;
        case AAUDIO_STREAM_STATE_PAUSING:
            if (s->pauseStuck) break;
            if (s->pauseCountdown > 0) {
                --s->pauseCountdown;
            } else {
                s->state = AAUDIO_STREAM_STATE_PAUSED;
            }
            break;
        case AAUDIO_STREAM_STATE_FLUSHING:
            s->state = AAUDIO_STREAM_STATE_FLUSHED;
            break;
        case AAUDIO_STREAM_STATE_STOPPING:
            s->state = AAUDIO_STREAM_STATE_STOPPED;
            break;
        default:
            break;
    }
    return s->state;
}

aaudio_result_t AAudioStream_write(AAudioStream* s, const void*, int32_t frames, int64_t) {
    if (s->state != AAUDIO_STREAM_STATE_STARTED) return 0;
    if (frames <= 0) return 0;
    if (s->writeWouldBlock) return AAUDIO_ERROR_WOULD_BLOCK;
    int64_t pending = s->framesWritten - s->framesRead;
    int64_t room = s->capacity - pending;
    if (room <= 0) return 0;
    int32_t n = static_cast<int32_t>(std::min<int64_t>(frames, room));
    s->framesWritten += n;
    // 模拟硬件立即消费；如需测试 pending，可后续加开关。
    s->framesRead += n;
    return n;
}

int32_t AAudioStream_getSampleRate(AAudioStream* s) { return s->rate; }
int32_t AAudioStream_getChannelCount(AAudioStream* s) { return s->channels; }
aaudio_format_t AAudioStream_getFormat(AAudioStream* s) { return s->format; }
aaudio_sharing_mode_t AAudioStream_getSharingMode(AAudioStream* s) { return s->sharing; }
int64_t AAudioStream_getFramesRead(AAudioStream* s) { return s->framesRead; }
int64_t AAudioStream_getFramesWritten(AAudioStream* s) { return s->framesWritten; }
int32_t AAudioStream_getBufferCapacityInFrames(AAudioStream* s) { return s->capacity; }
aaudio_result_t AAudioStream_setBufferSizeInFrames(AAudioStream* s, int32_t frames) {
    if (frames > 0) s->capacity = frames;
    return AAUDIO_OK;
}
int32_t AAudioStream_getXRunCount(AAudioStream*) { return 0; }

}  // extern "C"
