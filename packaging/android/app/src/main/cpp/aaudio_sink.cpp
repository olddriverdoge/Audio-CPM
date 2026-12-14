#include <jni.h>
#include <aaudio/AAudio.h>
#include <android/log.h>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <unistd.h>
#include <cmath>
#include <algorithm>
#include <mutex>
#include <atomic>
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
    bool playing = false;
    bool paused = false;
    int sharingMode = 0;
    float volume = 1.0f;
    std::vector<uint8_t> scaledBuffer;
    // 输出端计量：直接对即将写入 DAC 的 PCM 做统计。
    // ExoPlayer 的 AudioProcessor 在 HiFi/直出/offload 路径上可能整段不运行，
    // 那时 bands 恒为 0，但这里的样本永远是真的（因为它就是送进驱动的数据）。
    std::atomic<float> mRms{0.0f};
    std::atomic<float> mPeak{0.0f};
    std::atomic<float> mBass{0.0f};
    std::atomic<float> mMid{0.0f};
    std::atomic<float> mHigh{0.0f};
    std::atomic<uint64_t> mFrames{0};
    float lpLo = 0.0f;
    float lpHi = 0.0f;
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

static Sink *sinkOf(jlong handle) {
    return reinterpret_cast<Sink *>(static_cast<intptr_t>(handle));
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
        // 保留约 40ms 的硬件缓冲，兼顾低延迟和连续输出。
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
    sink->playing = false;
    sink->paused = false;
    sink->volume = 1.0f;
    sink->sharingMode = usedSharing;
    setError("");
    LOGI("open %d Hz %d ch format %d sharing %d", actualRate, actualCh, actualFmt, usedSharing);
    return static_cast<jlong>(reinterpret_cast<intptr_t>(sink));
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    // 从 PAUSING 状态立刻 start 在部分 ROM 会返回 INVALID_STATE，
    // 表现为恢复播放后反复 underrun/一卡一卡；等状态真正到 PAUSED 再启动。
    s->paused = false;
    for (int i = 0; i < 50; i++) {
        auto st = AAudioStream_getState(s->stream);
        if (st != AAUDIO_STREAM_STATE_PAUSING && st != AAUDIO_STREAM_STATE_STARTING) break;
        usleep(2000);
    }
    auto r = AAudioStream_requestStart(s->stream);
    if (r != AAUDIO_OK) {
        setError("AAudio start failed: " + std::to_string(r));
        LOGW("start failed %d", r);
        return;
    }
    s->playing = true;
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePause(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    // 先标记 paused，避免 pause 未完成时 handleBuffer 里的 auto-start
    // 又把流拉起来，造成“暂停后自己恢复/恢复后反复卡顿”。
    s->paused = true;
    s->playing = false;
    AAudioStream_requestPause(s->stream);
    // 等 PAUSED 落定再返回，恢复时不会撞上 PAUSING。
    for (int i = 0; i < 50; i++) {
        if (AAudioStream_getState(s->stream) == AAUDIO_STREAM_STATE_PAUSED) break;
        usleep(2000);
    }
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFlush(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    // AAudio 要求先 pause 再 flush；直接在播放中 flush 部分 ROM 会阻塞，
    // 表现就是拖动/点指定位置后整个 UI 卡死。
    bool wasPlaying = s->playing;
    s->playing = false;
    if (wasPlaying) s->paused = false; else s->paused = true;
    AAudioStream_requestPause(s->stream);
    for (int i = 0; i < 50; i++) {
        if (AAudioStream_getState(s->stream) == AAUDIO_STREAM_STATE_PAUSED) break;
        usleep(2000);
    }
    // 用 framesRead 做 seek 后的基准，不能用 framesWritten：
    // 写入量比实际听到的量多一个硬件缓冲，用 written 会让进度条整体提前。
    int64_t readBeforeFlush = AAudioStream_getFramesRead(s->stream);
    s->baseFrames = readBeforeFlush;
    AAudioStream_requestFlush(s->stream);
    int64_t readAfterFlush = AAudioStream_getFramesRead(s->stream);
    if (readAfterFlush < readBeforeFlush) s->baseFrames = 0; // 计数器被 ROM 归零
    if (wasPlaying) {
        auto r = AAudioStream_requestStart(s->stream);
        if (r == AAUDIO_OK) s->playing = true;
    }
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePendingFrames(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || s->paused) return 0;
    int64_t written = AAudioStream_getFramesWritten(s->stream);
    int64_t read = AAudioStream_getFramesRead(s->stream);
    int64_t pending = written - read;
    return static_cast<jint>(pending < 0 ? 0 : (pending > INT32_MAX ? INT32_MAX : pending));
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
    // 暂停期间 ExoPlayer 仍可能补一帧 preroll；直接丢弃，不能在这里 start，
    // 否则 pause 会被 handleBuffer 的 auto-start 顶回去。
    if (s->paused) return bytes;
    // 某些调用顺序下 Media3 先写数据、后调用 play()，AAudio 未 start 时 write 会失败或静音。
    // 这里做一次幂等启动，避免“显示播放但没声音”。
    if (!s->playing) {
        auto r = AAudioStream_requestStart(s->stream);
        if (r == AAUDIO_OK) s->playing = true;
    }
    int64_t total = 0;

    if (std::fabs(s->volume - 1.0f) > 0.001f) {
        size_t bytes = static_cast<size_t>(frames) * s->bytesPerFrame;
        s->scaledBuffer.resize(bytes);
        std::memcpy(s->scaledBuffer.data(), src, bytes);
        if (s->format == AAUDIO_FORMAT_PCM_I16) {
            int16_t *p = reinterpret_cast<int16_t *>(s->scaledBuffer.data());
            int samples = frames * s->channels;
            for (int i = 0; i < samples; i++) p[i] = static_cast<int16_t>(p[i] * s->volume);
        } else if (s->format == AAUDIO_FORMAT_PCM_FLOAT) {
            float *p = reinterpret_cast<float *>(s->scaledBuffer.data());
            int samples = frames * s->channels;
            for (int i = 0; i < samples; i++) p[i] *= s->volume;
        }
        src = s->scaledBuffer.data();
    }

    // ---- 计量：按 mono 混音算 RMS / 峰值 / 三频段能量 ----
    {
        const int ch = s->channels;
        const int totalSamples = frames * ch;
        const float aLo = 1.0f - std::exp(-2.0f * 3.14159265f * 180.0f / (float)s->sampleRate);
        const float aHi = 1.0f - std::exp(-2.0f * 3.14159265f * 2000.0f / (float)s->sampleRate);
        double sum2 = 0.0, sb = 0.0, sm = 0.0, sh = 0.0;
        float pk = 0.0f;
        int n = 0;
        for (int i = 0; i + ch <= totalSamples; i += ch) {
            float x = 0.0f;
            if (s->format == AAUDIO_FORMAT_PCM_I16) {
                const int16_t *p = reinterpret_cast<const int16_t *>(src);
                for (int c = 0; c < ch; c++) x += p[i + c] / 32768.0f;
            } else {
                const float *p = reinterpret_cast<const float *>(src);
                for (int c = 0; c < ch; c++) x += p[i + c];
            }
            x /= (float)ch;
            s->lpLo += aLo * (x - s->lpLo);
            s->lpHi += aHi * (x - s->lpHi);
            const float lo = s->lpLo;
            const float mi = s->lpHi - s->lpLo;
            const float hi = x - s->lpHi;
            sb += std::fabs(lo); sm += std::fabs(mi); sh += std::fabs(hi);
            sum2 += (double)x * x;
            if (std::fabs(x) > pk) pk = std::fabs(x);
            n++;
        }
        if (n > 0) {
            const float rms = (float)std::sqrt(sum2 / n);
            // 峰值跟随按**秒**衰减（τ=0.10s），不按"每次 write 调用"。
            // 原来固定 ×0.80/次：缓冲区一换（播放器 chunk 大小、是否开频谱、
            // 是否 offload）衰减速度就跟着变，同一个鼓点在封面上的观感完全不同。
            const float secs = (float)frames / (float)std::max(1, s->sampleRate);
            const float kDecay = std::exp(-secs / 0.10f);
            auto decay = [kDecay](std::atomic<float> &slot, float v) {
                float prev = slot.load(std::memory_order_relaxed) * kDecay;
                slot.store(v > prev ? v : prev, std::memory_order_relaxed);
            };
            decay(s->mRms, std::min(1.0f, rms));
            decay(s->mPeak, std::min(1.0f, pk));
            decay(s->mBass, std::min(1.0f, (float)(sb / n) * 2.2f));
            decay(s->mMid, std::min(1.0f, (float)(sm / n) * 3.0f));
            decay(s->mHigh, std::min(1.0f, (float)(sh / n) * 4.0f));
            s->mFrames.fetch_add((uint64_t)frames, std::memory_order_relaxed);
        }
    }

    while (total < frames) {
        int64_t n = AAudioStream_write(s->stream, src + total * s->bytesPerFrame,
                                       frames - total, 2000000000LL); // 2s
        if (n < 0) {
            setError("AAudio write failed: " + std::to_string(n));
            return static_cast<jint>(n);
        }
        if (n == 0) continue;
        total += n;
    }
    return static_cast<jint>(total * s->bytesPerFrame);
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePositionUs(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return -1;
    // 不使用 AAudioTimestamp：部分 NDK 版本的 timestamp 类型/API 级别不稳定。
    // framesWritten 是“已提交给硬件”的量，比耳朵听到的多一个缓冲；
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

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeMeter(
        JNIEnv *env, jclass, jlong handle, jfloatArray out) {
    Sink *s = sinkOf(handle);
    if (!s || !out) return;
    float v[5];
    v[0] = s->mRms.load(std::memory_order_relaxed);
    v[1] = s->mPeak.load(std::memory_order_relaxed);
    v[2] = s->mBass.load(std::memory_order_relaxed);
    v[3] = s->mMid.load(std::memory_order_relaxed);
    v[4] = s->mHigh.load(std::memory_order_relaxed);
    env->SetFloatArrayRegion(out, 0, 5, v);
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeMeterFrames(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return s ? (jlong)s->mFrames.load(std::memory_order_relaxed) : 0;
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
