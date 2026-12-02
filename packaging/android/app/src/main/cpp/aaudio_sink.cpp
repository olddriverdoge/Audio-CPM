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
    bool playing = false;
    bool paused = false;
    int sharingMode = 0;
    float volume = 1.0f;
    std::vector<uint8_t> scaledBuffer;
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
    // AAUDIO_FORMAT_PCM_I24_PACKED / I32 从 API 31 才有；用数值避免低 NDK 头文件缺枚举。
    if (fmt == 3) return 3;
    if (fmt == 4) return 4;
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
    sink->baseWritten = 0;
    sink->baseRead = 0;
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
    // requestStart 是异步的；STARTING 阶段 write 在部分 ROM 会返回 INVALID_STATE。
    // 等到 STARTED/STARTING 再交给解码线程，避免第一帧被拒后进入 BUFFERING。
    for (int i = 0; i < 100; i++) {
        auto st = AAudioStream_getState(s->stream);
        if (st == AAUDIO_STREAM_STATE_STARTED
                || st == AAUDIO_STREAM_STATE_STARTING
                || st == AAUDIO_STREAM_STATE_PAUSED
                || st == AAUDIO_STREAM_STATE_STOPPED) break;
        usleep(2000);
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
    // seek 后允许 handleBuffer 的 auto-start 重新拉起流；暂停中 seek 则保持丢弃。
    s->paused = false;

    // 只有真正在 STARTED/STARTING 时才需要 pause；STOPPED/FLUSHED 上 requestPause
    // 会返回 INVALID_STATE，后面的状态轮询会白等 200ms。
    auto beforeState = AAudioStream_getState(s->stream);
    if (beforeState == AAUDIO_STREAM_STATE_STARTED
            || beforeState == AAUDIO_STREAM_STATE_STARTING) {
        AAudioStream_requestPause(s->stream);
        for (int i = 0; i < 100; i++) {
            if (AAudioStream_getState(s->stream) == AAUDIO_STREAM_STATE_PAUSED) break;
            usleep(2000);
        }
    }

    // requestFlush 是异步的：调用后流先进入 FLUSHING，真正到 FLUSHED 才能
    // requestStart。之前没等状态就直接 start，部分 ROM 的 EXCLUSIVE 流会返回
    // INVALID_STATE，之后 write 一直喂不进去，表现就是 seek 后永久 BUFFERING。
    bool flushed = false;
    auto flushResult = AAudioStream_requestFlush(s->stream);
    if (flushResult == AAUDIO_OK) {
        for (int i = 0; i < 100; i++) {
            auto st = AAudioStream_getState(s->stream);
            if (st == AAUDIO_STREAM_STATE_FLUSHED
                    || st == AAUDIO_STREAM_STATE_PAUSED
                    || st == AAUDIO_STREAM_STATE_STOPPED) {
                flushed = true;
                break;
            }
            usleep(2000);
        }
    }
    if (!flushed) {
        // 部分 ROM 的 EXCLUSIVE 流不支持 requestFlush，或 200ms 内没到 FLUSHED：
        // 直接 stop 清空硬件缓冲，不能在 FLUSHING 状态 start。
        AAudioStream_requestStop(s->stream);
        for (int i = 0; i < 100; i++) {
            if (AAudioStream_getState(s->stream) == AAUDIO_STREAM_STATE_STOPPED) break;
            usleep(2000);
        }
    }

    // flush 完成后再取基准：framesRead 在部分 ROM 上会归零，也可能继续增长；
    // 用 flush 后的实时值，进度和 pending 都从这里重新算。
    int64_t readAfterFlush = AAudioStream_getFramesRead(s->stream);
    s->baseFrames = readAfterFlush;
    s->baseRead = readAfterFlush;
    s->baseWritten = AAudioStream_getFramesWritten(s->stream);

    if (wasPlaying) {
        auto r = AAudioStream_requestStart(s->stream);
        if (r != AAUDIO_OK) {
            // flush 后直接 start 失败：stop 到稳定状态再 start 一次。
            AAudioStream_requestStop(s->stream);
            for (int i = 0; i < 100; i++) {
                if (AAudioStream_getState(s->stream) == AAUDIO_STREAM_STATE_STOPPED) break;
                usleep(2000);
            }
            r = AAudioStream_requestStart(s->stream);
        }
        if (r == AAUDIO_OK) {
            for (int i = 0; i < 100; i++) {
                auto st = AAudioStream_getState(s->stream);
                if (st == AAUDIO_STREAM_STATE_STARTED
                        || st == AAUDIO_STREAM_STATE_STARTING
                        || st == AAUDIO_STREAM_STATE_PAUSED
                        || st == AAUDIO_STREAM_STATE_STOPPED) break;
                usleep(2000);
            }
            s->playing = true;
            s->paused = false;
        } else {
            // 关键：启动失败不能再把 paused 置真。nativeWrite 看到 paused 会
            // 直接 return bytes 假装写成功，PCM 被永久丢弃，表现就是 state=3、
            // playing=true、频谱有数据，但 framesRead 不增长、位置卡死。
            // 这里保持 paused=false，让 nativeWrite 的 auto-start 再试。
            setError("AAudio start after flush failed: " + std::to_string(r));
            s->playing = false;
            s->paused = false;
        }
    } else {
        s->paused = true;
    }
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePendingFrames(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || s->paused) return 0;
    int64_t written = AAudioStream_getFramesWritten(s->stream) - s->baseWritten;
    int64_t read = AAudioStream_getFramesRead(s->stream) - s->baseRead;
    int64_t pending = written - read;
    // flush 后 framesWritten/framesRead 可能只归零一个，差值会变成几十万帧；
    // 这里按物理缓冲上限截断，避免 hasPendingData() 永久为 true 把渲染器卡住。
    if (pending < 0) pending = 0;
    if (pending > s->sampleRate) pending = s->sampleRate;
    return static_cast<jint>(pending > INT32_MAX ? INT32_MAX : pending);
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
        if (r == AAUDIO_OK) {
            s->playing = true;
            for (int i = 0; i < 100; i++) {
                auto st = AAudioStream_getState(s->stream);
                if (st == AAUDIO_STREAM_STATE_STARTED
                        || st == AAUDIO_STREAM_STATE_STARTING
                        || st == AAUDIO_STREAM_STATE_PAUSED
                        || st == AAUDIO_STREAM_STATE_STOPPED) break;
                usleep(2000);
            }
        } else {
            setError("AAudio auto-start failed: " + std::to_string(r));
            return -3;
        }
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

    int zeroRetries = 0;
    while (total < frames) {
        int64_t n = AAudioStream_write(s->stream, src + total * s->bytesPerFrame,
                                       frames - total, 2000000000LL); // 2s
        if (n < 0) {
            setError("AAudio write failed: " + std::to_string(n));
            return static_cast<jint>(n);
        }
        if (n == 0) {
            // 流在 STARTING/FLUSHING 时可能短暂返回 0；最多重试 3 次，
            // 不能再 continue 死循环把 ExoPlayer 的播放线程挂住。
            if (++zeroRetries > 3) {
                setError("AAudio write returned 0");
                return -2;
            }
            usleep(1000);
            continue;
        }
        zeroRetries = 0;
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
