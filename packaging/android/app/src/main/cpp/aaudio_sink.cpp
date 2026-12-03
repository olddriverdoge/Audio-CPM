#include <jni.h>
#include <aaudio/AAudio.h>
#include <android/log.h>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <unistd.h>
#include <cmath>
#include <algorithm>
#include <chrono>
#include <mutex>
#include <string>
#include <vector>

#define LOG_TAG "Audio-CPM/AAudioNative"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__)
#define LOGW(...) __android_log_print(ANDROID_LOG_WARN, LOG_TAG, __VA_ARGS__)

struct Sink {
    AAudioStream *stream = nullptr;
    int sampleRate = 0;
    int channels = 0;
    int format = 0;
    int bytesPerFrame = 2;
    int64_t baseFrames = 0;
    int64_t baseWritten = 0;
    int64_t baseRead = 0;
    // 播放意图：play() 置真，pause() 置假。flush 不改变它。
    // 数据是否真的在流动只看 AAudioStream_getState() == STARTED。
    bool playRequested = false;
    int sharingMode = 0;
    float volume = 1.0f;
    std::vector<uint8_t> scaledBuffer;
};

static std::mutex gLock;
static std::string gLastError;

static int64_t nowMs() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
}

static void setError(const std::string &s) {
    std::lock_guard<std::mutex> lk(gLock);
    gLastError = s;
}

static int bytesForFormat(int fmt) {
    if (fmt == AAUDIO_FORMAT_PCM_I16) return 2;
    if (fmt == AAUDIO_FORMAT_PCM_FLOAT) return 4;
    // AAUDIO_FORMAT_PCM_I24_PACKED / I32 从 API 31 才有；用数值避免低 NDK 头文件缺枚举。
    if (fmt == 3) return 3;
    if (fmt == 4) return 4;
    return 0;
}

static Sink *sinkOf(jlong handle) {
    return reinterpret_cast<Sink *>(static_cast<intptr_t>(handle));
}

static bool isTransientState(aaudio_stream_state_t st) {
    return st == AAUDIO_STREAM_STATE_STARTING
           || st == AAUDIO_STREAM_STATE_PAUSING
           || st == AAUDIO_STREAM_STATE_FLUSHING
           || st == AAUDIO_STREAM_STATE_STOPPING
           || st == AAUDIO_STREAM_STATE_CLOSING;
}

static bool canStartFrom(aaudio_stream_state_t st) {
    return st == AAUDIO_STREAM_STATE_OPEN
           || st == AAUDIO_STREAM_STATE_PAUSED
           || st == AAUDIO_STREAM_STATE_FLUSHED
           || st == AAUDIO_STREAM_STATE_STOPPED;
}

/** 等过渡状态结束；返回最终状态。最多 timeoutMs。 */
static aaudio_stream_state_t waitStable(Sink *s, int timeoutMs) {
    aaudio_stream_state_t st = AAudioStream_getState(s->stream);
    int loops = timeoutMs / 2;
    for (int i = 0; i < loops && isTransientState(st); i++) {
        usleep(2000);
        st = AAudioStream_getState(s->stream);
    }
    return st;
}

static aaudio_stream_state_t waitForState(Sink *s, aaudio_stream_state_t target, int timeoutMs) {
    int loops = timeoutMs / 2;
    for (int i = 0; i < loops; i++) {
        auto st = AAudioStream_getState(s->stream);
        if (st == target) return st;
        usleep(2000);
    }
    return AAudioStream_getState(s->stream);
}

static aaudio_stream_state_t waitForState2(
        Sink *s, aaudio_stream_state_t a, aaudio_stream_state_t b, int timeoutMs) {
    int loops = timeoutMs / 2;
    for (int i = 0; i < loops; i++) {
        auto st = AAudioStream_getState(s->stream);
        if (st == a || st == b) return st;
        usleep(2000);
    }
    return AAudioStream_getState(s->stream);
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeOpen(
        JNIEnv *, jclass, jint sampleRate, jint channels, jint format, jint deviceId, jint bufferFrames) {
    if (sampleRate <= 0 || channels <= 0 || bytesForFormat(format) == 0) {
        setError("invalid format");
        return 0;
    }

    auto makeBuilder = [&](int sharing) -> AAudioStreamBuilder * {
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
        // EXCLUSIVE 的默认缓冲很小，解码线程稍微晚一点就会 underrun（听起来一卡一卡）。
        // 保留约 80ms 的硬件缓冲，兼顾低延迟和连续输出。
        int target = bufferFrames > 0 ? bufferFrames : (sampleRate / 12); // ~80ms
        AAudioStreamBuilder_setBufferCapacityInFrames(b, target * 2);
        return b;
    };

    AAudioStream *stream = nullptr;
    int usedSharing = AAUDIO_SHARING_MODE_EXCLUSIVE;
    auto openWith = [&](int sharing) -> bool {
        AAudioStreamBuilder *b = makeBuilder(sharing);
        if (!b) return false;
        auto r = AAudioStreamBuilder_openStream(b, &stream);
        AAudioStreamBuilder_delete(b);
        if (r != AAUDIO_OK || stream == nullptr) return false;
        int actualRate = AAudioStream_getSampleRate(stream);
        int actualCh = AAudioStream_getChannelCount(stream);
        auto actualFmtValue = AAudioStream_getFormat(stream);
        int actualFmt = static_cast<int>(actualFmtValue);
        if (actualRate != sampleRate || actualCh != channels || actualFmt != format) {
            setError("AAudio actual mismatch: " + std::to_string(actualRate) + "/" +
                     std::to_string(actualCh) + "/" + std::to_string(actualFmt) +
                     " need " + std::to_string(sampleRate) + "/" +
                     std::to_string(channels) + "/" + std::to_string(format));
            AAudioStream_close(stream);
            stream = nullptr;
            return false;
        }
        // 部分 ROM 的 builder 只设置 capacity，不会自动把 size 提到目标值；
        // 显式设置一次，避免实际可写空间仍然只有几毫秒。
        int target = bufferFrames > 0 ? bufferFrames : (sampleRate / 12); // ~80ms
        AAudioStream_setBufferSizeInFrames(stream, target);
        usedSharing = sharing;
        return true;
    };

    // 很多设备/ROM 不支持 EXCLUSIVE。先试独占，失败自动退到 AAudio SHARED，
    // 不再直接掉到 DefaultAudioSink；这样至少能拿到 AAudio 低延迟输出。
    bool opened = openWith(AAUDIO_SHARING_MODE_EXCLUSIVE);
    if (!opened) {
        LOGW("AAudio exclusive unavailable, retry shared: %s", gLastError.c_str());
        opened = openWith(AAUDIO_SHARING_MODE_SHARED);
    }
    if (!opened || stream == nullptr) {
        if (gLastError.empty()) setError("AAudio open failed");
        return 0;
    }

    int actualRate = AAudioStream_getSampleRate(stream);
    int actualCh = AAudioStream_getChannelCount(stream);
    auto actualFmtValue = AAudioStream_getFormat(stream);
    int actualFmt = static_cast<int>(actualFmtValue);
    Sink *sink = new Sink();
    sink->stream = stream;
    sink->sampleRate = actualRate;
    sink->channels = actualCh;
    sink->format = actualFmt;
    sink->bytesPerFrame = bytesForFormat(actualFmt) * actualCh;
    sink->baseFrames = 0;
    sink->baseWritten = 0;
    sink->baseRead = 0;
    sink->playRequested = false;
    sink->volume = 1.0f;
    sink->sharingMode = usedSharing;
    setError("");
    LOGI("open %d Hz %d ch format %d sharing %d", actualRate, actualCh, actualFmt, usedSharing);
    return static_cast<jlong>(reinterpret_cast<intptr_t>(sink));
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeSetPlayRequested(
        JNIEnv *, jclass, jlong handle, jboolean requested) {
    Sink *s = sinkOf(handle);
    if (s) s->playRequested = (requested == JNI_TRUE);
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    // 记录“想播”；即使这次 start 没成功，后续 write 还会重试。
    s->playRequested = true;
    aaudio_stream_state_t st = AAudioStream_getState(s->stream);
    if (st == AAUDIO_STREAM_STATE_STARTED || st == AAUDIO_STREAM_STATE_STARTING) return;
    if (isTransientState(st)) st = waitStable(s, 60);
    if (!canStartFrom(st)) {
        LOGW("start skipped, state=%d", (int) st);
        return;
    }
    auto r = AAudioStream_requestStart(s->stream);
    if (r != AAUDIO_OK) {
        setError("AAudio start failed: " + std::to_string(r));
        LOGW("start failed %d (state=%d)", r, (int) st);
        return;
    }
    // requestStart 是异步的。只等 STARTING/STARTED，绝不把 PAUSED/STOPPED 当成功；
    // 没到就保持 playRequested，让第一帧 write 再拉起。
    for (int i = 0; i < 15; i++) {
        st = AAudioStream_getState(s->stream);
        if (st == AAUDIO_STREAM_STATE_STARTED || st == AAUDIO_STREAM_STATE_STARTING) break;
        usleep(2000);
    }
    if (st != AAUDIO_STREAM_STATE_STARTED && st != AAUDIO_STREAM_STATE_STARTING) {
        LOGW("start not effective yet, state=%d", (int) st);
    }
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePause(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    s->playRequested = false;
    auto st = AAudioStream_getState(s->stream);
    // 状态图里 requestPause 是从 Started 发出的；Starting 上先等它落定。
    if (st == AAUDIO_STREAM_STATE_STARTING) st = waitStable(s, 200);
    if (st == AAUDIO_STREAM_STATE_STARTED) {
        AAudioStream_requestPause(s->stream);
        // 等 PAUSED 落定，但最多 ~120ms；等不到也不阻塞播放线程。
        for (int i = 0; i < 60; i++) {
            st = AAudioStream_getState(s->stream);
            if (st == AAUDIO_STREAM_STATE_PAUSED) break;
            usleep(2000);
        }
    }
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFlush(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return -1;

    int64_t t0 = nowMs();
    // AAudio 文档：requestFlush 只在 PAUSING/PAUSED 有效；数据只在 STARTED 流动。
    // 状态图：Started -> Pausing -> Paused -> Flushing -> Flushed -> Starting。
    auto st = AAudioStream_getState(s->stream);

    // 0.5.34 的回归点：STARTING 上 requestPause 会把这个 ROM 永久卡在 PAUSING。
    // requestPause 只从 STARTED 发出；STARTING 先等它落定。
    if (st == AAUDIO_STREAM_STATE_STARTING) {
        st = waitStable(s, 300);
        if (st == AAUDIO_STREAM_STATE_STARTING) {
            // 还没真正开始，没有旧音频要丢；保持 STARTING，下一帧 write 继续等。
            LOGW("flush skipped: still STARTING");
            int64_t read = AAudioStream_getFramesRead(s->stream);
            s->baseFrames = read;
            s->baseRead = read;
            s->baseWritten = AAudioStream_getFramesWritten(s->stream);
            return static_cast<jint>(st);
        }
    }

    if (st == AAUDIO_STREAM_STATE_STARTED) {
        auto r = AAudioStream_requestPause(s->stream);
        if (r == AAUDIO_OK) {
            st = waitForState(s, AAUDIO_STREAM_STATE_PAUSED, 300);
        } else {
            LOGW("requestPause failed %d, state=%d", r, (int) st);
        }
    }

    // 进来时已经是 PAUSING（上一次 pause 没落定）：只等它到 PAUSED，
    // 不在 PAUSING 上再 requestFlush/requestStop，这个 ROM 会永久卡住。
    if (st == AAUDIO_STREAM_STATE_PAUSING) {
        st = waitForState(s, AAUDIO_STREAM_STATE_PAUSED, 500);
    }

    if (st == AAUDIO_STREAM_STATE_PAUSED) {
        auto r = AAudioStream_requestFlush(s->stream);
        if (r == AAUDIO_OK) {
            st = waitForState2(s, AAUDIO_STREAM_STATE_FLUSHED, AAUDIO_STREAM_STATE_STOPPED, 300);
        } else {
            LOGW("requestFlush failed %d, state=%d", r, (int) st);
        }
    }

    // 仍然停在 PAUSING/FLUSHING：不在这里 stop（多半 INVALID_STATE）。
    // 把状态返回给 Java，由 Java 关流重开，保证下一次写入一定能 start。
    int64_t read = AAudioStream_getFramesRead(s->stream);
    s->baseFrames = read;
    s->baseRead = read;
    s->baseWritten = AAudioStream_getFramesWritten(s->stream);
    LOGI("flush done %lldms state=%d", (long long) (nowMs() - t0), (int) st);
    return static_cast<jint>(st);
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePendingFrames(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return 0;
    int64_t w = AAudioStream_getFramesWritten(s->stream);
    int64_t r = AAudioStream_getFramesRead(s->stream);
    if (r < s->baseRead) {
        // 少数 ROM 会在 flush/stop 后把 framesRead 归零；重新锚定，避免 pending 永久为正。
        s->baseRead = r;
        s->baseWritten = w;
    }
    int64_t pending = (w - s->baseWritten) - (r - s->baseRead);
    if (pending < 0) pending = 0;
    int32_t cap = AAudioStream_getBufferCapacityInFrames(s->stream);
    if (cap <= 0) cap = s->sampleRate / 10;
    if (pending > cap) pending = cap;
    return static_cast<jint>(pending);
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeXRunCount(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return -1;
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

    int frames = bytes / s->bytesPerFrame;
    if (frames <= 0) return 0;
    // 暂停/还没要求播放：不要假装写成功把 PCM 吞掉，返回 0 让渲染器保留这块数据。
    if (!s->playRequested) return 0;

    auto st = AAudioStream_getState(s->stream);
    if (st == AAUDIO_STREAM_STATE_FLUSHING
            || st == AAUDIO_STREAM_STATE_PAUSING
            || st == AAUDIO_STREAM_STATE_STOPPING) {
        // 过渡态不写、更不阻塞；交给 ExoPlayer 下一次 retry。
        return 0;
    }
    // play() 之后流通常还在 STARTING。这里必须等它落定再写：
    // 直接返回 0 会让 handleBuffer 误以为数据已被接收，整条管线空转。
    if (st == AAUDIO_STREAM_STATE_STARTING) {
        for (int i = 0; i < 20 && st == AAUDIO_STREAM_STATE_STARTING; i++) {
            usleep(2000);
            st = AAudioStream_getState(s->stream);
        }
        if (st != AAUDIO_STREAM_STATE_STARTED) return 0;
    }
    if (canStartFrom(st)) {
        LOGI("auto-start from state=%d", (int) st);
        auto r = AAudioStream_requestStart(s->stream);
        if (r != AAUDIO_OK) {
            // 过渡态里 requestStart 会 INVALID_STATE；返回 0，下次再试，不报致命错误。
            LOGW("auto-start failed %d (state=%d)", r, (int) st);
            return 0;
        }
        // requestStart 是异步的；等到真正 STARTED 再写。只等 40ms，
        // 等不到就返回 0，让 ExoPlayer 下一帧重试，绝不阻塞播放线程。
        for (int i = 0; i < 20; i++) {
            st = AAudioStream_getState(s->stream);
            if (st == AAUDIO_STREAM_STATE_STARTED) break;
            usleep(2000);
        }
    }
    // 文档：只有 STARTED 才允许数据流动。STARTING 上写可能返回 INVALID_STATE。
    if (st != AAUDIO_STREAM_STATE_STARTED) return 0;

    int64_t total = 0;

    if (std::fabs(s->volume - 1.0f) > 0.001f) {
        size_t scaledBytes = static_cast<size_t>(frames) * s->bytesPerFrame;
        s->scaledBuffer.resize(scaledBytes);
        std::memcpy(s->scaledBuffer.data(), src, scaledBytes);
        if (s->format == AAUDIO_FORMAT_PCM_I16) {
            int16_t *p = reinterpret_cast<int16_t *>(s->scaledBuffer.data());
            int samples = frames * s->channels;
            for (int i = 0; i < samples; i++) p[i] = static_cast<int16_t>(p[i] * s->volume);
        } else if (s->format == AAUDIO_FORMAT_PCM_FLOAT) {
            float *p = reinterpret_cast<float *>(s->scaledBuffer.data());
            int samples = frames * s->channels;
            for (int i = 0; i < samples; i++) p[i] *= s->volume;
        } else if (s->format == 3) {
            // I24_PACKED：小端 3 字节有符号。先符号扩展到 int32，乘完音量再裁回 3 字节。
            uint8_t *p = s->scaledBuffer.data();
            int samples = frames * s->channels;
            for (int i = 0; i < samples; i++) {
                int32_t v = static_cast<int32_t>(
                        (static_cast<uint32_t>(p[i * 3])) |
                        (static_cast<uint32_t>(p[i * 3 + 1]) << 8) |
                        (static_cast<uint32_t>(p[i * 3 + 2]) << 16));
                if (v & 0x800000) v |= ~0xFFFFFF;
                v = static_cast<int32_t>(v * s->volume);
                p[i * 3] = static_cast<uint8_t>(v & 0xFF);
                p[i * 3 + 1] = static_cast<uint8_t>((v >> 8) & 0xFF);
                p[i * 3 + 2] = static_cast<uint8_t>((v >> 16) & 0xFF);
            }
        } else if (s->format == 4) {
            int32_t *p = reinterpret_cast<int32_t *>(s->scaledBuffer.data());
            int samples = frames * s->channels;
            for (int i = 0; i < samples; i++) p[i] = static_cast<int32_t>(p[i] * s->volume);
        }
        src = s->scaledBuffer.data();
    }

    // 关键：timeout=0 非阻塞。AAudio 文档明确“数据只在 STARTED 流动”；
    // 在 FLUSHED/PAUSED 上用阻塞写会等满 timeout 返回 0，旧代码 2s x 4 次
    // 正好把播放线程挂住 8 秒，表现为 seek 后 BUFFERING。
    while (total < frames) {
        int64_t n = AAudioStream_write(s->stream, src + total * s->bytesPerFrame,
                                       frames - total, 0);
        if (n < 0) {
            if (n == AAUDIO_ERROR_WOULD_BLOCK) break;
            setError("AAudio write failed: " + std::to_string(n));
            return static_cast<jint>(n);
        }
        if (n == 0) break;
        total += n;
    }
    return static_cast<jint>(total * s->bytesPerFrame);
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeResetPosition(
        JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    // configure 复用同一条流时，framesRead 还停在旧位置；以当前计数为新 0 点，
    // 第一帧 PCM 的 presentationTimeUs 才是真正的媒体位置。
    int64_t read = AAudioStream_getFramesRead(s->stream);
    s->baseFrames = read;
    s->baseRead = read;
    s->baseWritten = AAudioStream_getFramesWritten(s->stream);
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePositionUs(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return -1;
    // 不使用 AAudioTimestamp：部分 NDK 版本的 timestamp 类型/API 级别不稳定。
    // framesRead 才是硬件已经消费的量，进度条应与实际声音同步。
    int64_t frames = AAudioStream_getFramesRead(s->stream);
    int64_t rel = frames - s->baseFrames;
    if (rel < 0) {
        // 部分 ROM 在 flush 后会把 framesRead 计数器归零；此时旧 base 已经失效，
        // 继续用旧 base 会让进度长时间卡在 0 再突然跳。重新锚定到当前计数。
        s->baseFrames = frames;
        rel = 0;
    }
    return static_cast<jlong>(rel * 1000000LL / s->sampleRate);
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetState(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return s ? static_cast<jint>(AAudioStream_getState(s->stream)) : -1;
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetFramesRead(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return s ? static_cast<jlong>(AAudioStream_getFramesRead(s->stream)) : -1;
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetFramesWritten(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return s ? static_cast<jlong>(AAudioStream_getFramesWritten(s->stream)) : -1;
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeIsPlayRequested(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return (s && s->playRequested) ? JNI_TRUE : JNI_FALSE;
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

extern "C" JNIEXPORT jstring JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeLastError(JNIEnv *env, jclass) {
    std::lock_guard<std::mutex> lk(gLock);
    return env->NewStringUTF(gLastError.c_str());
}
