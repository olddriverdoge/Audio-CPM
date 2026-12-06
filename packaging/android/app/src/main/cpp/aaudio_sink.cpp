#include <jni.h>
#include <aaudio/AAudio.h>
#include <android/log.h>
#include <atomic>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <unistd.h>
#include <time.h>
#include <cmath>
#include <algorithm>
#include <mutex>
#include <string>
#include <vector>

#define LOG_TAG "Audio-CPM/AAudioNative"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__)
#define LOGW(...) __android_log_print(ANDROID_LOG_WARN, LOG_TAG, __VA_ARGS__)

/*
 * 输出架构：AAudio 数据回调 + 生产者/消费者无锁环形缓冲。
 *
 * 0.5.26~0.5.39 用「Media3 线程里阻塞 AAudioStream_write」自己推送，和 Media3
 * 的 pause/flush 语义冲突：ExoPlayer 在起播/seek 时会 play()→stop()→pause()→
 * flush()，之后继续灌 buffer 但不再调 play()，旧的 paused 分支把这些 buffer
 * 当 preroll 全部丢掉（handleBuffer 却返回 true），于是「响几声就没声了」；
 * 同时阻塞写遇到 requestPause/requestFlush 会互等，整个 sink 连同 API 一起卡死。
 *
 * 现在的做法：
 *   - handleBuffer 只把 PCM 追加进环形缓冲（永不阻塞、永不丢弃、满了返回 0 让上层重试）
 *   - AAudio 回调线程负责从环形缓冲取数据填硬件缓冲，暂停时自然停止取数
 *   - 所有 JNI 侧调用都不再触碰 AAudio 的阻塞写接口
 */
struct Sink {
    AAudioStream *stream = nullptr;
    int sampleRate = 0;
    int channels = 0;
    int format = 0;
    int bytesPerFrame = 2;
    int64_t baseFrames = 0;
    bool playing = false;
    bool paused = false;
    bool useCallback = false;
    int sharingMode = 0;
    float volume = 1.0f;

    // 环形缓冲：容量为 2 的幂，按字节计。单生产者（Media3 线程）/单消费者（回调线程）
    std::vector<uint8_t> ring;
    size_t ringMask = 0;
    std::atomic<size_t> ringWrite{0};
    std::atomic<size_t> ringRead{0};

    // 回调不再被调用的看门狗（只在 nativeWrite 里更新）
    int64_t wdLastFramesRead = -1;
    int64_t wdLastProgressNs = 0;
    int recoveries = 0;
};

static std::mutex gLock;
static std::string gLastError;

static void setError(const std::string &s) {
    std::lock_guard<std::mutex> lk(gLock);
    gLastError = s;
}

static int bytesForFormat(int fmt) {
    if (fmt == AAUDIO_FORMAT_PCM_I16) return 2;
    if (fmt == AAUDIO_FORMAT_PCM_FLOAT) return 4;
    return 0;
}

static int64_t nowNs() {
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<int64_t>(ts.tv_sec) * 1000000000LL + ts.tv_nsec;
}

static Sink *sinkOf(jlong handle) {
    return reinterpret_cast<Sink *>(static_cast<intptr_t>(handle));
}

// NDK 只暴露 AAUDIO_STREAM_STATE_* 这些枚举值，没有可用的枚举类型名，
// 统一按 int 比较，避免不同 NDK 版本的类型名/缺失状态导致编译失败。
static int streamState(AAudioStream *stream) {
    return stream ? static_cast<int>(AAudioStream_getState(stream)) : -1;
}

static bool waitForState(AAudioStream *stream, int want, int timeoutMs) {
    if (!stream) return false;
    int loops = timeoutMs / 2;
    for (int i = 0; i < loops; i++) {
        if (streamState(stream) == want) return true;
        usleep(2000);
    }
    return streamState(stream) == want;
}

// 把流从任意状态拉回 STARTED。requestStart 只在 FLUSHED/PAUSED/OPEN/STOPPED
// 这类静止态才保证成功；对 FLUSHING/PAUSING 立即 start 会返回 INVALID_STATE。
static bool startStreamLocked(Sink *s) {
    if (!s || !s->stream) return false;
    s->paused = false;
    for (int attempt = 0; attempt < 10; attempt++) {
        int st = streamState(s->stream);
        if (st == static_cast<int>(AAUDIO_STREAM_STATE_STARTED) ||
            st == static_cast<int>(AAUDIO_STREAM_STATE_STARTING)) {
            s->playing = true;
            return true;
        }
        if (st == static_cast<int>(AAUDIO_STREAM_STATE_FLUSHING) ||
            st == static_cast<int>(AAUDIO_STREAM_STATE_PAUSING) ||
            st == static_cast<int>(AAUDIO_STREAM_STATE_STOPPING)) {
            usleep(3000);
            continue;
        }
        auto r = AAudioStream_requestStart(s->stream);
        if (r == AAUDIO_OK) {
            s->playing = true;
            return true;
        }
        setError("AAudio start failed: " + std::to_string(r));
        usleep(5000);
    }
    return false;
}

// ---- 环形缓冲：生产者（Media3 线程）与消费者（AAudio 回调线程）----

static size_t ringCapacityFrames(int sampleRate) {
    // 约 300ms。够吸收解码抖动，又不会让 seek 后的延迟太大。
    size_t frames = static_cast<size_t>(sampleRate > 0 ? sampleRate : 48000) * 3 / 10;
    if (frames < 1024) frames = 1024;
    return frames;
}

static size_t roundUpPow2(size_t v) {
    size_t p = 1;
    while (p < v) p <<= 1;
    return p;
}

static size_t ringPush(Sink *s, const uint8_t *src, size_t bytes) {
    if (!s || bytes == 0) return 0;
    size_t cap = s->ringMask + 1;              // mask 是 cap-1
    size_t w = s->ringWrite.load(std::memory_order_relaxed);
    size_t r = s->ringRead.load(std::memory_order_acquire);
    size_t used = w - r;
    if (used >= cap) return 0;
    size_t space = cap - used;
    size_t take = bytes < space ? bytes : space;
    // 单帧对齐，避免半个采样帧进入缓冲
    if (s->bytesPerFrame > 0) take -= take % static_cast<size_t>(s->bytesPerFrame);
    if (take == 0) return 0;
    size_t pos = w & s->ringMask;
    size_t head = cap - pos;
    if (take <= head) {
        std::memcpy(s->ring.data() + pos, src, take);
    } else {
        std::memcpy(s->ring.data() + pos, src, head);
        std::memcpy(s->ring.data(), src + head, take - head);
    }
    s->ringWrite.store(w + take, std::memory_order_release);
    return take;
}

// NDK 的 C 头里回调原型是 AAudioStream_dataCallback，
// 返回值类型是 aaudio_data_callback_result_t（= int32_t）。
static aaudio_data_callback_result_t onAudioData(AAudioStream *, void *userData,
                                                void *audioData, int32_t numFrames) {
    Sink *s = static_cast<Sink *>(userData);
    if (!s || !audioData) return AAUDIO_CALLBACK_RESULT_CONTINUE;
    size_t need = static_cast<size_t>(numFrames) * static_cast<size_t>(s->bytesPerFrame);
    size_t cap = s->ringMask + 1;
    size_t w = s->ringWrite.load(std::memory_order_acquire);
    size_t r = s->ringRead.load(std::memory_order_relaxed);
    size_t avail = w - r;
    size_t take = avail < need ? avail : need;
    // 单帧对齐
    if (s->bytesPerFrame > 0) take -= take % static_cast<size_t>(s->bytesPerFrame);
    uint8_t *dst = static_cast<uint8_t *>(audioData);
    if (take > 0) {
        size_t pos = r & s->ringMask;
        size_t head = cap - pos;
        if (take <= head) {
            std::memcpy(dst, s->ring.data() + pos, take);
        } else {
            std::memcpy(dst, s->ring.data() + pos, head);
            std::memcpy(dst + head, s->ring.data(), take - head);
        }
        s->ringRead.store(r + take, std::memory_order_release);
    }
    // 音量在回调里做，Media3 的 setVolume 只改这一个 float
    float vol = s->volume;
    if (std::fabs(vol - 1.0f) > 0.001f && take > 0) {
        if (s->format == AAUDIO_FORMAT_PCM_I16) {
            int16_t *p = reinterpret_cast<int16_t *>(dst);
            int n = static_cast<int>(take / 2);
            for (int i = 0; i < n; i++) p[i] = static_cast<int16_t>(p[i] * vol);
        } else if (s->format == AAUDIO_FORMAT_PCM_FLOAT) {
            float *p = reinterpret_cast<float *>(dst);
            int n = static_cast<int>(take / 4);
            for (int i = 0; i < n; i++) p[i] *= vol;
        }
    }
    // 不够的部分补静音，避免残留上一轮数据
    if (take < need) std::memset(dst + take, 0, need - take);
    return AAUDIO_CALLBACK_RESULT_CONTINUE;
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeOpen(
        JNIEnv *, jclass, jint sampleRate, jint channels, jint format, jint deviceId, jint bufferFrames) {
    if (sampleRate <= 0 || channels <= 0 || bytesForFormat(format) == 0) {
        setError("invalid format");
        return 0;
    }

    // 先建 Sink，回调里要拿到它
    Sink *sink = new Sink();
    sink->sampleRate = sampleRate;
    sink->channels = channels;
    sink->format = format;
    sink->bytesPerFrame = bytesForFormat(format) * channels;
    sink->baseFrames = 0;
    sink->playing = false;
    sink->paused = false;
    sink->volume = 1.0f;
    size_t capBytes = roundUpPow2(ringCapacityFrames(sampleRate) * static_cast<size_t>(sink->bytesPerFrame));
    sink->ring.assign(capBytes, 0);
    sink->ringMask = capBytes - 1;

    auto makeBuilder = [&](int sharing, bool withCallback) -> AAudioStreamBuilder * {
        AAudioStreamBuilder *b = nullptr;
        auto r = AAudio_createStreamBuilder(&b);
        if (r != AAUDIO_OK || b == nullptr) return nullptr;
        AAudioStreamBuilder_setDirection(b, AAUDIO_DIRECTION_OUTPUT);
        AAudioStreamBuilder_setSharingMode(b, static_cast<decltype(AAUDIO_SHARING_MODE_EXCLUSIVE)>(sharing));
        AAudioStreamBuilder_setPerformanceMode(b, AAUDIO_PERFORMANCE_MODE_LOW_LATENCY);
        AAudioStreamBuilder_setFormat(b, static_cast<decltype(AAUDIO_FORMAT_PCM_I16)>(format));
        AAudioStreamBuilder_setChannelCount(b, channels);
        AAudioStreamBuilder_setSampleRate(b, sampleRate);
        if (deviceId > 0) AAudioStreamBuilder_setDeviceId(b, deviceId);
        if (withCallback) {
            AAudioStreamBuilder_setDataCallback(
                    b, reinterpret_cast<AAudioStream_dataCallback>(onAudioData), sink);
        }
        int target = bufferFrames > 0 ? bufferFrames : (sampleRate / 12); // ~80ms
        AAudioStreamBuilder_setBufferCapacityInFrames(b, target * 2);
        return b;
    };

    auto openWith = [&](int sharing, bool withCallback) -> bool {
        AAudioStreamBuilder *b = makeBuilder(sharing, withCallback);
        if (!b) return false;
        AAudioStream *stream = nullptr;
        auto r = AAudioStreamBuilder_openStream(b, &stream);
        AAudioStreamBuilder_delete(b);
        if (r != AAUDIO_OK || stream == nullptr) return false;
        int actualRate = AAudioStream_getSampleRate(stream);
        int actualCh = AAudioStream_getChannelCount(stream);
        int actualFmt = static_cast<int>(AAudioStream_getFormat(stream));
        if (actualRate != sampleRate || actualCh != channels || actualFmt != format) {
            setError("AAudio actual mismatch: " + std::to_string(actualRate) + "/" +
                     std::to_string(actualCh) + "/" + std::to_string(actualFmt) +
                     " need " + std::to_string(sampleRate) + "/" +
                     std::to_string(channels) + "/" + std::to_string(format));
            AAudioStream_close(stream);
            return false;
        }
        int target = bufferFrames > 0 ? bufferFrames : (sampleRate / 12);
        AAudioStream_setBufferSizeInFrames(stream, target);
        sink->stream = stream;
        sink->useCallback = withCallback;
        sink->sharingMode = sharing;
        return true;
    };

    // 回调模式优先（独占 + 回调），失败退到独占阻塞写，再退到共享阻塞写。
    bool opened = openWith(AAUDIO_SHARING_MODE_EXCLUSIVE, true);
    if (!opened) {
        LOGW("callback open failed, retry blocking exclusive: %s", gLastError.c_str());
        opened = openWith(AAUDIO_SHARING_MODE_EXCLUSIVE, false);
    }
    if (!opened) {
        LOGW("exclusive unavailable, retry shared blocking: %s", gLastError.c_str());
        opened = openWith(AAUDIO_SHARING_MODE_SHARED, false);
    }
    if (!opened || sink->stream == nullptr) {
        if (gLastError.empty()) setError("AAudio open failed");
        delete sink;
        return 0;
    }

    setError("");
    LOGI("open %d Hz %d ch format %d sharing %d callback %d",
         sampleRate, channels, format, sink->sharingMode, sink->useCallback ? 1 : 0);
    return static_cast<jlong>(reinterpret_cast<intptr_t>(sink));
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    if (!startStreamLocked(s)) {
        s->playing = false;
        LOGW("start failed state=%d err=%s", streamState(s->stream), gLastError.c_str());
    }
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePause(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    // 只改意图，不丢缓冲：暂停期间 handleBuffer 仍可预存一段，恢复时立刻有声。
    s->paused = true;
    s->playing = false;
    AAudioStream_requestPause(s->stream);
    waitForState(s->stream, static_cast<int>(AAUDIO_STREAM_STATE_PAUSED), 120);
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFlush(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    bool wasPlaying = s->playing;
    s->playing = false;
    // 丢弃还没播出去的 PCM：seek 后这些是旧位置的数据
    s->ringRead.store(s->ringWrite.load(std::memory_order_acquire),
                      std::memory_order_release);
    s->ringRead.store(s->ringWrite.load(std::memory_order_acquire),
                      std::memory_order_release);
    if (s->useCallback) {
        // 回调流不支持 requestFlush：flush 后流会停在 FLUSHED，回调再也不来。
        // 用 stop→start 清空 AAudio 内部缓冲，语义等价且可靠。
        AAudioStream_requestStop(s->stream);
        waitForState(s->stream, static_cast<int>(AAUDIO_STREAM_STATE_STOPPED), 300);
        s->baseFrames = AAudioStream_getFramesRead(s->stream);
        s->wdLastFramesRead = -1;
        s->wdLastProgressNs = 0;
        if (wasPlaying) {
            if (!startStreamLocked(s)) {
                s->playing = false;
                LOGW("callback flush restart failed state=%d", streamState(s->stream));
            }
        }
        return;
    }
    AAudioStream_requestPause(s->stream);
    waitForState(s->stream, static_cast<int>(AAUDIO_STREAM_STATE_PAUSED), 120);
    int64_t readBeforeFlush = AAudioStream_getFramesRead(s->stream);
    s->baseFrames = readBeforeFlush;
    AAudioStream_requestFlush(s->stream);
    waitForState(s->stream, static_cast<int>(AAUDIO_STREAM_STATE_FLUSHED), 200);
    int64_t readAfterFlush = AAudioStream_getFramesRead(s->stream);
    if (readAfterFlush < readBeforeFlush) s->baseFrames = 0; // 计数器被 ROM 归零
    if (wasPlaying) {
        if (!startStreamLocked(s)) {
            s->playing = false;
            LOGW("flush restart failed state=%d", streamState(s->stream));
        }
    }
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePendingFrames(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || !s->stream) return 0;
    size_t w = s->ringWrite.load(std::memory_order_acquire);
    size_t r = s->ringRead.load(std::memory_order_relaxed);
    int64_t ringFrames = static_cast<int64_t>(w - r) / (s->bytesPerFrame > 0 ? s->bytesPerFrame : 1);
    int64_t written = AAudioStream_getFramesWritten(s->stream);
    int64_t read = AAudioStream_getFramesRead(s->stream);
    int64_t pending = ringFrames + (written - read);
    if (pending < 0) pending = 0;
    if (pending > INT32_MAX) pending = INT32_MAX;
    return static_cast<jint>(pending);
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeXRunCount(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || !s->stream) return -1;
    return static_cast<jint>(AAudioStream_getXRunCount(s->stream));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetSharingMode(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return (s && s->sharingMode == AAUDIO_SHARING_MODE_EXCLUSIVE) ? 1 : 0;
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    AAudioStream_requestStop(s->stream);
    AAudioStream_close(s->stream);
    delete s;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeWrite(
        JNIEnv *env, jclass, jlong handle, jobject buffer, jint bytes) {
    Sink *s = sinkOf(handle);
    if (!s || !buffer || bytes <= 0) return -100;
    uint8_t *src = static_cast<uint8_t *>(env->GetDirectBufferAddress(buffer));
    jlong capacity = env->GetDirectBufferCapacity(buffer);
    if (!src || capacity < bytes) return -101; // 只接受 direct buffer

    if (s->useCallback) {
        // 只入队，不碰 AAudio；队列满就返回 0，让 Media3 下一轮重试。
        // 暂停时也照常入队（相当于 preroll 缓冲），恢复播放立刻有声。
        size_t pushed = ringPush(s, src, static_cast<size_t>(bytes));
        int64_t now = nowNs();
        int64_t framesRead = AAudioStream_getFramesRead(s->stream);
        if (framesRead != s->wdLastFramesRead) {
            s->wdLastFramesRead = framesRead;
            s->wdLastProgressNs = now;
        } else if (s->wdLastProgressNs == 0) {
            s->wdLastProgressNs = now;
        } else if (s->playing && !s->paused && (now - s->wdLastProgressNs) > 600000000LL) {
            // 状态是 STARTED 但 framesRead 长时间不动 = 回调线程已停（flush 后遗留
            // 的 FLUSHED 内部状态），stop→start 把它拉回来。
            LOGW("watchdog: no audio progress for 600ms, restarting stream");
            AAudioStream_requestStop(s->stream);
            waitForState(s->stream, static_cast<int>(AAUDIO_STREAM_STATE_STOPPED), 300);
            s->baseFrames = AAudioStream_getFramesRead(s->stream);
            s->recoveries++;
            s->wdLastProgressNs = now;
            s->wdLastFramesRead = s->baseFrames;
            startStreamLocked(s);
        }
        if (pushed == 0) usleep(1000); // 队列满时退让 1ms，避免 Media3 空转
        return static_cast<jint>(pushed);
    }

    // 兼容路径：没有拿到回调时退回阻塞写（老 ROM 的保险丝）
    if (s->paused) return bytes;
    if (!s->playing && !startStreamLocked(s)) return 0;
    int frames = bytes / s->bytesPerFrame;
    if (frames <= 0) return 0;
    int64_t n = AAudioStream_write(s->stream, src, frames, 100000000LL);
    if (n < 0) {
        setError("AAudio write failed: " + std::to_string(n));
        if (startStreamLocked(s)) {
            n = AAudioStream_write(s->stream, src, frames, 100000000LL);
        }
    }
    if (n < 0) return static_cast<jint>(n);
    return static_cast<jint>(n * s->bytesPerFrame);
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePositionUs(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || !s->stream) return -1;
    // framesRead 是硬件已经消费的量，进度条应与实际声音同步。
    int64_t frames = AAudioStream_getFramesRead(s->stream);
    int64_t rel = frames - s->baseFrames;
    if (rel < 0) {
        // 部分 ROM 在 flush 后会把 framesRead 计数器归零，重新锚定。
        s->baseFrames = frames;
        rel = 0;
    }
    return static_cast<jlong>(rel * 1000000LL / s->sampleRate);
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeSetVolume(
        JNIEnv *, jclass, jlong handle, jfloat volume) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    s->volume = std::max(0.0f, std::min(1.0f, static_cast<float>(volume)));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetSampleRate(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle); return s ? s->sampleRate : 0;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetChannels(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle); return s ? s->channels : 0;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetFormat(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle); return s ? s->format : 0;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeState(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || !s->stream) return -1;
    return static_cast<jint>(streamState(s->stream));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFramesRead(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || !s->stream) return -1;
    return static_cast<jint>(AAudioStream_getFramesRead(s->stream));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFramesWritten(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || !s->stream) return -1;
    return static_cast<jint>(AAudioStream_getFramesWritten(s->stream));
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeIsPaused(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return (s && s->paused) ? JNI_TRUE : JNI_FALSE;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeRingFrames(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return -1;
    size_t w = s->ringWrite.load(std::memory_order_acquire);
    size_t r = s->ringRead.load(std::memory_order_relaxed);
    return static_cast<jint>((w - r) / static_cast<size_t>(s->bytesPerFrame));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeRecoveries(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return s ? static_cast<jint>(s->recoveries) : -1;
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeUsesCallback(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return (s && s->useCallback) ? JNI_TRUE : JNI_FALSE;
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeLastError(JNIEnv *env, jclass) {
    std::lock_guard<std::mutex> lk(gLock);
    return env->NewStringUTF(gLastError.c_str());
}
